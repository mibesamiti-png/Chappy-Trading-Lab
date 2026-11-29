"""Bounded receive loop and next-action decision; mock transport."""
import ast
import threading
import unittest
from pathlib import Path
SOURCE=Path(__file__).resolve().parents[1]/'operations/runner_dist/START_GUI.pyw'
tree=ast.parse(SOURCE.read_text(encoding='utf-8'))
names={'job_next_action','job_next_text','job_auto_receive'}
constants={'MAIL_POLL_SECONDS','MAIL_MAX_POLLS','HANDOFF_JOB_FILE'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names or isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in constants for t in n.targets)]
scope={}
exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),scope)
class Cancel:
    def __init__(self):
        self.stopped=False
        self.waits=[]
    def is_set(self):
        return self.stopped
    def wait(self,seconds):
        self.waits.append(seconds)
        return self.stopped
class AutoReceiveTests(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.cancel=Cancel()
        self.saved={'state':'BLOCKED','result':{'checks':{'independent_session':'FAIL','dependencies':'UNVERIFIED'}}}
        self.responses=[('WAITING','wait'),('SAVED','report')]
        def exchange(parent,api,action,approved=False):
            self.calls.append((action,approved))
            return self.responses.pop(0)
        scope['job_mail_exchange']=exchange
        scope['resume_read']=lambda p:{}
        scope['handoff_result_saved']=lambda p,r:self.saved
    def run_loop(self,approved=True,max_polls=3,notify=lambda *a:None):
        return scope['job_auto_receive'](Path('.'),None,self.cancel,notify,approved,1,max_polls)
    def test_wait_receive_stop_and_choose(self):
        state,report=self.run_loop()
        self.assertEqual(state,'SAVED')
        self.assertIn('独立AIセッション',report)
        self.assertEqual(self.calls,[('receive',True),('receive',True)])
        self.assertEqual(self.cancel.waits,[1])
    def test_timeout(self):
        self.responses=[('WAITING','wait')]*3
        self.assertEqual(self.run_loop()[0],'TIMEOUT')
        self.assertEqual(len(self.calls),3)
    def test_cancel(self):
        self.assertEqual(self.run_loop(notify=lambda *a:setattr(self.cancel,'stopped',True))[0],'STOPPED')
        self.assertEqual(len(self.calls),1)
    def test_pre_cancel_and_no_approval(self):
        self.cancel.stopped=True
        self.assertEqual(self.run_loop()[0],'STOPPED')
        with self.assertRaises(ValueError):
            self.run_loop(False)
        self.assertEqual(self.calls,[])
    def test_network_error_not_retried(self):
        def fail(*a,**kw):
            self.calls.append('failure')
            raise OSError('network')
        scope['job_mail_exchange']=fail
        with self.assertRaises(OSError):
            self.run_loop()
        self.assertEqual(self.calls,['failure'])
    def test_next_actions(self):
        self.assertEqual(scope['job_next_action'](None),'WAIT_FOR_RESPONSE')
        self.assertEqual(scope['job_next_action'](self.saved),'FRESH_SESSION_REQUIRED')
        self.saved['result']['checks']['independent_session']='PASS'
        self.assertEqual(scope['job_next_action'](self.saved),'RESOLVE_UNVERIFIED_CHECKS')
        self.saved['result']['checks']['dependencies']='PASS'
        self.saved['state']='REVIEW_REQUIRED'
        self.assertEqual(scope['job_next_action'](self.saved),'OWNER_EVIDENCE_REVIEW')
