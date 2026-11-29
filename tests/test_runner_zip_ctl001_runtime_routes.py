"""Reuse exact-version diagnostic evidence; no new probe or external access."""
import ast
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

SOURCE=Path(__file__).resolve().parents[1]/'operations/runner_dist/START_GUI.pyw'
tree=ast.parse(SOURCE.read_text(encoding='utf-8'))
names={'ctl001_existing_routes','ctl001_route_text','diagnostic_read','resume_read'}
constants={'CTL001_ROUTE_FILE','DIAG_FILE','DIAG_LIMIT','DIAG_STEPS','DIAG_CODES'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names or
       isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in constants for t in n.targets)]
scope=dict(Path=Path,os=os,stat=stat,json=json,local_folder=Path,atomic=lambda p,b:p.write_bytes(b))
exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),scope)


class ExistingRouteTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.version='0.8.46'
        self.report=dict(schema=1,scope='LOCAL_DEBUG_ONLY',version=self.version,
            market_member_reads=0,research_access='LOCKED',
            steps=[dict(key=k,status='PASS',ms=0) for k,_ in scope['DIAG_STEPS']])
        self.target=self.root/'ctl_pyarrow_26_0_1'
        self.target.mkdir()
        (self.target/'ctl-owned.txt').write_bytes(b'CTL_PYARROW_26_0_1\n')
        self.exe=self.target/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
        self.exe.parent.mkdir()
        self.exe.write_bytes(b'artificial nonexecutable fixture')
    def save(self):
        (self.root/scope['DIAG_FILE']).write_text(json.dumps(self.report))
    def run_routes(self):
        return scope['ctl001_existing_routes'](self.root,self.version)
    def test_reuses_dedicated_route_not_base_python(self):
        self.save()
        before=(self.root/scope['DIAG_FILE']).read_bytes()
        r=self.run_routes()
        self.assertEqual(r['parquet_route'],'RECORDED_PASS')
        self.assertEqual(r['calendar_index_route'],'RECORDED_PASS')
        self.assertEqual(r['scientific_pipeline_route'],'RECORDED_PASS')
        self.assertEqual(r['original_work'],'UNVERIFIED')
        self.assertEqual(r['research_access'],'LOCKED')
        self.assertEqual(r['holdout'],'LOCKED')
        self.assertEqual(before,(self.root/scope['DIAG_FILE']).read_bytes())
        self.assertNotIn(str(self.root),scope['ctl001_route_text'](r))
    def test_stale_or_missing_evidence(self):
        for version in ('0.8.45',None):
            self.report['version']=version
            self.save()
            r=self.run_routes()
            self.assertEqual(r['parquet_route'],'UNVERIFIED')
        (self.root/scope['DIAG_FILE']).unlink()
        self.assertEqual(self.run_routes()['calendar_index_route'],'UNVERIFIED')
    def test_missing_owned_environment_downgrades_cached_pass(self):
        self.save()
        self.exe.unlink()
        r=self.run_routes()
        self.assertEqual(r['parquet_route'],'UNVERIFIED')
        self.assertEqual(r['scientific_pipeline_route'],'UNVERIFIED')
        self.assertEqual(r['calendar_index_route'],'RECORDED_PASS')
    def test_skips_and_failures_not_promoted(self):
        for row in self.report['steps']:
            if row['key']=='calendar_index':
                row['status']='SKIP_NOT_CONFIGURED'
            elif row['key']=='parquet':
                row['status']='FAIL_IO'
        self.save()
        r=self.run_routes()
        self.assertEqual(r['parquet_route'],'RECORDED_FAILURE')
        self.assertEqual(r['calendar_index_route'],'UNVERIFIED')
        self.assertEqual(r['scientific_pipeline_route'],'UNVERIFIED')
