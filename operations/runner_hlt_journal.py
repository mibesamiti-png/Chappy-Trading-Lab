"""HLT v1 local engineering journal; not the scientific shared DB or a grant.

Trusted host supplies an already verified request and current consent.
Explicit provisioning only; ordinary opens never recreate a missing journal.
No transport, kernel execution, key material or external data access here.
"""
import os
import re
import sqlite3
import stat
from contextlib import contextmanager

from runner_job_controller import _directory
from runner_hlt_wire import canonical, decode, digest, LIMIT

NAME = 'hlt_mutations.local.sqlite3'


def _hex(value, length):
    return type(value) is str and re.fullmatch('[0-9a-f]{%d}' % length, value) is not None


def _count(value):
    return type(value) is int and 1 <= value <= 40


def _path(root):
    return _directory(root) / NAME


def provision(root, pairing_id, session_id, max_ticks):
    """Trusted initial setup only, separately authorized; never overwrite."""
    if not _hex(pairing_id, 32) or not _hex(session_id, 32) or not _count(max_ticks):
        raise ValueError('HLT_JOURNAL_BINDING')
    path = _path(root)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    with _connection(root, write=True) as db:
        db.execute('CREATE TABLE identity (pairing TEXT, session TEXT, ceiling INTEGER, last_clock INTEGER)')
        db.execute('INSERT INTO identity VALUES (?,?,?,0)', (pairing_id, session_id, max_ticks))
        db.execute('CREATE TABLE mutation (seq INTEGER PRIMARY KEY, request_id TEXT UNIQUE NOT NULL, '
                   'request_sha TEXT NOT NULL, receipt BLOB, receipt_sha TEXT)')
        db.execute('CREATE TABLE seen_request (request_id TEXT PRIMARY KEY, issued INTEGER NOT NULL)')
        db.execute('CREATE TABLE replay_clock (last_clock INTEGER NOT NULL)')
        db.execute('INSERT INTO replay_clock VALUES (0)')


@contextmanager
def _connection(root, *, write=False):
    with _connection_path(_path(root),write=write) as db:
        yield db


@contextmanager
def _connection_path(path, *, write=False):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ValueError('HLT_JOURNAL_FILE')
    db = sqlite3.connect(path.as_uri() + ('?mode=rw' if write else '?mode=ro'), uri=True,
                         timeout=2, isolation_level=None)
    try:
        if write:
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
        else:
            db.execute('BEGIN')
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def _inspect(db, pairing_id, session_id):
    rows = db.execute('SELECT pairing,session,ceiling,last_clock FROM identity').fetchall()
    if len(rows) != 1 or rows[0][:2] != (pairing_id, session_id):
        raise ValueError('HLT_JOURNAL_BINDING')
    ceiling, clock = rows[0][2:]
    if not _count(ceiling) or type(clock) is not int or clock < 0:
        raise ValueError('HLT_JOURNAL_CHANGED')
    ledger = db.execute('SELECT seq,request_id,request_sha,receipt,receipt_sha '
                        'FROM mutation ORDER BY seq').fetchall()
    if len(ledger) > ceiling:
        raise ValueError('HLT_JOURNAL_CHANGED')
    for i, (seq, rid, sha, raw, saved_sha) in enumerate(ledger, 1):
        if seq != i or not _hex(rid, 32) or not _hex(sha, 64):
            raise ValueError('HLT_JOURNAL_CHANGED')
        if raw is None:
            if saved_sha is not None or i != len(ledger):
                raise ValueError('HLT_JOURNAL_CHANGED')
        elif type(raw) is not bytes or digest(decode(raw)) != saved_sha:
            raise ValueError('HLT_JOURNAL_CHANGED')
    return ceiling, clock, ledger


def claim(root, request, *, now, authorized):
    """Commit one mutation claim before invoking the existing kernel.

    No duplicate may dispatch. Pending claims require review, not replay.
    Callers must also recheck consent immediately before dispatch and reply.
    """
    if request['op'] != 'tick' or not _count(request['seq']) or not _hex(request['request_id'], 32):
        raise ValueError('HLT_JOURNAL_REQUEST')
    if type(now) is not int or now < 1 or authorized() is not True:
        raise ValueError('HLT_JOURNAL_AUTHORITY')
    sha = digest(request)
    with _connection(root, write=True) as db:
        ceiling, clock, ledger = _inspect(db, request['pairing_id'], request['session_id'])
        if now < clock:
            raise ValueError('HLT_CLOCK_ROLLBACK')
        if ledger and ledger[-1][3] is None:
            raise ValueError('HLT_NEEDS_REVIEW')
        seq = request['seq']
        if seq <= len(ledger):
            if ledger[seq-1][2] == sha:
                raise ValueError('HLT_RECEIPT_ONLY')
            raise ValueError('HLT_SEQUENCE_CONFLICT')
        if seq != len(ledger)+1 or seq > ceiling:
            raise ValueError('HLT_SEQUENCE_LIMIT')
        if any(row[1] == request['request_id'] for row in ledger):
            raise ValueError('HLT_REQUEST_REPLAY')
        if authorized() is not True:
            raise ValueError('HLT_JOURNAL_AUTHORITY')
        db.execute('INSERT INTO mutation(seq,request_id,request_sha) VALUES (?,?,?)',
                   (seq, request['request_id'], sha))
        db.execute('UPDATE identity SET last_clock=?', (now,))
    return sha


def save_receipt(root, request, result):
    """Persist exact kernel result after a claimed transition; never overwrite.

    Host must check full signed response size before saving. If saving fails,
    the pending claim remains and may not be executed again.
    """
    if type(result) is not dict:
        raise ValueError('HLT_RECEIPT_BODY')
    raw = canonical(result)
    if len(raw) > LIMIT:
        raise ValueError('HLT_RECEIPT_SIZE')
    sha = digest(request)
    with _connection(root, write=True) as db:
        _, _, ledger = _inspect(db, request['pairing_id'], request['session_id'])
        seq = request['seq']
        if not _count(seq) or seq != len(ledger) or ledger[-1][2] != sha:
            raise ValueError('HLT_RECEIPT_BINDING')
        if ledger[-1][3] is not None:
            raise ValueError('HLT_RECEIPT_ALREADY_SAVED')
        db.execute('UPDATE mutation SET receipt=?,receipt_sha=? WHERE seq=?',
                   (raw, digest(result), seq))


def status(root, pairing_id, session_id):
    """Read-only engineering counters; no context, no kernel invocation."""
    with _connection(root) as db:
        ceiling, _, ledger = _inspect(db, pairing_id, session_id)
        pending = bool(ledger and ledger[-1][3] is None)
        saved = ledger[:-1] if pending else ledger
        return dict(max_ticks=ceiling, next_seq=len(ledger)+(0 if pending else 1),
                    pending_claim=pending,
                    last_receipt=None if not saved else
                    dict(seq=saved[-1][0], request_sha256=saved[-1][2]))


def local_evidence_counts(root, pairing_id, session_id, terminal_digest=None):
    """One bounded read-only journal observation, no receipt bodies returned."""
    path=_path(root)
    def clean():
        return not any(os.path.lexists(str(path)+suffix) for suffix in ("-wal","-shm","-journal"))
    if not clean():
        raise ValueError("HLT_EVIDENCE_JOURNAL_BUSY")
    with _connection(root) as db:
        ceiling,_,ledger=_inspect(db,pairing_id,session_id)
        pending=bool(ledger and ledger[-1][3] is None)
        result=dict(max_ticks=ceiling,mutations=len(ledger),
                    committed=len(ledger)-int(pending),pending=pending,
                    terminal_match=bool(ledger and not pending and terminal_digest is not None
                        and ledger[-1][4]==terminal_digest))
        if not clean():
            raise ValueError("HLT_EVIDENCE_JOURNAL_BUSY")
        return result


def local_terminal_matches(root, pairing_id, session_id, terminal_digest):
    """Local display verification only; no receipt disclosure or mutation."""
    path=_path(root)
    def no_sidecars():
        return not any(os.path.lexists(str(path)+suffix) for suffix in ("-wal","-shm","-journal"))
    if not _hex(terminal_digest,64) or not no_sidecars():
        return False
    with _connection(root) as db:
        _,_,ledger=_inspect(db,pairing_id,session_id)
        return bool(ledger and ledger[-1][3] is not None
                    and ledger[-1][4]==terminal_digest and no_sidecars())


def receipt(root, pairing_id, session_id, seq, request_sha256, *, can_read):
    """Read-only; exact binding, no result disclosure without current consent."""
    if not _count(seq) or not _hex(request_sha256, 64):
        raise ValueError('HLT_RECEIPT_BINDING')
    with _connection(root) as db:
        _, _, ledger = _inspect(db, pairing_id, session_id)
        if seq > len(ledger):
            return dict(state='NOT_FOUND', seq=seq, request_sha256=request_sha256)
        row = ledger[seq-1]
        if row[2] != request_sha256:
            raise ValueError('HLT_SEQUENCE_CONFLICT')
        if row[3] is None:
            return dict(state='NEEDS_REVIEW', seq=seq, request_sha256=request_sha256)
        out = dict(state='METADATA_ONLY', seq=seq, request_sha256=request_sha256)
        if can_read() is True:
            out['state'] = 'FOUND'
            out['result'] = decode(row[3])
        return out


def accept_fresh(root, request, *, now):
    """Durably reserve an authenticated request ID, before any operation.

    Only a trusted host may call after wire verification. Read-only RPCs do
    not change research or mutation counters; this security metadata is
    persisted independently. Retain IDs for the entire paired session.
    Missing/corrupt journal fails closed, never silently creates a new one.
    Clock rollback blocks normal requests; authenticated stop remains safe
    to attempt because it only reduces authority.
    """
    rid = request['request_id']
    issued = request['issued']
    if (not _hex(rid, 32) or type(now) is not int or now < 1 or
            type(issued) is not int or not 1 <= issued <= 2**63-1 or
            abs(now-issued) > 60):
        return False
    return _reserve_fresh(root,request,now=now,connection=_connection,inspect=_inspect)


def _reserve_fresh(root,request,*,now,connection,inspect):
    # Trusted callers validate the signed envelope before reserving an ID.
    # Keep validation here too so both versions use exactly the same rules.
    rid,issued=request['request_id'],request['issued']
    if (not _hex(rid,32) or type(now) is not int or now<1 or
            type(issued) is not int or not 1<=issued<=2**63-1 or abs(now-issued)>60):
        return False
    with connection(root, write=True) as db:
        inspect(db, request['pairing_id'], request['session_id'])
        rows = db.execute('SELECT last_clock FROM replay_clock').fetchall()
        if len(rows) != 1 or type(rows[0][0]) is not int or rows[0][0] < 0:
            raise ValueError('HLT_REPLAY_CLOCK')
        clock = rows[0][0]
        if now < clock and request['op'] != 'stop':
            return False
        if db.execute('SELECT 1 FROM seen_request WHERE request_id=?', (rid,)).fetchone():
            return False
        db.execute('INSERT INTO seen_request VALUES (?,?)', (rid, issued))
        db.execute('UPDATE replay_clock SET last_clock=?', (max(clock, now),))
    return True
