"""Regression: revocation must not stop unrelated legacy resident work."""
import ast
import threading
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

SOURCE=Path(__file__).resolve().parents[1]/'operations/runner_dist/START_GUI.pyw'

class AutoStopTests(unittest.TestCase):
    def test_revocation_only_targets_active_auto_worker(self):
        tree=ast.parse(SOURCE.read_text(encoding='utf-8'))
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='DataDesktop')
        method=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='toggle_remote_auto')
        for active in (False,True):
            with self.subTest(active=active), tempfile.TemporaryDirectory() as tmp:
                revoked=[]; logs=[]; states=[]
                scope=dict(Path=Path,time=time,auto_remote_read=lambda *a:{'schema':1},auto_remote_disable=lambda p:revoked.append(p))
                exec(compile(ast.Module(body=[method],type_ignores=[]),str(SOURCE),'exec'),scope)
                legacy=threading.Event()
                auto=threading.Event() if active else None
                owner=SimpleNamespace(closing=False,path=str(Path(tmp)/'jobs.sqlite3'),
                    cancel=legacy,remote_auto_cancel=auto,remote_auto_blocked=False,
                    auto_remote_btn=SimpleNamespace(configure=lambda **kw:states.append(kw)),log=logs.append)
                scope['toggle_remote_auto'](owner)
                self.assertTrue(owner.remote_auto_blocked)
                self.assertFalse(legacy.is_set())
                if active:self.assertTrue(auto.is_set())
                self.assertEqual(revoked,[Path(tmp)])
                self.assertEqual(states,[{'text':'自動待受 OFF'}])

if __name__=='__main__':
    unittest.main()
