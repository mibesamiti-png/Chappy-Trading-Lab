"""Fixed operational request dispatch; no scientific jobs or remote writes."""
import ast
import hashlib
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
SOURCE=Path(__file__).resolve().parents[1]/'operations/runner_dist/START_GUI.pyw'
tree=ast.parse(SOURCE.read_text(encoding='utf-8'))
names={'control_queue_summary','job_snapshot','job_decision','handoff_job_allowed','handoff_job_record','handoff_job_dispatch','handoff_job_text','handoff_request_id','handoff_result_template','resume_read'}
constants={'CONTROL_IDS','JOB_MODES','HANDOFF_JOB_FILE','HANDOFF_JOB_CONTRACT','HANDOFF_CHECKS'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names or isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in constants for t in n.targets)]
scope=dict(Path=Path,hashlib=hashlib,json=json,os=os,re=re,local_folder=lambda x:Path(x))
exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),scope)
def fixture():
    tasks=[dict(id='CTL-%03d'%i,priority=i,status='completed') for i in range(1,7)]
    tasks[0]['status']='blocked'
    tasks[4]['decision']='no_go_for_new_predictive_models_on_this_branch'
    tasks[5]['status']='approval_required'
    q=dict(schema_version=1,revision=2,holdout=dict(year=2026,status='locked'),tasks=tasks)
    lease=dict(schema_version=1,status='idle',owner=None,task_ids=[],expires_utc=None)
    return scope['job_snapshot'](q,lease)
class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.parent=Path(self.tmp.name)
        self.snapshot=fixture()
        self.reads=0
        self.qualified=True
        self.dest=self.parent/scope['HANDOFF_JOB_FILE']
        def fetch(api):
            self.reads+=1
            return self.snapshot
        scope['job_fetch']=fetch
        scope['handoff_summary']=lambda p,api:dict(status='READY_FOR_FRESH_AGENT_PROBE' if self.qualified else 'PENDING_SYNTHETIC',revision=2,finished_stages=2)
    def dispatch(self,mode='manual',selected='CTL-001',approved=True,preview=None):
        return scope['handoff_job_dispatch'](self.parent,None,preview or self.snapshot,mode,selected,approved)
    def test_approved_manual_persists_and_reuses(self):
        result=self.dispatch()
        original=self.dest.read_bytes()
        self.assertEqual(result['state'],'WAITING_EXTERNAL_AGENT')
        self.assertEqual(self.dispatch('assisted',None),result)
        self.assertEqual(self.dest.read_bytes(),original)
        self.assertIn('CTL-001',scope['handoff_job_text'](result))
        self.assertNotIn(str(self.parent),scope['handoff_job_text'](result))
    def test_no_approval_no_reads_or_write(self):
        with self.assertRaises(ValueError):
            self.dispatch(approved=False)
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.reads,0)
    def test_autonomous_and_closed_tasks_refused(self):
        for mode,task in [('autonomous',None),('manual','CTL-004'),('manual','CTL-006')]:
            with self.assertRaises(ValueError):
                self.dispatch(mode,task)
        self.assertFalse(self.dest.exists())
    def test_live_snapshot_changed_refused(self):
        old=fixture()
        self.snapshot=dict(self.snapshot,remote='OBSERVED_ACTIVE_STOP')
        with self.assertRaisesRegex(ValueError,'JOB_PREVIEW_CHANGED'):
            self.dispatch(preview=old)
        self.assertFalse(self.dest.exists())
    def test_unqualified_handoff_refused(self):
        self.qualified=False
        with self.assertRaisesRegex(ValueError,'JOB_HANDOFF_NOT_READY'):
            self.dispatch()
        self.assertFalse(self.dest.exists())
    def test_existing_record_mismatch_preserved(self):
        self.dest.write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError,'JOB_SAVED_REQUEST_MISMATCH'):
            self.dispatch()
        self.assertEqual(self.dest.read_bytes(),b'{}')
    def test_second_live_snapshot_changed_refused(self):
        original=self.snapshot
        calls=[]
        def fetch(api):
            calls.append(1)
            return original if len(calls)==1 else dict(original,remote='OBSERVED_ACTIVE_STOP')
        scope['job_fetch']=fetch
        with self.assertRaisesRegex(ValueError,'JOB_STATE_CHANGED'):
            self.dispatch()
        self.assertFalse(self.dest.exists())
