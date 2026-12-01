"""RCV-01 offline checkpoint audit candidate. No network, writes or authority.

Trusted caller must hold the common execution lock and exclude all writers.
Not part of the installed bundle. Outputs are local diagnostics only, not a
signed continuation manifest or permission. Do not pass them to model input.
"""
import os
import hashlib

import runner_hlt_v2_plan as plan
import runner_hlt_v2_wire as wire
import runner_hlt_v2_journal as journal
import runner_hlt_v2_records as records
import runner_synthetic_cycles as cycles
from runner_private_results import _digest

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def clean_db(root):
    path = journal._path(root)
    require(not any(os.path.lexists(str(path)+suffix)
                    for suffix in ("-wal", "-shm", "-journal")),
            "RCV_DIRTY_JOURNAL")

def audit_prefix(root, runtime, *, pairing_id, session_id, contract_sha256):
    """Audit the committed Lab projection only, using no actual computation.

    The caller verifies protected local pairing, pin, consent and exclusivity
    separately. The historic request timestamp/body are not stored in this
    journal: the simulated envelopes are NOT evidence of original requests.
    Hub must reconcile the original request digests and provider effects.
    """
    io = records.RecordIO(root)
    clean_db(io.root)
    actual = io.snapshot()
    session = wire.decode(actual[cycles.SESSION])
    require(session.get("session_id") == session_id
            and session.get("scope") == "LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY"
            and session.get("research_access") == session.get("holdout") == "LOCKED"
            and session.get("max_cycles") == 2 and session.get("max_revisions") == 1
            and type(session.get("issued")) is int and type(session.get("expires")) is int
            and 1 <= session["expires"] - session["issued"] <= 1800,
            "RCV_SESSION")
    with journal._connection(io.root) as db:
        ceiling, _, rows = journal._inspect(db, pairing_id, session_id, wire.PROFILE, contract_sha256)
        stopped = journal._stop_value(db)
    clean_db(io.root)
    pending = bool(rows and rows[-1][5] is None)
    committed = len(rows)-int(pending)
    revoked = cycles.REVOKED in actual
    if revoked:
        require(wire.decode(actual[cycles.REVOKED]) == {"session_sha256": _digest(session)},
                "RCV_REVOCATION")
    base = dict(mutations=len(rows), committed=committed, max_ticks=ceiling,
                pending=pending, journal_stopped=stopped, revoked=revoked,
                authority="NOT_ESTABLISHED", request_identity="HUB_RECONCILIATION_REQUIRED")
    if pending:
        return dict(base, state="HOLD_REVIEW", reason="PENDING_MUTATION")
    # Rebuild the historical *logical* state using the existing pure planner.
    # Only original saved decisions are supplied; no provider, live grant,
    # disk writes or kernel computation. A synthetic envelope is local only.
    rebuilt = {cycles.SESSION: actual[cycles.SESSION]}
    last = None
    result_bound = runtime["pilot_expected"]()
    for seq, rid, request_sha, before_sha, expected_sha, raw, receipt_sha in rows:
        require(plan.snapshot_digest(rebuilt) == before_sha, "RCV_SNAPSHOT_PREFIX")
        result = wire.decode(raw)
        response = None
        if result.get("state") == "SAVED" and result.get("stage") != "FIXED_COMPUTATION":
            require(last is not None and last.get("state") == "NEED_DECISION",
                    "RCV_DECISION_PREDECESSOR")
            request = last["request"]
            stage, cycle = request["stage"], request["cycle"]
            require(stage == result.get("stage") and cycle == result.get("cycle"),
                    "RCV_DECISION_STAGE")
            name = "synthetic_cycle_%02d/%s.local.json" % (cycle, stage.lower())
            require(name in actual, "RCV_DECISION_MISSING")
            saved = wire.decode(actual[name])
            value = saved["value"]
            payload = value if stage == "PLAN" else value["response"]
            response = dict(cycle=cycle,stage=stage,request_sha256=request["request_sha256"],payload=payload)
        synthetic = dict(v=2,kind="request",profile_sha256=wire.PROFILE,
            pairing_id=pairing_id,session_id=session_id,request_id=rid,
            issued=session["issued"],op="tick",seq=seq,body={"response":response})
        projected = plan.project(rebuilt,session,runtime,synthetic,now=session["issued"],
            authorized=True,key=b"\x00"*32,fixed_result_bound=result_bound)
        require(wire.canonical(projected["result"]) == raw
                and wire.journal_result_digest(projected["result"]) == expected_sha == receipt_sha,
                "RCV_RECEIPT_PROJECTION")
        for name, content in projected["writes"]:
            require(actual.get(name) == content, "RCV_RECORD_MISMATCH")
            rebuilt[name] = content
        last = result
    historical = {k:v for k,v in actual.items() if k != cycles.REVOKED}
    require(rebuilt == historical, "RCV_UNCOMMITTED_RECORD")
    # Check stability after pure replay. No repair of a changed snapshot.
    clean_db(io.root)
    with journal._connection(io.root) as db:
        ceiling2, _, rows2 = journal._inspect(db,pairing_id,session_id,wire.PROFILE,contract_sha256)
        require((ceiling2,rows2,journal._stop_value(db)) == (ceiling,rows,stopped),
                "RCV_JOURNAL_CHANGED")
    clean_db(io.root)
    require(io.snapshot() == actual, "RCV_RECORD_CHANGED")
    terminal = last is not None and last.get("state") in ("COMPLETE","STOPPED")
    fixed = "synthetic_cycle_fixture.local.json" in rebuilt
    logical = None if last is None else last.get("state")
    return dict(base, state="PREFIX_VERIFIED_LOCAL_ONLY", reason=None,
        last_state=logical, terminal=terminal, fixed_result_present=fixed,
        snapshot_sha256=plan.snapshot_digest(rebuilt),
        prefix_sha256=hashlib.sha256(wire.canonical(
            [[row[0],row[2],row[3],row[6]] for row in rows])).hexdigest())

def classify_closure(root, audit, *, setup_stop_verified, listener_drained):
    """Pure diagnostic for already verified local identity; no latch creation.

    A signed remote stop can leave SETUP_STOP absent. This is not an
    authorization to bypass previous_closed or to create a child session.
    """
    require(type(setup_stop_verified) is bool and type(listener_drained) is bool,
            "RCV_CLOSURE_INPUT")
    if not listener_drained or audit.get("state") != "PREFIX_VERIFIED_LOCAL_ONLY":
        return "HOLD_REVIEW"
    if not audit.get("revoked"):
        return "NO_DURABLE_REVOCATION"
    if setup_stop_verified:
        return "EXISTING_CLOSURE_RECHECK_REQUIRED"
    if audit.get("journal_stopped"):
        return "REMOTE_STOP_SETUP_LATCH_MISSING"
    return "HOLD_REVIEW"
