"""Actual desktop adapter and embedded source acceptance with artificial consent."""
import ast
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'operations'))
import runner_hlt_desktop as desktop
import runner_synthetic_cycles as cycles
import runner_hlt_pairing as pairing
import test_runner_zip_synthetic_cycles as fixture

class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.SyntheticCycleTests('test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute')
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.payloads={}
        payloads=self.payloads
        class Vault:
            def __init__(self,path):self.path=path
            def save(self,raw):
                self.path.write_bytes(b'encrypted fixture')
                payloads[self.path]=raw
            def load(self):return payloads[self.path]
        self.vault=Vault
        self.runtime=dict(self.f.s,VERSION='0.8.50')
        self.owner=SimpleNamespace(path=str(self.root/'existing.sqlite'),busy=False,resident=False,
            parquet_busy=False,catalog_busy=False,folder_dialog=None,closing=False,
            saved_token='artificial-saved-auth',token=SimpleNamespace(get=lambda:'artificial-saved-auth'),
            runner_execution_lock=threading.Lock(),buttons=lambda:None)

    def setup(self):
        return desktop.provision(self.root,self.runtime,self.f.session['queue_record'],
            self.owner.saved_token,now=100,approved=True,port=self.port(),vault_factory=self.vault)

    def port(self):
        import socket
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));return sock.getsockname()[1]

    def link(self):
        return desktop.DesktopLink(self.owner,self.runtime,vault_factory=self.vault,now=lambda:101)

    def drain(self,link):
        link.shutdown()
        deadline=time.monotonic()+5
        while link.blocks_update() and time.monotonic()<deadline:
            time.sleep(.02);link.poll()
        self.assertFalse(link.blocks_update())

    def test_no_implicit_grant_explicit_setup_restore_close_and_persistent_stop(self):
        link=self.link();link.poll()
        self.assertEqual(list(self.root.iterdir()),[])
        with self.assertRaisesRegex(ValueError,'HLT_SETUP_APPROVAL'):
            desktop.provision(self.root,self.runtime,{},'fixture',now=100)
        self.setup()
        before={p.name:p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        with self.assertRaises(FileExistsError):self.setup()
        link=self.link();link.poll()
        self.addCleanup(lambda:self.drain(link))
        self.assertTrue(link.blocks_update())
        self.assertTrue(self.owner.busy and self.owner.parquet_busy)
        self.assertTrue(link.lifecycle.host._authorized())
        self.drain(link)
        self.assertFalse((self.root/cycles.REVOKED).exists())
        self.assertFalse(self.owner.busy or self.owner.parquet_busy)
        restored=self.link();restored.poll()
        self.addCleanup(lambda:self.drain(restored))
        self.assertTrue(restored.blocks_update())
        restored.stop();self.drain(restored)
        self.assertTrue((self.root/cycles.REVOKED).exists())
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.root.iterdir()
            if p.is_file() and p.name in before})
        last=self.link();last.poll()
        self.assertFalse(last.blocks_update())
        self.assertIn('取消',last.status)

    def test_changed_auth_or_partial_setup_never_resets(self):
        desktop._once(self.root/desktop.SETUP,{'schema':1,'scope':pairing.SCOPE})
        link=self.link();link.poll()
        self.assertTrue(link.blocked)
        self.assertEqual([p.name for p in self.root.iterdir()],[desktop.SETUP])
        with self.assertRaises(FileExistsError):self.setup()

    def test_token_only_vault_is_not_used_for_pairing(self):
        # Compatibility is implemented via the existing DPAPI primitive, not Vault.save(JSON).
        source=Path(desktop.__file__).read_text(encoding='utf-8')
        self.assertIn('from vault import dpapi, atomic',source)
        self.assertNotIn('from vault import Vault',source)

    def test_bundle_sources_load_all_hlt_modules_without_installation(self):
        source=Path(__file__).resolve().parents[1]/'operations/runner_dist/START_GUI.pyw'
        tree=ast.parse(source.read_text(encoding='utf-8'))
        nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='continuation_modules' or
            isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='CONTINUATION_SOURCES' for t in n.targets)]
        ns={}
        exec(compile(ast.Module(body=nodes,type_ignores=[]),str(source),'exec'),ns)
        modules=ns['continuation_modules']()
        self.assertIn('runner_hlt_desktop',modules)
        self.assertIn('runner_hlt_pairing',modules)
        for name,raw in ns['CONTINUATION_SOURCES'].items():
            expected=source.parents[1]/(name+'.py')
            self.assertEqual(raw,expected.read_text(encoding='utf-8'))


    def test_new_explicit_trial_preserves_revoked_original_and_refuses_active_or_partial(self):
        old=self.setup()
        def next_trial(approved=True):
            return desktop.provision_next(self.root,self.runtime,self.f.session['queue_record'],
                self.owner.saved_token,now=102,approved=approved,port=self.port(),vault_factory=self.vault)
        with self.assertRaisesRegex(ValueError,'HLT_PREVIOUS_NOT_REVOKED'):next_trial()
        with self.assertRaisesRegex(ValueError,'HLT_SETUP_APPROVAL'):next_trial(False)
        cycles.revoke(self.root)
        old_session=desktop._read(self.root/cycles.SESSION)
        before={p:p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        new=next_trial()
        self.assertEqual(new.parent,self.root/desktop.TRIALS/'trial-01')
        self.assertEqual(desktop.current_root(self.root),new.parent)
        self.assertNotEqual(desktop._read(new.parent/cycles.SESSION)['session_id'],old_session['session_id'])
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        self.assertEqual(self.link().root,new.parent)
        self.assertTrue((self.root/cycles.REVOKED).exists())
        self.assertFalse((new.parent/cycles.REVOKED).exists())
        with self.assertRaisesRegex(ValueError,'HLT_PREVIOUS_NOT_REVOKED'):next_trial()
        cycles.revoke(new.parent)
        second=next_trial()
        self.assertEqual(second.parent.name,'trial-02')
        self.assertTrue((new.parent/cycles.REVOKED).exists())
        # A partially allocated newest trial is review-only; never fallback to a prior grant.
        (self.root/desktop.TRIALS/'trial-03').mkdir()
        link=self.link();link.poll()
        self.assertTrue(link.blocked)
        self.assertEqual(link.root.name,'trial-03')
        with self.assertRaises(Exception):next_trial()
        self.assertEqual(before,{p:p.read_bytes() for p in before})


    def test_active_checkpoint_restore_and_uncertain_claim_display(self):
        # Exercise real desktop lifecycle and saved signed RPC state; no provider,
        # external network or calculation. RPC is in-process to isolate recovery.
        import hashlib
        import hmac
        import runner_hlt_wire as wire
        import runner_hlt_journal as journal
        self.setup()
        record=pairing.load(self.root,self.vault)
        key=bytes.fromhex(record['key_hex'])
        counter=0
        def request(op,seq=None,body=None):
            nonlocal counter
            counter+=1
            return dict(v=1,kind='request',pairing_id=record['pairing_id'],
                session_id=record['session_id'],request_id='%032x'%counter,
                issued=101,op=op,seq=seq,body=body if body is not None else {})
        def call(link,req):
            raw=wire.canonical(dict(req,mac=hmac.new(key,wire.canonical(req),hashlib.sha256).hexdigest()))
            result=wire.decode(link.lifecycle.host.rpc(raw))
            mac=result.pop('mac')
            self.assertEqual(mac,hmac.new(key,wire.canonical(result),hashlib.sha256).hexdigest())
            self.assertEqual(result['request_sha256'],wire.digest(req))
            return result['body']
        link=self.link();link.poll();self.addCleanup(lambda:self.drain(link))
        first=request('tick',1,{'response':None})
        out=call(link,first)
        self.assertEqual(out['state'],'NEED_DECISION')
        link.poll()
        self.assertIn('1/40',link.status)
        self.drain(link)
        self.assertFalse((self.root/cycles.REVOKED).exists())
        restored=self.link();restored.poll();self.addCleanup(lambda:self.drain(restored))
        self.assertTrue(restored.blocks_update())
        status=call(restored,request('status'))
        self.assertEqual(status['next_seq'],2)
        self.assertEqual(call(restored,request('receipt',body=status['last_receipt']))['result'],out)
        with self.assertRaises(ValueError):
            call(restored,first)
        accepted=call(restored,request('tick',2,{'response':self.f.answer(out)}))
        self.assertEqual(accepted['state'],'SAVED')
        # Model a process loss after durable claim, before transition/receipt.
        pending=request('tick',3,{'response':None})
        journal.claim(self.root,pending,now=101,authorized=lambda:True)
        restored.poll()
        self.assertIn('記録要確認',restored.status)
        self.assertIn('3/40',restored.status)
        self.drain(restored)
        after=self.link();after.poll();self.addCleanup(lambda:self.drain(after))
        self.assertIn('記録要確認',after.status)
        self.assertIn('3/40',after.status)
        status=call(after,request('status'))
        self.assertEqual(status['state'],'NEEDS_REVIEW')
        self.assertEqual(status['next_seq'],3)
        self.assertEqual(call(after,request('receipt',body=dict(seq=3,request_sha256=wire.digest(pending))))['state'],'NEEDS_REVIEW')
        self.assertEqual(call(after,request('tick',3,{'response':None}))['state'],'NEEDS_REVIEW')
        self.assertEqual(self.f.computations,0)
        self.assertEqual(call(after,request('stop'))['state'],'STOPPED')
        self.drain(after)
        inactive=self.link();inactive.poll()
        self.assertFalse(inactive.blocks_update())
        self.assertIn('記録要確認',inactive.status)
        self.assertIn('3/40',inactive.status)
        self.assertIn('権限終了',inactive.status)
        self.assertTrue((self.root/cycles.REVOKED).exists())


    def test_socket_checkpoint_restart_receipt_and_next_transition(self):
        """Actual loopback HTTP, original fixed port, saved authority; no live AI."""
        import hashlib
        import hmac
        from http.client import HTTPConnection
        import runner_hlt_wire as wire
        import runner_hlt_journal as journal
        self.setup()
        record=pairing.load(self.root,self.vault)
        key=bytes.fromhex(record['key_hex'])
        counter=0
        def request(op,seq=None,body=None):
            nonlocal counter
            counter+=1
            return dict(v=1,kind='request',pairing_id=record['pairing_id'],
                session_id=record['session_id'],request_id='%032x'%counter,
                issued=101,op=op,seq=seq,body={} if body is None else body)
        def http(req,expected=200,discard=False):
            raw=wire.canonical(dict(req,mac=hmac.new(key,wire.canonical(req),hashlib.sha256).hexdigest()))
            conn=HTTPConnection('127.0.0.1',record['port'],timeout=5)
            try:
                conn.request('POST','/hlt/v1/rpc',body=raw,
                    headers={'Content-Type':'application/json'})
                response=conn.getresponse()
                self.assertEqual(response.status,expected)
                payload=response.read()
            finally:
                conn.close()
            if discard or expected!=200:
                return None
            result=wire.decode(payload)
            mac=result.pop('mac')
            self.assertEqual(mac,hmac.new(key,wire.canonical(result),hashlib.sha256).hexdigest())
            self.assertEqual(result['request_id'],req['request_id'])
            self.assertEqual(result['request_sha256'],wire.digest(req))
            return result['body']
        link=self.link();link.poll();self.addCleanup(lambda:self.drain(link))
        self.assertTrue(link.blocks_update(),link.status)
        first=request('tick',1,{'response':None})
        # Client intentionally discards the first response, not a new execution.
        http(first,discard=True)
        before=journal.status(self.root,record['pairing_id'],record['session_id'])
        self.assertEqual(before['next_seq'],2)
        session_bytes=(self.root/cycles.SESSION).read_bytes()
        self.drain(link)
        self.assertFalse((self.root/cycles.REVOKED).exists())
        # Exact same port and pairing; no new setup, no clock or budget reset.
        restored=self.link();restored.poll();self.addCleanup(lambda:self.drain(restored))
        self.assertTrue(restored.blocks_update(),restored.status)
        status=http(request('status'))
        self.assertTrue(status['authorized'])
        self.assertEqual(status['next_seq'],2)
        self.assertEqual(status['last_receipt'],before['last_receipt'])
        receipt=http(request('receipt',body=before['last_receipt']))
        self.assertEqual(receipt['state'],'FOUND')
        self.assertEqual(receipt['result']['state'],'NEED_DECISION')
        http(first,expected=400)
        self.assertEqual(http(request('tick',2,{'response':self.f.answer(receipt['result'])}))['state'],'SAVED')
        self.assertEqual(http(request('status'))['next_seq'],3)
        self.assertEqual(self.f.computations,0)
        self.assertEqual((self.root/cycles.SESSION).read_bytes(),session_bytes)
        self.assertEqual(http(request('stop'))['state'],'STOPPED')
        self.drain(restored)
        last=self.link();last.poll()
        self.assertFalse(last.blocks_update())
        self.assertIn('2/40',last.status)
        self.assertTrue((self.root/cycles.REVOKED).exists())
