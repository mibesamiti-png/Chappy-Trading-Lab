"""Public startup status: one explicitly authorized, fixed-schema receipt."""
import ast
import hashlib
import json
import os
import re
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path
import test_runner_zip_plan_proposals as existing

SOURCE=Path(__file__).resolve().parents[1]/'operations/runner_dist/START_GUI.pyw'
tree=ast.parse(SOURCE.read_text(encoding='utf-8'))
names={'ctl001_status_allow','ctl001_status_body','ctl001_status_publish'}
constants={'CTL001_STATUS_PERMISSION','CTL001_STATUS_MARKER','CTL001_STARTUP_FILE',
           'CTL001_DEP_FILE','CTL001_DEP_KEYS','CTL001_DEP_CODES'}
scope=dict(existing.scope,stat=stat)
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names or
       isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in constants for t in n.targets)]
exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),scope)


class StatusTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.now=int(time.time())
        self.grant=scope['auto_remote_enable'](self.root,self.now,True)
        self.cancel=threading.Event()
        self.comments=[]
        self.calls=0
        self.local=dict(schema=1,scope='LOCAL_SELECTED_DB_ONLY',ctl001='BLOCKED',
            research_access='LOCKED',holdout='LOCKED',market_member_reads=0,
            pilot_receipts='PASS',selected_db='PASS',completed_task_ids='FAIL',
            private_path='never-public',completed_count=3)
        self.deps=dict(schema=1,scope='RUNNER_BASE_ISOLATED_INTERPRETER_ONLY',
            work_environment='UNVERIFIED',research_access='LOCKED',holdout='LOCKED',
            market_member_reads=0,checks=dict.fromkeys(scope['CTL001_DEP_KEYS'],'PASS'))
        for key,obj in (('CTL001_STARTUP_FILE',self.local),('CTL001_DEP_FILE',self.deps)):
            (self.root/scope[key]).write_text(json.dumps(obj))
    def api(self,endpoint,method='GET',body=None):
        if endpoint==scope['MAIL_GET'] and method=='GET':
            return self.comments[:]
        if endpoint==scope['MAIL_POST'] and method=='POST':
            self.calls+=1
            c=dict(id=len(self.comments)+1,body=body['body'],author_association='OWNER',user={'id':scope['REMOTE_OWNER_ID']})
            self.comments.append(c)
            return c
        raise AssertionError(endpoint)
    def publish(self,api=None):
        return scope['ctl001_status_publish'](self.root,api or self.api,self.cancel,self.grant,'0.8.45',lambda:self.now)
    def approve(self):
        scope['ctl001_status_allow'](self.root,self.grant,True)
    def test_old_grant_does_not_authorize_publication(self):
        self.assertEqual(self.publish(),'NOT_AUTHORIZED')
        self.assertEqual(self.calls,0)
        with self.assertRaises(ValueError):
            scope['ctl001_status_allow'](self.root,self.grant,False)
    def test_fixed_report_once(self):
        self.approve()
        self.assertEqual(self.publish(),'POSTED')
        self.assertEqual(self.publish(),'POSTED')
        self.assertEqual(self.calls,1)
        body=self.comments[0]['body']
        self.assertNotIn('never-public',body)
        self.assertNotIn('completed_count',body)
        self.assertNotIn(self.grant['grant_id'],body)
        self.assertIn('"ctl001": "BLOCKED"',body)
    def test_uncertain_post_no_retry(self):
        self.approve()
        def fail(endpoint,method='GET',body=None):
            if method=='POST':
                self.calls+=1
                raise OSError('lost response')
            return self.api(endpoint,method,body)
        self.assertEqual(self.publish(fail),'POST_UNCERTAIN')
        self.assertEqual(self.publish(),'POST_UNCERTAIN')
        self.assertEqual(self.calls,1)
    def test_revoke_and_invalid_status(self):
        self.approve()
        self.local['selected_db']='secret path'
        (self.root/scope['CTL001_STARTUP_FILE']).write_text(json.dumps(self.local))
        with self.assertRaises(ValueError):
            self.publish()
        scope['auto_remote_disable'](self.root)
        self.assertEqual(self.publish(),'NOT_AUTHORIZED')
        self.assertEqual(self.calls,0)
