"""Synthetic in-process RPC; not live host or real permission acceptance."""
import hashlib
import hmac
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'operations'))
import runner_hlt_rpc as rpc
import runner_hlt_journal as journal
import runner_hlt_wire as wire


class HltRpcTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.key=b'x'*32
        self.pair='a'*32
        self.session='b'*32
        self.cancel=threading.Event()
        self.lock=threading.Lock()
        self.allowed=True
        self.calls=[]
        self.seen=set()
        journal.provision(self.root,self.pair,self.session,3)

    def request(self,op='tick',seq=1,body=None,rid='c'*32):
        return dict(v=1,kind='request',pairing_id=self.pair,session_id=self.session,
                    request_id=rid,issued=1700000000,op=op,seq=seq,
                    body={'response':None} if body is None and op=='tick' else body or {})

    def signed(self,req):
        return wire.canonical(dict(req,mac=hmac.new(self.key,wire.canonical(req),hashlib.sha256).hexdigest()))

    def fresh(self,req):
        rid=req['request_id']
        if rid in self.seen:return False
        self.seen.add(rid)
        return True

    def transition(self,response):
        self.calls.append(response)
        return dict(state='NEED_DECISION',request=dict(cycle=1,stage='PLAN',
                    context={},request_sha256=wire.digest({})),completed_cycles=0)

    def call(self,req):
        raw=rpc.dispatch(self.signed(req),root=self.root,key=self.key,
            pairing_id=self.pair,session_id=self.session,now=lambda:1700000000,
            accept_fresh=self.fresh,authorized=lambda:self.allowed,
            can_read=lambda:self.allowed,snapshot=lambda:dict(state='WAITING',
            reason=None,expires=1700001800,completed_cycles=0),
            transition=self.transition,cancel=self.cancel,revoke=lambda:True,
            mutation_lock=self.lock,app_version='0.8.49')
        obj=wire.decode(raw)
        mac=obj.pop('mac')
        self.assertEqual(mac,hmac.new(self.key,wire.canonical(obj),hashlib.sha256).hexdigest())
        self.assertEqual(obj['request_sha256'],wire.digest(req))
        return obj,mac

    def test_hub_fixed_vector_and_receipt_without_second_tick(self):
        req=self.request()
        self.assertEqual(wire.digest(req),'d7f7273af96501c835e3f0038d046ce1d0488f5905041be79a3b011abd3bc33b')
        self.assertEqual(json.loads(self.signed(req))['mac'],'009d9f44adc7d149516eca149385280b4fa615ecbf76b1413793a909e0b12c32')
        out,mac=self.call(req)
        self.assertEqual(mac,'31ec13a9b0ad8ba5618342c4e05461bfde33cae3538641e41d195a86a20f68fa')
        status,_=self.call(self.request('status',None,rid='d'*32))
        self.assertEqual(status['body']['next_seq'],2)
        receipt=self.request('receipt',None,dict(seq=1,request_sha256=wire.digest(req)),rid='e'*32)
        found,_=self.call(receipt)
        self.assertEqual(found['body']['state'],'FOUND')
        self.assertEqual(found['body']['result'],out['body'])
        self.allowed=False
        metadata,_=self.call(dict(receipt,request_id='f'*32))
        self.assertEqual(metadata['body']['state'],'METADATA_ONLY')
        self.assertNotIn('result',metadata['body'])
        self.assertEqual(len(self.calls),1)

    def test_uncertain_transition_cannot_replay(self):
        def fail(_):
            self.calls.append(None)
            raise RuntimeError('synthetic failure')
        self.transition=fail
        out,_=self.call(self.request())
        self.assertEqual(out['body']['state'],'NEEDS_REVIEW')
        status,_=self.call(self.request('status',None,rid='d'*32))
        self.assertEqual(status['body']['state'],'NEEDS_REVIEW')
        self.assertEqual(status['body']['next_seq'],1)
        self.call(self.request(seq=2,rid='e'*32))
        self.assertEqual(len(self.calls),1)

    def test_stop_does_not_wait_for_mutation_lock(self):
        with self.lock:
            out,_=self.call(self.request('stop',None))
        self.assertTrue(self.cancel.is_set())
        self.assertEqual(out['body']['state'],'STOPPED')
        refused,_=self.call(self.request(rid='d'*32))
        self.assertEqual(refused['body']['state'],'STOPPED')
        self.assertEqual(self.calls,[])
