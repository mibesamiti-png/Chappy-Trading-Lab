"""Installed Lab worker retains immutable outcomes after authority expiry."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHIM = (
    "import runpy,sys,time; stamp=int(sys.argv.pop(1)); "
    "time.time=lambda:stamp; p=sys.argv.pop(1);sys.argv[0]=p;"
    "runpy.run_path(p,run_name='__main__')"
)


class InstalledOfflineTerminalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.appdata = self.root / "appdata"
        self.appdata.mkdir()
        self.dist = self.root / "payload"
        self.dist.mkdir()
        manifest = json.loads((ROOT / "operations/runner_release.json").read_bytes())
        self.assertEqual(manifest["scope"], "SYNTHETIC_ONLY")
        self.assertEqual(len(manifest["files"]), 6)
        for name, digest in manifest["files"].items():
            raw = subprocess.check_output(["git", "show", "HEAD:operations/runner_dist/" + name], cwd=ROOT)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
            (self.dist / name).write_bytes(raw)
        self.trial = self.appdata / "CTL_Runner_v2" / "offline_synthetic" / ("a" * 32)

    def call(self, now, action, *options, ok=True):
        args = [sys.executable, "-I", "-B", "-c", SHIM, str(now), str(self.dist / "START_GUI.pyw"),
                "--offline-lab-json", action, "--trial-id", "a" * 32, *options]
        r = subprocess.run(args, env=dict(os.environ, LOCALAPPDATA=str(self.appdata)),
                           cwd=self.root, capture_output=True, text=True, timeout=20)
        if not ok:
            self.assertEqual(r.returncode, 2, r.stdout)
            self.assertEqual(r.stderr.strip(), "OFFLINE_LAB_REFUSED")
            self.assertEqual(r.stdout, "")
            return None
        self.assertEqual(r.returncode, 0, r.stderr)
        result = json.loads(r.stdout)
        self.assertEqual(result["provider"], "NONE")
        self.assertEqual((result["research_access"], result["holdout"]), ("LOCKED", "LOCKED"))
        return result

    def bytes_on_disk(self):
        return {p.relative_to(self.trial): p.read_bytes()
                for p in self.trial.rglob("*") if p.is_file()}

    def test_reopen_completed_status_survives_expiry_clock_rollback_and_stop(self):
        self.call(100, "start", "--max-cycles", "1")
        terminal = self.call(101, "tick")
        self.assertEqual((terminal["state"], terminal["completed_cycles"], terminal["fixed_computations"]),
                         ("COMPLETE", 1, 1))
        before = self.bytes_on_disk()
        for stamp in (99, 1899, 1900, 9999):
            self.assertEqual(self.call(stamp, "status"), terminal)
            self.assertEqual(self.call(stamp, "tick"), terminal)
        self.assertEqual(self.call(9999, "revoke"), terminal)
        self.call(9999, "resume", ok=False)
        self.assertEqual(self.bytes_on_disk(), before)
        print("LAB_D7_HISTORY_STABLE PASS terminal evidence unchanged beyond authority expiry")

    def test_incomplete_trial_cannot_run_outside_original_clock_window(self):
        self.call(100, "start", "--max-cycles", "5")
        one = self.call(101, "tick")
        self.assertEqual((one["completed_cycles"], one["remaining_cycles"]), (1, 4))
        before = self.bytes_on_disk()
        for stamp in (99, 1900):
            stopped = self.call(stamp, "tick")
            self.assertEqual(stopped, dict(one, state="STOPPED"))
            self.call(stamp, "resume", ok=False)
        self.assertEqual(self.bytes_on_disk(), before)
        print("LAB_D7_CLOCK_BOUNDS PASS no renewed authority, new computation or writes")


if __name__ == "__main__":
    unittest.main()
