"""Follow-up jobs: preserve previous result, separate mailbox namespace."""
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
names={'control_queue_summary','job_snapshot','job_decision','handoff_job_allowed','handoff_job_record','resume_read','handoff_job_text','handoff_request_id','handoff_result_template','handoff_result_validate','handoff_result_evaluate','handoff_result_saved','handoff_result_import','handoff_result_text','job_mail_body','job_mail_scan','job_mail_exchange','job_next_action','job_next_text','followup_record','followup_context','followup_body','followup_write_once','followup_exchange'}
constants={'CONTROL_IDS','JOB_MODES','HANDOFF_JOB_FILE','HANDOFF_JOB_CONTRACT','HANDOFF_RESULT_FILE','HANDOFF_CHECKS','HANDOFF_CHECK_LABELS','DUAL_BASE','MAIL_POST','MAIL_GET','MAIL_REQUEST','MAIL_RESULT','FOLLOWUP_JOB_FILE','FOLLOWUP_RESULT_FILE','FOLLOWUP_REQUEST','FOLLOWUP_RESULT'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names or isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in constants for t in n.targets)]
scope=dict(Path=Path,hashlib=hashlib,json=json,os=os,re=re,local_folder=lambda x:Path(x))
exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),scope)
class FollowupTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent=Path(tmp.name)
        tasks=[dict(id='CTL-%03d'%i,priority=i,status='completed') for i in range(1,7)]
        tasks[0]['status']='blocked'
        tasks[4]['decision']='no_go_for_new_predictive_models_on_this_branch'
        tasks[5]['status']='approval_required'
        q=dict(schema_version=1,revision=2,holdout=dict(year=2026,status='locked'),tasks=tasks)
        lease=dict(schema_version=1,status='idle',owner=None,task_ids=[],expires_utc=None)
        self.live=scope['job_snapshot'](q,lease)
        scope['job_fetch']=lambda api:self.live
        self.first=scope['handoff_job_record'](self.live)
        self.first_path=self.parent/scope['HANDOFF_JOB_FILE']
        self.first_path.write_text(json.dumps(self.first))
        result=scope['handoff_result_template'](self.first)
        result['checks']['independent_session']='FAIL'
        self.saved=scope['handoff_result_evaluate'](result)
        self.saved_path=self.parent/scope['HANDOFF_RESULT_FILE']
        self.saved_path.write_text(json.dumps(self.saved))
        self.comments=[dict(id=1,author_association='OWNER',body=scope['job_mail_body'](self.first)),
                       dict(id=2,author_association='OWNER',body=scope['MAIL_RESULT']+json.dumps(result))]
        self.posts=0
    def api(self,endpoint,method='GET',body=None):
        if endpoint==scope['MAIL_GET'] and method=='GET':
            return self.comments[:]
        if endpoint==scope['MAIL_POST'] and method=='POST':
            self.posts+=1
            self.comments.append(dict(id=len(self.comments)+1,body=body['body'],author_association='OWNER'))
            return self.comments[-1]
        raise AssertionError(endpoint)
    def exchange(self,action,approved=True):
        return scope['followup_exchange'](self.parent,self.api,action,approved)
    def reply(self,wrong=False,all_pass=False):
        record=scope['followup_record'](self.first,self.saved)
        result=scope['handoff_result_template'](self.first if wrong else record)
        if all_pass:
            result['checks']={k:'PASS' for k in result['checks']}
        self.comments.append(dict(id=len(self.comments)+1,author_association='OWNER',body=scope['FOLLOWUP_RESULT']+json.dumps(result)))
    def test_second_roundtrip_preserves_first(self):
        before=(self.first_path.read_bytes(),self.saved_path.read_bytes())
        self.assertEqual(self.exchange('send')[0],'SENT')
        self.assertEqual(self.exchange('send')[0],'SENT')
        self.assertEqual(self.posts,1)
        self.assertEqual(self.exchange('receive')[0],'WAITING')
        record,issued,_=scope['followup_context'](self.parent,self.live)
        self.assertTrue(issued)
        self.assertNotEqual(scope['handoff_request_id'](record),scope['handoff_request_id'](self.first))
        self.reply(all_pass=True)
        self.assertEqual(self.exchange('receive')[0],'SAVED')
        self.assertEqual(self.exchange('receive')[0],'SAVED')
        self.assertEqual(self.exchange('send')[0],'SAVED')
        self.assertEqual(self.posts,1)
        _,_,saved=scope['followup_context'](self.parent,self.live)
        self.assertEqual(saved['state'],'REVIEW_REQUIRED')
        self.assertEqual(saved['research_access'],'LOCKED')
        self.assertEqual(before,(self.first_path.read_bytes(),self.saved_path.read_bytes()))
        self.assertEqual(scope['job_mail_scan'](self.comments,self.first)[0],1)
    def test_no_approval_no_request(self):
        with self.assertRaises(ValueError):
            self.exchange('send',False)
        with self.assertRaises(ValueError):
            self.exchange('receive')
        self.assertEqual(self.posts,0)
        self.assertFalse((self.parent/scope['FOLLOWUP_JOB_FILE']).exists())
    def test_wrong_result_id_rejected(self):
        self.exchange('send')
        self.reply(wrong=True)
        with self.assertRaises(ValueError):
            self.exchange('receive')
        self.assertFalse((self.parent/scope['FOLLOWUP_RESULT_FILE']).exists())
    def test_busy_or_missing_first_result(self):
        original=self.live
        self.live=dict(self.live,remote='OBSERVED_ACTIVE_STOP')
        with self.assertRaises(ValueError):
            self.exchange('send')
        self.live=original
        self.saved_path.unlink()
        with self.assertRaises(ValueError):
            self.exchange('send')
        self.assertEqual(self.posts,0)
    def test_review_required_does_not_create_followup(self):
        result=scope['handoff_result_template'](self.first)
        result['checks']={k:'PASS' for k in result['checks']}
        self.saved_path.write_text(json.dumps(scope['handoff_result_evaluate'](result)))
        with self.assertRaises(ValueError):
            self.exchange('send')
        self.assertEqual(self.posts,0)
    def test_duplicate_second_answer_stops(self):
        self.exchange('send')
        self.reply()
        self.reply()
        with self.assertRaises(ValueError):
            self.exchange('receive')
    def test_remote_orphan_stops(self):
        record=scope['followup_record'](self.first,self.saved)
        self.comments.append(dict(id=3,author_association='OWNER',body=scope['followup_body'](record)))
        with self.assertRaises(ValueError):
            self.exchange('send')
        self.assertEqual(self.posts,0)
