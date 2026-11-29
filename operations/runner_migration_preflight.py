"""Read-only inspection of a user-selected legacy research backup.
No extraction, path resolution from private metadata, migration, lease or execution.
The report is deliberately status-only; a backup is not the authoritative DB.
"""
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path, PureWindowsPath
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


def _windows_open_identity(fd):
    # Windows CRT fstat and path lstat can expose different inode/device
    # metadata. Use the native 128-bit identity on the actual open handles.
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class FileIdInfo(ctypes.Structure):
        _fields_ = [("volume", ctypes.c_ulonglong),
                    ("identifier", ctypes.c_ubyte * 16)]

    class AttributeTagInfo(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]

    query = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
    query.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    query.restype = wintypes.BOOL
    handle = msvcrt.get_osfhandle(fd)
    identity = FileIdInfo()
    attributes = AttributeTagInfo()
    for kind, value in ((18, identity), (9, attributes)):
        if not query(handle, kind, ctypes.byref(value), ctypes.sizeof(value)):
            raise OSError(ctypes.get_last_error(), "Windows file identity unavailable")
    _require(not attributes.attributes & 0x400 and any(identity.identifier),
             "ORIGIN_UNSUPPORTED_FILE")
    return identity.volume, bytes(identity.identifier)


def _read_origin_file(path, limit):
    # Only caller-selected, already-authorized local paths. Never follow a
    # registry reference, create a directory, or open an SQLite connection.
    path = Path(path)
    before = _regular_identity(path.lstat())
    _require(0 < before[2] <= limit, "ORIGIN_FILE_SIZE")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        opened = _regular_identity(os.fstat(stream.fileno()))
        if os.name == "nt":
            # Compare same-API observations, not incompatible path/CRT IDs.
            _require(opened[2] == before[2], "ORIGIN_CHANGED")
            identity = _windows_open_identity(stream.fileno())
        else:
            _require(opened == before, "ORIGIN_CHANGED")
            identity = None
        raw = stream.read(limit + 1)
        _require(len(raw) == before[2] and
                 _regular_identity(os.fstat(stream.fileno())) == opened and
                 _regular_identity(path.lstat()) == before, "ORIGIN_CHANGED")
        if os.name == "nt":
            # Reopen the path while the original handle is still live.
            # Never accept a different object merely because sizes match.
            other = os.open(path, flags)
            try:
                _require(_windows_open_identity(other) == identity and
                         _windows_open_identity(stream.fileno()) == identity and
                         _regular_identity(os.fstat(other)) == opened and
                         _regular_identity(path.lstat()) == before, "ORIGIN_CHANGED")
            finally:
                os.close(other)
    return before + (identity,), raw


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


# Local archive-pair import preparation. No archive paths are used as OS paths.
OUTPUT_ROOT = "outputs/"
BUNDLE_MARKER = "migration-bundle.json"
BUNDLE_STATE = {"schema":1,"kind":"INERT_REGISTERED_OUTPUTS_BUNDLE",
                "execution":"LOCKED","authority":"NONE","migration":"NOT_PERFORMED"}
MAX_OUTPUT_TOTAL = 512 * 1024 * 1024
MAX_OUTPUT_MEMBERS = 10000


def _pair_metadata(z):
    _require(not any(GUARD + suffix in z.namelist() for suffix in
                     ("-wal","-shm","-journal")), "DATABASE_SIDECAR_PRESENT")
    raw = tuple(_read_member(z, name, limit) for name, limit in
                ((REGISTRY,MAX_MEMBER),(CATALOG,MAX_MEMBER),(GUARD,MAX_DB)))
    catalog = _json(raw[1])
    report, private = _inspect_metadata(_json(raw[0]), catalog, raw[2])
    artifacts = catalog["artifacts"]
    names = set()
    for name, entry in artifacts.items():
        path = PureWindowsPath(entry["path"])
        _require(type(name) is str and
                 re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}", name) is not None
                 and not name.endswith(".") and path.is_absolute()
                 and path.parent.name == "outputs" and path.name == name
                 and name.casefold() not in names, "UNSUPPORTED_ARTIFACT_REFERENCE")
        names.add(name.casefold())
    _require(sum(entry["size"] for entry in artifacts.values()) <= MAX_OUTPUT_TOTAL,
             "OUTPUT_SIZE_LIMIT")
    return report, private, raw, artifacts


def _output_members(z, artifacts):
    _require(len(z.infolist()) <= MAX_OUTPUT_MEMBERS, "OUTPUT_MEMBER_LIMIT")
    lookup = {}
    for item in z.infolist():
        lookup.setdefault(item.filename.casefold(), []).append(item)
    selected = {}
    for name, entry in artifacts.items():
        expected = OUTPUT_ROOT + name
        matches = lookup.get(expected.casefold(), [])
        _require(len(matches) == 1 and matches[0].filename == expected,
                 "OUTPUT_MISSING_OR_AMBIGUOUS")
        item = matches[0]
        mode = stat.S_IFMT(item.external_attr >> 16)
        _require(not item.is_dir() and mode in (0, stat.S_IFREG)
                 and not item.flag_bits & 1 and item.file_size == entry["size"],
                 "OUTPUT_MEMBER_INVALID")
        selected[name] = item
    return selected


def _stream_output(z, item, expected, sink=None):
    digest = hashlib.sha256()
    count = 0
    with z.open(item) as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            count += len(chunk)
            _require(count <= expected["size"], "OUTPUT_SIZE_CHANGED")
            digest.update(chunk)
            if sink is not None:
                _require(sink.write(chunk) == len(chunk), "OUTPUT_WRITE_INCOMPLETE")
    _require(count == expected["size"] and digest.hexdigest() == expected["sha256"],
             "OUTPUT_DIGEST_MISMATCH")


def _selected_scope(approved_artifacts, artifacts):
    # Caller must supply the reviewed explicit scope; suffix alone is not consent.
    _require(type(approved_artifacts) in (list, tuple, set, frozenset)
             and all(type(x) is str for x in approved_artifacts),
             "INVALID_ARTIFACT_SCOPE")
    scope = set(approved_artifacts)
    _require(len(scope) == len(approved_artifacts) and scope <= set(artifacts),
             "INVALID_ARTIFACT_SCOPE")
    return scope


def inspect_output_backup(work_path, outputs_path, *, approved_artifacts=()):
    """Check catalog entries and hash only explicitly approved artifact contents.

    Opaque byte hashing, no parsing or market/holdout evaluation. The caller
    must review rights and scope before choosing names; extras are never read.
    No extraction, local path resolution, or authority effect.
    """
    try:
        with zipfile.ZipFile(work_path) as work, zipfile.ZipFile(outputs_path) as outputs:
            report, _, _, artifacts = _pair_metadata(work)
            selected = _output_members(outputs, artifacts)
            scope = _selected_scope(approved_artifacts, artifacts)
            for name in sorted(scope):
                _stream_output(outputs, selected[name], artifacts[name])
            return {**report, "status":"REGISTERED_OUTPUTS_CHECKED",
                    "size_matches":len(selected),"hash_matches":len(scope),
                    "hash_pending":len(selected)-len(scope),
                    "extra_members":sum(not i.is_dir() for i in outputs.infolist())-len(selected),
                    "artifact_contents":"ALL_HASH_MATCH" if scope == set(artifacts)
                    else "PARTIAL_OR_UNVERIFIED", "authority":"NONE"}
    except PreflightBlocked:
        raise
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,
            sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError):
        raise PreflightBlocked("OUTPUT_BACKUP_UNREADABLE_OR_INVALID") from None


def _verify_staged_bundle(staged, private, raw, scope):
    _, current, staged_raw, catalog = _pair_metadata(staged)
    _require(current == private and staged_raw == raw, "STAGE_CONTENT_CHANGED")
    _require(_canonical_digest(_json(_read_member(staged, BUNDLE_MARKER, MAX_MEMBER))) ==
             _canonical_digest(BUNDLE_STATE), "STAGE_MARKER_INVALID")
    _require(set(staged.namelist()) == {REGISTRY, CATALOG, GUARD, BUNDLE_MARKER} |
             {OUTPUT_ROOT + name for name in scope}
             and len(staged.infolist()) == 4 + len(scope), "STAGE_CONTENT_CHANGED")
    verified = _output_members(staged, catalog)
    for name in sorted(scope):
        _stream_output(staged, verified[name], catalog[name])


def inspect_staged_bundle(work_path, bundle_path, *, approved_artifacts=()):
    """Reopen an inert bundle against its separately retained original backup.

    Byte identity at the reviewed scope is not live freshness, retirement,
    authorization, or a scientific execution qualification. No writes.
    """
    try:
        with zipfile.ZipFile(work_path, "r") as work:
            report, private, raw, artifacts = _pair_metadata(work)
        scope = _selected_scope(approved_artifacts, artifacts)
        _require(scope == set(artifacts), "FULL_ARTIFACT_SCOPE_REQUIRED")
        _require(Path(bundle_path).suffix == ".ctl-bundle", "INVALID_STAGE_DESTINATION")
        with zipfile.ZipFile(bundle_path, "r") as staged:
            _verify_staged_bundle(staged, private, raw, scope)
        return {**report, "status":"INERT_BACKUP_BUNDLE_REOPENED",
                "size_matches":len(scope), "hash_matches":len(scope), "hash_pending":0,
                "artifact_contents":"ALL_HASH_MATCH", "stage_readback":"MATCH",
                "freshness":"UNVERIFIED", "old_writer_retirement":"UNVERIFIED",
                "authority":"NONE", "execution":"LOCKED", "migration":"NOT_PERFORMED"}
    except PreflightBlocked:
        raise
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,
            sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError):
        raise PreflightBlocked("BUNDLE_UNAVAILABLE_OR_INCOMPLETE") from None


def stage_backup_pair(work_path, outputs_path, destination, *,
                      approved_artifacts=(), approved=False):
    """Prepare one inert local bundle, only with separately approved full scope.

    No loose DB, original DB write, executable, dependency installation or
    runtime registration. The source archives are opened read-only. A failed
    creation remains inert and must be reconciled, never auto-overwritten.
    """
    _require(approved is True, "STAGING_APPROVAL_REQUIRED")
    try:
        destination = Path(destination)
        _require(destination.is_absolute() and destination.suffix == ".ctl-bundle",
                 "INVALID_STAGE_DESTINATION")
        for parent in destination.parents:
            st = parent.lstat()
            _require(stat.S_ISDIR(st.st_mode)
                     and not getattr(st, "st_file_attributes", 0) & 0x400,
                     "INVALID_STAGE_DESTINATION")
        _require(not os.path.lexists(destination), "STAGE_ALREADY_EXISTS")
        with zipfile.ZipFile(work_path) as work, zipfile.ZipFile(outputs_path) as outputs:
            report, private, raw, artifacts = _pair_metadata(work)
            selected = _output_members(outputs, artifacts)
            scope = _selected_scope(approved_artifacts, artifacts)
            _require(scope == set(artifacts), "FULL_ARTIFACT_SCOPE_REQUIRED")
            # No registration; metadata bytes and outputs are kept unchanged.
            # No compression to avoid repeated expensive recompression.
            with destination.open("xb") as stream:
                with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_STORED) as out:
                    for name, data in zip((REGISTRY,CATALOG,GUARD),raw):
                        out.writestr(name,data)
                    for name in sorted(scope):
                        with out.open(OUTPUT_ROOT+name,"w") as sink:
                            _stream_output(outputs,selected[name],artifacts[name],sink)
                    out.writestr(BUNDLE_MARKER,json.dumps(BUNDLE_STATE,sort_keys=True))
                stream.flush()
                os.fsync(stream.fileno())
        with zipfile.ZipFile(destination) as staged:
            _verify_staged_bundle(staged, private, raw, scope)
        return {**report,"status":"INERT_BACKUP_BUNDLE_STAGED",
                "size_matches":len(scope),"hash_matches":len(scope),"hash_pending":0,
                "artifact_contents":"ALL_HASH_MATCH","stage_readback":"MATCH",
                "freshness":"UNVERIFIED","old_writer_retirement":"UNVERIFIED",
                "authority":"NONE","execution":"LOCKED","migration":"NOT_PERFORMED"}
    except PreflightBlocked:
        raise
    except FileExistsError:
        raise PreflightBlocked("STAGE_ALREADY_EXISTS") from None
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,
            sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError):
        raise PreflightBlocked("BUNDLE_UNAVAILABLE_OR_INCOMPLETE") from None


def local_import_main(argv=None):
    """Local qualification entry point; never register or activate research.

    A whole registered-output scope is an explicit operator choice, not
    implied by selecting the archives. No network or arbitrary commands.
    """
    import argparse

    class Parser(argparse.ArgumentParser):
        def error(self, message):
            # Avoid echoing caller-supplied private file paths.
            self.exit(2, "INVALID_LOCAL_IMPORT_ARGUMENTS\n")

    parser = Parser(description="Prepare and verify a locked legacy research backup.")
    parser.add_argument("--work", required=True)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--outputs")
    inputs.add_argument("--reopen", metavar="PRIVATE_CTL_BUNDLE")
    parser.add_argument("--verify-registered", action="store_true",
                        help="Approve opaque hashing of all reviewed registered outputs")
    parser.add_argument("--prepare", metavar="PRIVATE_CTL_BUNDLE")
    parser.add_argument("--approve-staging", action="store_true")
    args = parser.parse_args(argv)
    try:
        _require(bool(args.prepare) == args.approve_staging,
                 "STAGING_APPROVAL_REQUIRED")
        _require(not args.reopen or (not args.prepare and not args.approve_staging),
                 "INVALID_LOCAL_IMPORT_ARGUMENTS")
        _require(not (args.prepare or args.reopen) or args.verify_registered,
                 "FULL_ARTIFACT_SCOPE_REQUIRED")
        scope = ()
        if args.verify_registered:
            with zipfile.ZipFile(args.work) as work:
                _, _, _, artifacts = _pair_metadata(work)
                # Explicit local operator approval for this reviewed backup
                # convention. No unregistered members, source market archive,
                # or dependency code is selected.
                scope = tuple(sorted(artifacts))
        if args.reopen:
            report = inspect_staged_bundle(args.work, args.reopen, approved_artifacts=scope)
        elif args.prepare:
            report = stage_backup_pair(args.work,args.outputs,args.prepare,
                                       approved_artifacts=scope,approved=True)
        else:
            report = inspect_output_backup(args.work,args.outputs,
                                           approved_artifacts=scope)
        print(json.dumps(report,sort_keys=True,ensure_ascii=True))
        return 0
    except PreflightBlocked as exc:
        print(json.dumps({"status":"BLOCKED","reason":str(exc),
                          "authority":"NONE","execution":"LOCKED",
                          "holdout":"LOCKED","migration":"NOT_PERFORMED"}))
        return 3
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,
            sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError):
        print(json.dumps({"status":"BLOCKED","reason":"LOCAL_IMPORT_UNAVAILABLE",
                          "authority":"NONE","execution":"LOCKED",
                          "holdout":"LOCKED","migration":"NOT_PERFORMED"}))
        return 3


if __name__ == "__main__":
    raise SystemExit(local_import_main())
