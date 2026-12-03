"""Subprocess acceptance of exact six candidate payloads, with disposable data."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]


class InstalledOfflineLabTests(unittest.TestCase):
    def test_update_shape_launch_pause_resume_and_revoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            candidate = base / "candidate"
            build = subprocess.run([
                sys.executable, "-B", str(REPO / "scripts/build_installed_offline_lab_candidate.py"),
                "--out", str(candidate)], text=True, capture_output=True)
            self.assertEqual(build.returncode, 0, build.stderr)
            print(build.stdout, end="")
            manifest = json.loads((candidate / "runner_release.json").read_bytes())
            payload = candidate / "runner_dist"
            self.assertEqual(set(manifest), {"schema", "version", "min_launcher", "files", "scope"})
            self.assertEqual((manifest["schema"], manifest["min_launcher"], manifest["scope"]),
                             (1, 1, "SYNTHETIC_ONLY"))
            self.assertEqual(set(manifest["files"]), {"START_GUI.pyw", "app_version.py", "api_bridge.py",
                                                     "desktop.py", "synthetic_mailbox.py", "vault.py"})
            self.assertEqual({p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                              for p in payload.iterdir()}, manifest["files"])
            self.assertEqual((payload / "app_version.py").read_bytes(),
                             ("VERSION = " + repr(manifest["version"]) + "\n").encode())
            for leaf in ("appdata", "unrelated-cwd"):
                (base / leaf).mkdir()
            env = dict(os.environ, LOCALAPPDATA=str(base / "appdata"))
            env.pop("PYTHONPATH", None)
            trial = "a" * 32

            def call(action, *options, token=trial, ok=True):
                run = subprocess.run([sys.executable, "-I", "-B", str(payload / "START_GUI.pyw"),
                                      "--offline-lab-json", action, "--trial-id", token, *options],
                                     cwd=base / "unrelated-cwd", env=env, capture_output=True, text=True,
                                     timeout=20)
                if not ok:
                    self.assertNotEqual(run.returncode, 0, run.stdout)
                    self.assertEqual(run.stderr.strip(), "OFFLINE_LAB_REFUSED")
                    self.assertFalse(run.stdout)
                    return None
                self.assertEqual(run.returncode, 0, run.stderr)
                data = json.loads(run.stdout)
                self.assertEqual(data["session_id"], token)
                self.assertEqual(data["provider"], "NONE")
                self.assertEqual(data["scope"], "LOCAL_CONFIGURABLE_SYNTHETIC_CYCLES_ONLY")
                self.assertEqual((data["research_access"], data["holdout"]), ("LOCKED", "LOCKED"))
                return data

            call("start", "--max-cycles", "6", ok=False)
            call("start", token="../../wrong/path", ok=False)
            started = call("start", "--max-cycles", "5")
            self.assertEqual((started["state"], started["max_cycles"], started["fixed_computations"]),
                             ("READY", 5, 0))
            first = call("tick")
            self.assertEqual((first["completed_cycles"], first["remaining_cycles"], first["fixed_computations"]),
                             (1, 4, 1))
            paused = call("pause")
            self.assertEqual((paused["state"], paused["evidence_sha256"]), ("PAUSED", first["evidence_sha256"]))
            self.assertEqual(call("tick"), paused)
            self.assertEqual(call("status"), paused)
            call("resume", "--max-cycles", "4", ok=False)
            resumed = call("resume")
            self.assertEqual(resumed["cycle_prefix_sha256"], first["cycle_prefix_sha256"])
            second = call("tick")
            self.assertEqual(second["cycle_prefix_sha256"][:1], first["cycle_prefix_sha256"])
            self.assertEqual(second["completed_cycles"], 2)
            self.assertEqual(second["fixed_computations"], 1)
            for n in (3, 4, 5):
                end = call("tick")
                self.assertEqual(end["completed_cycles"], n)
                self.assertEqual(end["fixed_computations"], 1)
            self.assertEqual((end["state"], end["remaining_cycles"]), ("COMPLETE", 0))
            self.assertEqual(call("tick"), end)
            self.assertEqual(call("status"), end)
            default = call("start", token="b" * 32)
            self.assertEqual(default["max_cycles"], 2)
            call("start", token="c" * 32, *("--max-cycles", "1"))
            self.assertEqual(call("tick", token="c" * 32)["state"], "COMPLETE")
            self.assertEqual(call("revoke", token="b" * 32)["state"], "STOPPED")
            self.assertEqual(call("tick", token="b" * 32)["state"], "STOPPED")
            call("resume", token="b" * 32, ok=False)
            appdata = base / "appdata"
            self.assertEqual({p.name for p in appdata.iterdir()}, {"CTL_Runner_v2"})
            self.assertEqual({p.name for p in (appdata / "CTL_Runner_v2").iterdir()}, {"offline_synthetic"})
            self.assertEqual({p.name for p in (appdata / "CTL_Runner_v2" / "offline_synthetic" / trial).iterdir()
                              if p.is_dir()}, {"synthetic_cycle_%02d" % i for i in range(1, 6)})
        print("LAB_INSTALLED_OFFLINE_CANDIDATE PASS exact six hashes; 1/default 2/5; per-process pause/reopen; saved prefixes; one fixed compute")


if __name__ == "__main__":
    unittest.main()
