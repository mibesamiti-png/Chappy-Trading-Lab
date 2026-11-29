"""Two finite local cycles; fixture decisions are not independent AI review."""
import json
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'operations'))
import runner_synthetic_cycles as cycles
import test_runner_zip_plan_proposals as existing


class SyntheticCycleTests(unittest.TestCase):
    def setUp(self):
        self.f=existing.PlanTests('test_no_proposal_stops')
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.root=self.f.parent.resolve();self.s=dict(existing.scope)
        self.session=cycles.create_session(self.root,'e'*32,100,600,self.f.record,approved=True)
        self.now=101;self.allow=True;self.lock=threading.Lock();self.computations=0
        self.contexts={}
        original=self.s['pilot_compare']
        def compute():self.computations+=1;return original()
        self.s['pilot_compare']=compute
        self.q2='Does strict splitting preserve only one complete five-minute bar?'
        self.method2='Reuse the fixed four/six-minute artificial session comparison.'

    def run_tick(self,response=None):
        return cycles.tick(self.root,self.session,self.s,now=lambda:self.now,
            authorized=lambda _:self.allow,execution_lock=self.lock,response=response)

    def answer(self,out,uncertain=False):
        request=out['request'];ctx=request['context'];stage=request['stage'];n=request['cycle']
        if stage=='PLAN':
            value=self.s['plan_template'](self.f.record)
            value.update(kind='synthetic_method',question=('Does a naive join create one cross-session bar?' if n==1 else self.q2),
                novelty='Local artificial acceptance only; private scientific novelty is unverified.',
                method=('Use the fixed existing session-boundary comparison.' if n==1 else self.method2),
                expected_evidence='Existing fixed fixture counts.',stop_condition='Stop after the fixed fixture.',
                budget_minutes=5,max_tests=1,prior_tasks=[])
        elif stage=='CRITIQUE':
            value=self.s['critique_template'](ctx['record'])
            value['assessments']=self.f.assessments()
            if n==1:value['assessments']['novelty']['status']='uncertain'
            value['improvement']='State the artificial-only novelty boundary explicitly.'
        elif stage=='REVISION':
            value=self.s['revision_template'](ctx['record'],self.f.record,ctx['critique'])
            value['proposal']=dict(ctx['proposal'])
            value['proposal']['method']+=' No scientific novelty or generalization is claimed.'
            for key in value['responses']:value['responses'][key]='Limit this test to the existing artificial fixture.'
        elif stage=='REASSESS':
            value=self.s['reassess_template'](ctx['record'])
            value['assessments']=self.f.assessments('uncertain' if uncertain else 'supported')
            value['conclusion']='This is a simulated local review, not independent AI evidence.'
        elif stage=='ANALYSIS':
            value=self.s['pilot_analysis_template'](ctx['record'])
            value['interpretation']='The fixed result has one cross-boundary bar and one strict complete bar.'
            value['limitations']='Invented fixed fixture; no scientific proposal or independent reviewer qualification.'
            if n==1:value.update(decision='propose',next_question=self.q2,next_method=self.method2,
                next_expected_evidence='Existing fixed fixture counts.',next_stop_condition='Stop after the fixed fixture.',
                budget_minutes=5,max_tests=1)
        else:raise AssertionError(stage)
        return dict(cycle=n,stage=stage,request_sha256=request['request_sha256'],payload=value)

    def drive(self,uncertain=False):
        stages=[]
        for _ in range(30):
            out=self.run_tick()
            if out['state']=='NEED_DECISION':
                stages.append((out['request']['cycle'],out['request']['stage']))
                self.contexts[stages[-1]]=out['request']['context']
                self.assertEqual(self.run_tick(self.answer(out,uncertain))['state'],'SAVED')
            elif out['state'] in ('COMPLETE','STOPPED'):
                return out,stages
        self.fail('finite driver failed to stop')

    def test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute(self):
        out,stages=self.drive()
        self.assertEqual(out['completed_cycles'],2)
        self.assertEqual(out['reason'],'EVALUATOR_STOP')
        self.assertEqual(out['independent_review'],'UNVERIFIED')
        self.assertEqual(out['scientific_evaluation'],'NOT_PERFORMED')
        self.assertEqual(out['research_access'],'LOCKED')
        self.assertEqual(out['holdout'],'LOCKED')
        self.assertEqual(stages,[(1,'PLAN'),(1,'CRITIQUE'),(1,'REVISION'),(1,'REASSESS'),(1,'ANALYSIS'),
                                 (2,'PLAN'),(2,'CRITIQUE'),(2,'ANALYSIS')])
        self.assertEqual(self.computations,1)
        revised=json.loads((self.root/'synthetic_cycle_01/revision.local.json').read_text())['value']['response']['proposal']
        self.assertEqual(self.contexts[(1,'ANALYSIS')]['record']['public']['proposal_sha256'],
                         self.s['pilot_digest'](revised))
        before={p:p.read_bytes() for p in self.root.rglob('*.json')}
        self.s['pilot_compare']=lambda:(_ for _ in ()).throw(AssertionError('no repeated computation'))
        self.assertEqual(self.run_tick(),out)
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        self.now=700
        self.assertEqual(self.run_tick()['completed_cycles'],2)
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        self.now=101
        self.assertEqual(self.f.comments,[])
        with self.assertRaises(FileExistsError):
            cycles.create_session(self.root,'f'*32,100,600,self.f.record,approved=True)

    def test_failed_reassessment_stops_without_computation_or_second_revision(self):
        out,stages=self.drive(uncertain=True)
        self.assertEqual(out['state'],'STOPPED');self.assertEqual(out['completed_cycles'],0)
        self.assertEqual(self.computations,0)
        self.assertEqual(stages[-1],(1,'REASSESS'))

    def test_authority_response_identity_and_expiry_do_not_advance(self):
        out=self.run_tick();wrong=self.answer(out);wrong['cycle']=2
        with self.assertRaisesRegex(ValueError,'CYCLE_RESPONSE_IDENTITY'):self.run_tick(wrong)
        self.allow=False;self.assertEqual(self.run_tick()['state'],'STOPPED')
        self.allow=True;self.now=700;self.assertEqual(self.run_tick()['state'],'STOPPED')
        self.assertEqual(self.computations,0)
        self.now=101;cycles.revoke(self.root)
        self.assertEqual(self.run_tick()['state'],'STOPPED')

    def test_interrupted_fixed_computation_claim_is_not_repeated(self):
        for _ in range(12):
            out=self.run_tick()
            if out['state']=='NEED_DECISION':self.run_tick(self.answer(out))
            elif out.get('stage')=='FIXED_COMPUTATION':break
        (self.root/'synthetic_cycle_fixture.local.json').unlink()
        with self.assertRaisesRegex(ValueError,'CYCLE_COMPUTE_UNCERTAIN'):self.run_tick()
        self.assertEqual(self.computations,1)

    def test_local_adapter_reuses_saved_session_and_preserves_terminal_progress(self):
        from runner_local_cycle_adapter import controller_tick
        cancel=threading.Event()
        self.run_tick=lambda response=None:controller_tick(
            self.root,self.s,now=lambda:self.now,authorized=lambda _:self.allow,
            execution_lock=self.lock,cancel=cancel,response=response)
        out,stages=self.drive()
        self.assertEqual(out['completed_cycles'],2)
        self.assertEqual(self.computations,1)
        before={p:p.read_bytes() for p in self.root.rglob('*.json')}
        cancel.set()
        stopped=self.run_tick()
        self.assertEqual(stopped['state'],'STOPPED')
        self.assertEqual(stopped['completed_cycles'],2)
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        self.assertEqual(self.computations,1)
        self.assertEqual(self.f.comments,[])

    def test_local_adapter_missing_session_and_lost_authority_hide_context(self):
        from runner_local_cycle_adapter import controller_tick
        cancel=threading.Event()
        empty=self.root/'no_session'
        empty.mkdir()
        def tick(root,auth):
            return controller_tick(root,self.s,now=lambda:self.now,authorized=auth,
                                   execution_lock=self.lock,cancel=cancel)
        self.assertEqual(tick(empty,lambda _:True)['reason'],'SESSION_NOT_AUTHORIZED')
        self.assertEqual(list(empty.iterdir()),[])
        checks=iter((True,False))
        stopped=tick(self.root,lambda _:next(checks,False))
        self.assertEqual(stopped['state'],'STOPPED')
        self.assertNotIn('request',stopped)
        self.assertEqual(self.computations,0)
        cancel.set()
        stopped=tick(self.root,lambda _:True)
        self.assertEqual(stopped['state'],'STOPPED')
        self.assertNotIn('request',stopped)
        self.assertEqual(self.f.comments,[])


    def test_hlt_host_drives_existing_two_cycles_and_reopens(self):
        import hmac
        import hashlib
        from runner_hlt_host import LocalCycleHost
        import runner_hlt_journal as journal
        import runner_hlt_wire as wire
        pair='a'*32; sid=self.session['session_id']; key=b'x'*32
        journal.provision(self.root,pair,sid,40)
        cancel=threading.Event()
        def make_host():
            return LocalCycleHost(self.root,self.s,key=key,pairing_id=pair,
                session_id=sid,now=lambda:self.now,pairing_valid=lambda:True,
                execution_allowed=lambda _:self.allow,context_allowed=lambda _:True,
                execution_lock=self.lock,cancel=cancel,app_version='0.8.49')
        host=make_host()
        counter=0
        seq=1
        def call(op,body,number=None):
            nonlocal counter
            counter+=1
            req=dict(v=1,kind='request',pairing_id=pair,session_id=sid,
                     request_id=('%032x'%counter),issued=self.now,
                     op=op,seq=number,body=body)
            raw=wire.canonical(dict(req,mac=hmac.new(key,wire.canonical(req),hashlib.sha256).hexdigest()))
            out=wire.decode(host.rpc(raw))
            mac=out.pop('mac')
            self.assertEqual(mac,hmac.new(key,wire.canonical(out),hashlib.sha256).hexdigest())
            self.assertEqual(out['request_sha256'],wire.digest(req))
            return out['body']
        def run_tick(response=None):
            nonlocal seq
            out=call('tick',{'response':response},seq)
            seq+=1
            return out
        self.run_tick=run_tick
        self.assertEqual(call('status',{})['next_seq'],1)
        out,stages=self.drive()
        self.assertEqual(out['completed_cycles'],2)
        self.assertEqual(len(stages),8)
        self.assertEqual(self.computations,1)
        self.assertEqual(out['scientific_evaluation'],'NOT_PERFORMED')
        self.assertEqual(out['independent_review'],'UNVERIFIED')
        host=make_host()
        status=call('status',{})
        self.assertEqual(status['completed_cycles'],2)
        self.assertEqual(status['next_seq'],seq)
        last=status['last_receipt']
        self.assertEqual(call('receipt',last)['result'],out)
        self.now=700
        self.assertEqual(call('status',{})['completed_cycles'],2)
        self.assertEqual(call('receipt',last)['state'],'METADATA_ONLY')
        self.assertEqual(call('stop',{})['state'],'STOPPED')
        self.assertEqual(call('status',{})['completed_cycles'],2)
        self.assertEqual(self.computations,1)
        self.assertEqual(self.f.comments,[])

    def test_hlt_host_requires_existing_session_and_context_authority(self):
        from runner_hlt_host import LocalCycleHost
        import runner_hlt_journal as journal
        pair='a'*32; sid=self.session['session_id']
        cancel=threading.Event()
        def make_host(sid):
            return LocalCycleHost(self.root,self.s,key=b'x'*32,pairing_id=pair,
                session_id=sid,now=lambda:self.now,pairing_valid=lambda:True,
                execution_allowed=lambda _:True,context_allowed=lambda _:False,
                execution_lock=self.lock,cancel=cancel,app_version='0.8.49')
        with self.assertRaises(FileNotFoundError):
            make_host(sid)
        journal.provision(self.root,pair,sid,40)
        with self.assertRaisesRegex(ValueError,'HLT_SESSION_BINDING'):
            make_host('f'*32)
        host=make_host(sid)
        self.assertTrue(host._authorized())
        self.assertFalse(host._readable())
        self.assertEqual(self.computations,0)
        self.assertEqual(journal.status(self.root,pair,sid)['next_seq'],1)
