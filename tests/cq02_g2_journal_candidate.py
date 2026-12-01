"""G2 isolated v2 journal candidate, no released runner or scientific DB access.

Reuses the legacy SQLite connection safety and durable ledger transaction shape.
A separate file and explicit profile identity prevent implicit migration.
Caller must hold the trusted transition/mutation lock across snapshot, claim
and execution. Cross-resource atomicity is NOT provided by SQLite alone.
"""
import os
import types
import runner_hlt_journal as old
import cq02_g1_codec_candidate as codec
import cq02_g2_plan_candidate as planner

NAME="hlt_v2_candidate.local.sqlite3"


def _path(root):
    return old._directory(root)/NAME


_scope=dict(vars(old),_path=_path)
# contextmanager wraps the underlying generator; rebind only its path helper.
from contextlib import contextmanager
_fn=old._connection.__wrapped__
_connection=contextmanager(types.FunctionType(_fn.__code__,_scope,_fn.__name__,
    _fn.__defaults__,_fn.__closure__))
_connection.__wrapped__.__kwdefaults__=_fn.__kwdefaults__


def provision(root,pairing,session,ceiling,*,profile,contract_sha256):
    if profile!=codec.PROFILE or not old._hex(contract_sha256,64) or not old._hex(pairing,32) or not old._hex(session,32) or not old._count(ceiling):
        raise ValueError("PROFILE_MISMATCH")
    fd=os.open(_path(root),os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    os.close(fd)
    with _connection(root,write=True) as db:
        db.execute("CREATE TABLE identity (pairing TEXT, session TEXT, profile TEXT, contract_sha TEXT, ceiling INTEGER, last_clock INTEGER)")
        db.execute("INSERT INTO identity VALUES (?,?,?,?,?,0)",(pairing,session,profile,contract_sha256,ceiling))
        db.execute("CREATE TABLE seen_request (request_id TEXT PRIMARY KEY, issued INTEGER NOT NULL)")
        db.execute("CREATE TABLE replay_clock (last_clock INTEGER NOT NULL)")
        db.execute("INSERT INTO replay_clock VALUES (0)")
        db.execute("CREATE TABLE control (stopped INTEGER NOT NULL)")
        db.execute("INSERT INTO control VALUES (0)")
        db.execute("CREATE TABLE mutation (seq INTEGER PRIMARY KEY, request_id TEXT UNIQUE NOT NULL, request_sha TEXT NOT NULL, snapshot_sha TEXT NOT NULL, expected_result_sha TEXT NOT NULL, receipt BLOB, receipt_sha TEXT)")


def _inspect(db,pairing,session,profile,contract_sha256):
    if profile!=codec.PROFILE or not old._hex(contract_sha256,64):raise ValueError("PROFILE_MISMATCH")
    identity=db.execute("SELECT pairing,session,profile,contract_sha,ceiling,last_clock FROM identity").fetchall()
    if len(identity)!=1 or identity[0][:4]!=(pairing,session,profile,contract_sha256):
        raise ValueError("PROFILE_MISMATCH")
    ceiling,clock=identity[0][4:]
    if not old._count(ceiling) or type(clock) is not int or clock<0:
        raise ValueError("UNCERTAIN_COMMIT:IDENTITY")
    rows=db.execute("SELECT seq,request_id,request_sha,snapshot_sha,expected_result_sha,receipt,receipt_sha FROM mutation ORDER BY seq").fetchall()
    if len(rows)>ceiling:raise ValueError("UNCERTAIN_COMMIT:CEILING")
    for i,(seq,rid,sha,snap,expected,raw,saved) in enumerate(rows,1):
        if seq!=i or not old._hex(rid,32) or not all(old._hex(x,64) for x in (sha,snap,expected)):
            raise ValueError("UNCERTAIN_COMMIT:LEDGER")
        if raw is None:
            if saved is not None or i!=len(rows):raise ValueError("UNCERTAIN_COMMIT:PENDING")
        elif type(raw) is not bytes or codec.journal_result_digest(codec.decode(raw))!=saved or saved!=expected:
            raise ValueError("UNCERTAIN_COMMIT:RESULT")
    return ceiling,clock,rows


def _binding(req):
    return req["pairing_id"],req["session_id"],req["profile_sha256"]


def claim(root,req,plan,*,snapshot,now,authorized,contract_sha256):
    """Commit once, rechecking the trusted snapshot and grant in the transaction.

    Snapshot callback must be read-only, under caller's transition lock.
    Security freshness bookkeeping remains a distinct G4 integration task.
    """
    if req["op"]!="tick" or not old._count(req["seq"]) or not old._hex(req["request_id"],32):
        raise ValueError("MALFORMED:REQUEST")
    if type(now) is not int or now<1 or authorized() is not True:
        raise ValueError("UNAUTHORIZED")
    sha=codec.request_digest(req)
    with _connection(root,write=True) as db:
        ceiling,clock,rows=_inspect(db,*_binding(req),contract_sha256)
        if _stop_value(db):raise ValueError("UNAUTHORIZED:STOPPED")
        if now<clock:raise ValueError("STALE:CLOCK")
        if rows and rows[-1][5] is None:raise ValueError("UNCERTAIN_COMMIT:PENDING")
        if req["seq"]!=len(rows)+1 or req["seq"]>ceiling or any(r[1]==req["request_id"] for r in rows):
            raise ValueError("STALE:SEQUENCE")
        planner.revalidate(plan,snapshot(),req,authorized=authorized())
        if authorized() is not True:raise ValueError("UNAUTHORIZED")
        expected=codec.journal_result_digest(plan["result"])
        db.execute("INSERT INTO mutation(seq,request_id,request_sha,snapshot_sha,expected_result_sha) VALUES (?,?,?,?,?)",
            (req["seq"],req["request_id"],sha,plan["snapshot_sha256"],expected))
        db.execute("UPDATE identity SET last_clock=?",(now,))
    return sha


def save_receipt(root,req,result,*,contract_sha256):
    raw=codec.canonical(result)
    if type(result) is not dict or len(raw)>codec.LIMIT:raise ValueError("CAPACITY:RESULT")
    sha=codec.request_digest(req)
    actual=codec.journal_result_digest(result)
    with _connection(root,write=True) as db:
        _,_,rows=_inspect(db,*_binding(req),contract_sha256)
        if not rows or req["seq"]!=len(rows) or rows[-1][2]!=sha or rows[-1][5] is not None:
            raise ValueError("UNCERTAIN_COMMIT:BINDING")
        if rows[-1][4]!=actual:raise ValueError("UNCERTAIN_COMMIT:RESULT_MISMATCH")
        db.execute("UPDATE mutation SET receipt=?,receipt_sha=? WHERE seq=?",(raw,actual,req["seq"]))


def status(root,pairing,session,profile,*,contract_sha256):
    with _connection(root) as db:
        ceiling,_,rows=_inspect(db,pairing,session,profile,contract_sha256)
        pending=bool(rows and rows[-1][5] is None)
        saved=rows[:-1] if pending else rows
        return dict(max_ticks=ceiling,next_seq=len(rows)+(0 if pending else 1),
            pending_claim=pending,last_receipt=None if not saved else
            dict(seq=saved[-1][0],request_sha256=saved[-1][2]))


def receipt(root,pairing,session,profile,seq,sha,*,can_read,contract_sha256):
    if not old._count(seq) or not old._hex(sha,64):raise ValueError("MALFORMED:RECEIPT")
    with _connection(root) as db:
        _,_,rows=_inspect(db,pairing,session,profile,contract_sha256)
        out=dict(state="NOT_FOUND",seq=seq,request_sha256=sha)
        if seq>len(rows):return out
        row=rows[seq-1]
        if row[2]!=sha:raise ValueError("STALE:RECEIPT")
        if row[5] is None:
            out["state"]="NEEDS_REVIEW"
        elif can_read() is True:
            out.update(state="FOUND",result=codec.decode(row[5]))
        else:
            out["state"]="METADATA_ONLY"
        return out


def accept_fresh(root,req,*,now,contract_sha256):
    """Reuse legacy durable freshness semantics in the separate v2 DB.
    This records only authenticated security metadata, not research progress.
    """
    if req["profile_sha256"]!=codec.PROFILE:raise ValueError("PROFILE_MISMATCH")
    scope=dict(vars(old),_connection=_connection,
               _inspect=lambda db,pair,sid:_inspect(db,pair,sid,codec.PROFILE,contract_sha256))
    original=old.accept_fresh
    fn=types.FunctionType(original.__code__,scope,original.__name__,
                          original.__defaults__,original.__closure__)
    fn.__kwdefaults__=original.__kwdefaults__
    return fn(root,req,now=now)


def _stop_value(db):
    rows=db.execute("SELECT stopped FROM control").fetchall()
    if rows not in ([(0,)],[(1,)]):raise ValueError("UNCERTAIN_COMMIT:CONTROL")
    return bool(rows[0][0])


def stopped(root,pairing,session,profile,*,contract_sha256):
    with _connection(root) as db:
        _inspect(db,pairing,session,profile,contract_sha256)
        return _stop_value(db)


def latch_stop(root,pairing,session,profile,*,contract_sha256):
    with _connection(root,write=True) as db:
        _inspect(db,pairing,session,profile,contract_sha256)
        _stop_value(db)
        db.execute("UPDATE control SET stopped=1")
