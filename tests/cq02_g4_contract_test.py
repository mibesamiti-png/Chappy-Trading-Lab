"""G4 independently implemented peer contract interoperability."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/"operations"), os.environ["CQ_HUB_ROOT"]]
import cq02_g4_contract_candidate as lab
from app import hlt_v2_contract as hub
from app import hlt_v2_codec as hub_codec
from app.hlt_local import Pairing
from app.foundation_store import Store
from dev_cq02_g3_test import FileFixtureVault

class ContractInterop(unittest.TestCase):
    def test_bilateral_confirmation_readback_reconnect(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            p=Pairing(8765,"a"*32,"b"*32,b"x"*32)
            ids=dict(pairing_id=p.pairing_id,session_id=p.session_id)
            h=hub.offer("HUB","1"*32);l=lab.offer("2"*32)
            ht=hub.transcript(h,l,**ids)
            lt=lab.transcript(h,l,p.pairing_id,p.session_id)
            self.assertEqual(ht,lt)
            self.assertEqual(hub.digest(ht),lab.digest(lt))
            hc=hub.confirmation(p.key,"HUB",ht)
            lc=lab.confirmation(p.key,"LAB",lt)
            self.assertEqual(hc,lab.confirmation(p.key,"HUB",lt))
            self.assertEqual(lc,hub.confirmation(p.key,"LAB",ht))
            hs=Store(FileFixtureVault(root/"hub.json"))
            hp=hub.pin_candidate(p.key,"HUB",h,l,**ids,hub_confirmation=hc,lab_confirmation=lc)
            lp=lab.candidate(p.key,h,l,p.pairing_id,p.session_id,hc,lc)
            hub.save_pin(hs,p.key,"HUB",hp,**ids)
            lab.save_pin(root,p.key,p.pairing_id,p.session_id,lp)
            self.assertEqual(lp["body"]["contract"],hp["body"]["contract"])
            self.assertEqual(lp["body"]["contract"]["authority"],"NOT_ESTABLISHED")
            hs=Store(FileFixtureVault(root/"hub.json"))
            a=hub.ConnectionProof(hs,p,"HUB")
            b=lab.Connection(root,p.key,p.pairing_id,p.session_id)
            c=a.begin()
            proof=lab.proof(root,p.key,p.pairing_id,p.session_id,c)
            self.assertEqual(a.accept(proof)["contract_sha256"],lab.digest(lt))
            d=b.begin()
            hp2=hub.proof(hs,p.key,"HUB",challenge=d,**ids)
            self.assertEqual(b.accept(hp2),a.read())
            with self.assertRaises(hub_codec.CodecError):a.accept(proof)
            with self.assertRaises(ValueError):b.accept(hp2)
            with self.assertRaises(hub_codec.CodecError):a.read()
            with self.assertRaises(ValueError):b.read()
            c=a.begin();d=b.begin()
            a.accept(lab.proof(root,p.key,p.pairing_id,p.session_id,c))
            b.accept(hub.proof(hs,p.key,"HUB",challenge=d,**ids))
            self.assertEqual(a.read(),b.read())
            print("CQ02_G4_BILATERAL PASS contract_sha256="+lab.digest(lt)+" authority=NOT_ESTABLISHED fixture_only",flush=True)
