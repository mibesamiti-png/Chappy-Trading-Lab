"""Exercise planning against the runner's actual V2 parser and scanner."""
import json
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'operations'))
from runner_job_plan import build_plan, next_action, OPS
import test_runner_zip_plan_proposals as existing


class JobPlanTests(unittest.TestCase):
    def setUp(self):
        self.s=existing.scope
        self.record=dict(schema=2, operation='SEQUENTIAL_SYNTHETIC', scope='SYNTHETIC_ONLY',
            market_access='LOCKED', holdout='LOCKED', session_id='a'*32, queue_sha256='b'*64,
            max_commands=4, operations=list(OPS))
        self.steps=[{'operation':OPS[0],'parameters':{'missing_a':[2,3],'missing_b':[2,5]}},
            {'operation':OPS[1],'parameters':{}},
            {'operation':OPS[2],'parameters':{'horizon':5,'missing':7}},
            {'operation':OPS[3],'parameters':{'length':8,'horizon':1,'pattern':'alternating','missing':[2,3]}}]
        self.kw=dict(parse=self.s['seq_parse'],digest=self.s['pilot_digest'])
        self.plan=build_plan(self.record,self.steps,100,60,**self.kw)
        self.comments=[]
    def add(self, body):
        self.comments.append(dict(id=len(self.comments)+1,body=body,author_association='OWNER',
                                  user={'id':self.s['REMOTE_OWNER_ID']}))
    def action(self,now=101,plan=None):
        return next_action(self.plan if plan is None else plan,self.record,self.comments,now,scan=self.s['seq_scan'],**self.kw)
    def ready(self):
        self.add(self.s['seq_ready_body'](self.record))
    def test_four_operations_and_reuse(self):
        self.assertEqual(self.action()['state'],'WAIT_READY')
        self.ready()
        previous=None
        for n in range(1,5):
            cmd=self.action()['command']
            self.assertEqual(cmd['sequence'],n)
            self.assertEqual(cmd['previous_result_sha256'],previous)
            self.add(self.s['SEQ_COMMAND']+json.dumps(cmd))
            self.assertEqual(self.action()['state'],'WAIT_RESULT')
            result=self.s['seq_receipt'](cmd,True)
            self.add(self.s['seq_body'](result))
            previous=self.s['pilot_digest'](result)
        self.assertEqual(self.action()['state'],'COMPLETE')
        self.assertEqual(self.action()['state'],'COMPLETE')
    def test_changed_history_and_wrong_author(self):
        self.ready()
        cmd=self.action()['command']
        cmd.update(operation=OPS[1],parameters={})
        self.add(self.s['SEQ_COMMAND']+json.dumps(cmd))
        with self.assertRaisesRegex(ValueError,'PLAN_HISTORY_CHANGED'):
            self.action()
        self.comments.pop()
        self.comments[0]['user']['id']=1
        with self.assertRaises(ValueError):
            self.action()
    def test_expiry_and_plan_change(self):
        self.ready()
        self.assertEqual(self.action(160)['state'],'STOPPED')
        self.assertEqual(self.action(99)['state'],'STOPPED')
        for change in (dict(schema=True),dict(expires=161),dict(plan_sha256='0'*64)):
            with self.assertRaises(ValueError):
                self.action(plan=dict(self.plan,**change))
    def test_bad_steps_and_legacy(self):
        for steps in ([],self.steps*2,[self.steps[0]]*2,
                      [{'operation':'arbitrary-code','parameters':{}}],
                      [{'operation':OPS[1],'parameters':{'path':'bad'}}]):
            with self.assertRaises(ValueError):
                build_plan(self.record,steps,100,60,**self.kw)
        self.record['operations']=list(OPS[:3])
        with self.assertRaises(ValueError):
            build_plan(self.record,self.steps,100,60,**self.kw)
    def test_modified_result(self):
        self.ready()
        cmd=self.action()['command']
        self.add(self.s['SEQ_COMMAND']+json.dumps(cmd))
        result=self.s['seq_receipt'](cmd)
        result['observations']['complete']['adjacent_pairs']=999
        self.add(self.s['seq_body'](result))
        with self.assertRaises(ValueError):
            self.action()
