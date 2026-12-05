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
