import json
import hashlib
import contextlib
import io
import pathlib
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parents[1] / part) for part in ("scripts","operations")]
import runner_migration_preflight as p
from run_guard import RunGuard, Busy, LostLease


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        db = self.root / "fixture.sqlite"
        g = RunGuard(db)
        g.acquire("fixture")
        for task in sorted(p.TASKS):
            g.finish_task("fixture", task, "synthetic-v1")
        g.checkpoint("fixture", {"stage":"synthetic"})
        g.release("fixture")
        self.registry = {"private_catalog":"DO_NOT_OPEN","shared_guard":"DO_NOT_OPEN","readme":"fixture"}
        self.catalog = {"holdout":"sealed; fixture", "active_automation":False,
                        "artifacts":{"fake":{"path":"DO_NOT_OPEN","sha256":"a"*64,"size":1}}}
        self.raw = db.read_bytes()
        self.path = self.root / "backup.zip"

    def make(self, extras=()):
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr(p.REGISTRY, json.dumps(self.registry))
            z.writestr(p.CATALOG, json.dumps(self.catalog))
            z.writestr(p.GUARD, self.raw)
            for name, value in extras:
                z.writestr(name, value)

    def test_valid_archive_is_read_only_and_not_authority(self):
        self.make([("../not-extracted", b"fixture")])
        before = self.path.read_bytes()
        result = p.inspect_backup(self.path)
        self.assertEqual(result["completion_total"], 4)
        self.assertEqual(result["artifact_references"], 1)
        self.assertEqual(result["execution"], "LOCKED")
        self.assertEqual(result["live_identity"], "UNVERIFIED")
        self.assertEqual(result["artifact_contents"], "UNVERIFIED")
        self.assertEqual(result["migration"], "NOT_PERFORMED")
        self.assertNotIn("DO_NOT_OPEN", json.dumps(result))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(sorted(x.name for x in self.root.iterdir()), ["backup.zip", "fixture.sqlite"])

    def comparison_pair(self):
        self.make()
        first = self.path
        self.path = self.root / "candidate.zip"
        return first

    def mutate_db(self, sql):
        c = sqlite3.connect(":memory:")
        try:
            c.deserialize(self.raw)
            c.execute(sql)
            c.commit()
            self.raw = c.serialize()
        finally:
            c.close()

    def test_identical_snapshots_do_not_prove_freshness_or_authority(self):
        first = self.comparison_pair()
        self.make()
        before = (first.read_bytes(), self.path.read_bytes())
        result = p.compare_backups(first, self.path)
        self.assertEqual(result["status"], "SNAPSHOT_METADATA_MATCH")
        self.assertEqual(set(result["checks"].values()), {"MATCH"})
        for key in ("freshness","live_identity","artifact_contents","old_writer_retirement"):
            self.assertEqual(result[key], "UNVERIFIED")
        self.assertEqual(result["execution"], "LOCKED")
        self.assertEqual(result["migration"], "NOT_PERFORMED")
        self.assertNotIn("DO_NOT_OPEN", json.dumps(result))
        self.assertEqual((first.read_bytes(), self.path.read_bytes()), before)

    def test_same_count_different_completion_refused(self):
        first = self.comparison_pair()
        self.mutate_db("UPDATE completed SET revision='other' WHERE task='CTL-002'")
        self.make()
        result = p.compare_backups(first, self.path)
        self.assertEqual(result["backup_completion_total"], result["candidate_completion_total"])
        self.assertEqual(result["status"], "SNAPSHOT_DIVERGENCE")
        self.assertEqual(result["checks"]["completions"], "DIFFERENT")

    def test_changed_checkpoint_detected(self):
        first = self.comparison_pair()
        self.mutate_db("UPDATE guard SET checkpoint='{}'")
        self.make()
        result = p.compare_backups(first, self.path)
        self.assertEqual(result["status"], "SNAPSHOT_DIVERGENCE")
        self.assertEqual(result["checks"]["guard"], "DIFFERENT")

    def test_changed_registry_and_catalog_detected(self):
        first = self.comparison_pair()
        self.registry["shared_guard"] = "DIFFERENT_PRIVATE_REFERENCE"
        self.catalog["artifacts"]["fake"]["sha256"] = "b"*64
        self.make()
        result = p.compare_backups(first, self.path)
        self.assertEqual(result["status"], "SNAPSHOT_DIVERGENCE")
        self.assertEqual(result["checks"]["registry"], "DIFFERENT")
        self.assertEqual(result["checks"]["catalog"], "DIFFERENT")
        self.assertNotIn("DIFFERENT_PRIVATE_REFERENCE", json.dumps(result))

    def test_metadata_numeric_types_are_not_equal(self):
        first = self.comparison_pair()
        self.catalog["extra"] = 1
        self.make()
        second = self.path
        self.path = self.root / "third.zip"
        self.catalog["extra"] = True
        self.make()
        result = p.compare_backups(second, self.path)
        self.assertEqual(result["checks"]["catalog"], "DIFFERENT")

    def test_invalid_second_snapshot_fails_closed(self):
        first = self.comparison_pair()
        self.make([(p.GUARD+"-wal", b"fixture")])
        with self.assertRaisesRegex(p.PreflightBlocked, "DATABASE_SIDECAR_PRESENT"):
            p.compare_backups(first, self.path)

    def origin_files(self):
        registry = self.root / "registry.json"
        catalog = self.root / "catalog.json"
        guard = self.root / "origin.sqlite"
        registry.write_text(json.dumps(self.registry), encoding="utf-8")
        catalog.write_text(json.dumps(self.catalog), encoding="utf-8")
        guard.write_bytes(self.raw)
        return dict(registry_path=registry, catalog_path=catalog, guard_path=guard)

    def test_origin_comparison_read_only(self):
        self.make()
        paths = self.origin_files()
        before = {p:p.read_bytes() for p in paths.values()}
        result = p.compare_origin_files(self.path, **paths)
        self.assertEqual(result["status"], "ORIGIN_METADATA_MATCH")
        self.assertEqual(result["origin_observation"], "TWO_READS_MATCH")
        for key in ("atomic_snapshot","live_identity","freshness","old_writer_retirement"):
            self.assertEqual(result[key], "UNVERIFIED")
        self.assertEqual(result["execution"], "LOCKED")
        self.assertEqual({p:p.read_bytes() for p in paths.values()}, before)
        self.assertEqual(len(list(self.root.iterdir())), 5)
        self.assertNotIn("DO_NOT_OPEN", json.dumps(result))

    def test_origin_divergent_completion(self):
        self.make()
        self.mutate_db("UPDATE completed SET revision='different' WHERE task='CTL-002'")
        paths = self.origin_files()
        result = p.compare_origin_files(self.path, **paths)
        self.assertEqual(result["status"], "ORIGIN_METADATA_DIVERGENCE")
        self.assertEqual(result["checks"]["completions"], "DIFFERENT")
        self.assertEqual(result["execution"], "LOCKED")

    def test_origin_sidecar_rejected_without_opening_database(self):
        self.make()
        paths = self.origin_files()
        pathlib.Path(str(paths["guard_path"])+"-wal").write_bytes(b"fixture")
        with patch.object(p, "_read_origin_file", side_effect=AssertionError("unexpected read")):
            with self.assertRaisesRegex(p.PreflightBlocked, "ORIGIN_DATABASE_SIDECAR_PRESENT"):
                p.compare_origin_files(self.path, **paths)

    def test_origin_change_between_reads_rejected(self):
        self.make()
        paths = self.origin_files()
        original = p._read_origin_file
        calls = []
        def change(path, limit):
            calls.append(path)
            if len(calls) == 4:
                paths["registry_path"].write_text("{}", encoding="utf-8")
            return original(path, limit)
        with patch.object(p, "_read_origin_file", side_effect=change):
            with self.assertRaisesRegex(p.PreflightBlocked, "ORIGIN_CHANGED"):
                p.compare_origin_files(self.path, **paths)

    @unittest.skipUnless(sys.platform == "win32", "native Windows file identity")
    def test_native_windows_identity_change_rejected(self):
        self.make()
        paths = self.origin_files()
        original = p._windows_open_identity
        calls = []
        def different(fd):
            result = original(fd)
            calls.append(result)
            return (result[0], b"X" * 16) if len(calls) == 2 else result
        with patch.object(p, "_windows_open_identity", side_effect=different):
            with self.assertRaisesRegex(p.PreflightBlocked, "ORIGIN_CHANGED"):
                p.compare_origin_files(self.path, **paths)

    def test_origin_missing_path_is_not_created(self):
        self.make()
        paths = self.origin_files()
        paths["guard_path"].unlink()
        with self.assertRaisesRegex(p.PreflightBlocked, "ORIGIN_UNREADABLE_OR_INVALID"):
            p.compare_origin_files(self.path, **paths)
        self.assertFalse(paths["guard_path"].exists())

    def test_stage_requires_separate_approval(self):
        self.make()
        paths = self.origin_files()
        dest = self.root / "pending.ctl-stage"
        with self.assertRaisesRegex(p.PreflightBlocked, "STAGING_APPROVAL_REQUIRED"):
            p.stage_metadata(self.path, dest, **paths)
        self.assertFalse(dest.exists())

    def test_stage_preserves_exact_source_bytes_but_has_no_authority(self):
        self.make()
        paths = self.origin_files()
        dest = self.root / "pending.ctl-stage"
        before = {path:path.read_bytes() for path in paths.values()}
        result = p.stage_metadata(self.path, dest, approved=True, **paths)
        self.assertEqual(result["status"], "INERT_METADATA_STAGED")
        self.assertEqual(result["stage_readback"], "MATCH")
        self.assertEqual(result["authority"], "NONE")
        self.assertEqual(result["execution"], "LOCKED")
        self.assertEqual(result["migration"], "NOT_PERFORMED")
        with zipfile.ZipFile(dest) as archive:
            for name, key in ((p.REGISTRY,"registry_path"), (p.CATALOG,"catalog_path"),
                              (p.GUARD,"guard_path")):
                self.assertEqual(archive.read(name), before[paths[key]])
            self.assertEqual(json.loads(archive.read(p.STAGE_MARKER)), p.STAGE_STATE)
        self.assertEqual({path:path.read_bytes() for path in paths.values()}, before)
        self.assertEqual(p.compare_backups(self.path, dest)["status"], "SNAPSHOT_METADATA_MATCH")
        self.assertFalse(dest.read_bytes().startswith(b"SQLite format 3"))
        self.assertNotIn("DO_NOT_OPEN", json.dumps(result))

    def test_stage_refuses_divergent_metadata(self):
        self.make()
        self.mutate_db("UPDATE completed SET revision='other' WHERE task='CTL-002'")
        paths = self.origin_files()
        dest = self.root / "pending.ctl-stage"
        with self.assertRaisesRegex(p.PreflightBlocked, "ORIGIN_DIVERGENCE"):
            p.stage_metadata(self.path, dest, approved=True, **paths)
        self.assertFalse(dest.exists())

    def test_stage_never_overwrites(self):
        self.make()
        paths = self.origin_files()
        dest = self.root / "pending.ctl-stage"
        dest.write_bytes(b"prior interrupted or existing stage")
        with self.assertRaisesRegex(p.PreflightBlocked, "STAGE_ALREADY_EXISTS"):
            p.stage_metadata(self.path, dest, approved=True, **paths)
        self.assertEqual(dest.read_bytes(), b"prior interrupted or existing stage")

    def test_stage_refuses_live_sqlite_destination(self):
        self.make()
        paths = self.origin_files()
        dest = self.root / "live.sqlite"
        with self.assertRaisesRegex(p.PreflightBlocked, "INVALID_STAGE_DESTINATION"):
            p.stage_metadata(self.path, dest, approved=True, **paths)
        self.assertFalse(dest.exists())

    def test_stage_readback_failure_never_reports_success(self):
        self.make()
        paths = self.origin_files()
        dest = self.root / "pending.ctl-stage"
        original = p._read_origin_file
        def fail(path, limit):
            if path == dest:
                raise OSError("fixture readback failure")
            return original(path, limit)
        with patch.object(p, "_read_origin_file", side_effect=fail):
            with self.assertRaisesRegex(p.PreflightBlocked, "STAGING_UNAVAILABLE_OR_INCOMPLETE"):
                p.stage_metadata(self.path, dest, approved=True, **paths)
        self.assertTrue(dest.exists())  # Inert stage retained for explicit reconciliation.
        with self.assertRaisesRegex(p.PreflightBlocked, "STAGE_ALREADY_EXISTS"):
            p.stage_metadata(self.path, dest, approved=True, **paths)

    def retirement_fixture(self):
        self.make()
        paths = self.origin_files()
        dest = self.root / "pending.ctl-stage"
        p.stage_metadata(self.path, dest, approved=True, **paths)
        return dest, paths["guard_path"], "ctl-retired-" + "a"*32

    def mark_fixture_retired(self, guard, owner):
        # Artificial fixture only. No actual retirement writer is implemented.
        with contextlib.closing(sqlite3.connect(guard)) as c, c:
            c.execute("UPDATE guard SET owner=?,status='active',deadline=? WHERE id=1",
                      (owner, p.RETIREMENT_DEADLINE))

    def test_retirement_fence_legacy_compatibility_and_history(self):
        dest, guard, owner = self.retirement_fixture()
        self.mark_fixture_retired(guard, owner)
        before = guard.read_bytes()
        result = p.inspect_retirement_candidate(dest, guard_path=guard, retirement_owner=owner)
        self.assertEqual(result["status"], "RETIREMENT_FENCE_OBSERVED")
        self.assertEqual(result["checkpoint"], "MATCH")
        self.assertEqual(result["completions"], "MATCH")
        self.assertEqual(result["old_writer_retirement"], "UNVERIFIED")
        self.assertEqual(result["authority"], "NONE")
        self.assertEqual(result["execution"], "LOCKED")
        self.assertEqual(guard.read_bytes(), before)
        legacy = RunGuard(guard)
        with self.assertRaises(Busy):
            legacy.acquire("old-writer")
        with self.assertRaises(LostLease):
            legacy.live(owner)
        with self.assertRaises(LostLease):
            legacy.release("old-writer")
        self.assertEqual(legacy.inspect()["status"], "active")

    def test_retirement_released_or_foreign_guard_refused(self):
        dest, guard, owner = self.retirement_fixture()
        with self.assertRaisesRegex(p.PreflightBlocked, "RETIREMENT_FENCE_MISMATCH"):
            p.inspect_retirement_candidate(dest, guard_path=guard, retirement_owner=owner)
        self.mark_fixture_retired(guard, "ctl-retired-"+"b"*32)
        with self.assertRaisesRegex(p.PreflightBlocked, "RETIREMENT_FENCE_MISMATCH"):
            p.inspect_retirement_candidate(dest, guard_path=guard, retirement_owner=owner)

    def test_retired_guard_changed_history_refused(self):
        dest, guard, owner = self.retirement_fixture()
        self.mark_fixture_retired(guard, owner)
        with contextlib.closing(sqlite3.connect(guard)) as c, c:
            c.execute("UPDATE guard SET checkpoint='{}'")
        with self.assertRaisesRegex(p.PreflightBlocked, "RETIRED_HISTORY_CHANGED"):
            p.inspect_retirement_candidate(dest, guard_path=guard, retirement_owner=owner)

    def test_retired_guard_same_count_changed_revision_refused(self):
        dest, guard, owner = self.retirement_fixture()
        self.mark_fixture_retired(guard, owner)
        with contextlib.closing(sqlite3.connect(guard)) as c, c:
            c.execute("UPDATE completed SET revision='other' WHERE task='CTL-002'")
        with self.assertRaisesRegex(p.PreflightBlocked, "RETIRED_HISTORY_CHANGED"):
            p.inspect_retirement_candidate(dest, guard_path=guard, retirement_owner=owner)

    def test_retirement_fence_is_not_irreversible(self):
        dest, guard, owner = self.retirement_fixture()
        self.mark_fixture_retired(guard, owner)
        # The legacy implementation permits its exact owner to release;
        # do not mistake this cooperative marker for server-enforced fencing.
        RunGuard(guard).release(owner)
        with self.assertRaisesRegex(p.PreflightBlocked, "RETIREMENT_FENCE_MISMATCH"):
            p.inspect_retirement_candidate(dest, guard_path=guard, retirement_owner=owner)

    def output_pair(self):
        data = {"fixture.json":b"synthetic metadata", "fixture.sqlite":b"opaque fixture"}
        self.catalog["artifacts"] = {
            name:{"path":"C:/synthetic/outputs/"+name,"size":len(raw),
                  "sha256":hashlib.sha256(raw).hexdigest()}
            for name,raw in data.items()}
        self.make()
        outputs = self.root / "outputs.zip"
        with zipfile.ZipFile(outputs,"w") as z:
            for name,raw in data.items():
                z.writestr(p.OUTPUT_ROOT+name,raw)
            z.writestr("outputs/extra.txt",b"not registered")
        return outputs, data

    def test_output_pair_only_reads_explicit_scope(self):
        outputs,data = self.output_pair()
        original = p._stream_output
        seen = []
        def capture(z,item,expected,sink=None):
            seen.append(item.filename)
            return original(z,item,expected,sink)
        with patch.object(p,"_stream_output",side_effect=capture):
            result = p.inspect_output_backup(self.path,outputs,
                                             approved_artifacts=["fixture.json"])
        self.assertEqual(seen,["outputs/fixture.json"])
        self.assertEqual((result["size_matches"],result["hash_matches"],
                          result["hash_pending"],result["extra_members"]),(2,1,1,1))
        self.assertEqual(result["execution"],"LOCKED")

    def test_output_pair_rejects_duplicate_and_bad_digest(self):
        outputs,data = self.output_pair()
        with zipfile.ZipFile(outputs,"w") as z:
            for name,raw in data.items():
                z.writestr(p.OUTPUT_ROOT+name,raw)
            z.writestr("outputs/FIXTURE.JSON",data["fixture.json"])
        with self.assertRaisesRegex(p.PreflightBlocked,"OUTPUT_MISSING_OR_AMBIGUOUS"):
            p.inspect_output_backup(self.path,outputs)
        with zipfile.ZipFile(outputs,"w") as z:
            for name,raw in data.items():
                z.writestr(p.OUTPUT_ROOT+name,b"x"*len(raw))
        with self.assertRaisesRegex(p.PreflightBlocked,"OUTPUT_DIGEST_MISMATCH"):
            p.inspect_output_backup(self.path,outputs,approved_artifacts=["fixture.json"])

    def test_bundle_requires_approval_and_all_content_scope(self):
        outputs,data = self.output_pair()
        dest = self.root / "prepared.ctl-bundle"
        with self.assertRaisesRegex(p.PreflightBlocked,"STAGING_APPROVAL_REQUIRED"):
            p.stage_backup_pair(self.path,outputs,dest,approved_artifacts=list(data))
        with self.assertRaisesRegex(p.PreflightBlocked,"FULL_ARTIFACT_SCOPE_REQUIRED"):
            p.stage_backup_pair(self.path,outputs,dest,approved=True,
                                approved_artifacts=["fixture.json"])
        self.assertFalse(dest.exists())

    def test_bundle_preserves_registered_bytes_without_activation(self):
        outputs,data = self.output_pair()
        dest = self.root / "prepared.ctl-bundle"
        before = (self.path.read_bytes(),outputs.read_bytes())
        result = p.stage_backup_pair(self.path,outputs,dest,approved=True,
                                     approved_artifacts=list(data))
        self.assertEqual(result["status"],"INERT_BACKUP_BUNDLE_STAGED")
        self.assertEqual(result["hash_matches"],2)
        self.assertEqual(result["authority"],"NONE")
        self.assertEqual(result["execution"],"LOCKED")
        self.assertEqual((self.path.read_bytes(),outputs.read_bytes()),before)
        with zipfile.ZipFile(dest) as z:
            self.assertNotIn("outputs/extra.txt",z.namelist())
            for name,raw in data.items():
                self.assertEqual(z.read(p.OUTPUT_ROOT+name),raw)
            self.assertEqual(z.read(p.GUARD),self.raw)
        with self.assertRaisesRegex(p.PreflightBlocked,"STAGE_ALREADY_EXISTS"):
            p.stage_backup_pair(self.path,outputs,dest,approved=True,
                                approved_artifacts=list(data))

    def test_reopen_bundle_requires_original_and_explicit_scope(self):
        outputs, data = self.output_pair()
        dest = self.root / "prepared.ctl-bundle"
        p.stage_backup_pair(self.path, outputs, dest, approved=True,
                            approved_artifacts=list(data))
        before = dest.read_bytes()
        with self.assertRaisesRegex(p.PreflightBlocked, "FULL_ARTIFACT_SCOPE_REQUIRED"):
            p.inspect_staged_bundle(self.path, dest)
        args = ["--work", str(self.path), "--reopen", str(dest), "--verify-registered"]
        result = io.StringIO()
        with contextlib.redirect_stdout(result):
            self.assertEqual(p.local_import_main(args), 0)
        report = json.loads(result.getvalue())
        self.assertEqual(report["status"], "INERT_BACKUP_BUNDLE_REOPENED")
        self.assertEqual(report["hash_matches"], 2)
        self.assertEqual(report["authority"], "NONE")
        self.assertEqual(report["freshness"], "UNVERIFIED")
        self.assertEqual(report["execution"], "LOCKED")
        self.assertEqual(dest.read_bytes(), before)
        self.mutate_db("UPDATE completed SET revision='other' WHERE task='CTL-002'")
        self.make()
        with self.assertRaisesRegex(p.PreflightBlocked, "STAGE_CONTENT_CHANGED"):
            p.inspect_staged_bundle(self.path, dest, approved_artifacts=list(data))

    def test_reopen_bundle_refuses_tampered_output_or_extra_member(self):
        outputs, data = self.output_pair()
        dest = self.root / "prepared.ctl-bundle"
        p.stage_backup_pair(self.path, outputs, dest, approved=True,
                            approved_artifacts=list(data))
        with zipfile.ZipFile(dest) as z:
            entries = {name:z.read(name) for name in z.namelist()}
        for changed, reason in (
                ({**entries, p.OUTPUT_ROOT+"fixture.json":b"x"*len(data["fixture.json"])},
                 "OUTPUT_DIGEST_MISMATCH"),
                ({**entries, "extra.txt":b"fixture"}, "STAGE_CONTENT_CHANGED")):
            with zipfile.ZipFile(dest, "w") as z:
                for name, raw in changed.items():
                    z.writestr(name, raw)
            with self.assertRaisesRegex(p.PreflightBlocked, reason):
                p.inspect_staged_bundle(self.path, dest, approved_artifacts=list(data))

    def test_hlt_terminal_bridge_exact_receipt_and_separate_consent(self):
        import runner_research_store as store
        import runner_hlt_host as h
        import runner_hlt_journal as j
        import runner_synthetic_cycles as cycles
        import threading
        outputs,data=self.output_pair()
        dest=self.root/"research_store.sqlite"
        baseline=store.import_pair(self.path,outputs,dest,approved=True,approved_artifacts=list(data))
        root=self.root/"hlt";root.mkdir()
        sid="a"*32;pair="b"*32
        cycles.create_session(root,sid,100,100,dict(scope="PROPOSAL_ONLY",research_access="LOCKED",holdout="LOCKED"),approved=True)
        j.provision(root,pair,sid,4)
        host=h.LocalCycleHost(root,{},key=b"x"*32,pairing_id=pair,session_id=sid,now=lambda:101,
            pairing_valid=lambda:True,execution_allowed=lambda s:True,context_allowed=lambda s:True,
            execution_lock=threading.Lock(),cancel=threading.Event(),app_version="fixture")
        terminal=dict(state="COMPLETE",completed_cycles=2,reason="FINITE_CYCLE_BUDGET",
            scope="LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY",computation="SHARED_FIXED_FIXTURE_ONLY",
            scientific_evaluation="NOT_PERFORMED",independent_review="UNVERIFIED",
            research_access="LOCKED",holdout="LOCKED")
        h._read(root/cycles.SESSION)
        (root/"synthetic_cycle_terminal.local.json").write_text(json.dumps(terminal),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"LAB_TERMINAL_RECEIPT"):
            host.persist_lab_terminal(dest,storage_allowed=lambda:True)
        req=dict(op="tick",seq=1,request_id="c"*32,pairing_id=pair,session_id=sid)
        j.claim(root,req,now=101,authorized=lambda:True)
        with self.assertRaisesRegex(ValueError,"LAB_TERMINAL_RECEIPT"):
            host.persist_lab_terminal(dest,storage_allowed=lambda:True)
        j.save_receipt(root,req,terminal)
        with self.assertRaisesRegex(ValueError,"LAB_TERMINAL_AUTHORITY_OR_BUSY"):
            host.persist_lab_terminal(dest,storage_allowed=lambda:False)
        self.assertEqual(host.persist_lab_terminal(dest,storage_allowed=lambda:True)["receipt"],"SAVED")
        self.assertEqual(host.persist_lab_terminal(dest,storage_allowed=lambda:True)["receipt"],"REPLAY")
        self.assertEqual(store.inspect_store(dest,verify_artifacts=True),baseline)
        with contextlib.closing(sqlite3.connect(dest)) as db:
            self.assertEqual(json.loads(db.execute("SELECT raw FROM lab_terminals").fetchone()[0]),terminal)
        (root/"synthetic_cycle_terminal.local.json").write_text(json.dumps(dict(terminal,completed_cycles=1)),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"LAB_TERMINAL_RECEIPT"):
            host.persist_lab_terminal(dest,storage_allowed=lambda:True)

    def test_lab_progress_transaction_replay_and_restart(self):
        import runner_research_store as store
        outputs,data=self.output_pair()
        dest=self.root/"research_store.sqlite"
        original=store.import_pair(self.path,outputs,dest,approved=True,approved_artifacts=list(data))
        def event(n,kind,step,**changes):
            return dict(operation_id="%032x"%n,expected_seq=n-1,job_id="a"*32,kind=kind,
                        step=step,total=2,result_digest="b"*64 if kind=="RESULT" else None,**changes)
        e1=event(1,"START",0)
        e2=event(2,"CHECKPOINT",1)
        e3=event(3,"RESULT",2)
        allow=lambda:True
        with self.assertRaisesRegex(p.PreflightBlocked,"LAB_ACCESS_DENIED"):
            store.save_progress(dest,e1,authorized=lambda:False)
        self.assertEqual(store.progress_status(dest,authorized=allow)["saved_events"],0)
        self.assertEqual(store.save_progress(dest,e1,authorized=allow)["receipt"],"SAVED")
        self.assertEqual(store.save_progress(dest,e1,authorized=allow)["receipt"],"REPLAY")
        with self.assertRaisesRegex(p.PreflightBlocked,"LAB_OPERATION_REBIND"):
            store.save_progress(dest,dict(e1,total=3),authorized=allow)
        with self.assertRaisesRegex(p.PreflightBlocked,"LAB_EVENT_STALE"):
            store.save_progress(dest,e3,authorized=allow)
        checks=iter((True,True,False))
        with self.assertRaisesRegex(p.PreflightBlocked,"LAB_ACCESS_DENIED"):
            store.save_progress(dest,e2,authorized=lambda:next(checks))
        self.assertEqual(store.progress_status(dest,authorized=allow)["saved_events"],1)
        store.save_progress(dest,e2,authorized=allow)
        result=store.save_progress(dest,e3,authorized=allow)
        self.assertEqual((result["completed_jobs"],result["saved_events"]),(1,3))
        self.assertEqual(store.inspect_store(dest,verify_artifacts=True),original)
        import subprocess
        script="import sys,json;sys.path.insert(0,sys.argv[1]);import runner_research_store as s;print(json.dumps(s.progress_status(sys.argv[2],authorized=lambda:True)))"
        child=subprocess.run([sys.executable,"-c",script,str(pathlib.Path(store.__file__).parent),str(dest)],
                             capture_output=True,text=True,timeout=15)
        self.assertEqual(child.returncode,0,child.stderr)
        self.assertEqual(json.loads(child.stdout)["completed_jobs"],1)
        with contextlib.closing(sqlite3.connect(dest)) as db, db:
            db.execute("UPDATE lab_events SET digest=? WHERE seq=2",("0"*64,))
        with self.assertRaisesRegex(p.PreflightBlocked,"LAB_JOURNAL_CHANGED"):
            store.progress_status(dest,authorized=allow)

    def test_lab_progress_competing_writers(self):
        import runner_research_store as store
        from concurrent.futures import ThreadPoolExecutor
        import threading
        outputs,data=self.output_pair()
        dest=self.root/"research_store.sqlite"
        store.import_pair(self.path,outputs,dest,approved=True,approved_artifacts=list(data))
        barrier=threading.Barrier(2)
        def submit(n):
            barrier.wait(timeout=5)
            try:
                store.save_progress(dest,dict(operation_id="%032x"%n,expected_seq=0,
                    job_id="%032x"%n,kind="START",step=0,total=1,result_digest=None),authorized=lambda:True)
                return "SAVED"
            except p.PreflightBlocked:
                return "BLOCKED"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(submit,(1,2))),["BLOCKED","SAVED"])
        self.assertEqual(store.progress_status(dest,authorized=lambda:True)["saved_events"],1)

    def test_lab_cutover_single_cas_and_read_only_reconciliation(self):
        import runner_research_store as store
        outputs,data=self.output_pair()
        dest=self.root/"research_store.sqlite"
        baseline=store.import_pair(self.path,outputs,dest,approved=True,approved_artifacts=list(data))
        legacy=dict(schema_version=1,status="idle",owner=None,task_ids=[],expires_utc=None)
        remote=["a"*40,legacy];calls=[]
        allow=lambda:True
        evidence="e"*64
        retired=lambda digest:digest==evidence
        def prepare(record=legacy,verify=retired):
            return store.prepare_cutover(dest,cutover_id="c"*32,legacy_blob="a"*40,
                legacy=record,retirement_digest=evidence,authorized=allow,retired=verify)
        with self.assertRaisesRegex(p.PreflightBlocked,"LAB_CUTOVER_CONSENT"):
            prepare(verify=lambda _:False)
        with self.assertRaisesRegex(p.PreflightBlocked,"LAB_CUTOVER_LEGACY"):
            prepare(dict(legacy,status="active",owner="old"))
        self.assertEqual(store.cutover_status(dest)["phase"],"NONE")
        proposed=prepare()
        self.assertEqual(prepare(),proposed)
        self.assertEqual(proposed["schema_version"],2)
        self.assertEqual(proposed["research_access"],"LOCKED")
        def observe():return tuple(remote)
        def cas(expected,record):
            calls.append(expected)
            self.assertEqual(expected,remote[0])
            remote[:]=["b"*40,record]
            raise OSError("lost response after commit")
        remote[0]="d"*40
        with self.assertRaisesRegex(p.PreflightBlocked,"LAB_CUTOVER_STALE"):
            store.fence_once(dest,observe=observe,compare_and_swap=cas,authorized=allow,retired=retired)
        self.assertEqual(calls,[])
        remote[0]="a"*40
        with self.assertRaises(OSError):
            store.fence_once(dest,observe=observe,compare_and_swap=cas,authorized=allow,retired=retired)
        self.assertEqual(store.cutover_status(dest)["phase"],"REQUESTED")
        with self.assertRaisesRegex(p.PreflightBlocked,"LAB_CUTOVER_NO_RETRY"):
            store.fence_once(dest,observe=observe,compare_and_swap=cas,authorized=allow,retired=retired)
        self.assertEqual(calls,["a"*40])
        with self.assertRaisesRegex(p.PreflightBlocked,"LAB_CUTOVER_CONSENT"):
            store.reconcile_fence(dest,observe=observe,authorized=lambda:False,retired=retired)
        with self.assertRaisesRegex(p.PreflightBlocked,"LAB_CUTOVER_UNCERTAIN"):
            store.reconcile_fence(dest,observe=lambda:("b"*40,legacy),authorized=allow,retired=retired)
        self.assertEqual(store.reconcile_fence(dest,observe=observe,authorized=allow,retired=retired)["phase"],"FENCED_LOCKED")
        self.assertEqual(store.cutover_status(dest)["authority"],"NONE")
        self.assertEqual(store.reconcile_fence(dest,observe=observe,authorized=allow,retired=retired)["execution"],"LOCKED")
        self.assertEqual(calls,["a"*40])
        self.assertEqual(store.inspect_store(dest,verify_artifacts=True),baseline)

    def test_d3_revocation_after_durable_request_prevents_cas_and_retry(self):
        import runner_research_store as store

        outputs, data = self.output_pair()
        dest = self.root / "research_store.sqlite"
        baseline = store.import_pair(self.path, outputs, dest, approved=True,
                                     approved_artifacts=list(data))
        legacy = dict(schema_version=1, status="idle", owner=None,
                      task_ids=[], expires_utc=None)
        retired = lambda digest: digest == "e" * 64
        store.prepare_cutover(dest, cutover_id="c" * 32, legacy_blob="a" * 40,
                              legacy=legacy, retirement_digest="e" * 64,
                              authorized=lambda: True, retired=retired)

        observed_phases = []
        def revoke_after_durable_request():
            # The public status reader opens its own connection. It can
            # see REQUESTED only after the writer made the intent durable.
            phase = store.cutover_status(dest)["phase"]
            observed_phases.append(phase)
            return phase == "PREPARED"

        observe = lambda: ("a" * 40, legacy)
        cas = unittest.mock.Mock(side_effect=AssertionError("CAS must not run"))
        with self.assertRaisesRegex(p.PreflightBlocked, "LAB_CUTOVER_CONSENT"):
            store.fence_once(dest, observe=observe, compare_and_swap=cas,
                             authorized=revoke_after_durable_request, retired=retired)
        self.assertIn("PREPARED", observed_phases)
        self.assertEqual(observed_phases[-1], "REQUESTED")
        requested = dest.read_bytes()

        # Even restored consent cannot retry an ambiguous durable intent.
        with self.assertRaisesRegex(p.PreflightBlocked, "LAB_CUTOVER_NO_RETRY"):
            store.fence_once(dest, observe=observe, compare_and_swap=cas,
                             authorized=lambda: True, retired=retired)
        with self.assertRaisesRegex(p.PreflightBlocked, "LAB_CUTOVER_UNCERTAIN"):
            store.reconcile_fence(dest, observe=observe,
                                  authorized=lambda: True, retired=retired)
        cas.assert_not_called()
        self.assertEqual(store.cutover_status(dest), dict(phase="REQUESTED",
            authority="NONE", execution="LOCKED", holdout="LOCKED"))
        self.assertEqual(store.inspect_store(dest, verify_artifacts=True), baseline)
        self.assertEqual(dest.read_bytes(), requested)
        print("D3_REVOKE_BEFORE_CAS PASS durable request kept, no write or retry", flush=True)

    def test_d3_unsigned_cutover_readback_refuses_foreign_baseline(self):
        import ast
        import types
        import bundle_runner_continuation as bundler
        import runner_research_store as released
        tree = ast.parse(bundler.unsigned_d3_review_source())
        node = next(n for n in tree.body if isinstance(n, ast.Assign)
                    and any(isinstance(x, ast.Name) and x.id == "CONTINUATION_SOURCES"
                            for x in n.targets))
        sources = ast.literal_eval(node.value)
        candidate = types.ModuleType("d3_review_store")
        exec(compile(sources["runner_research_store"], "<d3-review-store>", "exec"),
             candidate.__dict__)
        outputs, data = self.output_pair()
        dest = self.root / "research_store.sqlite"
        original = released.import_pair(self.path, outputs, dest, approved=True,
                                        approved_artifacts=list(data))
        legacy = dict(schema_version=1, status="idle", owner=None, task_ids=[], expires_utc=None)
        allow = lambda: True
        retired = lambda digest: digest == "e"*64
        candidate.prepare_cutover(dest, cutover_id="c"*32, legacy_blob="a"*40,
            legacy=legacy, retirement_digest="e"*64, authorized=allow, retired=retired)
        self.assertEqual(candidate.cutover_status(dest)["phase"], "PREPARED")
        self.assertEqual(candidate.inspect_store(dest, verify_artifacts=True), original)
        # Simulate a mismatched, internally checksummed intent in a
        # disposable DB. The checksum alone is not a baseline binding.
        with contextlib.closing(sqlite3.connect(dest)) as db:
            row = candidate._cutover_read(db)
            row["baseline"] = "0"*64
            candidate._cutover_write(db, row)
            db.commit()
        before = dest.read_bytes()
        self.assertEqual(released.cutover_status(dest)["phase"], "PREPARED")
        for read in (candidate.cutover_status, candidate.inspect_store, candidate.store_binding):
            with self.assertRaisesRegex(p.PreflightBlocked, "LAB_CUTOVER_BASELINE_CHANGED"):
                read(dest)
        self.assertEqual(dest.read_bytes(), before)
        print("D3_CUTOVER_BASELINE_BINDING PASS mismatched checksummed intent refused without writes", flush=True)

    def test_d3_review_fixed_transport_lost_response_no_retry(self):
        import ast
        import types
        import bundle_runner_continuation as bundler
        import test_runner_zip_dual_guard as dual
        tree = ast.parse(bundler.unsigned_d3_review_source())
        node = next(n for n in tree.body if isinstance(n, ast.Assign)
                    and any(isinstance(x, ast.Name) and x.id == "CONTINUATION_SOURCES"
                            for x in n.targets))
        sources = ast.literal_eval(node.value)
        store = types.ModuleType("d3_transport_store")
        exec(compile(sources["runner_research_store"], "<d3-review-store>", "exec"),
             store.__dict__)
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                  and n.name == "d3_review_cutover_transport")
        scope = dict(dual.scope)
        exec(compile(ast.Module(body=[fn], type_ignores=[]), "<d3-review-transport>", "exec"), scope)
        run = scope["d3_review_cutover_transport"]
        # Use actual generated readiness/report functions; stub only input
        # attribute and dependency observations, never the SQLite status.
        names = {"lab_execution_readiness", "lab_readiness_text"}
        nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
        self.assertEqual({n.name for n in nodes}, names)
        scope.update(read_folders=lambda _: {}, zip_paths=lambda _: [],
                     CTL001_DEP_KEYS=("fixture",), CTL001_DEP_CODES=("PASS",))
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "<d3-readiness>", "exec"), scope)
        def readiness(phase):
            report = scope["lab_execution_readiness"](self.root, store,
                {"checks":{"fixture":"PASS"}}, {})
            self.assertEqual(report["cutover_phase"], phase)
            self.assertEqual(report["authority"], "NONE")
            self.assertEqual(report["legacy_retirement"], "UNVERIFIED")
            self.assertEqual(report["execution"], "LOCKED")
            self.assertEqual(report["holdout"], "LOCKED")
            self.assertIn(phase, scope["lab_readiness_text"](report))
            return report
        outputs, data = self.output_pair()
        dest = self.root / "research_store.sqlite"
        original = store.import_pair(self.path, outputs, dest, approved=True,
                                     approved_artifacts=list(data))
        class LostResponse(dual.Service):
            def __init__(self):
                super().__init__()
                self.calls = []
            def __call__(self, endpoint, method="GET", body=None):
                self.calls.append((endpoint, method))
                result = super().__call__(endpoint, method, body)
                if method == "PUT":
                    raise OSError("fixture lost response after CAS")
                return result
        api = LostResponse()
        readiness("NONE")
        allow = lambda: True
        retired = lambda digest: digest == "e"*64
        sha, legacy = scope["dual_remote_lease"](api)
        store.prepare_cutover(dest, cutover_id="c"*32, legacy_blob=sha,
            legacy=legacy, retirement_digest="e"*64, authorized=allow, retired=retired)
        readiness("PREPARED")
        args = dict(api=api, authorized=allow, retired=retired)
        with self.assertRaisesRegex(ValueError, "D3_REVIEW_APPROVAL_REQUIRED"):
            run(self.root, store, **args)
        self.assertEqual(api.writes, 0)
        with self.assertRaises(OSError):
            run(self.root, store, approved=True, **args)
        self.assertEqual(store.cutover_status(dest)["phase"], "REQUESTED")
        readiness("REQUESTED")
        with self.assertRaisesRegex(p.PreflightBlocked, "LAB_CUTOVER_NO_RETRY"):
            run(self.root, store, approved=True, **args)
        final = run(self.root, store, approved=True, reconcile_only=True, **args)
        self.assertEqual(final, dict(phase="FENCED_LOCKED", authority="NONE",
                                    execution="LOCKED", holdout="LOCKED"))
        self.assertEqual(api.writes, 1)
        self.assertEqual(api.comments, 0)
        self.assertEqual([x for x in api.calls if x[1] == "PUT"],
                         [(scope["DUAL_LEASE"], "PUT")])
        self.assertTrue(all(endpoint in (scope["DUAL_LEASE"], scope["DUAL_LEASE_GET"])
                            for endpoint, _ in api.calls))
        self.assertEqual(store.inspect_store(dest, verify_artifacts=True), original)
        # A separate old runner without a Lab-owned DB sees the actual
        # schema-2 fence and must refuse before any local or remote write.
        old_root = self.root / "old-runner"
        old_root.mkdir()
        old_db = old_root / "run_guard.sqlite"
        dual.fixture_db(old_db)
        old_bytes = old_db.read_bytes()
        with self.assertRaises(ValueError):
            dual.scope["dual_run"](old_root, old_db, api)
        self.assertEqual(api.writes, 1)
        self.assertEqual(api.comments, 0)
        self.assertEqual(old_db.read_bytes(), old_bytes)
        self.assertFalse((old_root / dual.scope["DUAL_JOURNAL"]).exists())
        before = dest.read_bytes()
        with patch.object(store, "cutover_status", side_effect=AssertionError("second store snapshot")) as second, \
             patch.object(store.sqlite3, "connect", wraps=store.sqlite3.connect) as connect:
            report = readiness("FENCED_LOCKED")
        second.assert_not_called()
        store_opens = [args for args in connect.call_args_list
                       if args.args and str(args.args[0]).startswith(dest.as_uri())]
        self.assertEqual(len(store_opens), 1)
        self.assertEqual(store_opens[0].args[0], dest.as_uri() + "?mode=ro")
        self.assertEqual(report["artifacts"], original["artifact_count"])
        self.assertEqual(report["completed_revisions"], original["completion_total"])
        self.assertNotIn("cutover_phase", store.inspect_store(dest))
        self.assertEqual(dest.read_bytes(), before)
        print("D3_ONE_READINESS_SNAPSHOT PASS counts and phase from one read-only store connection", flush=True)
        # A checksummed but unrelated local fence must never be advertised
        # to the operator as FENCED_LOCKED. Keep all paths sealed even
        # when the store and the remote mock otherwise look healthy.
        with contextlib.closing(sqlite3.connect(dest)) as db:
            row = store._cutover_read(db)
            row["baseline"] = "0" * 64
            store._cutover_write(db, row)
            db.commit()
        foreign = dest.read_bytes()
        endpoint_calls = tuple(api.calls)
        report = readiness("UNVERIFIED")
        self.assertEqual(report["store"], "FAIL")
        self.assertEqual(report["legacy_local_routes"], "PAUSED")
        self.assertEqual(report["market_member_reads"], 0)
        text = scope["lab_readiness_text"](report)
        self.assertIn("専用DB FAIL", text)
        self.assertNotIn("FENCED_LOCKED", text)
        self.assertEqual(tuple(api.calls), endpoint_calls)
        self.assertEqual(dest.read_bytes(), foreign)
        self.assertEqual(report["store_blocker"], "CUTOVER_BASELINE_MISMATCH")
        self.assertIn("CUTOVER_BASELINE_MISMATCH", text)
        sidecar = dest.with_name(dest.name + "-journal")
        sidecar.write_bytes(b"synthetic sidecar evidence")
        blocked = readiness("UNVERIFIED")
        self.assertEqual(blocked["store_blocker"], "SQLITE_SIDECAR_PRESENT")
        self.assertEqual(sidecar.read_bytes(), b"synthetic sidecar evidence")
        self.assertEqual(dest.read_bytes(), foreign)
        sidecar.unlink()
        for details in (("PRIVATE_FIXTURE_PATH/DO_NOT_PUBLISH.sqlite",), ({"raw": "PRIVATE_FIXTURE_PATH"},)):
            with patch.object(store, "inspect_store", side_effect=ValueError(*details)):
                blocked = readiness("UNVERIFIED")
            self.assertEqual(blocked["store_blocker"], "STORE_CHECK_FAILED")
            self.assertNotIn("PRIVATE_FIXTURE_PATH", json.dumps(blocked))
            self.assertNotIn("PRIVATE_FIXTURE_PATH", scope["lab_readiness_text"](blocked))
        self.assertEqual(tuple(api.calls), endpoint_calls)
        self.assertEqual(dest.read_bytes(), foreign)
        print("D3_READINESS_BLOCKER_CODES PASS baseline, sidecar and redacted failures", flush=True)
        print("D3_FOREIGN_FENCE_READINESS PASS stale local fence not advertised", flush=True)
        print("D3_LEGACY_FENCE_READINESS PASS old runner refuses fence, local phase visible, no new authority", flush=True)
        print("D3_FIXED_TRANSPORT_REVIEW PASS existing fixed lease endpoint one CAS lost response read-only reconcile locked", flush=True)

    def test_lab_owned_store_direct_pair_no_intermediate(self):
        import runner_research_store as store
        outputs,data = self.output_pair()
        dest = self.root / "research_store.sqlite"
        with self.assertRaisesRegex(p.PreflightBlocked,"FULL_ARTIFACT_SCOPE_REQUIRED"):
            store.import_pair(self.path,outputs,dest,approved=True)
        self.assertFalse(dest.exists())
        result=store.import_pair(self.path,outputs,dest,approved=True,approved_artifacts=list(data))
        self.assertEqual(result,store.inspect_store(dest,verify_artifacts=True))
        self.assertFalse(list(self.root.glob("*.ctl-bundle")))

    def test_lab_owned_store_import_and_independent_reopen(self):
        import runner_research_store as store
        import subprocess
        outputs,data = self.output_pair()
        bundle = self.root / "prepared.ctl-bundle"
        p.stage_backup_pair(self.path,outputs,bundle,approved=True,approved_artifacts=list(data))
        dest = self.root / "research_store.sqlite"
        before = (self.path.read_bytes(),outputs.read_bytes(),bundle.read_bytes())
        with self.assertRaisesRegex(p.PreflightBlocked,"STORE_APPROVAL_REQUIRED"):
            store.import_bundle(self.path,bundle,dest,approved_artifacts=list(data))
        self.assertFalse(dest.exists())
        result = store.import_bundle(self.path,bundle,dest,approved=True,approved_artifacts=list(data))
        self.assertEqual((result["artifact_count"],result["hash_matches"],result["completion_total"]),(2,2,4))
        self.assertEqual(result["authority"],"NONE")
        with contextlib.closing(sqlite3.connect(dest)) as db:
            self.assertEqual(dict(db.execute("SELECT name,raw FROM artifacts")),data)
            self.assertEqual(db.execute("SELECT count(*) FROM completed").fetchone(),(4,))
        self.assertEqual((self.path.read_bytes(),outputs.read_bytes(),bundle.read_bytes()),before)
        self.path.unlink()
        outputs.unlink()
        bundle.unlink()
        script = "import sys,json;sys.path.insert(0,sys.argv[1]);import runner_research_store as s;print(json.dumps(s.inspect_store(sys.argv[2],verify_artifacts=True)))"
        child = subprocess.run([sys.executable,"-c",script,str(pathlib.Path(store.__file__).parent),str(dest)],
                               capture_output=True,text=True,timeout=15)
        self.assertEqual(child.returncode,0,child.stderr)
        self.assertEqual(json.loads(child.stdout),result)
        with self.assertRaisesRegex(p.PreflightBlocked,"STORE_ALREADY_EXISTS"):
            store.import_bundle(self.path,bundle,dest,approved=True,approved_artifacts=list(data))

    def test_lab_owned_store_interruption_and_corruption_fail_closed(self):
        import runner_research_store as store
        outputs,data = self.output_pair()
        bundle = self.root / "prepared.ctl-bundle"
        p.stage_backup_pair(self.path,outputs,bundle,approved=True,approved_artifacts=list(data))
        dest = self.root / "research_store.sqlite"
        with patch.object(store,"_readback",side_effect=OSError("artificial interruption")):
            with self.assertRaisesRegex(p.PreflightBlocked,"STORE_UNAVAILABLE_OR_INCOMPLETE"):
                store.import_bundle(self.path,bundle,dest,approved=True,approved_artifacts=list(data))
        self.assertTrue(dest.exists())
        with self.assertRaises(p.PreflightBlocked):
            store.inspect_store(dest)
        with self.assertRaisesRegex(p.PreflightBlocked,"STORE_ALREADY_EXISTS"):
            store.import_bundle(self.path,bundle,dest,approved=True,approved_artifacts=list(data))
        dest.unlink()  # fixture-only cleanup, no product auto-overwrite.
        store.import_bundle(self.path,bundle,dest,approved=True,approved_artifacts=list(data))
        with contextlib.closing(sqlite3.connect(dest)) as db, db:
            db.execute("UPDATE artifacts SET raw=zeroblob(size)")
        with self.assertRaisesRegex(p.PreflightBlocked,"STORE_ARTIFACT_CHANGED"):
            store.inspect_store(dest,verify_artifacts=True)

    def test_local_entry_default_metadata_only_and_explicit_hash(self):
        outputs,data = self.output_pair()
        args = ["--work",str(self.path),"--outputs",str(outputs)]
        for extra, expected in (([],0),(["--verify-registered"],2)):
            result = io.StringIO()
            with contextlib.redirect_stdout(result):
                self.assertEqual(p.local_import_main(args+extra),0)
            report = json.loads(result.getvalue())
            self.assertEqual(report["hash_matches"],expected)
            self.assertEqual(report["execution"],"LOCKED")
            self.assertNotIn(str(self.root),result.getvalue())

    def test_local_entry_staging_requires_explicit_approval(self):
        outputs,data = self.output_pair()
        dest = self.root / "prepared.ctl-bundle"
        args = ["--work",str(self.path),"--outputs",str(outputs),
                "--prepare",str(dest),"--verify-registered"]
        result = io.StringIO()
        with contextlib.redirect_stdout(result):
            self.assertEqual(p.local_import_main(args),3)
        self.assertFalse(dest.exists())
        self.assertEqual(json.loads(result.getvalue())["reason"],"STAGING_APPROVAL_REQUIRED")
        result = io.StringIO()
        with contextlib.redirect_stdout(result):
            self.assertEqual(p.local_import_main(args+["--approve-staging"]),0)
        self.assertEqual(json.loads(result.getvalue())["status"],"INERT_BACKUP_BUNDLE_STAGED")
        self.assertTrue(dest.is_file())

    def test_sidecar_rejected(self):
        self.make([(p.GUARD+"-wal", b"fixture")])
        with self.assertRaisesRegex(p.PreflightBlocked, "DATABASE_SIDECAR_PRESENT"):
            p.inspect_backup(self.path)

    def test_automation_rejected(self):
        self.catalog["active_automation"] = True
        self.make()
        with self.assertRaisesRegex(p.PreflightBlocked, "RESEARCH_SCOPE_UNVERIFIED"):
            p.inspect_backup(self.path)

    def test_boolean_size_rejected(self):
        self.catalog["artifacts"]["fake"]["size"] = True
        self.make()
        with self.assertRaisesRegex(p.PreflightBlocked, "INVALID_ARTIFACT_METADATA"):
            p.inspect_backup(self.path)

    def test_corrupt_database_rejected(self):
        self.raw = b"not sqlite"
        self.make()
        with self.assertRaisesRegex(p.PreflightBlocked, "INVALID_DATABASE"):
            p.inspect_backup(self.path)

    def test_active_guard_rejected(self):
        c = sqlite3.connect(":memory:")
        try:
            c.deserialize(self.raw)
            c.execute("UPDATE guard SET status='active'")
            c.commit()
            self.raw = c.serialize()
        finally:
            c.close()
        self.make()
        with self.assertRaisesRegex(p.PreflightBlocked, "GUARD_NOT_RELEASED"):
            p.inspect_backup(self.path)

    def test_missing_completion_rejected(self):
        c = sqlite3.connect(":memory:")
        try:
            c.deserialize(self.raw)
            c.execute("DELETE FROM completed WHERE task='CTL-002'")
            c.commit()
            self.raw = c.serialize()
        finally:
            c.close()
        self.make()
        with self.assertRaisesRegex(p.PreflightBlocked, "MISSING_COMPLETED_TASK"):
            p.inspect_backup(self.path)


if __name__ == "__main__":
    unittest.main()
