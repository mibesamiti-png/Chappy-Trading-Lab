"""Existing real V2 service plus bounded continuation; artificial only."""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'operations'))
from runner_job_windows import create_grant,tick,revoke,GRANT
from runner_job_controller import controller_tick
from runner_job_plan import build_plan
import test_runner_zip_plan_proposals as existing


class WindowTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.s=existing.scope
        old=self.s.get('job_fetch')
        self.addCleanup(lambda:self.s.update(job_fetch=old))
        tasks=[dict(id='CTL-%03d'%i,priority=i,status='completed') for i in range(1,7)]
        tasks[0]['status']='blocked'
        tasks[4]['decision']='no_go_for_new_predictive_models_on_this_branch'
        tasks[5]['status']='approval_required'
        self.live=self.s['job_snapshot'](dict(schema_version=1,revision=2,
            holdout=dict(year=2026,status='locked'),tasks=tasks),
            dict(schema_version=1,status='idle',owner=None,task_ids=[],expires_utc=None))
        self.s['job_fetch']=lambda _:self.live
        self.comments=[]
        self.cancel=threading.Event()
        self.now=101
        self.permit=True
        self.kw=dict(closed=self.s['seq_batch_closed'],partition=self.s['seq_batch_partition'],
                     batch_path=self.s['seq_batch_path'])
        self.old=lambda:self.s['seq_service_tick'](self.root,self.api,self.cancel,True)[:2]
    def post(self,body):
        c=dict(id=len(self.comments)+1,body=body,author_association='OWNER',
               user={'id':self.s['REMOTE_OWNER_ID']})
        self.comments.append(c)
        return c
    def api(self,endpoint,method='GET',body=None):
        if endpoint==self.s['MAIL_GET'] and method=='GET':
            return self.comments[:]
        if endpoint==self.s['MAIL_POST'] and method=='POST':
            return self.post(body['body'])
        raise AssertionError(endpoint)
    def batch(self,run,offset,final):
        self.assertEqual(run(),('WAITING',offset))
        rec=__import__('json').loads(self.comments[-1]['body'].split('\n')[1])
        prev=None
        for n in range(1,5):
            cmd=self.s['seq_template'](rec,n,prev)
            cmd.update(operation='horizon-completeness-v1',parameters={'horizon':5,'missing':n+offset%12})
            self.post(self.s['SEQ_COMMAND']+__import__('json').dumps(cmd))
            self.assertEqual(run(),(final if n==4 else 'WAITING',offset+n))
            prev=self.s['pilot_digest'](self.s['seq_receipt'](cmd))
    def legacy(self):
        for i in range(3):
            self.batch(self.old,4*i,'SAVED' if i==2 else 'WAITING')
    def grant(self,approved=True,windows=2):
        return create_grant(self.root,self.comments,'a'*32,100,600,windows,approved=approved,**self.kw)
    def run_new(self,grant):
        return tick(self.root,grant,read=lambda:self.comments[:],api=self.api,cancel=self.cancel,
                    now=lambda:self.now,allowed=lambda _:self.permit,service=self.s['seq_service_tick'],
                    mail_get=self.s['MAIL_GET'],**self.kw)
    def test_two_windows_preserve_legacy_and_stop_at_36(self):
        self.legacy()
        old={p:p.read_bytes() for p in self.root.rglob('*.local.json')}
        grant=self.grant()
        for i in range(6):
            self.batch(lambda:self.run_new(grant),4*i,'COMPLETE' if i==5 else 'WAITING')
        self.assertEqual(len(self.comments),81)
        self.assertEqual(self.run_new(grant),('COMPLETE',24))
        self.assertEqual(old,{p:p.read_bytes() for p in old})
        self.assertEqual(len(list(self.root.rglob('remote_sequence_v2_*_result.local.json'))),36)
        with self.assertRaisesRegex(FileExistsError,'WINDOW_GRANT_ALREADY_BOUND'):
            self.grant()
        self.assertEqual(len(self.comments),81)
    def test_no_grant_or_unsealed_history(self):
        with self.assertRaisesRegex(ValueError,'WINDOW_APPROVAL'):
            self.grant(False)
        with self.assertRaises((OSError,ValueError)):
            self.grant()
        self.assertFalse((self.root/GRANT).exists())
        self.assertEqual(self.comments,[])
    def test_modified_history_and_revoke(self):
        self.legacy()
        grant=self.grant()
        original=self.comments[0]['body']
        self.comments[0]['body']+='changed'
        with self.assertRaises(ValueError):
            self.run_new(grant)
        self.comments[0]['body']=original
        revoke(self.root,grant)
        self.assertEqual(self.run_new(grant),('STOPPED',None))
        self.assertEqual(len(self.comments),27)
    def test_expiry_and_capacity(self):
        self.legacy()
        for _ in range(20):
            self.post('ordinary comment')
        with self.assertRaisesRegex(ValueError,'WINDOW_MAIL_CAPACITY'):
            self.grant()
        grant=self.grant(windows=1)
        self.now=700
        self.assertEqual(self.run_new(grant),('STOPPED',None))
        self.assertEqual(len(self.comments),47)

    def test_real_controller_uses_same_finite_grant_across_windows(self):
        self.legacy()
        grant=self.grant()
        controller=self.root/'controller'
        controller.mkdir()
        def run():
            return self.run_new(grant)
        for batch in range(6):
            self.assertEqual(run(),('WAITING',batch*4))
            rec=json.loads(self.comments[-1]['body'].split('\n')[1])
            kw=dict(parse=self.s['seq_parse'],digest=self.s['pilot_digest'])
            steps=[dict(operation='horizon-completeness-v1',
                        parameters=dict(horizon=15,missing=i+batch)) for i in range(4)]
            plan=build_plan(rec,steps,100,600,**kw)
            def ctl(limit=9):
                return controller_tick(controller,plan,rec,read=lambda:self.comments[:],
                    post=self.post,live_record=lambda r:self.s['seq_record'](
                        self.live,r['session_id'],r['operations']),
                    allowed=lambda *_:self.permit and self.s['resume_read'](self.root/GRANT)==grant,
                    now=lambda:self.now,scan=self.s['seq_scan'],max_sessions=limit,**kw)
            if batch==0:
                with self.assertRaisesRegex(ValueError,'CONTROLLER_SESSIONS'):
                    ctl(3)
            for i in range(1,5):
                self.assertEqual(ctl()['state'],'POSTED')
                self.assertEqual(ctl()['state'],'WAIT_RESULT')
                self.assertEqual(run(),('COMPLETE' if batch==5 and i==4 else 'WAITING',batch*4+i))
            self.assertEqual(ctl()['state'],'COMPLETE')
        self.assertEqual(run(),('COMPLETE',24))
        self.assertEqual(len(self.comments),81)
        self.assertEqual(len(list(controller.rglob('send_*.json'))),24)

    def test_duplicate_grant_refused_before_and_after_revoke(self):
        self.legacy()
        grant=self.grant(windows=1)
        before=(self.root/GRANT).read_bytes()
        with self.assertRaisesRegex(FileExistsError,'WINDOW_GRANT_ALREADY_BOUND'):
            self.grant()
        revoke(self.root,grant)
        with self.assertRaisesRegex(FileExistsError,'WINDOW_GRANT_ALREADY_BOUND'):
            self.grant()
        self.assertEqual((self.root/GRANT).read_bytes(),before)
        self.assertEqual(self.run_new(grant),('STOPPED',None))
