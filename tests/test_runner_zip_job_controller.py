"""Controller transport integration using production V2 parser and scanner."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'operations'))
from runner_job_plan import build_plan, OPS
from runner_job_controller import controller_tick, session_comments, COMMAND
import test_runner_zip_plan_proposals as existing


class ControllerTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.s=existing.scope
        self.record=dict(schema=2,operation='SEQUENTIAL_SYNTHETIC',scope='SYNTHETIC_ONLY',
            market_access='LOCKED',holdout='LOCKED',session_id='a'*32,queue_sha256='b'*64,
            max_commands=4,operations=list(OPS))
        self.steps=[dict(operation=OPS[1],parameters={}),dict(operation=OPS[2],parameters={'horizon':5,'missing':7})]
        self.kw=dict(parse=self.s['seq_parse'],digest=self.s['pilot_digest'])
        self.plan=build_plan(self.record,self.steps,100,60,**self.kw)
        self.comments=[]
        self.add(self.s['seq_ready_body'](self.record))
        self.calls=0
        self.clock=101
        self.permit=True
        self.live=self.record
    def add(self,body):
        obj=dict(id=len(self.comments)+1,body=body,author_association='OWNER',user={'id':self.s['REMOTE_OWNER_ID']})
        self.comments.append(obj)
        return obj
    def post(self,body):
        self.calls+=1
        return self.add(body)
    def tick(self,**kw):
        args=dict(read=lambda:self.comments[:],post=self.post,live_record=lambda _:self.live,
                  allowed=lambda *_:self.permit,now=lambda:self.clock,scan=self.s['seq_scan'],**self.kw)
        args.update(kw)
        return controller_tick(self.root,self.plan,self.record,**args)
    def reply(self):
        cmd=json.loads(self.comments[-1]['body'][len(COMMAND):])
        self.add(self.s['seq_body'](self.s['seq_receipt'](cmd,True)))
    def test_two_jobs_and_persisted_resume(self):
        self.assertEqual(self.tick()['state'],'POSTED')
        self.assertEqual(self.tick()['state'],'WAIT_RESULT')
        self.reply()
        self.assertEqual(self.tick()['state'],'POSTED')
        self.reply()
        self.assertEqual(self.tick()['state'],'COMPLETE')
        self.assertEqual(self.tick()['state'],'COMPLETE')
        self.assertEqual(self.calls,2)
    def test_unknown_post_not_retried(self):
        def fail(body):
            self.calls+=1
            raise OSError('connection lost')
        self.assertEqual(self.tick(post=fail)['state'],'POST_UNCERTAIN')
        self.assertEqual(self.tick()['state'],'POST_UNCERTAIN')
        self.assertEqual(self.calls,1)
    def test_post_accepted_but_response_lost(self):
        def fail(body):
            self.post(body)
            raise OSError('response lost')
        self.assertEqual(self.tick(post=fail)['state'],'POST_UNCERTAIN')
        self.assertEqual(self.tick()['state'],'WAIT_RESULT')
        self.reply()
        self.assertEqual(self.tick()['state'],'POSTED')
        self.assertEqual(self.calls,2)
    def test_no_approval_stale_and_expired(self):
        self.permit=False
        with self.assertRaisesRegex(ValueError,'CONTROLLER_APPROVAL'):
            self.tick()
        self.permit=True
        self.live=dict(self.record,queue_sha256='c'*64)
        with self.assertRaisesRegex(ValueError,'CONTROLLER_LIVE_CHANGED'):
            self.tick()
        self.live=self.record
        self.clock=160
        self.assertEqual(self.tick()['state'],'STOPPED')
        self.assertEqual(self.calls,0)
        self.assertEqual(list(self.root.iterdir()),[])
    def test_transcript_change_before_send(self):
        original=self.comments[:]
        count=0
        def read():
            nonlocal count
            count+=1
            if count==2:
                self.add('another public comment')
                # A second READY for same session is an invalid replay.
                self.add(original[0]['body'])
            return self.comments[:]
        with self.assertRaises(ValueError):
            self.tick(read=read)
        self.assertEqual(self.calls,0)
    def test_revoke_after_intent(self):
        count=0
        def allowed(*_):
            nonlocal count
            count+=1
            return count<3
        with self.assertRaisesRegex(ValueError,'CONTROLLER_APPROVAL'):
            self.tick(allowed=allowed)
        self.assertEqual(self.tick()['state'],'POST_UNCERTAIN')
        self.assertEqual(self.calls,0)
    def test_plan_bound_and_unclaimed_command_refused(self):
        self.assertEqual(self.tick()['state'],'POSTED')
        alternative=build_plan(self.record,list(reversed(self.steps)),100,60,**self.kw)
        self.plan=alternative
        with self.assertRaises(ValueError):
            self.tick()
        self.assertEqual(self.calls,1)
    def test_prior_completed_session_and_current(self):
        previous=dict(self.record,session_id='c'*32,operations=list(OPS[:3]))
        self.comments=[]
        self.add(self.s['seq_ready_body'](previous))
        prev=None
        for n in range(1,5):
            cmd=self.s['seq_template'](previous,n,prev)
            self.add(COMMAND+json.dumps(cmd))
            result=self.s['seq_receipt'](cmd)
            self.add(self.s['seq_body'](result))
            prev=self.s['pilot_digest'](result)
        self.add(self.s['seq_ready_body'](self.record))
        self.assertEqual(self.tick()['state'],'POSTED')
        self.assertEqual(self.calls,1)
        self.comments.pop(8)
        with self.assertRaises(ValueError):
            self.tick()
    def test_foreign_remote_command_not_adopted(self):
        cmd=self.s['seq_template'](self.record,1,None)
        cmd.update(self.steps[0])
        self.add(COMMAND+json.dumps(cmd))
        with self.assertRaises(FileNotFoundError):
            self.tick()
        self.assertEqual(self.calls,0)
