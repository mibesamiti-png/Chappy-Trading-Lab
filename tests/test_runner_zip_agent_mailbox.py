"""Bounded GitHub mailbox, mock transport only."""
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
names={'control_queue_summary','job_snapshot','job_decision','handoff_job_allowed','handoff_job_record','resume_read','handoff_job_text','handoff_request_id','handoff_result_template','handoff_result_validate','handoff_result_evaluate','handoff_result_saved','handoff_result_import','handoff_result_text','job_mail_body','job_mail_scan','job_mail_exchange'}
constants={'CONTROL_IDS','JOB_MODES','HANDOFF_JOB_FILE','HANDOFF_JOB_CONTRACT','HANDOFF_RESULT_FILE','HANDOFF_CHECKS','HANDOFF_CHECK_LABELS','DUAL_BASE','MAIL_POST','MAIL_GET','MAIL_REQUEST','MAIL_RESULT'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names or isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in constants for t in n.targets)]
scope=dict(Path=Path,hashlib=hashlib,json=json,os=os,re=re,local_folder=lambda x:Path(x))
exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),scope)
class MailTests(unittest.TestCase):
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
        self.record=scope['handoff_job_record'](self.live)
        (self.parent/scope['HANDOFF_JOB_FILE']).write_text(json.dumps(self.record))
        self.comments=[]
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
        return scope['job_mail_exchange'](self.parent,self.api,action,approved)
    def reply(self,association='OWNER',changes=None):
        result=scope['handoff_result_template'](self.record)
        if changes:
            result.update(changes)
        self.comments.append(dict(id=len(self.comments)+1,author_association=association,body=scope['MAIL_RESULT']+json.dumps(result)))
    def test_send_once_receive_and_reuse(self):
        self.assertEqual(self.exchange('send')[0],'SENT')
        self.assertEqual(self.exchange('send')[0],'SENT')
        self.assertEqual(self.posts,1)
        self.assertNotIn(str(self.parent),self.comments[0]['body'])
        self.assertEqual(self.exchange('receive')[0],'WAITING')
        self.reply()
        self.assertEqual(self.exchange('receive')[0],'SAVED')
        self.assertEqual(self.exchange('receive')[0],'SAVED')
        saved=scope['handoff_result_saved'](self.parent,self.record)
        self.assertEqual(saved['state'],'BLOCKED')
        self.assertEqual(saved['research_access'],'LOCKED')
    def test_no_approval_or_busy(self):
        with self.assertRaises(ValueError):
            self.exchange('send',False)
        self.live=dict(self.live,remote='OBSERVED_ACTIVE_STOP')
        with self.assertRaises(ValueError):
            self.exchange('send')
        self.assertEqual(self.posts,0)
    def test_untrusted_response_rejected(self):
        self.exchange('send')
        self.reply('NONE')
        with self.assertRaises(ValueError):
            self.exchange('receive')
    def test_wrong_id_and_extra_field_rejected(self):
        self.exchange('send')
        self.reply(changes={'request_id':'0'*64})
        with self.assertRaises(ValueError):
            self.exchange('receive')
    def test_ambiguous_results_rejected(self):
        self.exchange('send')
        self.reply()
        self.reply()
        with self.assertRaises(ValueError):
            self.exchange('receive')
    def test_result_without_request_rejected(self):
        self.reply()
        with self.assertRaises(ValueError):
            self.exchange('receive')
    def test_full_page_stops(self):
        self.comments=[dict(body='other')]*100
        with self.assertRaises(ValueError):
            self.exchange('send')
        self.assertEqual(self.posts,0)
