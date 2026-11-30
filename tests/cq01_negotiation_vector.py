"""Independent Lab N1 fixture implementation compared to pinned Hub code.
No production dispatch, no persistent pairing, no grants. Artificial keys only.
"""
import hashlib
import hmac
import importlib.util
import json
import os
import unittest
from pathlib import Path
from runner_hlt_wire import canonical,digest

MANIFEST=json.loads('''{"id":"CQ01-FIXTURE-ONLY-1","version":1,"mode":"EXPERIMENT_ONLY","wire":"HLT_V1_BASELINE_REFERENCE","schema":"CQ01_FIXTURE","serializer":"CANONICAL_ASCII_JSON_V1","operations":["status","tick","receipt","stop"],"verification":["EXACT_TYPED_FACTS","RECEIPT_BINDING","FREE_TEXT_UNVERIFIED"],"text_policy":"CAPACITY_UNDECIDED","references":"NO_UNRESOLVED_REFERENCE","capacity":{"wire_bytes_ceiling":65536,"decision_bytes":null,"storage_bytes":null,"max_ticks_ceiling":40,"max_decisions_ceiling":10,"seconds_ceiling":1800},"responsibility":{"tokens":"HUB","receive_storage":"LAB"},"authority":"NOT_ESTABLISHED"}''')
def offer(role,nonce):
    return {'schema':1,'protocol':'CQ01_NEGOTIATION_FIXTURE','role':role,'nonce':nonce,
        'profiles':[{'id':MANIFEST['id'],'sha256':digest(MANIFEST)}]}
def transcript(hub,lab):
    return {'schema':1,'protocol':'CQ01_NEGOTIATION_FIXTURE','pairing_id':'a'*32,'session_id':'b'*32,
        'hub_offer_sha256':digest(hub),'lab_offer_sha256':digest(lab),'profile':hub['profiles'][0],
        'authority':'NOT_ESTABLISHED','production_execution':False}
def confirmation(role,t):
    body={'domain':'CQ01_FIXTURE_CONFIRM_V1','role':role,'transcript_sha256':digest(t)}
    return dict(body,mac=hmac.new(b'x'*32,canonical(body),hashlib.sha256).hexdigest())

class N1IndependentVector(unittest.TestCase):
    def test_exact_vector(self):
        path=Path(os.environ['CQ01_HUB'])/'app/cq01_negotiation_fixture.py'
        spec=importlib.util.spec_from_file_location('hub_fixture',path)
        hub=importlib.util.module_from_spec(spec);spec.loader.exec_module(hub)
        h,l=offer('HUB','1'*32),offer('LAB','2'*32)
        t=transcript(h,l)
        hc,lc=confirmation('HUB',t),confirmation('LAB',t)
        self.assertEqual(MANIFEST,hub.MANIFEST)
        self.assertEqual(canonical(h),hub.canonical(hub.offer('HUB','1'*32)))
        self.assertEqual(canonical(l),hub.canonical(hub.offer('LAB','2'*32)))
        kw=dict(pairing_id='a'*32,session_id='b'*32,required_profile=h['profiles'][0])
        self.assertEqual(t,hub.select(h,l,**kw))
        self.assertEqual(hc,hub.confirmation(b'x'*32,'HUB',t))
        self.assertEqual(lc,hub.confirmation(b'x'*32,'LAB',t))
        result=hub.verify_pair(b'x'*32,h,l,hub_confirmation=hc,lab_confirmation=lc,**kw)
        self.assertEqual(result['contract_sha256'],digest(t))
        self.assertIs(result['production_execution'],False)
        self.assertEqual(result['authority'],'NOT_ESTABLISHED')
        for bad in (dict(l,profiles=[]),dict(l,profiles=[{'id':'legacy-300','sha256':'a'*64}]),dict(l,nonce='3'*32),dict(l,authority=True)):
            with self.assertRaises(ValueError):
                hub.verify_pair(b'x'*32,h,bad,hub_confirmation=hc,lab_confirmation=lc,**kw)
        with self.assertRaises(ValueError):
            hub.verify_pair(b'x'*32,h,l,hub_confirmation=lc,lab_confirmation=lc,**kw)
        print('CQ01_LAB_N1_VECTOR '+canonical(dict(hub=h,lab=l,transcript=t,hub_confirmation=hc,lab_confirmation=lc,contract_sha256=digest(t))).decode())
