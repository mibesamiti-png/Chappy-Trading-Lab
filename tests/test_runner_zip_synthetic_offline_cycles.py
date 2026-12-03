"""Exercise the actual local plan/review engine with synthetic typed decisions."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "operations"))
import runner_synthetic_cycles as legacy
import runner_synthetic_offline_cycles as offline
import test_runner_zip_plan_proposals as existing


class OfflineFixture:
    """Shared local-only test driver; root is caller-selected disposable storage."""

    def __init__(self, root=None, *, max_cycles=None, session_id=None, resume=False):
        if (type(resume) is not bool or
                (resume and (root is None or max_cycles is not None or session_id is not None))):
            raise ValueError("OFFLINE_FIXTURE_RESUME_OVERRIDE")
        self.root = None if root is None else Path(root).absolute()
        self.selection = max_cycles
        self.session_id = session_id
        self.resume = resume
        self.lock = threading.Lock()
        self.now = 101
        self.allowed = True
        self.computations = 0
        self.early_stop = False

    def __enter__(self):
        self.f = existing.PlanTests("test_no_proposal_stops")
        self.f.setUp()
        self.runtime = dict(existing.scope)
        if self.root is None:
            self.root = self.f.parent.resolve()
        original = self.runtime["pilot_compare"]

        def compare():
            self.computations += 1
            return original()

        self.runtime["pilot_compare"] = compare
        silent = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network forbidden"))
        self.runtime["job_fetch"] = silent
        try:
            if not self.resume:
                kwargs = {} if self.selection is None else {"max_cycles": self.selection}
                offline.create_session(self.root, self.session_id or "e" * 32,
                                       100, 600, self.f.record, approved=True, **kwargs)
            snapshot = self.status()
            self.session_id = snapshot["session_id"]
            self.max_cycles = snapshot["max_cycles"]
            return self
        except BaseException:
            self.f.doCleanups()
            raise

    def __exit__(self, *exc):
        self.f.doCleanups()

    def status(self):
        return offline.status(self.root, execution_lock=self.lock)

    def restore(self):
        return self.status()

    def revoke(self):
        offline.revoke(self.root, execution_lock=self.lock)

    def tick(self, response=None):
        return offline.tick(self.root, self.runtime, now=lambda: self.now,
                            authorized=lambda _: self.allowed, execution_lock=self.lock, response=response)

    @staticmethod
    def _question(n):
        return "What does the fixed session-boundary fixture show in offline round %d?" % n

    def answer(self, out):
        request = out["request"]
        ctx = request["context"]
        stage = request["stage"]
        n = request["cycle"]
        tool = self.runtime
        if stage == "PLAN":
            value = tool["plan_template"](self.f.record)
            value.update(kind="synthetic_method", question=self._question(n),
                         novelty="Local artificial fixture only.",
                         method="Review the existing fixed session-boundary comparison.",
                         expected_evidence="Existing fixed fixture counts.",
                         stop_condition="Stop after the fixed fixture.",
                         budget_minutes=5, max_tests=1, prior_tasks=[])
        elif stage == "CRITIQUE":
            value = tool["critique_template"](ctx["record"])
            value["assessments"] = self.f.assessments()
            value["improvement"] = "Preserve the artificial-only boundary."
        elif stage == "ANALYSIS":
            value = tool["pilot_analysis_template"](ctx["record"])
            value["interpretation"] = "Compare the previously saved invented session-boundary measurements."
            value["limitations"] = "Fixed fixture only; no independent review or market result."
            if not self.early_stop:
                value.update(decision="propose", next_question=self._question(n + 1),
                             next_method="Review the existing fixed session-boundary comparison.",
                             next_expected_evidence="Existing fixed fixture counts.",
                             next_stop_condition="Stop after the fixed fixture.",
                             budget_minutes=5, max_tests=1)
        else:
            raise AssertionError(stage)
        return dict(cycle=n, stage=stage, request_sha256=request["request_sha256"], payload=value)

    def drive(self, *, stop_after=None):
        for _ in range(64):
            result = self.tick()
            if result["state"] in ("STOPPED", "COMPLETE"):
                return result
            if result["state"] == "NEED_DECISION":
                result = self.tick(self.answer(result))
                if stop_after is not None and result["completed_cycles"] == stop_after:
                    return result
        raise AssertionError("finite offline driver did not stop")


class OfflineCycleLimitTests(unittest.TestCase):
    def test_selected_1_default_2_and_explicit_5_complete_with_one_compute(self):
        for choice, expected in ((1, 1), (None, 2), (5, 5)):
            with self.subTest(limit=choice), OfflineFixture(max_cycles=choice) as lab:
                self.assertEqual(lab.status()["max_cycles"], expected)
                result = lab.drive()
                self.assertEqual((result["state"], result["reason"]), ("COMPLETE", "FINITE_CYCLE_BUDGET"))
                self.assertEqual((result["completed_cycles"], result["remaining_cycles"]), (expected, 0))
                self.assertEqual(lab.computations, 1)
                self.assertEqual(lab.status()["research_access"], "LOCKED")
                self.assertEqual(lab.status()["holdout"], "LOCKED")
                self.assertFalse((lab.root / ("synthetic_cycle_%02d" % (expected + 1))).exists())
                self.assertEqual(lab.f.posts, 0)
        print("LAB_OFFLINE_CAPS PASS 1, default 2, and 5; one fixed computation each", flush=True)

    def test_reopen_partial_5_no_recompute_or_cap_override_and_stop_keeps_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            with OfflineFixture(root, max_cycles=5) as first:
                self.assertEqual(first.drive(stop_after=2)["completed_cycles"], 2)
                self.assertEqual(first.computations, 1)
                before = first.status()
                saved = {p: p.read_bytes() for p in root.rglob("*.json")}
                first.allowed = False
                held = first.tick()
                self.assertEqual((held["state"], held["completed_cycles"], held["remaining_cycles"]),
                                 ("STOPPED", 2, 3))
                self.assertNotIn("request", held)
                self.assertEqual({p: p.read_bytes() for p in saved}, saved)
                with self.assertRaises(FileExistsError):
                    offline.create_session(root, "f" * 32, 100, 600, first.f.record,
                                           approved=True, max_cycles=4)
            for value in (4, 5):
                with self.assertRaisesRegex(ValueError, "RESUME_OVERRIDE"):
                    OfflineFixture(root, max_cycles=value, resume=True)
            with OfflineFixture(root, resume=True) as restored:
                self.assertEqual(restored.restore(), before)
                self.assertEqual(restored.drive(stop_after=3)["remaining_cycles"], 2)
                self.assertEqual(restored.computations, 0)
                restored.revoke()
                stopped = restored.tick()
                self.assertEqual((stopped["state"], stopped["completed_cycles"], stopped["remaining_cycles"]),
                                 ("STOPPED", 3, 2))
            with OfflineFixture(root, resume=True) as stopped:
                self.assertEqual(stopped.status()["completed_cycles"], 3)
                self.assertEqual(stopped.tick()["state"], "STOPPED")
                self.assertEqual(stopped.computations, 0)
        print("LAB_OFFLINE_REOPEN PASS partial prefix, no recompute, no cap override, revoked count retained", flush=True)

    def test_invalid_unknown_and_unapproved_create_without_writes(self):
        with tempfile.TemporaryDirectory() as tmp, OfflineFixture() as lab:
            root = Path(tmp).resolve()
            args = (root, "a" * 32, 100, 600, lab.f.record)
            for invalid in (True, False, 0, -1, 6, 2.0, "3", None):
                with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "OFFLINE_CYCLE_LIMIT"):
                    offline.create_session(*args, approved=True, max_cycles=invalid)
            with self.assertRaisesRegex(ValueError, "CYCLE_APPROVAL"):
                offline.create_session(*args, max_cycles=5)
            with self.assertRaises(TypeError):
                offline.create_session(*args, approved=True, max_cycles=3, options={})
            self.assertEqual(list(root.iterdir()), [])
            with self.assertRaises(TypeError):
                legacy.create_session(*args, approved=True, max_cycles=5)
            self.assertEqual(list(root.iterdir()), [])

    def test_untrusted_responses_cannot_add_options_or_extend_the_cap(self):
        with OfflineFixture(max_cycles=1) as lab:
            request = lab.tick()
            decision = lab.answer(request)
            before = lab.status()
            for invalid in (dict(decision, cycle=True), dict(decision, cycle=2),
                            dict(decision, max_cycles=5)):
                with self.assertRaisesRegex(ValueError, "OFFLINE_CYCLE_RESPONSE"):
                    lab.tick(invalid)
            self.assertEqual(lab.status(), before)
            completed = lab.drive()
            self.assertEqual(completed["completed_cycles"], 1)
            with self.assertRaisesRegex(ValueError, "OFFLINE_CYCLE_BUDGET_EXHAUSTED"):
                lab.tick(dict(decision, cycle=2))
            self.assertEqual(lab.status()["remaining_cycles"], 0)
            self.assertEqual(lab.computations, 1)
        print("LAB_OFFLINE_NO_LATE_EXPANSION PASS invalid options and past-cap responses refused", flush=True)

    def test_changed_persisted_cap_or_analysis_and_out_of_bound_cycle_refused(self):
        with OfflineFixture(max_cycles=5) as lab:
            lab.drive(stop_after=1)
            session = lab.root / offline.SESSION
            original = session.read_bytes()
            modified = json.loads(original)
            modified["max_cycles"] = 4
            session.write_text(json.dumps(modified), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "BINDING_CHANGED"):
                lab.restore()
            session.write_bytes(original)
            over = lab.root / "synthetic_cycle_06"
            over.mkdir()
            with self.assertRaisesRegex(ValueError, "OVERRUN"):
                lab.restore()
            over.rmdir()
            record = lab.root / "synthetic_cycle_01" / "analysis.local.json"
            modified = json.loads(record.read_bytes())
            modified["analysis_binding"] = "0" * 64
            record.write_text(json.dumps(modified), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "ANALYSIS_CHANGED"):
                lab.restore()


if __name__ == "__main__":
    unittest.main()
