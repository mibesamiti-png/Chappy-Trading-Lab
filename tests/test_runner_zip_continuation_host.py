"""Signed bundle and actual desktop dispatch with simulated GUI/auth/transport."""
import ast
import json
import os
import queue
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import test_runner_zip_job_windows as window_fixture

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'operations/runner_dist/START_GUI.pyw'
TREE=ast.parse(SOURCE.read_text(encoding='utf-8'))
HELPERS={'continuation_modules','continuation_read','continuation_stop',
         'continuation_enable','continuation_host_tick','runner_waiting_text'}


class ContinuationHostTests(unittest.TestCase):
    def setUp(self):
        self.f=window_fixture.WindowTests('test_no_grant_or_unsealed_history')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.h=dict(self.f.s,os=os,time=SimpleNamespace(time=lambda:self.f.now),
                    queue=queue,Path=Path,sys=SimpleNamespace(argv=['START_GUI.pyw']))
        nodes=[n for n in TREE.body if isinstance(n,ast.FunctionDef) and n.name in HELPERS or
               isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='CONTINUATION_SOURCES' for t in n.targets)]
        exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),self.h)

    def test_bundle_matches_reviewed_modules_and_loads_without_installation(self):
        sources=set(self.h['CONTINUATION_SOURCES'])
        offline={'runner_synthetic_offline_cycles','runner_offline_review_engine','runner_offline_installed'} & sources
        if offline:
            self.assertEqual(offline,{'runner_synthetic_offline_cycles','runner_offline_review_engine','runner_offline_installed'})
        for name,source in self.h['CONTINUATION_SOURCES'].items():
            # Generated offline modules are checked by the exact canonical
            # bundler below; legacy embedded sources still match raw files.
            if name not in offline:
                self.assertEqual(source,(ROOT/'operations'/(name+'.py')).read_text(encoding='utf-8'))
        before=dict(sys.modules)
        v2={name for name in sources if name.startswith('runner_hlt_v2_')}
        self.assertEqual(len(v2),14)
        modules=self.h['continuation_modules']()
        self.assertEqual(set(modules),sources-v2-offline)
        for name in sources:
            self.assertIs(sys.modules.get(name),before.get(name))
        full=self.h['continuation_modules'](include_v2=True)
        self.assertEqual(set(full),sources-offline)
        if offline:
            self.h['sys'].argv=['START_GUI.pyw','--offline-lab-json']
            self.assertEqual(set(self.h['continuation_modules']()),sources-v2)
            self.h['sys'].argv=['START_GUI.pyw']
        for name in sources:
            self.assertIs(sys.modules.get(name),before.get(name))
        with self.assertRaisesRegex(ValueError,'HLT_VERSION_SELECTION'):
            self.h['continuation_modules'](include_v2=1)
        result=subprocess.run([sys.executable,str(ROOT/'scripts/bundle_runner_continuation.py'),'--check'],
                              capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_saved_consent_immutable_restore_expiry_stop_and_no_implicit_grant(self):
        self.assertIsNone(self.h['continuation_read'](self.f.root,101))
        self.f.legacy()
        before={p:p.read_bytes() for p in self.f.root.rglob('*.local.json')}
        with self.assertRaisesRegex(ValueError,'CONTINUATION_APPROVAL'):
            self.h['continuation_enable'](self.f.root,self.f.api,100)
        grant=self.h['continuation_enable'](self.f.root,self.f.api,100,True)
        self.assertEqual(grant['max_commands'],24)
        self.assertEqual(self.h['continuation_read'](self.f.root,101),grant)
        self.assertIsNone(self.h['continuation_read'](self.f.root,86500))
        with self.assertRaises(FileExistsError):
            self.h['continuation_enable'](self.f.root,self.f.api,102,True)
        self.h['continuation_stop'](self.f.root)
        self.assertIsNone(self.h['continuation_read'](self.f.root,101))
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        self.assertEqual(len(self.f.comments),27)

    def desktop(self):
        callbacks=[]
        class ImmediateThread:
            def __init__(self,target,**kw):self.target=target
            def start(self):self.target()
        class FakeBase:
            def update_tick(self):return 'UPDATE_ALLOWED'
        cls=next(n for n in TREE.body if isinstance(n,ast.ClassDef) and n.name=='DataDesktop')
        methods=[n for n in cls.body if isinstance(n,ast.FunctionDef) and
                 n.name in ('auto_remote_poll','toggle_remote_auto','update_tick')]
        self.h.update(FakeBase=FakeBase,
            threading=SimpleNamespace(Thread=ImmediateThread,Event=threading.Event),
            dual_api=lambda e,m='GET',b=None,token=None:self.f.api(e,m,b))
        node=ast.ClassDef(name='Host',bases=[ast.Name(id='FakeBase',ctx=ast.Load())],
            keywords=[],body=methods,decorator_list=[])
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[])),str(SOURCE),'exec'),self.h)
        owner=self.h['Host']()
        owner.path=str(self.f.root/'existing-state.sqlite')
        owner.closing=False;owner.remote_auto_blocked=False;owner.remote_auto_cancel=None
        owner.runner_execution_lock=threading.Lock()
        owner.busy=False;owner.resident=False;owner.parquet_busy=False;owner.catalog_busy=False
        owner.folder_dialog=None;owner.saved_token='fixture_saved_auth'
        owner.token=SimpleNamespace(get=lambda:owner.saved_token)
        owner.ctl001_status_ready=False;owner.ctl001_status_attempted=False
        owner.root=SimpleNamespace(after=lambda delay,callback:callbacks.append((delay,callback)))
        owner.auto_remote_btn=SimpleNamespace(configure=lambda **kw:None)
        owner.job_manager_btn=SimpleNamespace(configure=lambda **kw:None)
        owner.log=lambda msg:None
        owner.buttons=lambda:None
        return owner,callbacks

    def test_actual_desktop_dispatch_busy_update_gate_auth_and_stop(self):
        self.f.legacy()
        grant=self.f.grant(windows=1)
        legacy={p:p.read_bytes() for p in self.f.root.rglob('*.local.json')}
        owner,callbacks=self.desktop()
        # No active old auto permission is needed for a separately saved scope.
        owner.auto_remote_poll()
        self.assertTrue(owner.parquet_busy)
        self.assertIs(owner.update_tick(),False)
        self.assertEqual(len(self.f.comments),28) # one READY, no commands
        delay,finish=callbacks.pop(0)
        self.assertEqual(delay,150)
        finish()
        self.assertFalse(owner.parquet_busy)
        self.assertEqual(owner.update_tick(),'UPDATE_ALLOWED')
        self.assertEqual(self.h['continuation_read'](self.f.root,101),grant)
        callbacks.clear()
        # A fresh desktop restores the same pending READY without reposting.
        restarted,callbacks=self.desktop()
        restarted.auto_remote_poll();callbacks.pop(0)[1]()
        self.assertEqual(len(self.f.comments),28)
        restarted.toggle_remote_auto()
        self.assertIsNone(self.h['continuation_read'](self.f.root,101))
        self.assertEqual(legacy,{p:p.read_bytes() for p in legacy})
        callbacks.clear();restarted.remote_auto_blocked=False
        restarted.auto_remote_poll()
        self.assertEqual(len(self.f.comments),28)

    def test_desktop_does_not_start_without_saved_auth_or_while_other_work_busy(self):
        self.f.legacy();self.f.grant(windows=1)
        owner,callbacks=self.desktop()
        owner.saved_token=''
        owner.auto_remote_poll()
        self.assertEqual(len(self.f.comments),27)
        self.assertFalse(owner.parquet_busy)
        owner.saved_token='restored';owner.busy=True
        owner.auto_remote_poll()
        self.assertEqual(len(self.f.comments),27)


class V2FreshTrialRootTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name).resolve()
        sys.path.insert(0,str(ROOT/'operations'))
        self.addCleanup(sys.path.remove,str(ROOT/'operations'))
        import runner_hlt_v2_trials as trials
        self.t=trials
        self.crypto=lambda data,protect:data
        self.owner=SimpleNamespace(path=str(self.base/'jobs.sqlite3'),busy=False,resident=False,
            parquet_busy=False,catalog_busy=False,folder_dialog=None,closing=False,
            saved_token='artificial-auth',token=SimpleNamespace(get=lambda:'artificial-auth'),
            runner_execution_lock=threading.Lock())

    def setup_closed(self):
        t=self.t
        root=t.desktop.prepare_setup(self.owner,approved=True,crypto=self.crypto).parent
        rec=t.pairing.load(root,crypto=self.crypto)
        from runner_job_controller import _once
        _once(root/t.desktop.SETUP_STOP,dict(schema=2,pairing_id=rec['pairing_id'],
            session_id=rec['session_id']))
        return root

    def allocate(self,**kw):
        with self.owner.runner_execution_lock:
            return self.t.allocate_next(self.base,crypto=self.crypto,**kw)

    def snapshot(self,root):
        return {str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}

    def test_v2_canceled_setup_reserves_fresh_root_without_old_writes(self):
        root=self.setup_closed()
        before=self.snapshot(root)
        self.assertEqual(self.t.previous_closed(root,crypto=self.crypto),'SETUP_ONLY_CLOSED')
        new=self.allocate(approved=True,drained=True)
        self.assertEqual(new,self.base/self.t.TRIALS/'trial-01')
        self.assertEqual(self.t.current_root(self.base),new)
        self.assertEqual(self.t.roots(self.base),(root,new))
        self.assertEqual(self.snapshot(root),before)
        self.assertEqual(list(new.iterdir()),[])
        with self.assertRaises((ValueError,OSError)):
            self.allocate(approved=True,drained=True)
        self.assertEqual(self.snapshot(root),before)

    def test_v2_no_implicit_approval_or_undrained_allocation(self):
        root=self.setup_closed()
        before=self.snapshot(root)
        for kwargs in (dict(approved=False,drained=True),dict(approved=True,drained=False)):
            with self.assertRaisesRegex(ValueError,'V2_TRIAL_APPROVAL'):
                self.allocate(**kwargs)
        self.assertFalse((self.base/self.t.TRIALS).exists())
        self.assertEqual(self.snapshot(root),before)

    def test_v2_active_corrupt_stop_and_partial_execution_refused(self):
        root=self.setup_closed()
        stop=root/self.t.desktop.SETUP_STOP
        saved=stop.read_bytes()
        stop.unlink()
        with self.assertRaises((ValueError,OSError)):
            self.allocate(approved=True,drained=True)
        stop.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            self.allocate(approved=True,drained=True)
        stop.write_bytes(saved)
        (root/self.t.desktop.EXECUTION_CLAIM).write_bytes(b'{}')
        before=self.snapshot(root)
        with self.assertRaisesRegex(ValueError,'V2_PREVIOUS_PARTIAL_EXECUTION'):
            self.allocate(approved=True,drained=True)
        self.assertFalse((self.base/self.t.TRIALS).exists())
        self.assertEqual(self.snapshot(root),before)

    def test_v2_fresh_setup_creates_distinct_pairing_without_execution(self):
        root=self.setup_closed()
        before=self.snapshot(root)
        old=self.t.pairing.load(root,crypto=self.crypto)
        self.owner.hlt_link=SimpleNamespace(root=root,blocks_update=lambda:False,idle=lambda:True)
        path=self.t.desktop.prepare_setup(self.owner,approved=True,crypto=self.crypto,fresh=True)
        self.assertEqual(path.parent,self.base/self.t.TRIALS/'trial-01')
        new=self.t.pairing.load(path.parent,crypto=self.crypto)
        for key in ('pairing_id','session_id','key_hex'):
            self.assertNotEqual(old[key],new[key])
        self.assertEqual(self.snapshot(root),before)
        self.assertFalse((path.parent/self.t.desktop.EXECUTION_CONSENT).exists())
        self.assertFalse((path.parent/self.t.cycles.SESSION).exists())
        self.assertEqual(self.t.current_root(self.base),path.parent)
        self.assertEqual(self.t.evidence.capture(self.base,version='0.8.62',now=100,
            read_only=True,crypto=self.crypto,trial_root=root),('NOT_FINAL',None))

    def test_v2_gap_in_trial_index_never_falls_back(self):
        self.setup_closed()
        parent=self.base/self.t.TRIALS
        parent.mkdir()
        (parent/'trial-02').mkdir()
        with self.assertRaisesRegex(ValueError,'V2_TRIAL_INDEX'):
            self.t.current_root(self.base)

