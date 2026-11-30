"""Private Lab-owned import store. Import is not execution authority.
Legacy paths are retained as opaque evidence, never resolved. No market inputs.
"""
import hashlib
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
    p._require(set(actual) == {("table", sql) for sql in SCHEMA}, "STORE_SCHEMA")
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


def inspect_store(path, *, verify_artifacts=False):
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
            return _readback(db,verify_artifacts)
        finally:
            db.close()
    except p.PreflightBlocked:
        raise
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError,
            sqlite3.Error,RuntimeError,NotImplementedError):
        raise p.PreflightBlocked("STORE_UNAVAILABLE_OR_INCOMPLETE") from None
