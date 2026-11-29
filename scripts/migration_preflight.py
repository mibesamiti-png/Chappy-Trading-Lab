"""Read-only inspection of a user-selected legacy research backup.
No extraction, path resolution from private metadata, migration, lease or execution.
The report is deliberately status-only; a backup is not the authoritative DB.
"""
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import zipfile

REGISTRY = "work/ctl_checkout/.local/registry.json"
CATALOG = "work/ctl_private/catalog.json"
GUARD = "work/ctl_private/run_guard.sqlite"
TASKS = {"CTL-002", "CTL-003", "CTL-004", "CTL-005"}
MAX_MEMBER = 1024 * 1024
MAX_DB = 16 * 1024 * 1024


class PreflightBlocked(ValueError):
    pass


def _require(condition, reason):
    if not condition:
        raise PreflightBlocked(reason)


def _unique_pairs(pairs):
    result = {}
    for k, v in pairs:
        _require(k not in result, "DUPLICATE_JSON_KEY")
        result[k] = v
    return result


def _json(raw):
    return json.loads(raw, object_pairs_hook=_unique_pairs,
                      parse_constant=lambda _: _require(False, "INVALID_JSON_NUMBER"))


def _read_member(archive, name, limit):
    matches = [item for item in archive.infolist() if item.filename == name]
    _require(len(matches) == 1, "MISSING_OR_DUPLICATE_MEMBER")
    entry = matches[0]
    mode = stat.S_IFMT(entry.external_attr >> 16)
    _require(not entry.is_dir() and mode in (0, stat.S_IFREG)
             and not (entry.flag_bits & 1) and 0 < entry.file_size <= limit,
             "UNSUPPORTED_MEMBER")
    with archive.open(entry) as stream:
        raw = stream.read(limit + 1)
    _require(len(raw) == entry.file_size <= limit, "MEMBER_SIZE_MISMATCH")
    return raw


def _datetime(value):
    _require(type(value) is str, "INVALID_TIMESTAMP")
    parsed = dt.datetime.fromisoformat(value)
    _require(parsed.tzinfo is not None, "INVALID_TIMESTAMP")


def _canonical_digest(value):
    # Type-sensitive canonical representation; no private hashes in public reports.
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                     allow_nan=False, separators=(',', ':')).encode('ascii')).hexdigest()


RETIREMENT_DEADLINE = "2000-01-01T00:00:00+00:00"


def _inspect_database(raw, retirement_owner=None):
    _require(raw.startswith(b"SQLite format 3\x00"), "INVALID_DATABASE")
    conn = sqlite3.connect(":memory:")
    try:
        # No temporary file and no connection to the archived path.
        conn.deserialize(raw)
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA query_only=ON")
        objects = conn.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
        expected_schema = {
            ("table", "guard", "CREATE TABLE guard (id INTEGER PRIMARY KEY CHECK(id=1),owner TEXT,status TEXT,deadline TEXT,checkpoint TEXT)"),
            ("table", "completed", "CREATE TABLE completed (task TEXT,revision TEXT,owner TEXT,finished TEXT,PRIMARY KEY(task,revision))"),
        }
        _require(set(objects) == expected_schema, "UNEXPECTED_DATABASE_OBJECTS")
        for table, expected in (("guard", ["id","owner","status","deadline","checkpoint"]),
                                ("completed", ["task","revision","owner","finished"])):
            columns = conn.execute("PRAGMA table_info(" + table + ")").fetchall()
            _require([c[1] for c in columns] == expected, "UNEXPECTED_DATABASE_SCHEMA")
        _require(conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
                 "DATABASE_INTEGRITY")
        rows = conn.execute("SELECT id,owner,status,deadline,checkpoint FROM guard").fetchall()
        _require(len(rows) == 1 and rows[0][0] == 1, "INVALID_GUARD")
        if retirement_owner is None:
            _require(rows[0][2] == "released", "GUARD_NOT_RELEASED")
        else:
            _require(rows[0][1:4] == (retirement_owner, "active", RETIREMENT_DEADLINE),
                     "RETIREMENT_FENCE_MISMATCH")
        _, owner, _, deadline, checkpoint = rows[0]
        _require(type(owner) is str and bool(owner) and type(checkpoint) is str,
                 "INVALID_GUARD")
        _datetime(deadline)
        _require(type(_json(checkpoint)) is dict, "INVALID_CHECKPOINT")
        counts = dict.fromkeys(sorted(TASKS), 0)
        seen = set()
        completions = conn.execute(
            "SELECT task,revision,owner,finished FROM completed ORDER BY task,revision").fetchall()
        for task, revision, owner, finished in completions:
            _require(task in TASKS and type(revision) is str and bool(revision)
                     and type(owner) is str and bool(owner)
                     and (task, revision) not in seen, "INVALID_COMPLETION")
            _datetime(finished)
            seen.add((task, revision))
            counts[task] += 1
        _require(all(counts.values()), "MISSING_COMPLETED_TASK")
        return counts, {"guard":_canonical_digest(rows[0]),
                        "checkpoint":_canonical_digest(checkpoint),
                        "completions":_canonical_digest(completions)}
    finally:
        conn.close()


def _inspect_metadata(registry, catalog, raw):
    _require(type(registry) is dict and set(registry) == {"private_catalog","shared_guard","readme"}
             and all(type(v) is str and v for v in registry.values()), "INVALID_REGISTRY")
    _require(type(catalog) is dict and catalog.get("active_automation") is False
             and type(catalog.get("holdout")) is str
             and catalog["holdout"].startswith("sealed;"), "RESEARCH_SCOPE_UNVERIFIED")
    artifacts = catalog.get("artifacts")
    _require(type(artifacts) is dict and 0 < len(artifacts) <= 10000, "INVALID_CATALOG")
    for entry in artifacts.values():
        _require(type(entry) is dict and set(entry) == {"path","sha256","size"}
                 and type(entry["path"]) is str and bool(entry["path"])
                 and type(entry["size"]) is int and entry["size"] >= 0
                 and type(entry["sha256"]) is str
                 and re.fullmatch(r"[a-f0-9]{64}", entry["sha256"]) is not None,
                 "INVALID_ARTIFACT_METADATA")
    counts, private = _inspect_database(raw)
    private.update(registry=_canonical_digest(registry), catalog=_canonical_digest(catalog))
    report = {"status":"BACKUP_METADATA_VERIFIED", "artifact_references":len(artifacts),
        "completion_counts":counts, "completion_total":sum(counts.values()),
        "checkpoint":"PRESENT", "archived_guard":"RELEASED",
        "live_identity":"UNVERIFIED", "artifact_contents":"UNVERIFIED",
        "migration":"NOT_PERFORMED", "execution":"LOCKED", "holdout":"LOCKED"}
    return report, private


def _snapshot(path):
    """Read and compare only the exact metadata members from this archive opening."""
    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = archive.namelist()
            _require(not any(GUARD + suffix in names for suffix in ("-wal", "-shm", "-journal")),
                     "DATABASE_SIDECAR_PRESENT")
            registry = _json(_read_member(archive, REGISTRY, MAX_MEMBER))
            catalog = _json(_read_member(archive, CATALOG, MAX_MEMBER))
            return _inspect_metadata(registry, catalog, _read_member(archive, GUARD, MAX_DB))
    except PreflightBlocked:
        raise
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,
            sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError):
        # Never expose private paths, SQLite contents or exception payloads.
        raise PreflightBlocked("BACKUP_UNREADABLE_OR_INVALID") from None


def inspect_backup(path):
    """Safe status-only report; saved paths are not access grants."""
    return _snapshot(path)[0]


def compare_backups(backup_path, candidate_path):
    """Compare two explicitly selected snapshots, NOT live filesystem identity.

    A matching pair can be two copies of the same stale backup. This function
    has no ability to attest freshness, stop writers or authorize a cutover.
    """
    left, first = _snapshot(backup_path)
    right, second = _snapshot(candidate_path)
    return _compare(left, first, right, second)


def _compare(left, first, right, second):
    checks = {key: "MATCH" if first[key] == second[key] else "DIFFERENT"
              for key in ("registry", "catalog", "guard", "completions")}
    return {"status":"SNAPSHOT_METADATA_MATCH" if all(v == "MATCH" for v in checks.values())
            else "SNAPSHOT_DIVERGENCE",
            "checks":checks, "backup_completion_total":left["completion_total"],
            "candidate_completion_total":right["completion_total"],
            "freshness":"UNVERIFIED", "live_identity":"UNVERIFIED",
            "artifact_contents":"UNVERIFIED", "old_writer_retirement":"UNVERIFIED",
            "migration":"NOT_PERFORMED", "execution":"LOCKED", "holdout":"LOCKED"}


def _regular_identity(st):
    _require(stat.S_ISREG(st.st_mode)
             and not getattr(st, "st_file_attributes", 0) & 0x400,
             "ORIGIN_UNSUPPORTED_FILE")
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _read_origin_file(path, limit):
    # Only caller-selected, already-authorized local paths. Never follow a
    # registry reference, create a directory, or open an SQLite connection.
    path = Path(path)
    before = _regular_identity(path.lstat())
    _require(0 < before[2] <= limit, "ORIGIN_FILE_SIZE")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        _require(_regular_identity(os.fstat(stream.fileno())) == before,
                 "ORIGIN_CHANGED")
        raw = stream.read(limit + 1)
        _require(len(raw) == before[2] and
                 _regular_identity(os.fstat(stream.fileno())) == before and
                 _regular_identity(path.lstat()) == before, "ORIGIN_CHANGED")
    return before, raw


def _no_sidecars(path):
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            Path(str(path) + suffix).lstat()
        except FileNotFoundError:
            continue
        raise PreflightBlocked("ORIGIN_DATABASE_SIDECAR_PRESENT")


def compare_origin_files(backup_path, *, registry_path, catalog_path, guard_path):
    """Read exact caller-selected origin metadata, with no source DB writes.

    Two bounded reads detect observed changes. Not an atomic cross-file snapshot,
    proof of writer retirement, or permission grant; refuse WAL/journal state.
    The intended executor must supply authorized paths, never guess or resolve
    them from untrusted metadata. Output is status-only.
    """
    try:
        return _compare_origin(backup_path, registry_path, catalog_path, guard_path)[0]
    except PreflightBlocked:
        raise
    except (OSError, ValueError, TypeError, KeyError, OverflowError,
            RecursionError, sqlite3.Error, RuntimeError, NotImplementedError):
        raise PreflightBlocked("ORIGIN_UNREADABLE_OR_INVALID") from None


def _compare_origin(backup_path, registry_path, catalog_path, guard_path):
    left, first = _snapshot(backup_path)
    paths = ((registry_path, MAX_MEMBER), (catalog_path, MAX_MEMBER),
             (guard_path, MAX_DB))
    _no_sidecars(guard_path)
    initial = [_read_origin_file(path, limit) for path, limit in paths]
    _no_sidecars(guard_path)
    final = [_read_origin_file(path, limit) for path, limit in paths]
    _no_sidecars(guard_path)
    _require(initial == final, "ORIGIN_CHANGED")
    raw = tuple(item[1] for item in final)
    right, second = _inspect_metadata(_json(raw[0]), _json(raw[1]), raw[2])
    report = _compare(left, first, right, second)
    report["status"] = ("ORIGIN_METADATA_MATCH" if report["status"] ==
                        "SNAPSHOT_METADATA_MATCH" else "ORIGIN_METADATA_DIVERGENCE")
    report["origin_observation"] = "TWO_READS_MATCH"
    report["atomic_snapshot"] = "UNVERIFIED"
    return report, raw, second


STAGE_MARKER = "migration-stage.json"
STAGE_STATE = {"schema":1, "kind":"INERT_METADATA_STAGE",
               "execution":"LOCKED", "authority":"NONE",
               "artifact_contents":"UNVERIFIED", "migration":"NOT_PERFORMED"}


def stage_metadata(backup_path, destination, *, registry_path, catalog_path,
                   guard_path, approved=False):
    """Create a non-executable metadata package, never a second live database.

    Explicit local staging permission is required independently of cutover.
    Caller supplies the already-authorized source and private destination.
    No dependency execution, artifact copies, live database writes, or lease.
    Even success does not establish retirement, freshness or execution authority.
    """
    _require(approved is True, "STAGING_APPROVAL_REQUIRED")
    try:
        destination = Path(destination)
        _require(destination.is_absolute() and destination.suffix == ".ctl-stage",
                 "INVALID_STAGE_DESTINATION")
        # Use an existing local directory, reject symlink/reparse ancestors.
        for parent in destination.parents:
            st = parent.lstat()
            _require(stat.S_ISDIR(st.st_mode)
                     and not getattr(st, "st_file_attributes", 0) & 0x400,
                     "INVALID_STAGE_DESTINATION")
        _require(not os.path.lexists(destination), "STAGE_ALREADY_EXISTS")
        report, raw, private = _compare_origin(backup_path, registry_path,
                                                catalog_path, guard_path)
        _require(report["status"] == "ORIGIN_METADATA_MATCH", "ORIGIN_DIVERGENCE")
        # A single inert archive rather than any RunGuard-openable SQLite path.
        # Keep exact source bytes, including the original checkpoint text.
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as z:
            for name, data in zip((REGISTRY, CATALOG, GUARD), raw):
                z.writestr(name, data)
            z.writestr(STAGE_MARKER, json.dumps(STAGE_STATE, sort_keys=True))
        payload = buffer.getvalue()
        _, staged = _snapshot(io.BytesIO(payload))
        _require(staged == private, "STAGE_CONTENT_CHANGED")
        # Never replace an existing file; an interrupted write remains inert.
        # Failed readback is not success and never triggers automatic overwrite.
        with destination.open("xb") as stream:
            _require(stream.write(payload) == len(payload), "STAGE_WRITE_INCOMPLETE")
            stream.flush()
            os.fsync(stream.fileno())
        _, reread = _read_origin_file(destination, MAX_DB + 2 * MAX_MEMBER + 65536)
        _require(reread == payload, "STAGE_READBACK_CHANGED")
        with zipfile.ZipFile(io.BytesIO(reread), "r") as z:
            _require(_json(_read_member(z, STAGE_MARKER, MAX_MEMBER)) == STAGE_STATE,
                     "STAGE_MARKER_INVALID")
        _, checked = _snapshot(io.BytesIO(reread))
        _require(checked == private, "STAGE_CONTENT_CHANGED")
        return {**report, "status":"INERT_METADATA_STAGED",
                "stage_readback":"MATCH", "authority":"NONE",
                "execution":"LOCKED", "migration":"NOT_PERFORMED"}
    except PreflightBlocked:
        raise
    except FileExistsError:
        raise PreflightBlocked("STAGE_ALREADY_EXISTS") from None
    except (OSError, ValueError, TypeError, KeyError, OverflowError,
            RecursionError, sqlite3.Error, zipfile.BadZipFile, RuntimeError,
            NotImplementedError):
        raise PreflightBlocked("STAGING_UNAVAILABLE_OR_INCOMPLETE") from None


def inspect_retirement_candidate(stage_path, *, guard_path, retirement_owner):
    """Check a proposed expired-active legacy fence, without installing it.

    This is an observation, not proof of retirement or authority. An older
    client can still release a guard if it knows its owner or ignores protocol;
    genuine retirement and reviewed remote CAS are separate prerequisites.
    No writer, remote call, automatic reconciliation or activation is exposed.
    """
    _require(type(retirement_owner) is str and
             re.fullmatch(r"ctl-retired-[a-f0-9]{32}", retirement_owner) is not None,
             "INVALID_RETIREMENT_OWNER")
    try:
        stage_path = Path(stage_path)
        _require(stage_path.suffix == ".ctl-stage", "INVALID_STAGE_DESTINATION")
        _, raw_stage = _read_origin_file(stage_path, MAX_DB + 2 * MAX_MEMBER + 65536)
        with zipfile.ZipFile(io.BytesIO(raw_stage)) as z:
            _require(_canonical_digest(_json(_read_member(z, STAGE_MARKER, MAX_MEMBER))) ==
                     _canonical_digest(STAGE_STATE), "STAGE_MARKER_INVALID")
        staged_report, staged = _snapshot(io.BytesIO(raw_stage))
        _no_sidecars(guard_path)
        before = _read_origin_file(guard_path, MAX_DB)
        _no_sidecars(guard_path)
        after = _read_origin_file(guard_path, MAX_DB)
        _no_sidecars(guard_path)
        _require(before == after, "ORIGIN_CHANGED")
        counts, observed = _inspect_database(after[1], retirement_owner)
        _require(staged["checkpoint"] == observed["checkpoint"] and
                 staged["completions"] == observed["completions"], "RETIRED_HISTORY_CHANGED")
        return {"status":"RETIREMENT_FENCE_OBSERVED", "checkpoint":"MATCH",
                "completions":"MATCH", "completion_total":sum(counts.values()),
                "staged_completion_total":staged_report["completion_total"],
                "old_writer_retirement":"UNVERIFIED", "remote_lease":"UNVERIFIED",
                "artifact_contents":"UNVERIFIED", "authority":"NONE",
                "execution":"LOCKED", "migration":"NOT_PERFORMED", "holdout":"LOCKED"}
    except PreflightBlocked:
        raise
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,
            sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError):
        raise PreflightBlocked("RETIREMENT_OBSERVATION_UNAVAILABLE") from None
