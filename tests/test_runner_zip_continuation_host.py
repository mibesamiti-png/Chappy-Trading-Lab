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
                    queue=queue,Path=Path)
        nodes=[n for n in TREE.body if isinstance(n,ast.FunctionDef) and n.name in HELPERS or
               isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='CONTINUATION_SOURCES' for t in n.targets)]
        exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),self.h)

    def test_bundle_matches_reviewed_modules_and_loads_without_installation(self):
        for name,source in self.h['CONTINUATION_SOURCES'].items():
            self.assertEqual(source,(ROOT/'operations'/(name+'.py')).read_text(encoding='utf-8'))
        before=dict(sys.modules)
        sources=set(self.h['CONTINUATION_SOURCES'])
        v2={name for name in sources if name.startswith('runner_hlt_v2_')}
        self.assertEqual(len(v2),13)
        modules=self.h['continuation_modules']()
        self.assertEqual(set(modules),sources-v2)
        for name in sources:
            self.assertIs(sys.modules.get(name),before.get(name))
        full=self.h['continuation_modules'](include_v2=True)
        self.assertEqual(set(full),sources)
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
