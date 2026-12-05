"""Private Lab-owned import store. Import is not execution authority.
Legacy paths are retained as opaque evidence, never resolved. No market inputs.
"""
import hashlib
import json
import re
import os
from pathlib import Path
import sqlite3
import stat
import zipfile

import runner_migration_preflight as p

SCHEMA = (
    "CREATE TABLE metadata (name TEXT PRIMARY KEY, raw BLOB NOT NULL)",
    "CREATE TABLE artifacts (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, digest TEXT NOT NULL, size INTEGER NOT NULL, raw BLOB NOT NULL)",
    "CREATE TABLE completed (task TEXT NOT NULL, revision TEXT NOT NULL, owner TEXT NOT NULL, finished TEXT NOT NULL, PRIMARY KEY(task,revision))",
    "CREATE TABLE checkpoint (id INTEGER PRIMARY KEY CHECK(id=1), raw TEXT NOT NULL)",
    "CREATE TABLE import_state (id INTEGER PRIMARY KEY CHECK(id=1), phase TEXT NOT NULL CHECK(phase='IMPORTED_LOCKED'))",
)


# Journal is separate from the immutable imported baseline. It accepts only
# bounded local artificial progress, never arbitrary SQL, paths or science.
JOURNAL_SCHEMA = "CREATE TABLE lab_events (seq INTEGER PRIMARY KEY, operation_id TEXT NOT NULL UNIQUE, raw TEXT NOT NULL, digest TEXT NOT NULL)"
MAX_EVENTS = 64
TERMINAL_SCHEMA = "CREATE TABLE lab_terminals (session_id TEXT PRIMARY KEY, raw TEXT NOT NULL, digest TEXT NOT NULL)"
MAX_TERMINALS = 15
CUTOVER_SCHEMA = "CREATE TABLE lab_cutover (id INTEGER PRIMARY KEY CHECK(id=1), raw TEXT NOT NULL, digest TEXT NOT NULL)"

def _history(raw):
    p._inspect_database(raw)
    db = sqlite3.connect(":memory:")
    try:
        db.deserialize(raw)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        return (db.execute("SELECT checkpoint FROM guard WHERE id=1").fetchone()[0],
                db.execute("SELECT task,revision,owner,finished FROM completed ORDER BY task,revision").fetchall())
    finally:
        db.close()


def _private_path(path):
    path = Path(path)
    p._require(path.is_absolute() and path.name == "research_store.sqlite",
               "INVALID_STORE_PATH")
    for parent in path.parents:
        st = parent.lstat()
        p._require(stat.S_ISDIR(st.st_mode) and
                   not getattr(st, "st_file_attributes", 0) & 0x400, "INVALID_STORE_PATH")
    return path


def _readback(db, verify_artifacts):
    actual = db.execute("SELECT type,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
    base = {("table", sql) for sql in SCHEMA}
    allowed=base | {("table",JOURNAL_SCHEMA),("table",TERMINAL_SCHEMA),("table",CUTOVER_SCHEMA)}
    p._require(base <= set(actual) <= allowed, "STORE_SCHEMA")
    if ("table",CUTOVER_SCHEMA) in actual:
        cutover = _cutover_read(db)
        p._require(cutover["baseline"] == _baseline_binding(db), "LAB_CUTOVER_BASELINE_CHANGED")
    if ("table",TERMINAL_SCHEMA) in actual:
        _terminals(db)
    if ("table",JOURNAL_SCHEMA) in actual:
        _journal(db)
    p._require(db.execute("SELECT id,phase FROM import_state").fetchall() ==
               [(1,"IMPORTED_LOCKED")], "STORE_NOT_COMMITTED")
    meta = dict(db.execute("SELECT name,raw FROM metadata"))
    p._require(set(meta) == {p.REGISTRY,p.CATALOG,p.GUARD}, "STORE_METADATA")
    report, _ = p._inspect_metadata(p._json(meta[p.REGISTRY]),p._json(meta[p.CATALOG]),meta[p.GUARD])
    checkpoint, completed = _history(meta[p.GUARD])
    p._require(db.execute("SELECT id,raw FROM checkpoint").fetchall() == [(1,checkpoint)]
               and db.execute("SELECT task,revision,owner,finished FROM completed ORDER BY task,revision").fetchall() == completed,
               "STORE_HISTORY_CHANGED")
    catalog = p._json(meta[p.CATALOG])["artifacts"]
    rows = db.execute("SELECT id,name,digest,size,length(raw) FROM artifacts ORDER BY name").fetchall()
    p._require(len(rows) == len(catalog), "STORE_ARTIFACTS")
    for rowid,name,digest,size,length in rows:
        entry = catalog.get(name)
        p._require(entry is not None and (digest,size,length) ==
                   (entry["sha256"],entry["size"],entry["size"]), "STORE_ARTIFACTS")
        if verify_artifacts:
            h = hashlib.sha256()
            with db.blobopen("artifacts","raw",rowid,readonly=True) as blob:
                while chunk := blob.read(1024*1024):
                    h.update(chunk)
            p._require(h.hexdigest() == digest, "STORE_ARTIFACT_CHANGED")
    return {"status":"LAB_STORE_IMPORTED_LOCKED", "artifact_count":len(rows),
            "hash_matches":len(rows) if verify_artifacts else 0,
            "completion_total":report["completion_total"], "checkpoint":"MATCH",
            "authority":"NONE","execution":"LOCKED","holdout":"LOCKED",
            "old_writer_retirement":"UNVERIFIED"}


def _import_selected(archive, dest, raw, artifacts, scope, members):
    checkpoint, completed = _history(raw[2])
    fd = os.open(dest, os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    os.close(fd)
    db = sqlite3.connect(dest.as_uri()+"?mode=rw",uri=True,isolation_level=None)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        for sql in SCHEMA:
            db.execute(sql)
        db.executemany("INSERT INTO metadata VALUES (?,?)",zip((p.REGISTRY,p.CATALOG,p.GUARD),raw))
        db.executemany("INSERT INTO completed VALUES (?,?,?,?)",completed)
        db.execute("INSERT INTO checkpoint VALUES (1,?)",(checkpoint,))
        for name in sorted(scope):
            entry = artifacts[name]
            cursor = db.execute("INSERT INTO artifacts(name,digest,size,raw) VALUES (?,?,?,zeroblob(?))",
                                (name,entry["sha256"],entry["size"],entry["size"]))
            with db.blobopen("artifacts","raw",cursor.lastrowid) as blob:
                class Sink:
                    def write(self, chunk):
                        blob.write(chunk)
                        return len(chunk)
                p._stream_output(archive,members[name],entry,Sink())
        db.execute("INSERT INTO import_state VALUES (1,'IMPORTED_LOCKED')")
        report = _readback(db,True)
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
    return report


def import_pair(work_path, outputs_path, destination, *, approved=False, approved_artifacts=()):
    """Import two selected original archives directly; no intermediate bundle."""
    p._require(approved is True,"STORE_APPROVAL_REQUIRED")
    try:
        dest = _private_path(destination)
        p._require(not os.path.lexists(dest),"STORE_ALREADY_EXISTS")
        with zipfile.ZipFile(work_path,"r") as work, zipfile.ZipFile(outputs_path,"r") as outputs:
            _, _, raw, artifacts = p._pair_metadata(work)
            scope = p._selected_scope(approved_artifacts,artifacts)
            p._require(scope == set(artifacts),"FULL_ARTIFACT_SCOPE_REQUIRED")
            members = p._output_members(outputs,artifacts)
            return _import_selected(outputs,dest,raw,artifacts,scope,members)
    except p.PreflightBlocked:
        raise
    except FileExistsError:
        raise p.PreflightBlocked("STORE_ALREADY_EXISTS") from None
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError,
            sqlite3.Error,zipfile.BadZipFile,RuntimeError,NotImplementedError):
        raise p.PreflightBlocked("STORE_UNAVAILABLE_OR_INCOMPLETE") from None


def import_bundle(work_path, bundle_path, destination, *, approved=False, approved_artifacts=()):
    """One-time explicit import to a NEW Lab-managed SQLite store.
    Exclusive create; one transaction; a failed file is never reused/overwritten.
    No registration or activation of scientific jobs.
    """
    p._require(approved is True,"STORE_APPROVAL_REQUIRED")
    try:
        dest = _private_path(destination)
        p._require(not os.path.lexists(dest),"STORE_ALREADY_EXISTS")
        with zipfile.ZipFile(work_path,"r") as work:
            _, private, raw, artifacts = p._pair_metadata(work)
        scope = p._selected_scope(approved_artifacts,artifacts)
        p._require(scope == set(artifacts),"FULL_ARTIFACT_SCOPE_REQUIRED")
        p._require(Path(bundle_path).suffix == ".ctl-bundle","INVALID_STAGE_DESTINATION")
        with zipfile.ZipFile(bundle_path,"r") as staged:
            p._verify_staged_bundle(staged,private,raw,scope)
            members = p._output_members(staged,artifacts)
            report = _import_selected(staged, dest, raw, artifacts, scope, members)
        return report
    except p.PreflightBlocked:
        raise
    except FileExistsError:
        raise p.PreflightBlocked("STORE_ALREADY_EXISTS") from None
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError,
            sqlite3.Error,zipfile.BadZipFile,RuntimeError,NotImplementedError):
        raise p.PreflightBlocked("STORE_UNAVAILABLE_OR_INCOMPLETE") from None


def inspect_store(path, *, verify_artifacts=False, include_cutover_phase=False):
    """Reopen committed Lab-owned data without any Work path or write."""
    try:
        path = _private_path(path)
        p._regular_identity(path.lstat())
        p._no_sidecars(path)
        db = sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            report = _readback(db,verify_artifacts)
            if include_cutover_phase:
                cutover = _cutover_read(db)
                report["cutover_phase"] = cutover["phase"] if cutover else "NONE"
            return report
        finally:
            db.close()
    except p.PreflightBlocked:
        raise
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError,
            sqlite3.Error,RuntimeError,NotImplementedError):
        raise p.PreflightBlocked("STORE_UNAVAILABLE_OR_INCOMPLETE") from None


def _encoded(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=True,allow_nan=False,separators=(",",":"))


def _event(value):
    p._require(type(value) is dict and set(value)=={"operation_id","expected_seq","job_id","kind","step","total","result_digest"},
               "LAB_EVENT_SCHEMA")
    p._require(type(value["operation_id"]) is str and re.fullmatch(r"[0-9a-f]{32}",value["operation_id"]) is not None
               and type(value["job_id"]) is str and re.fullmatch(r"[0-9a-f]{32}",value["job_id"]) is not None,
               "LAB_EVENT_ID")
    p._require(type(value["expected_seq"]) is int and 0<=value["expected_seq"]<MAX_EVENTS
               and type(value["step"]) is int and type(value["total"]) is int
               and 1<=value["total"]<=8 and 0<=value["step"]<=value["total"], "LAB_EVENT_RANGE")
    kind=value["kind"]
    digest=value["result_digest"]
    p._require((kind=="START" and value["step"]==0 and digest is None)
               or (kind=="CHECKPOINT" and 0<value["step"]<value["total"] and digest is None)
               or (kind=="RESULT" and value["step"]==value["total"] and type(digest) is str
                   and re.fullmatch(r"[0-9a-f]{64}",digest) is not None), "LAB_EVENT_KIND")
    return value


def _advance(previous, event, completed):
    if previous is None or previous["kind"]=="RESULT":
        p._require(event["kind"]=="START" and event["job_id"] not in completed,"LAB_EVENT_ORDER")
    else:
        p._require(event["job_id"]==previous["job_id"] and event["total"]==previous["total"]
                   and event["step"]==previous["step"]+1 and event["kind"]!="START","LAB_EVENT_ORDER")
    if event["kind"]=="RESULT":
        completed.add(event["job_id"])


def _journal(db):
    present=db.execute("SELECT 1 FROM sqlite_master WHERE name='lab_events'").fetchone()
    if not present:
        return []
    rows=db.execute("SELECT seq,operation_id,raw,digest FROM lab_events ORDER BY seq LIMIT ?",(MAX_EVENTS+1,)).fetchall()
    p._require(len(rows)<=MAX_EVENTS,"LAB_EVENT_LIMIT")
    events=[]
    completed=set()
    previous_digest="0"*64
    for seq,op,raw,digest in rows:
        p._require(type(raw) is str and len(raw)<=1024,"LAB_EVENT_SCHEMA")
        event=_event(p._json(raw))
        p._require(seq==len(events)+1 and event["expected_seq"]==seq-1
                   and event["operation_id"]==op and _encoded(event)==raw
                   and hashlib.sha256((previous_digest+raw).encode("ascii")).hexdigest()==digest,
                   "LAB_JOURNAL_CHANGED")
        _advance(events[-1] if events else None,event,completed)
        events.append(event)
        previous_digest=digest
    return events


def progress_status(path, *, authorized):
    """Local trusted-host read. Return only fixed counters, never imported data."""
    p._require(authorized() is True,"LAB_ACCESS_DENIED")
    try:
        path=_private_path(path)
        p._regular_identity(path.lstat())
        p._no_sidecars(path)
        db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            _readback(db,False)
            events=_journal(db)
            p._require(authorized() is True,"LAB_ACCESS_DENIED")
            return _progress(events)
        finally:
            db.close()
    except p.PreflightBlocked:
        raise
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,RuntimeError,RecursionError,OverflowError):
        raise p.PreflightBlocked("LAB_STORE_UNAVAILABLE") from None


def _progress(events):
    last=events[-1] if events else None
    return {"scope":"SYNTHETIC_ONLY","saved_events":len(events),
            "completed_jobs":sum(e["kind"]=="RESULT" for e in events),
            "phase":last["kind"] if last else "IDLE",
            "step":last["step"] if last else 0,"total":last["total"] if last else 0,
            "execution":"LOCKED","holdout":"LOCKED"}


def save_progress(path, event, *, authorized):
    """Trusted Lab host only. Fixed artificial events; no scientific authority.
    Callback must be supplied by host, not a request flag. SQLite serializes
    competing writers; retries with the exact operation ID are idempotent.
    """
    p._require(authorized() is True,"LAB_ACCESS_DENIED")
    event=_event(event)
    raw=_encoded(event)
    try:
        path=_private_path(path)
        p._regular_identity(path.lstat())
        p._no_sidecars(path)
        db=sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,isolation_level=None,timeout=2)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            _readback(db,False)
            p._require(authorized() is True,"LAB_ACCESS_DENIED")
            events=_journal(db)
            for prior in events:
                if prior["operation_id"]==event["operation_id"]:
                    p._require(_encoded(prior)==raw,"LAB_OPERATION_REBIND")
                    db.rollback()
                    return {**_progress(events),"receipt":"REPLAY","operation_seq":prior["expected_seq"]+1}
            p._require(len(events)<MAX_EVENTS and event["expected_seq"]==len(events),"LAB_EVENT_STALE")
            _advance(events[-1] if events else None,event,{e["job_id"] for e in events if e["kind"]=="RESULT"})
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='lab_events'").fetchone():
                db.execute(JOURNAL_SCHEMA)
            last=db.execute("SELECT digest FROM lab_events ORDER BY seq DESC LIMIT 1").fetchone()
            digest=hashlib.sha256(((last[0] if last else "0"*64)+raw).encode("ascii")).hexdigest()
            db.execute("INSERT INTO lab_events VALUES (?,?,?,?)",(len(events)+1,event["operation_id"],raw,digest))
            verified=_journal(db)
            p._require(authorized() is True,"LAB_ACCESS_DENIED")
            db.commit()
            return {**_progress(verified),"receipt":"SAVED","operation_seq":len(verified)}
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
    except p.PreflightBlocked:
        raise
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,RuntimeError,RecursionError,OverflowError):
        raise p.PreflightBlocked("LAB_STORE_UNAVAILABLE") from None


def _terminal(value):
    p._require(type(value) is dict and set(value)=={"state","completed_cycles","reason","scope",
        "computation","scientific_evaluation","independent_review","research_access","holdout"},
        "LAB_TERMINAL_SCHEMA")
    p._require(value["scope"]=="LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY"
        and value["computation"]=="SHARED_FIXED_FIXTURE_ONLY"
        and value["scientific_evaluation"]=="NOT_PERFORMED"
        and value["independent_review"]=="UNVERIFIED"
        and value["research_access"]==value["holdout"]=="LOCKED"
        and type(value["completed_cycles"]) is int and 0<=value["completed_cycles"]<=2
        and ((value["state"]=="COMPLETE" and value["completed_cycles"]==2 and value["reason"]=="FINITE_CYCLE_BUDGET")
             or (value["state"]=="STOPPED" and value["reason"]=="EVALUATOR_STOP" and value["completed_cycles"]>=1)
             or (value["state"]=="STOPPED" and value["reason"] in
                 ("NO_PROPOSAL","DUPLICATE_QUESTION","REVISION_STOP","FINAL_STOP_FAILED","FINAL_STOP_UNCERTAIN")
                 and value["completed_cycles"]<=1)), "LAB_TERMINAL_SCOPE")
    return value


def _terminals(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='lab_terminals'").fetchone():
        return {}
    rows=db.execute("SELECT session_id,raw,digest FROM lab_terminals ORDER BY session_id LIMIT ?",(MAX_TERMINALS+1,)).fetchall()
    p._require(len(rows)<=MAX_TERMINALS,"LAB_TERMINAL_LIMIT")
    result={}
    for sid,raw,sha in rows:
        p._require(type(sid) is str and re.fullmatch(r"[0-9a-f]{32}",sid) is not None
                   and type(raw) is str and len(raw)<=2048,"LAB_TERMINAL_SCHEMA")
        value=_terminal(p._json(raw))
        p._require(_encoded(value)==raw and hashlib.sha256(raw.encode("ascii")).hexdigest()==sha,
                   "LAB_TERMINAL_CHANGED")
        result[sid]=value
    return result


def _baseline_binding(db):
    return p._canonical_digest([(name,hashlib.sha256(raw).hexdigest())
        for name,raw in db.execute("SELECT name,raw FROM metadata ORDER BY name")])


def store_binding(path, *, require_capacity=False):
    """Local private identity of the immutable imported baseline."""
    path=_private_path(path)
    p._regular_identity(path.lstat())
    p._no_sidecars(path)
    db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        _readback(db,False)
        if require_capacity:
            p._require(len(_terminals(db)) < MAX_TERMINALS,"LAB_TERMINAL_LIMIT")
        return _baseline_binding(db)
    finally:
        db.close()


def saved_terminal_status(path, session_id, value, *, expected_binding):
    """Trusted local read-only comparison. Never returns private values."""
    try:
        path=_private_path(path)
        p._regular_identity(path.lstat())
        p._no_sidecars(path)
        p._require(_hex_id(session_id,32),"LAB_EVENT_ID")
        raw=_encoded(_terminal(value))
        db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=2)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            _readback(db,False)
            p._require(_baseline_binding(db)==expected_binding,"LAB_STORE_BINDING_CHANGED")
            saved=_terminals(db)
            p._no_sidecars(path)
            if session_id not in saved:
                return "NOT_SAVED"
            return "SAVED" if _encoded(saved[session_id])==raw else "UNKNOWN"
        finally:
            db.close()
    except Exception:
        return "UNKNOWN"


def save_terminal(path, session_id, value, *, authorized, expected_binding=None):
    """Store a trusted fixed synthetic terminal receipt; no new execution grant."""
    p._require(authorized() is True,"LAB_ACCESS_DENIED")
    p._require(type(session_id) is str and re.fullmatch(r"[0-9a-f]{32}",session_id) is not None,"LAB_EVENT_ID")
    raw=_encoded(_terminal(value))
    try:
        path=_private_path(path)
        p._regular_identity(path.lstat())
        p._no_sidecars(path)
        db=sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,isolation_level=None,timeout=2)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            _readback(db,False)
            p._require(authorized() is True,"LAB_ACCESS_DENIED")
            p._require(expected_binding is None or _baseline_binding(db)==expected_binding,"LAB_STORE_BINDING_CHANGED")
            saved=_terminals(db)
            if session_id in saved:
                p._require(_encoded(saved[session_id])==raw,"LAB_TERMINAL_REBIND")
                db.rollback()
                return {"receipt":"REPLAY","saved_terminals":len(saved),"execution":"LOCKED"}
            p._require(len(saved)<MAX_TERMINALS,"LAB_TERMINAL_LIMIT")
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='lab_terminals'").fetchone():
                db.execute(TERMINAL_SCHEMA)
            db.execute("INSERT INTO lab_terminals VALUES (?,?,?)",
                       (session_id,raw,hashlib.sha256(raw.encode("ascii")).hexdigest()))
            verified=_terminals(db)
            p._require(authorized() is True,"LAB_ACCESS_DENIED")
            db.commit()
            return {"receipt":"SAVED","saved_terminals":len(verified),"execution":"LOCKED"}
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
    except p.PreflightBlocked:
        raise
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,RuntimeError,RecursionError,OverflowError):
        raise p.PreflightBlocked("LAB_STORE_UNAVAILABLE") from None


# Authority transition contract. The only possible new remote state is a
# generation-1 LOCKED fence, never a scientific grant. No network here.
def _hex_id(value, size):
    return type(value) is str and re.fullmatch("[0-9a-f]{%d}"%size,value) is not None


def _idle_legacy(value):
    return (type(value) is dict and type(value.get("schema_version")) is int
            and value["schema_version"]==1 and value.get("status")=="idle"
            and "owner" in value and value["owner"] is None
            and value.get("task_ids")==[] and "expires_utc" in value and value["expires_utc"] is None)


def _fence(intent):
    return {"schema_version":2,"status":"fenced_locked","generation":1,
            "cutover_id":intent["cutover_id"],"owner":None,"task_ids":[],
            "expires_utc":None,"research_access":"LOCKED","holdout":"LOCKED"}


def _cutover_read(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='lab_cutover'").fetchone():
        return None
    rows=db.execute("SELECT id,raw,digest FROM lab_cutover").fetchall()
    p._require(len(rows)==1 and rows[0][0]==1,"LAB_CUTOVER_RECORD")
    _,raw,sha=rows[0]
    p._require(type(raw) is str and len(raw)<=2048 and _hex_id(sha,64),"LAB_CUTOVER_RECORD")
    value=p._json(raw)
    p._require(type(value) is dict and set(value)=={"cutover_id","baseline","legacy_blob","legacy_digest",
        "retirement_digest","phase","fenced_blob"} and _encoded(value)==raw
        and hashlib.sha256(raw.encode("ascii")).hexdigest()==sha,"LAB_CUTOVER_RECORD")
    p._require(_hex_id(value["cutover_id"],32) and _hex_id(value["baseline"],64)
        and _hex_id(value["legacy_blob"],40) and _hex_id(value["legacy_digest"],64)
        and _hex_id(value["retirement_digest"],64)
        and ((value["phase"] in ("PREPARED","REQUESTED") and value["fenced_blob"] is None)
             or (value["phase"]=="FENCED_LOCKED" and _hex_id(value["fenced_blob"],40)
                 and value["fenced_blob"]!=value["legacy_blob"])),"LAB_CUTOVER_RECORD")
    return value


def _cutover_write(db,value):
    raw=_encoded(value)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='lab_cutover'").fetchone():
        db.execute(CUTOVER_SCHEMA)
    db.execute("INSERT INTO lab_cutover VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET raw=excluded.raw,digest=excluded.digest",
               (raw,hashlib.sha256(raw.encode("ascii")).hexdigest()))
    p._require(_cutover_read(db)==value,"LAB_CUTOVER_RECORD")


def _cutover_tx(path, action):
    path=_private_path(path)
    p._regular_identity(path.lstat())
    p._no_sidecars(path)
    db=sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,isolation_level=None,timeout=2)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        _readback(db,False)
        value=action(db,_cutover_read(db))
        db.commit()
        return value
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def prepare_cutover(path, *, cutover_id, legacy_blob, legacy, retirement_digest, authorized, retired):
    """Record immutable local intent; no remote mutation, no authority.
    Trusted host callbacks must independently validate retirement evidence.
    An idle shared lease or an archived released guard alone is insufficient.
    """
    p._require(authorized() is True and retired(retirement_digest) is True,"LAB_CUTOVER_CONSENT")
    p._require(_hex_id(cutover_id,32) and _hex_id(legacy_blob,40)
               and _hex_id(retirement_digest,64) and _idle_legacy(legacy),"LAB_CUTOVER_LEGACY")
    def action(db,prior):
        p._require(authorized() is True and retired(retirement_digest) is True,"LAB_CUTOVER_CONSENT")
        value=dict(cutover_id=cutover_id,baseline=_baseline_binding(db),legacy_blob=legacy_blob,
                   legacy_digest=p._canonical_digest(legacy),retirement_digest=retirement_digest,
                   phase="PREPARED",fenced_blob=None)
        if prior is not None:
            p._require(prior==value,"LAB_CUTOVER_ALREADY_BOUND")
        else:
            _cutover_write(db,value)
        return _fence(value)
    return _cutover_tx(path,action)


def cutover_status(path):
    """Read-only local state; no private identity hashes returned."""
    path=_private_path(path)
    p._regular_identity(path.lstat())
    p._no_sidecars(path)
    db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        _readback(db,False)
        prior=_cutover_read(db)
        return {"phase":prior["phase"] if prior else "NONE",
                "authority":"NONE","execution":"LOCKED","holdout":"LOCKED"}
    finally:
        db.close()


def fence_once(path, *, observe, compare_and_swap, authorized, retired):
    """One trusted-host CAS attempt. Intent precedes mutation, no retry.
    observe() returns (blob_sha, record); compare_and_swap(expected_blob,record)
    must be an atomic CAS. Neither callback is supplied by an AI request.
    Actual deployment binding is deliberately absent.
    """
    def request(db,prior):
        p._require(prior is not None and prior["phase"]=="PREPARED","LAB_CUTOVER_NO_RETRY")
        p._require(authorized() is True and retired(prior["retirement_digest"]) is True
                   and _baseline_binding(db)==prior["baseline"],"LAB_CUTOVER_CONSENT")
        blob,record=observe()
        p._require(blob==prior["legacy_blob"] and _idle_legacy(record)
                   and p._canonical_digest(record)==prior["legacy_digest"],"LAB_CUTOVER_STALE")
        p._require(authorized() is True and retired(prior["retirement_digest"]) is True,"LAB_CUTOVER_CONSENT")
        value=dict(prior,phase="REQUESTED")
        _cutover_write(db,value)
        return value
    intent=_cutover_tx(path,request)
    p._require(authorized() is True and retired(intent["retirement_digest"]) is True,"LAB_CUTOVER_CONSENT")
    # A lost response leaves REQUESTED and may only be reconciled by observation.
    compare_and_swap(intent["legacy_blob"],_fence(intent))
    return reconcile_fence(path,observe=observe,authorized=authorized,retired=retired)


def reconcile_fence(path, *, observe, authorized, retired):
    """No CAS or computation on recovery; verify an exact observed fence."""
    def reconcile(db,prior):
        p._require(prior is not None and prior["phase"] in ("REQUESTED","FENCED_LOCKED"),"LAB_CUTOVER_NOT_REQUESTED")
        p._require(authorized() is True and retired(prior["retirement_digest"]) is True
                   and _baseline_binding(db)==prior["baseline"],"LAB_CUTOVER_CONSENT")
        blob,record=observe()
        p._require(_hex_id(blob,40) and blob!=prior["legacy_blob"]
                   and p._canonical_digest(record)==p._canonical_digest(_fence(prior)),"LAB_CUTOVER_UNCERTAIN")
        p._require(authorized() is True and retired(prior["retirement_digest"]) is True,"LAB_CUTOVER_CONSENT")
        if prior["phase"]=="FENCED_LOCKED":
            p._require(prior["fenced_blob"]==blob,"LAB_CUTOVER_FENCE_CHANGED")
        else:
            _cutover_write(db,dict(prior,phase="FENCED_LOCKED",fenced_blob=blob))
        return {"phase":"FENCED_LOCKED","authority":"NONE","execution":"LOCKED","holdout":"LOCKED"}
    return _cutover_tx(path,reconcile)
