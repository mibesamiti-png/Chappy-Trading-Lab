"""Bounded runtime qualification, no market files or package installation."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SOURCE=Path(__file__).resolve().parents[1]/'operations/runner_dist/START_GUI.pyw'
tree=ast.parse(SOURCE.read_text(encoding='utf-8'))
names={'ctl001_dependency_snapshot','ctl001_dependency_text','resume_read','parquet_command','parquet_env'}
constants={'CTL001_DEP_FILE','CTL001_DEP_KEYS','CTL001_DEP_WORKER','CTL001_DEP_CODES'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names or
       isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in constants for t in n.targets)]
scope=dict(Path=Path,os=os,sys=sys,subprocess=subprocess,json=json,local_folder=Path,
           atomic=lambda p,b:p.write_bytes(b))
exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),scope)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.real=scope['parquet_command']
        self.addCleanup(lambda:scope.update(parquet_command=self.real))
    def check(self):
        return scope['ctl001_dependency_snapshot'](self.root)
    def test_real_isolated_child(self):
        r=self.check()
        self.assertEqual(r['checks']['sqlite'],'PASS')
        self.assertEqual(set(r['checks']),set(scope['CTL001_DEP_KEYS']))
        self.assertTrue(all(v in scope['CTL001_DEP_CODES'][:5] for v in r['checks'].values()))
        self.assertEqual(r['work_environment'],'UNVERIFIED')
        self.assertEqual(r['research_access'],'LOCKED')
        self.assertEqual(r['holdout'],'LOCKED')
        self.assertEqual(r['market_member_reads'],0)
    def test_valid_fixed_codes_and_no_private_strings(self):
        checks=dict(zip(scope['CTL001_DEP_KEYS'],scope['CTL001_DEP_CODES'][:5]))
        scope['parquet_command']=lambda *a,**k:json.dumps(checks).encode()
        r=self.check()
        self.assertEqual(r['checks'],checks)
        self.assertNotIn(str(self.root),(self.root/scope['CTL001_DEP_FILE']).read_text())
    def test_reject_invalid_receipts(self):
        for raw in (b'not json',b'x'*4097,b'{}',json.dumps(dict.fromkeys(scope['CTL001_DEP_KEYS'],'secret path')).encode()):
            scope['parquet_command']=lambda *a,**k:raw
            self.assertEqual(set(self.check()['checks'].values()),{'FAIL_RECEIPT'})
    def test_timeout_and_io(self):
        for exc,expected in ((subprocess.TimeoutExpired('python',45),'FAIL_TIMEOUT'),(OSError('private path'),'FAIL_IO')):
            def fail(*a,**k):
                raise exc
            scope['parquet_command']=fail
            self.assertEqual(set(self.check()['checks'].values()),{expected})
