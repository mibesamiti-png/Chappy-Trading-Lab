"""Accept bounded owner-imported agent result, never certify research."""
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
names={'control_queue_summary','job_snapshot','job_decision','handoff_job_allowed','handoff_job_record','resume_read','handoff_request_id','handoff_result_template','handoff_result_validate','handoff_result_evaluate','handoff_result_saved','handoff_result_import','handoff_result_text'}
constants={'CONTROL_IDS','JOB_MODES','HANDOFF_JOB_FILE','HANDOFF_JOB_CONTRACT','HANDOFF_RESULT_FILE','HANDOFF_CHECKS','HANDOFF_CHECK_LABELS'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names or isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in constants for t in n.targets)]
scope=dict(Path=Path,hashlib=hashlib,json=json,os=os,re=re,local_folder=lambda x:Path(x))
exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),scope)
class ResultTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.parent=Path(self.tmp.name)
        tasks=[dict(id='CTL-%03d'%i,priority=i,status='completed') for i in range(1,7)]
        tasks[0]['status']='blocked'
        tasks[4]['decision']='no_go_for_new_predictive_models_on_this_branch'
        tasks[5]['status']='approval_required'
        q=dict(schema_version=1,revision=2,holdout=dict(year=2026,status='locked'),tasks=tasks)
        lease=dict(schema_version=1,status='idle',owner=None,task_ids=[],expires_utc=None)
        self.live=scope['job_snapshot'](q,lease)
        self.record=scope['handoff_job_record'](self.live)
        self.request=self.parent/scope['HANDOFF_JOB_FILE']
        self.request.write_text(json.dumps(self.record))
        self.dest=self.parent/scope['HANDOFF_RESULT_FILE']
        self.result=scope['handoff_result_template'](self.record)
        scope['job_fetch']=lambda api:self.live
    def receive(self,approved=True):
        return scope['handoff_result_import'](self.parent,None,json.dumps(self.result),approved)
    def test_report_all_pass_still_review(self):
        self.result['checks']={key:'PASS' for key in scope['HANDOFF_CHECKS']}
        saved=self.receive()
        self.assertEqual(saved['state'],'REVIEW_REQUIRED')
        self.assertEqual(saved['research_access'],'LOCKED')
        self.assertEqual(saved['provenance'],'OWNER_IMPORTED_AGENT_REPORT_UNVERIFIED')
        self.assertIn('CTL-001未完了',scope['handoff_result_text'](saved))
        before=self.dest.read_bytes()
        self.assertEqual(self.receive(),saved)
        self.assertEqual(self.dest.read_bytes(),before)
        self.assertEqual(json.loads(self.request.read_bytes()),self.record)
    def test_unverified_and_fail_block(self):
        self.result['checks']['independent_session']='FAIL'
        saved=self.receive()
        self.assertEqual(saved['state'],'BLOCKED')
        self.assertEqual(scope['handoff_result_saved'](self.parent,self.record),saved)
    def test_wrong_request_refused(self):
        self.result['request_id']='0'*64
        with self.assertRaises(ValueError):
            self.receive()
        self.assertFalse(self.dest.exists())
    def test_extra_field_bad_enum_and_duplicate_key_refused(self):
        self.result['secret']='not allowed'
        with self.assertRaises(ValueError):
            self.receive()
        self.result.pop('secret')
        self.result['checks']['dependencies']='anything'
        with self.assertRaises(ValueError):
            self.receive()
        with self.assertRaises(ValueError):
            scope['handoff_result_validate']('{"schema":1,"schema":1}',self.record)
        self.assertFalse(self.dest.exists())
    def test_approval_missing_or_busy_refused(self):
        with self.assertRaises(ValueError):
            self.receive(False)
        self.live=dict(self.live,remote='OBSERVED_ACTIVE_STOP')
        with self.assertRaises(ValueError):
            self.receive()
        self.assertFalse(self.dest.exists())
    def test_existing_report_never_overwritten(self):
        saved=self.receive()
        self.result['checks']['dependencies']='PASS'
        with self.assertRaisesRegex(ValueError,'RESULT_ALREADY_RECORDED'):
            self.receive()
        self.assertEqual(scope['handoff_result_saved'](self.parent,self.record),saved)
    def test_missing_request_refused(self):
        self.request.unlink()
        with self.assertRaises(FileNotFoundError):
            self.receive()
        self.assertFalse(self.dest.exists())
