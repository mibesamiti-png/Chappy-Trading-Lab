"""Pairing adapter tests with simulated Vault; no claim of real DPAPI."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'operations'))
import runner_hlt_pairing as pairing


class PairingTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.payloads={}
        payloads=self.payloads
        class FakeVault:
            def __init__(self,path):self.path=path
            def save(self,value):
                self.path.write_bytes(b'fixture encrypted marker')
                payloads[self.path]=value
            def load(self):return payloads.get(self.path,'')
        self.vault=FakeVault
        self.record=dict(schema=1,app='Chappy-Trading-Lab',
            scope='LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY',port=12345,
            pairing_id='a'*32,session_id='b'*32,key_hex='c'*64)

    def test_explicit_setup_then_restore_without_rebinding(self):
        self.assertIsNone(pairing.load(self.root,self.vault))
        with self.assertRaisesRegex(ValueError,'HLT_PAIRING_APPROVAL'):
            pairing.provision(self.root,self.vault,self.record)
        self.assertEqual(list(self.root.iterdir()),[])
        self.assertTrue(pairing.provision(self.root,self.vault,self.record,approved=True))
        self.assertEqual(pairing.load(self.root,self.vault),self.record)
        self.assertTrue(pairing.valid(self.root,self.vault,self.record))
        with self.assertRaises(FileExistsError):
            pairing.provision(self.root,self.vault,self.record,approved=True)
        self.assertFalse(pairing.valid(self.root,self.vault,dict(self.record,port=12346)))
        self.assertEqual([p.name for p in self.root.iterdir()],[pairing.NAME])

    def test_bad_record_and_unreadable_vault_refuse(self):
        for change in ({'port':True},{'key_hex':'x'*64},{'scope':'SCIENCE'},
                       {'session_id':'z'*32},{'schema':True},{'extra':'x'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                pairing.provision(self.root,self.vault,dict(self.record,**change),approved=True)
        self.assertEqual(list(self.root.iterdir()),[])
        pairing.provision(self.root,self.vault,self.record,approved=True)
        self.payloads[self.root/pairing.NAME]=''
        self.assertFalse(pairing.valid(self.root,self.vault,self.record))
        with self.assertRaises(FileExistsError):
            pairing.provision(self.root,self.vault,self.record,approved=True)


    def test_restore_cannot_create_session_or_journal(self):
        import threading
        def restore():
            return pairing.restore_host(self.root,self.vault,{},now=lambda:100,
                execution_allowed=lambda _:True,context_allowed=lambda _:True,
                execution_lock=threading.Lock(),cancel=threading.Event(),
                app_version='0.8.49')
        self.assertIsNone(restore())
        pairing.provision(self.root,self.vault,self.record,approved=True)
        with self.assertRaises(FileNotFoundError):
            restore()
        self.assertEqual([p.name for p in self.root.iterdir()],[pairing.NAME])
