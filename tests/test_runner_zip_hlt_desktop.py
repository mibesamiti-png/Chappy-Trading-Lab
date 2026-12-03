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

    def test_local_evidence_partial_stop_is_immutable_and_safe(self):
        import runner_hlt_journal as journal
        from unittest.mock import patch
        self.setup()
        self.assertEqual(desktop.capture_final_evidence(self.root,self.root,self.vault,
            version=self.runtime['VERSION'],now=101),('NOT_FINAL',None))
        record=pairing.load(self.root,self.vault)
        req=dict(op='tick',seq=1,request_id='c'*32,pairing_id=record['pairing_id'],session_id=record['session_id'])
        journal.claim(self.root,req,now=101,authorized=lambda:True)
        cycles.revoke(self.root)
        before={p.name:p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        link=self.link();link.poll()
        self.assertFalse(link.blocks_update())
        self.assertIn('ローカル証拠保存済み',link.status)
        path=self.root/desktop.EVIDENCE
        saved=path.read_bytes()
        state,report=desktop.capture_final_evidence(self.root,self.root,self.vault,
            version=self.runtime['VERSION'],now=101)
        self.assertEqual(state,'REPLAY')
        self.assertEqual((report['kind'],report['receipt'],report['runtime']),('PARTIAL_STOP','PENDING','UNKNOWN'))
        self.assertIsNone(report['completed_cycles'])
        self.assertNotIn(record['session_id'],str(report))
        self.assertNotIn(record['key_hex'],str(report))
        self.assertEqual(path.read_bytes(),saved)
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.root.iterdir() if p.is_file() and p.name in before})
        self.assertEqual(self.f.computations,0)
        with self.assertRaises(ValueError):
            desktop.evidence_summary(dict(report,raw='secret-canary'))
        # Corrupt evidence is never overwritten or silently repaired.
        path.write_bytes(b'not json')
        again=self.link();again.poll()
        self.assertIn('ローカル証拠保存要確認',again.status)
        self.assertEqual(path.read_bytes(),b'not json')

    def test_local_evidence_selected_history_read_only(self):
        self.setup()
        first=self.root
        cycles.revoke(first)
        state,report=desktop.capture_final_evidence(first,first,self.vault,
            version=self.runtime['VERSION'],now=101,read_only=True)
        self.assertEqual((state,report),('MISSING',None))
        self.assertFalse((first/desktop.EVIDENCE).exists())
        state,report=desktop.capture_final_evidence(first,first,self.vault,
            version=self.runtime['VERSION'],now=101)
        self.assertEqual(state,'SAVED')
        saved=(first/desktop.EVIDENCE).read_bytes()
        second=desktop.provision_next(first,self.runtime,self.f.session['queue_record'],
            self.owner.saved_token,now=102,approved=True,port=self.port(),vault_factory=self.vault).parent
        self.assertEqual(desktop.evidence_roots(first),[first,second])
        self.assertEqual(desktop.capture_final_evidence(first,first,self.vault,
            version=self.runtime['VERSION'],now=103,read_only=True),('REPLAY',report))
        self.assertEqual(desktop.capture_final_evidence(first,second,self.vault,
            version=self.runtime['VERSION'],now=103,read_only=True),('MISSING',None))
        self.assertEqual((first/desktop.EVIDENCE).read_bytes(),saved)
        self.assertFalse((second/desktop.EVIDENCE).exists())
        self.assertEqual(self.f.computations,0)

    def test_local_evidence_write_failure_never_recomputes(self):
        from unittest.mock import patch
        self.setup()
        cycles.revoke(self.root)
        before={p.name:p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        with patch.object(desktop,'_once',side_effect=OSError('secret-canary')):
            link=self.link();link.poll()
            self.assertIn('ローカル証拠保存要確認',link.status)
            self.assertNotIn('secret-canary',link.status)
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.root.iterdir() if p.is_file()})
        self.assertEqual(self.f.computations,0)

    def test_lab_storage_capacity_refused_before_new_grant(self):
        import runner_research_store as store
        import test_runner_migration_preflight as migration
        source=migration.PreflightTests('test_lab_owned_store_direct_pair_no_intermediate')
        source.setUp();self.addCleanup(source.doCleanups)
        outputs,data=source.output_pair()
        path=self.root/'research_store.sqlite'
        store.import_pair(source.path,outputs,path,approved=True,approved_artifacts=list(data))
        terminal=dict(state='COMPLETE',completed_cycles=2,reason='FINITE_CYCLE_BUDGET',
            scope=pairing.SCOPE,computation='SHARED_FIXED_FIXTURE_ONLY',
            scientific_evaluation='NOT_PERFORMED',independent_review='UNVERIFIED',
            research_access='LOCKED',holdout='LOCKED')
        for i in range(14):
            store.save_terminal(path,'%032x'%i,terminal,authorized=lambda:True)
        self.assertEqual(store.store_binding(path,require_capacity=True),store.store_binding(path))
        store.save_terminal(path,'%032x'%14,terminal,authorized=lambda:True)
        before=path.read_bytes()
        names=set(self.root.iterdir())
        with self.assertRaisesRegex(Exception,'LAB_TERMINAL_LIMIT'):
            desktop.provision_next(self.root,self.runtime,self.f.session['queue_record'],
                self.owner.saved_token,now=100,approved=True,port=self.port(),
                vault_factory=self.vault,storage_approved=True)
        self.assertEqual(set(self.root.iterdir()),names)
        self.assertEqual(path.read_bytes(),before)

    def test_opted_in_signed_cycle_automatically_saves_terminal(self):
        import hashlib,hmac,json,sqlite3,contextlib
        import runner_hlt_wire as wire
        import runner_research_store as store
        import test_runner_migration_preflight as migration
        source=migration.PreflightTests('test_lab_owned_store_direct_pair_no_intermediate')
        source.setUp();self.addCleanup(source.doCleanups)
        outputs,data=source.output_pair()
        path=self.root/'research_store.sqlite'
        baseline=store.import_pair(source.path,outputs,path,approved=True,approved_artifacts=list(data))
        desktop.provision_next(self.root,self.runtime,self.f.session['queue_record'],
            self.owner.saved_token,now=100,approved=True,port=self.port(),vault_factory=self.vault,
            storage_approved=True)
        self.assertTrue((self.root/desktop.LAB_STORAGE).is_file())
        record=pairing.load(self.root,self.vault)
        key=bytes.fromhex(record['key_hex'])
        link=self.link();link.poll();self.addCleanup(lambda:self.drain(link))
        self.assertTrue(link.blocks_update())
        host=link.lifecycle.host
        seq=0
        def tick(response=None):
            nonlocal seq
            seq+=1
            req=dict(v=1,kind='request',pairing_id=record['pairing_id'],session_id=record['session_id'],
                request_id='%032x'%seq,issued=101,op='tick',seq=seq,body={'response':response})
            raw=wire.canonical(dict(req,mac=hmac.new(key,wire.canonical(req),hashlib.sha256).hexdigest()))
            out=wire.decode(host.rpc(raw))
            mac=out.pop('mac')
            self.assertEqual(mac,hmac.new(key,wire.canonical(out),hashlib.sha256).hexdigest())
            return out['body']
        self.f.run_tick=tick
        terminal,_=self.f.drive()
        self.assertEqual(terminal['completed_cycles'],2)
        self.assertEqual(self.f.computations,1)
        self.assertEqual(host.lab_storage_state,'SAVED')
        with contextlib.closing(sqlite3.connect(path)) as db:
            rows=db.execute("SELECT raw FROM lab_terminals").fetchall()
        self.assertEqual([json.loads(x[0]) for x in rows],[terminal])
        self.assertEqual(store.inspect_store(path,verify_artifacts=True),baseline)
        link.poll()
        self.assertIn('研究DB保存済み',link.status)
        self.drain(link)
        state,report=desktop.capture_final_evidence(self.root,self.root,self.vault,
            version=self.runtime['VERSION'],now=101)
        self.assertEqual(state,'REPLAY')
        self.assertEqual((report['kind'],report['db_save'],report['completed_cycles']),('TERMINAL','SAVED',2))

    def test_terminal_restart_recovers_only_committed_receipt_without_tick(self):
        import contextlib,json,sqlite3
        import runner_hlt_journal as journal
        import runner_research_store as store
        import test_runner_migration_preflight as migration
        source=migration.PreflightTests('test_lab_owned_store_direct_pair_no_intermediate')
        source.setUp();self.addCleanup(source.doCleanups)
        outputs,data=source.output_pair()
        path=self.root/'research_store.sqlite'
        baseline=store.import_pair(source.path,outputs,path,approved=True,approved_artifacts=list(data))
        desktop.provision_next(self.root,self.runtime,self.f.session['queue_record'],
            self.owner.saved_token,now=100,approved=True,port=self.port(),vault_factory=self.vault,
            storage_approved=True)
        record=pairing.load(self.root,self.vault)
        terminal=dict(state='COMPLETE',completed_cycles=2,reason='FINITE_CYCLE_BUDGET',
            scope=pairing.SCOPE,computation='SHARED_FIXED_FIXTURE_ONLY',
            scientific_evaluation='NOT_PERFORMED',independent_review='UNVERIFIED',
            research_access='LOCKED',holdout='LOCKED')
        desktop._once(self.root/'synthetic_cycle_terminal.local.json',terminal)
        req=dict(op='tick',seq=1,request_id='c'*32,pairing_id=record['pairing_id'],session_id=record['session_id'])
        journal.claim(self.root,req,now=101,authorized=lambda:True)
        before=path.read_bytes()
        # A terminal file alone is not proof of committed execution.
        pending=self.link();pending.poll()
        self.assertFalse(pending.blocks_update())
        self.assertIn('研究DB保存要確認',pending.status)
        self.assertEqual(path.read_bytes(),before)
        journal.save_receipt(self.root,req,terminal)
        # Expired authority cannot be silently renewed to save.
        expired=desktop.DesktopLink(self.owner,self.runtime,vault_factory=self.vault,now=lambda:1901)
        expired.poll()
        self.assertFalse(expired.blocks_update())
        self.assertIn('研究DB保存要確認',expired.status)
        self.assertEqual(path.read_bytes(),before)
        # Simulate loss after receipt commit, before DB save.
        prior=journal.status(self.root,record['pairing_id'],record['session_id'])
        restored=self.link();restored.poll()
        self.assertFalse(restored.blocks_update())
        self.assertIn('研究DB保存済み',restored.status)
        self.assertEqual(journal.status(self.root,record['pairing_id'],record['session_id']),prior)
        with contextlib.closing(sqlite3.connect(path)) as db:
            self.assertEqual([json.loads(x[0]) for x in db.execute("SELECT raw FROM lab_terminals")],[terminal])
        # Simulate loss after DB commit but before response/UI confirmation.
        committed=path.read_bytes()
        again=self.link();again.poll()
        self.assertIn('研究DB保存済み',again.status)
        self.assertEqual(path.read_bytes(),committed)
        self.assertEqual(self.f.computations,0)
        self.assertEqual(store.inspect_store(path,verify_artifacts=True),baseline)
        # Revocation never turns an independently verified saved row into an unknown result.
        restored.revoke_inactive(approved=True)
        journal_bytes=(self.root/journal.NAME).read_bytes()
        revoked=self.link();revoked.poll()
        self.assertFalse(revoked.blocks_update())
        self.assertIn('研究DB保存済み',revoked.status)
        self.assertEqual(path.read_bytes(),committed)
        self.assertEqual((self.root/journal.NAME).read_bytes(),journal_bytes)
        self.assertEqual(self.f.computations,0)
        # Sidecar or inconsistent terminal is unknown; no repair or replay.
        side=Path(str(path)+'-journal');side.write_bytes(b'fixture')
        unknown=self.link();unknown.poll()
        self.assertIn('不明',unknown.status)
        side.unlink()
        terminal_file=self.root/'synthetic_cycle_terminal.local.json'
        original=terminal_file.read_bytes()
        terminal_file.write_text(json.dumps(dict(terminal,completed_cycles=1)),encoding='utf-8')
        mismatch=self.link();mismatch.poll()
        self.assertIn('不明',mismatch.status)
        terminal_file.write_bytes(original)
        self.assertEqual(path.read_bytes(),committed)
        self.assertEqual((self.root/journal.NAME).read_bytes(),journal_bytes)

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

    def test_occupied_port_is_reported_without_new_grant_or_retry(self):
        import socket
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            sock.listen(1)
            desktop.provision(self.root,self.runtime,self.f.session['queue_record'],
                self.owner.saved_token,now=100,approved=True,port=sock.getsockname()[1],
                vault_factory=self.vault)
            before={p.name:p.read_bytes() for p in self.root.iterdir() if p.is_file()}
            link=self.link();link.poll()
            self.assertTrue(link.blocked)
            self.assertIn('[PORT_BUSY]',link.status)
            link.poll()
            self.assertFalse(link.blocks_update())
            self.assertEqual({p.name:p.read_bytes() for p in self.root.iterdir() if p.is_file()},before)
            self.assertEqual(self.f.computations,0)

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
        ns={'sys':SimpleNamespace(argv=['START_GUI.pyw'])}
        exec(compile(ast.Module(body=nodes,type_ignores=[]),str(source),'exec'),ns)
        modules=ns['continuation_modules']()
        self.assertIn('runner_hlt_desktop',modules)
        self.assertIn('runner_hlt_pairing',modules)
        self.assertFalse(any(name.startswith('runner_hlt_v2_') for name in modules))
        with self.assertRaises(ValueError):ns['continuation_modules'](include_v2=1)
        # Run with embedded modules, not imports from the checkout. No setup,
        # file creation, socket bind or execution at load time.
        with tempfile.TemporaryDirectory() as tmp:
            before=list(Path(tmp).iterdir())
            v2=ns['continuation_modules'](include_v2=True)
            self.assertEqual(list(Path(tmp).iterdir()),before)
        self.assertIs(v2['runner_hlt_v2_desktop'].pairing,v2['runner_hlt_v2_pairing'])
        self.assertIs(v2['runner_hlt_v2_journal'].old,v2['runner_hlt_journal'])
        self.assertIs(v2['runner_hlt_v2_host'].codec,v2['runner_hlt_v2_wire'])
        self.assertIs(v2['runner_hlt_v2_control'].contract,v2['runner_hlt_v2_contract'])
        self.assertIs(v2['runner_hlt_v2_records'].wire,v2['runner_hlt_v2_wire'])
        offline={'runner_synthetic_offline_cycles','runner_offline_review_engine','runner_offline_installed'}
        self.assertEqual(set(v2),set(ns['CONTINUATION_SOURCES'])-offline)
        for name,raw in ns['CONTINUATION_SOURCES'].items():
            if name not in offline:
                expected=source.parents[1]/(name+'.py')
                self.assertEqual(raw,expected.read_text(encoding='utf-8'))
        if offline & set(ns['CONTINUATION_SOURCES']):
            # Exact generated source is checked by the canonical bundler.
            self.assertEqual(offline & set(ns['CONTINUATION_SOURCES']),offline)
            ns['sys'].argv=['START_GUI.pyw','--offline-lab-json']
            self.assertTrue(offline <= set(ns['continuation_modules']()))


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

 
    def test_inactive_trial_explicit_revoke_preserves_saved_records(self):
        self.setup()
        # A verified expired session is inactive, but still needs explicit revoke.
        link=desktop.DesktopLink(self.owner,self.runtime,vault_factory=self.vault,now=lambda:1901)
        link.poll()
        self.assertFalse(link.blocks_update())
        self.assertIn('期限外',link.status)
        before={p:p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        with self.assertRaisesRegex(ValueError,'HLT_STOP_APPROVAL'):
            link.revoke_inactive()
        self.owner.busy=True
        with self.assertRaisesRegex(ValueError,'HLT_STOP_BUSY_OR_CHANGED'):
            link.revoke_inactive(approved=True)
        self.owner.busy=False
        self.assertFalse((self.root/cycles.REVOKED).exists())
        link.revoke_inactive(approved=True)
        self.assertTrue(desktop.previous_closed(self.root,self.vault))
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        self.assertFalse((self.root/desktop.TRIALS).exists())
        self.assertTrue(link.cancel.is_set())
        self.assertTrue(link.blocked)
        self.assertEqual(self.f.computations,0)

    def test_inactive_trial_corrupt_revocation_is_not_replaced(self):
        self.setup()
        (self.root/cycles.REVOKED).write_text('{}',encoding='utf-8')
        link=self.link();link.poll()
        self.assertFalse(link.blocks_update())
        with self.assertRaisesRegex(ValueError,'HLT_PREVIOUS_REVOCATION_CHANGED'):
            link.revoke_inactive(approved=True)
        self.assertEqual((self.root/cycles.REVOKED).read_text(encoding='utf-8'),'{}')
        self.assertFalse((self.root/desktop.TRIALS).exists())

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
        self.assertTrue(restored.blocks_update() and not restored.blocked,restored.status)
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


# Spawn entry point: separate interpreter, same saved synthetic root and existing
# production DesktopLink. No private environment or real credentials.
def _process_recovery_worker(root, pipe):
    import base64
    from types import SimpleNamespace
    class FixtureVault:
        def __init__(self,path):self.path=path
        def load(self):return base64.b64decode(self.path.read_bytes(),validate=True).decode('utf-8')
    owner=SimpleNamespace(path=str(Path(root)/'existing.sqlite'),busy=False,resident=False,
        parquet_busy=False,catalog_busy=False,folder_dialog=None,closing=False,
        saved_token='artificial-saved-auth',token=SimpleNamespace(get=lambda:'artificial-saved-auth'),
        runner_execution_lock=threading.Lock(),buttons=lambda:None)
    runtime=dict(fixture.existing.scope,VERSION='0.8.52')
    def forbidden(*args,**kwargs):raise AssertionError('unexpected calculation')
    runtime['pilot_compare']=forbidden
    link=desktop.DesktopLink(owner,runtime,vault_factory=FixtureVault,now=lambda:101)
    # Expose only artificial test listener bind errors, never production data.
    original_start=desktop.ListenerLifecycle.start
    errors=[]
    def observed_start(lifecycle):
        try:return original_start(lifecycle)
        except OSError as exc:
            errors.append((type(exc).__name__,exc.errno,getattr(exc,'winerror',None)))
            raise
    desktop.ListenerLifecycle.start=observed_start
    try:
        link.poll()
        pipe.send((os.getpid(),link.blocks_update() and not link.blocked,
            link.status+(' / fixture bind error '+str(errors) if errors else '')))
        while not pipe.poll(.05):
            link.poll()
        if pipe.recv()!='close':raise AssertionError('unexpected control')
    finally:
        link.shutdown()
        deadline=time.monotonic()+8
        while link.blocks_update() and time.monotonic()<deadline:
            time.sleep(.02);link.poll()
        pipe.close()
    if link.blocks_update():raise AssertionError('worker did not drain')


class ProcessRecoveryTests(unittest.TestCase):
    def test_spawned_process_checkpoint_and_abrupt_exit(self):
        import base64
        import hashlib
        import hmac
        import multiprocessing
        from http.client import HTTPConnection
        import socket
        import runner_hlt_wire as wire
        import runner_hlt_journal as journal
        f=fixture.SyntheticCycleTests('test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute')
        f.setUp();self.addCleanup(f.doCleanups)
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        root=Path(tmp.name).resolve()
        class FixtureVault:
            def __init__(self,path):self.path=path
            def save(self,raw):self.path.write_bytes(base64.b64encode(raw.encode('utf-8')))
            def load(self):return base64.b64decode(self.path.read_bytes(),validate=True).decode('utf-8')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        desktop.provision(root,f.s,f.session['queue_record'],'artificial-saved-auth',
            now=100,approved=True,port=port,vault_factory=FixtureVault)
        record=pairing.load(root,FixtureVault)
        key=bytes.fromhex(record['key_hex'])
        session=(root/cycles.SESSION).read_bytes()
        consent=(root/desktop.CONSENT).read_bytes()
        ctx=multiprocessing.get_context('spawn')
        def cleanup(process,pipe):
            if process.is_alive():process.terminate();process.join(10)
            pipe.close()
            process.close()
        def start():
            parent,child=ctx.Pipe()
            process=ctx.Process(target=_process_recovery_worker,args=(str(root),child))
            process.start();child.close()
            self.addCleanup(cleanup,process,parent)
            self.assertTrue(parent.poll(15),'child startup timeout')
            pid,active,status=parent.recv()
            self.assertEqual(pid,process.pid)
            self.assertNotEqual(pid,os.getpid())
            return process,parent,active,status
        def close(process,pipe):
            pipe.send('close');process.join(15)
            self.assertFalse(process.is_alive())
            self.assertEqual(process.exitcode,0)
        count=0
        def req(op,seq=None,body=None):
            nonlocal count
            count+=1
            return dict(v=1,kind='request',pairing_id=record['pairing_id'],
                session_id=record['session_id'],request_id='%032x'%count,
                issued=101,op=op,seq=seq,body={} if body is None else body)
        def call(request,expected=200):
            raw=wire.canonical(dict(request,mac=hmac.new(key,wire.canonical(request),hashlib.sha256).hexdigest()))
            conn=HTTPConnection('127.0.0.1',port,timeout=5)
            try:
                conn.request('POST','/hlt/v1/rpc',body=raw,headers={'Content-Type':'application/json'})
                reply=conn.getresponse();self.assertEqual(reply.status,expected)
                payload=reply.read()
            finally:conn.close()
            if expected!=200:return None
            result=wire.decode(payload);mac=result.pop('mac')
            self.assertEqual(mac,hmac.new(key,wire.canonical(result),hashlib.sha256).hexdigest())
            self.assertEqual(result['request_id'],request['request_id'])
            self.assertEqual(result['request_sha256'],wire.digest(request))
            return result['body']
        a,pa,active,status=start()
        self.assertTrue(active,status)
        first=req('tick',1,{'response':None})
        out=call(first)
        self.assertEqual(out['state'],'NEED_DECISION')
        close(a,pa)
        b,pb,active,status=start()
        self.assertTrue(active,status)
        self.assertIn('1/40',status)
        cursor=call(req('status'))
        self.assertEqual(cursor['next_seq'],2)
        self.assertEqual(call(req('receipt',body=cursor['last_receipt']))['result'],out)
        call(first,expected=400)
        self.assertEqual(call(req('tick',2,{'response':f.answer(out)}))['state'],'SAVED')
        # Abruptly terminate only after confirmed durable receipt.
        b.terminate();b.join(15)
        self.assertFalse(b.is_alive())
        self.assertNotEqual(b.exitcode,0)
        c,pc,active,status=start()
        self.assertTrue(active,status)
        self.assertIn('2/40',status)
        cursor=call(req('status'))
        self.assertEqual(cursor['next_seq'],3)
        self.assertEqual(call(req('receipt',body=cursor['last_receipt']))['result']['state'],'SAVED')
        # Inject a pending claim using the existing journal to represent an
        # interrupted transition. Do not invoke the computation or provider.
        pending=req('tick',3,{'response':None})
        journal.claim(root,pending,now=101,authorized=lambda:True)
        c.terminate();c.join(15)
        self.assertFalse(c.is_alive())
        d,pd,active,status=start()
        self.assertTrue(active,status)
        self.assertIn('記録要確認',status)
        self.assertIn('3/40',status)
        self.assertEqual(call(req('status'))['state'],'NEEDS_REVIEW')
        self.assertEqual(call(req('receipt',body=dict(seq=3,request_sha256=wire.digest(pending))))['state'],'NEEDS_REVIEW')
        self.assertEqual(call(req('tick',3,{'response':None}))['state'],'NEEDS_REVIEW')
        self.assertEqual(call(req('stop'))['state'],'STOPPED')
        close(d,pd)
        e,pe,active,status=start()
        self.assertFalse(active,status)
        self.assertIn('3/40',status)
        self.assertIn('権限終了',status)
        close(e,pe)
        self.assertEqual((root/cycles.SESSION).read_bytes(),session)
        self.assertEqual((root/desktop.CONSENT).read_bytes(),consent)
        self.assertTrue((root/cycles.REVOKED).exists())
        self.assertEqual(journal.status(root,record['pairing_id'],record['session_id'])['next_seq'],3)


class V2GuiActionTests(unittest.TestCase):
    """Execute actual GUI methods with deterministic Tk/worker stand-ins."""
    def test_late_queue_reply_after_stop_never_creates_consent(self):
        import queue
        source=Path(__file__).resolve().parents[1]/'operations/runner_dist/START_GUI.pyw'
        tree=ast.parse(source.read_text(encoding='utf-8'))
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='DataDesktop')
        methods=[n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name in
                 ('hlt_v2_settings','hlt_poll','update_tick','stop','close')]
        callbacks=[];workers=[];calls=[]
        class Worker:
            def __init__(self,target,daemon):self.target=target
            def start(self):workers.append(self.target)
        ns=dict(os=os,Path=Path,queue=queue,threading=SimpleNamespace(Thread=Worker),
            messagebox=SimpleNamespace(askyesnocancel=lambda *a,**k:True),
            dual_api=lambda *a,**k:None,job_fetch=lambda api:{},plan_record=lambda q:{})
        exec(compile(ast.Module(body=methods,type_ignores=[]),str(source),'exec'),ns)
        with tempfile.TemporaryDirectory() as tmp:
            cancel=threading.Event()
            state={'drained':False}
            link=SimpleNamespace(root=Path(tmp),host=None,reserved=True,cancel=cancel,
                control=SimpleNamespace(read_binding=lambda:{}),setup_allowed=lambda:not cancel.is_set(),
                lifecycle=SimpleNamespace(drained=lambda:state['drained']),
                blocks_update=lambda:True,authorize_execution=lambda *a,**k:calls.append('GRANT'),
                attach_existing=lambda **k:calls.append('ATTACH'),status='fixture',
                poll=lambda:calls.append('POLL'))
            def stop(**kw):cancel.set();state['drained']=True
            link.stop=stop
            owner=SimpleNamespace(path=str(Path(tmp)/'existing.sqlite'),hlt_link=link,hlt_v2_selected=True,closing=False,
                saved_token='fixture',token=SimpleNamespace(get=lambda:'fixture'),
                hlt_modules={'runner_hlt_v2_desktop':SimpleNamespace(EXECUTION_CONSENT='consent.json')},
                hlt_setup_prompt=False,root=SimpleNamespace(after=lambda _,cb:callbacks.append(cb)),
                hlt_diagnostic=lambda code:calls.append(code),log=lambda s:None,
                hlt_poll=lambda:None)
            ns['hlt_v2_settings'](owner)
            self.assertTrue(owner.hlt_v2_queue_pending)
            self.assertTrue(owner.hlt_setup_prompt)
            self.assertEqual(len(workers),1)
            ns['stop'](owner)
            ns['hlt_poll'](owner)
            self.assertNotIn('POLL',calls)
            self.assertFalse(ns['update_tick'](owner))
            workers[0]()
            callbacks[0]()
            self.assertFalse(owner.hlt_v2_queue_pending)
            self.assertFalse(owner.hlt_setup_prompt)
            self.assertEqual(calls,['CHANGED'])
            self.assertFalse((Path(tmp)/'consent.json').exists())
            # A stopped setup cannot acquire consent even if the modal returns Yes.
            ns['hlt_v2_settings'](owner)
            self.assertEqual(len(workers),1)
            self.assertFalse(owner.hlt_setup_prompt)
            print('CQ02_G4_GUI_ACTION PASS late_queue_stop update_gate no_grant',flush=True)


    def test_evidence_routes_explicit_version_no_activation(self):
        source=Path(__file__).resolve().parents[1]/'operations/runner_dist/START_GUI.pyw'
        tree=ast.parse(source.read_text(encoding='utf-8'))
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='DataDesktop')
        methods=[n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name in
                 ('hlt_evidence_sources','hlt_evidence_read')]
        calls=[]
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            old=SimpleNamespace(evidence_roots=lambda b:(b,),PairingVault=object(),
                capture_final_evidence=lambda b,r,v,**kw:calls.append(('v1',kw['read_only'])) or ('REPLAY',{}))
            new=SimpleNamespace(capture=lambda b,**kw:calls.append(('v2',kw['read_only'],kw['trial_root'])) or ('REPLAY',{}))
            trial=base/'hlt_v2_trials'/'trial-01'
            def roots(b):
                self.assertEqual(b,base)
                return (base/'hlt_v2',trial) if trial.exists() else (base/'hlt_v2',)
            trials=SimpleNamespace(roots=roots)
            ns=dict(Path=Path,os=os,time=time,VERSION='0.8.62',
                continuation_modules=lambda **kw:calls.append(('load',kw)) or
                    {'runner_hlt_v2_evidence':new,'runner_hlt_v2_trials':trials})
            exec(compile(ast.Module(body=methods,type_ignores=[]),str(source),'exec'),ns)
            owner=SimpleNamespace(path=str(base/'existing.sqlite'),hlt_modules={'runner_hlt_desktop':old},
                hlt_v2_selected=False)
            owner.hlt_evidence_sources=lambda:ns['hlt_evidence_sources'](owner)
            self.assertEqual(owner.hlt_evidence_sources(),(('v1',base),))
            self.assertEqual(ns['hlt_evidence_read'](owner,('v1',base)),('REPLAY',{}))
            self.assertEqual(calls,[('v1',True)])
            (base/'hlt_v2').mkdir()
            self.assertEqual(owner.hlt_evidence_sources(),(('v1',base),('v2',base/'hlt_v2')))
            self.assertEqual(ns['hlt_evidence_read'](owner,('v2',base/'hlt_v2')),('REPLAY',{}))
            self.assertEqual(calls[-2:],[('load',{'include_v2':True}),('v2',True,base/'hlt_v2')])
            trial.mkdir(parents=True)
            self.assertEqual(owner.hlt_evidence_sources(),(('v1',base),('v2',base/'hlt_v2'),('v2',trial)))
            self.assertEqual(ns['hlt_evidence_read'](owner,('v2',trial)),('REPLAY',{}))
            self.assertEqual(calls[-1],('v2',True,trial))
            self.assertEqual(ns['hlt_evidence_read'](owner,('v2',base/'hlt_v2')),('REPLAY',{}))
            self.assertEqual(calls[-1],('v2',True,base/'hlt_v2'))
            self.assertEqual(list(trial.iterdir()),[])
            self.assertFalse(owner.hlt_v2_selected)
            self.assertEqual(set(owner.hlt_modules),{'runner_hlt_desktop'})
            self.assertEqual(list((base/'hlt_v2').iterdir()),[])
            with self.assertRaises(ValueError):
                ns['hlt_evidence_read'](owner,('v2',base/'other'))
            print('CQ02_G4_EVIDENCE_GUI PASS explicit_version readonly_default no_activation',flush=True)
