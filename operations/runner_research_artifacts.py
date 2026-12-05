"""Local-only, read-only consumption of an imported research artifact.

This is a preparation adapter, not a scientific execution grant or wire API.
Only a trusted local caller supplies the reviewed binding, name, byte cap
and authorization check. Never publish the returned private data.
"""
from contextlib import contextmanager
import hashlib
import re
import sqlite3

import runner_migration_preflight as p
import runner_research_store as store


@contextmanager
def open_verified_artifact(path, name, *, expected_binding, max_bytes, authorized):
    """Yield a verified read-only Blob from one immutable SQLite snapshot.

    The caller must not retain the handle outside this context, and must
    independently qualify execution and recheck consent before saving results.
    """
    p._require(type(name) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}", name)
               is not None and not name.endswith("."), "ARTIFACT_NAME_INVALID")
    p._require(store._hex_id(expected_binding, 64) and type(max_bytes) is int
               and 0 < max_bytes <= p.MAX_OUTPUT_TOTAL, "ARTIFACT_READ_SCOPE")

    def live():
        p._require(authorized(expected_binding, name, max_bytes) is True,
                   "ARTIFACT_READ_NOT_AUTHORIZED")

    live()
    path = store._private_path(path)
    p._regular_identity(path.lstat())
    p._no_sidecars(path)
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        store._readback(db, False)
        p._require(store._baseline_binding(db) == expected_binding, "ARTIFACT_BASELINE_CHANGED")
        live()
        row = db.execute("SELECT id,digest,size FROM artifacts WHERE name=?", (name,)).fetchone()
        p._require(row is not None, "ARTIFACT_NOT_REGISTERED")
        rowid, digest, size = row
        p._require(type(size) is int and 0 <= size <= max_bytes, "ARTIFACT_READ_LIMIT")
        with db.blobopen("artifacts", "raw", rowid, readonly=True) as blob:
            h = hashlib.sha256()
            while True:
                live()
                chunk = blob.read(1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
            p._require(len(blob) == size and h.hexdigest() == digest, "STORE_ARTIFACT_CHANGED")
            blob.seek(0)
            live()
            yield blob
            live()
    finally:
        db.close()


def verify_archive_job(root, run_id, job_id, *, expected_binding, authorized, execution_lock):
    """Trusted local CTL-001 archive subtask; not full installed continuity.

    One bounded request, private result and immutable claim. A saved result
    is historical evidence, not a fresh readiness or execution grant.
    The host owns the actual local execution lock and scoped authority.
    """
    import os
    import runner_private_results as private
    from runner_job_controller import _directory, _once, _read

    private._id(run_id, r"[0-9a-f]{32}")
    private._id(job_id, r"[0-9a-f]{32}-[1-4]")
    p._require(store._hex_id(expected_binding, 64), "ARCHIVE_JOB_BINDING")
    intent = dict(schema=1, operation="CTL001_ARCHIVE_READBACK", run_id=run_id,
                  job_id=job_id, baseline=expected_binding)
    input_digest = private._digest(intent)

    def live():
        p._require(authorized(run_id, job_id, expected_binding) is True,
                   "ARCHIVE_JOB_NOT_AUTHORIZED")

    def result_ok(result):
        p._require(type(result) is dict and set(result) == {
            "status", "artifact_count", "hash_matches", "completion_total",
            "checkpoint", "authority", "execution", "holdout", "old_writer_retirement"
        } and result["status"] == "LAB_STORE_IMPORTED_LOCKED"
            and type(result["artifact_count"]) is int
            and type(result["hash_matches"]) is int
            and 0 <= result["artifact_count"] == result["hash_matches"]
            and type(result["completion_total"]) is int and result["completion_total"] >= 0
            and result["checkpoint"] == "MATCH" and result["authority"] == "NONE"
            and result["execution"] == result["holdout"] == "LOCKED"
            and result["old_writer_retirement"] == "UNVERIFIED", "ARCHIVE_JOB_RESULT")
        return result

    live()
    if not execution_lock.acquire(blocking=False):
        return {"state": "BLOCKED", "reason": "EXECUTION_BUSY"}
    try:
        live()
        root = _directory(root)
        folder = private._folder(root, "private_runner_results.local")
        claims = private._folder(folder, "archive_claims")
        claim = claims / (run_id + "_" + job_id + ".local.json")
        bindings = private._folder(folder, "bindings")
        binding = bindings / (run_id + "_" + job_id + ".local.json")
        if os.path.lexists(claim):
            p._require(_read(claim) == intent, "ARCHIVE_JOB_REBIND")
            if not os.path.lexists(binding):
                return {"state": "NEEDS_REVIEW", "reason": "ARCHIVE_JOB_UNCERTAIN"}
            result = result_ok(private.read_result(root, run_id, job_id, input_digest))
            live()
            return {"state": "SAVED", "fresh_readback": False, "result": result}
        p._require(not os.path.lexists(binding), "ARCHIVE_JOB_UNBOUND_RESULT")
        live()
        try:
            _once(claim, intent)
        except FileExistsError:
            return {"state": "NEEDS_REVIEW", "reason": "ARCHIVE_JOB_UNCERTAIN"}
        # The claim intentionally survives interruption or denied authority.
        live()
        path = store._private_path(root / "research_store.sqlite")
        p._regular_identity(path.lstat())
        p._no_sidecars(path)
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            p._require(store._baseline_binding(db) == expected_binding, "ARCHIVE_JOB_BINDING")
            result = result_ok(store._readback(db, True))
            live()
        finally:
            db.close()
        live()
        private.save_result(root, run_id, job_id, input_digest, result)
        p._require(private.read_result(root, run_id, job_id, input_digest) == result,
                   "ARCHIVE_JOB_SAVE")
        live()
        return {"state": "SAVED", "fresh_readback": True, "result": result}
    finally:
        execution_lock.release()


def dispatch_archive_readback(root, request, *, approved_job, authorized, execution_lock):
    """Local host boundary for CTL-001; no network, new grant or source path.

    The caller must authenticate the peer and supply approved_job from its
    trusted local approval state, never from a request or model response.
    Only status enums and a freshness flag leave this boundary.
    """
    def status(state, reason, fresh=False):
        return dict(schema=1, operation="CTL001_ARCHIVE_READBACK", state=state,
                    reason=reason, fresh_readback=fresh,
                    installed_continuity="UNVERIFIED", scientific_execution="LOCKED",
                    holdout="LOCKED")

    if (type(request) is not dict or set(request) != {"operation", "run_id", "job_id"}
            or request["operation"] != "CTL001_ARCHIVE_READBACK"
            or not store._hex_id(request["run_id"], 32)
            or type(request["job_id"]) is not str
            or re.fullmatch(r"[0-9a-f]{32}-[1-4]", request["job_id"]) is None):
        return status("BLOCKED", "INVALID_REQUEST")
    if (type(approved_job) is not dict or set(approved_job) != {"run_id", "job_id", "baseline"}
            or approved_job["run_id"] != request["run_id"]
            or approved_job["job_id"] != request["job_id"]
            or not store._hex_id(approved_job["baseline"], 64)):
        return status("BLOCKED", "APPROVAL_MISMATCH")
    run_id, job_id, baseline = request["run_id"], request["job_id"], approved_job["baseline"]
    try:
        if authorized(run_id, job_id, baseline) is not True:
            return status("BLOCKED", "AUTHORITY_INACTIVE")
        receipt = verify_archive_job(root, run_id, job_id, expected_binding=baseline,
                                     authorized=authorized, execution_lock=execution_lock)
        if authorized(run_id, job_id, baseline) is not True:
            return status("BLOCKED", "AUTHORITY_INACTIVE")
        if receipt["state"] == "SAVED":
            fresh = receipt["fresh_readback"]
            if type(fresh) is not bool:
                return status("NEEDS_REVIEW", "LOCAL_ARCHIVE_CHECK_FAILED")
            return status("SAVED", "ARCHIVE_READBACK" if fresh else "HISTORICAL_RECEIPT", fresh)
        if receipt == {"state": "BLOCKED", "reason": "EXECUTION_BUSY"}:
            return status("BLOCKED", "EXECUTION_BUSY")
        if receipt == {"state": "NEEDS_REVIEW", "reason": "ARCHIVE_JOB_UNCERTAIN"}:
            return status("NEEDS_REVIEW", "ARCHIVE_JOB_UNCERTAIN")
    except Exception:
        # No exception text, local path, private result, digest or identifiers
        # may cross this boundary. Unknown outcomes never trigger a retry.
        pass
    return status("NEEDS_REVIEW", "LOCAL_ARCHIVE_CHECK_FAILED")
