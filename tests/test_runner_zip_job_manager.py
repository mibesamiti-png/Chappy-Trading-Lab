"""Queue/mode decisions only; no market reads or network."""
import ast
import unittest
from pathlib import Path
SOURCE=Path(__file__).resolve().parents[1]/'operations/runner_dist/START_GUI.pyw'
tree=ast.parse(SOURCE.read_text(encoding='utf-8'))
names={'control_queue_summary','job_snapshot','job_decision','job_decision_text'}
constants={'CONTROL_IDS','JOB_MODES','JOB_LABELS'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names or isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in constants for t in n.targets)]
scope={}
exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),scope)
def fixture():
    tasks=[dict(id='CTL-%03d'%i,priority=i,status='completed') for i in range(1,7)]
    tasks[0]['status']='blocked'
    tasks[4]['decision']='no_go_for_new_predictive_models_on_this_branch'
    tasks[5]['status']='approval_required'
    q=dict(schema_version=1,revision=2,holdout=dict(year=2026,status='locked'),tasks=tasks)
    lease=dict(schema_version=1,status='idle',owner=None,task_ids=[],expires_utc=None)
    return q,lease
class JobManagerTests(unittest.TestCase):
    def decision(self,mode,task=None,q=None,lease=None):
        a,b=fixture()
        return scope['job_decision'](scope['job_snapshot'](q or a,lease or b),mode,task)
    def test_current_queue_no_autonomous_job(self):
        d=self.decision('autonomous')
        self.assertEqual((d['task'],d['reason'],d['dispatch']),(None,'NO_AUTHORIZED_JOB','LOCKED'))
    def test_assisted_proposes_only_environment(self):
        d=self.decision('assisted')
        self.assertEqual((d['task'],d['proposal'],d['dispatch']),(None,'CTL-001','LOCKED'))
    def test_manual_completed_and_approval(self):
        for task,reason in [('CTL-001','BLOCKED'),('CTL-004','ALREADY_COMPLETE'),('CTL-006','OWNER_APPROVAL_REQUIRED')]:
            d=self.decision('manual',task)
            self.assertEqual((d['reason'],d['dispatch']),(reason,'LOCKED'))
    def test_remote_active_even_expired_stops_all_modes(self):
        q,lease=fixture()
        lease.update(status='active',owner='other',task_ids=['CTL-001'],expires_utc='2000-01-01T00:00:00Z')
        for mode in scope['JOB_MODES']:
            d=self.decision(mode,'CTL-001',q,lease)
            self.assertEqual((d['reason'],d['proposal'],d['dispatch']),('REMOTE_BUSY',None,'LOCKED'))
    def test_ready_is_not_dispatch_permission(self):
        q,lease=fixture()
        q['tasks'][0]['status']='ready'
        d=self.decision('autonomous',q=q,lease=lease)
        self.assertEqual((d['task'],d['reason'],d['dispatch']),('CTL-001','DISPATCH_REVIEW_REQUIRED','LOCKED'))
        q['tasks'][0]['depends_on']=['CTL-006']
        self.assertEqual(self.decision('autonomous',q=q,lease=lease)['reason'],'NO_AUTHORIZED_JOB')
    def test_changed_revision_or_holdout_refused(self):
        q,lease=fixture()
        q['revision']=3
        with self.assertRaises(ValueError):
            scope['job_snapshot'](q,lease)
        q['revision']=2
        q['holdout']['status']='unlocked'
        with self.assertRaises(ValueError):
            scope['job_snapshot'](q,lease)
