"""D4 end-to-end artificial loop: controller -> mailbox -> real runner -> controller.

Network and clock are injected. All calculations and claim/result reconciliation
use the released production functions extracted by the existing AST harness.
No market files or live GitHub requests.
"""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'operations'))
from runner_job_plan import build_plan, OPS
from runner_job_controller import controller_tick, READY, COMMAND, RESULT
import test_runner_zip_plan_proposals as existing


class EndToEndJobTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.runner=self.root/'runner'
        self.controller=self.root/'controller'
        self.runner.mkdir()
        self.controller.mkdir()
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
        self.grant=self.s['auto_remote_enable'](self.runner,100,True)
        self.now=101
        self.permit=True
        self.kw=dict(parse=self.s['seq_parse'],digest=self.s['pilot_digest'])

    def post(self,body):
        item=dict(id=len(self.comments)+1,body=body,author_association='OWNER',
                  user={'id':self.s['REMOTE_OWNER_ID']})
        self.comments.append(item)
        return item

    def api(self,endpoint,method='GET',body=None):
        if endpoint==self.s['MAIL_GET'] and method=='GET':
            return self.comments[:]
        if endpoint==self.s['MAIL_POST'] and method=='POST':
            return self.post(body['body'])
        raise AssertionError(endpoint)

    def tick_runner(self):
        return self.s['auto_remote_tick'](self.runner,self.api,self.cancel,self.grant,lambda:self.now)

    def record(self):
        return json.loads([c['body'] for c in self.comments if c['body'].startswith(READY)][-1].split('\n',2)[1])

    def plan(self,record):
        steps=[dict(operation=OPS[0],parameters=dict(missing_a=[2,3],missing_b=[2,5])),
               dict(operation=OPS[1],parameters={}),
               dict(operation=OPS[2],parameters=dict(horizon=5,missing=7))]
        steps.append(dict(operation=OPS[3],parameters=dict(length=8,horizon=1,pattern='alternating',missing=[2,3]))
            if OPS[3] in record['operations'] else dict(operation=OPS[2],parameters=dict(horizon=30,missing=0)))
        return build_plan(record,steps,100,600,**self.kw)

    def tick_controller(self,record,plan,**kw):
        args=dict(read=lambda:self.comments[:],post=self.post,live_record=lambda rec:
            self.s['seq_record'](self.live,rec['session_id'],rec['operations']),
            allowed=lambda *_:self.permit,now=lambda:self.now,scan=self.s['seq_scan'],**self.kw)
        args.update(kw)
        return controller_tick(self.controller,plan,record,**args)

    def files(self,path):
        return {str(p.relative_to(path)):p.read_bytes() for p in path.rglob('*.json')}

    def test_three_batches_twelve_actual_calculations_and_reconciliation(self):
        # Start with legacy capabilities, as for a v0.8.39 installation.
        old=self.s['seq_record'](self.live,'a'*32,self.s['SEQ_OPS_LEGACY'])
        self.s['followup_write_once'](self.runner/self.s['SEQ_FILE'],old)
        sessions=[]
        for batch in range(3):
            self.assertEqual(self.tick_runner()[:2],('WAITING',4*batch))
            record=self.record()
            sessions.append(record['session_id'])
            plan=self.plan(record)
            for n in range(1,5):
                self.assertEqual(self.tick_controller(record,plan)['state'],'POSTED')
                self.assertEqual(self.tick_controller(record,plan)['state'],'WAIT_RESULT')
                expected='SAVED' if batch==2 and n==4 else 'WAITING'
                self.assertEqual(self.tick_runner()[:2],(expected,4*batch+n))
            self.assertEqual(self.tick_controller(record,plan)['state'],'COMPLETE')
            self.assertEqual(self.tick_controller(record,plan)['state'],'COMPLETE')
        self.assertEqual(len(set(sessions)),3)
        self.assertEqual(sum(c['body'].startswith(READY) for c in self.comments),3)
        self.assertEqual(sum(c['body'].startswith(COMMAND) for c in self.comments),12)
        self.assertEqual(sum(c['body'].startswith(RESULT) for c in self.comments),12)
        self.assertEqual(len(list(self.runner.rglob('remote_sequence_v2_*_result.local.json'))),12)
        before=self.files(self.root)
        self.assertEqual(self.tick_runner()[:2],('SAVED',12))
        self.assertEqual(before,self.files(self.root))
        self.assertEqual(len(self.comments),27)

    def test_lost_controller_response_runner_recovers_without_resend(self):
        self.assertEqual(self.tick_runner()[:2],('WAITING',0))
        rec=self.record()
        plan=self.plan(rec)
        def lost(body):
            self.post(body)
            raise OSError('simulated response loss')
        self.assertEqual(self.tick_controller(rec,plan,post=lost)['state'],'POST_UNCERTAIN')
        self.assertEqual(self.tick_controller(rec,plan)['state'],'WAIT_RESULT')
        self.assertEqual(self.tick_runner()[:2],('WAITING',1))
        self.assertEqual(self.tick_controller(rec,plan)['state'],'POSTED')
        self.assertEqual(sum(c['body'].startswith(COMMAND) for c in self.comments),2)
        self.assertEqual(sum(c['body'].startswith(RESULT) for c in self.comments),1)

    def test_revoked_runner_does_not_compute_pending_command(self):
        self.assertEqual(self.tick_runner()[:2],('WAITING',0))
        rec=self.record()
        plan=self.plan(rec)
        self.assertEqual(self.tick_controller(rec,plan)['state'],'POSTED')
        self.s['auto_remote_disable'](self.runner)
        self.assertEqual(self.tick_runner()[0],'STOPPED')
        self.assertEqual(self.tick_controller(rec,plan)['state'],'WAIT_RESULT')
        self.assertFalse(list(self.runner.rglob('remote_sequence_v2_*_claim.local.json')))
        self.assertFalse(any(c['body'].startswith(RESULT) for c in self.comments))
        self.permit=False
        with self.assertRaisesRegex(ValueError,'CONTROLLER_APPROVAL'):
            self.tick_controller(rec,plan)
        self.assertEqual(len(self.comments),2)
