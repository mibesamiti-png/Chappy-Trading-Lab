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

def common_prefix_proof(*, pairing_id, session_id, contract_sha256, entries):
    """Proposed shared digest only, not authentication or execution authority.

    Both peers independently verify their own historical records first.
    Exact complete committed prefix required; no pending or truncated suffix.
    Only fields already durable on BOTH peers are included here.
    """
    require(wire._hex(pairing_id,32) and wire._hex(session_id,32)
            and wire._hex(contract_sha256,64), "RCV_COMMON_IDENTITY")
    require(type(entries) is list and len(entries)<=40, "RCV_COMMON_ENTRIES")
    for i,row in enumerate(entries,1):
        require(type(row) is dict and set(row)=={"seq","request_sha256","result_sha256"}
                and type(row["seq"]) is int and row["seq"]==i
                and wire._hex(row["request_sha256"],64)
                and wire._hex(row["result_sha256"],64), "RCV_COMMON_ENTRY")
    payload=dict(schema=1,profile_sha256=wire.PROFILE,pairing_id=pairing_id,
        session_id=session_id,contract_sha256=contract_sha256,entries=entries)
    digest=hashlib.sha256(b"RCV01-COMMITTED-PREFIX-V1\x00"+wire.canonical(payload)).hexdigest()
    return dict(schema=1,committed=len(entries),common_prefix_sha256=digest)


def _local_checkpoint(rebuilt, rows, session, runtime, *, pairing_id, session_id,
                      contract_sha256, ceiling, common):
    """Local-only candidate descriptor from a verified nonterminal prefix.

    Pure projection of the next no-response transition. No actual compute,
    import, session creation, or assertion about Hub budget/AI delivery.
    """
    require(0<len(rows)<ceiling, "RCV_CHECKPOINT_LIMIT")
    last=wire.decode(rows[-1][5])
    require(last["state"] in ("SAVED","NEED_DECISION"), "RCV_CHECKPOINT_TERMINAL")
    req=dict(v=2,kind="request",profile_sha256=wire.PROFILE,pairing_id=pairing_id,
        session_id=session_id,request_id="0"*32,issued=session["issued"],
        op="tick",seq=len(rows)+1,body={"response":None})
    next_result=plan.project(rebuilt,session,runtime,req,now=session["issued"],
        authorized=True,key=b"\x00"*32,fixed_result_bound=runtime["pilot_expected"]())["result"]
    if next_result["state"]=="NEED_DECISION":
        question=next_result["request"]
        next_step=dict(kind="NEED_DECISION",cycle=question["cycle"],stage=question["stage"],
            context_sha256=question["request_sha256"])
    elif next_result["state"]=="SAVED" and next_result.get("stage")=="FIXED_COMPUTATION":
        next_step=dict(kind="FIXED_COMPUTATION",cycle=next_result["cycle"],
            stage="FIXED_COMPUTATION",context_sha256=None)
    elif next_result["state"] in ("COMPLETE","STOPPED"):
        next_step=dict(kind="TERMINAL_FINALIZATION",cycle=None,stage=None,context_sha256=None)
    else:
        raise ValueError("RCV_CHECKPOINT_NEXT_STEP")
    inherited={name:hashlib.sha256(raw).hexdigest() for name,raw in sorted(rebuilt.items())
               if name not in (cycles.SESSION,cycles.REVOKED,"synthetic_cycle_terminal.local.json")}
    claim="synthetic_cycle_fixture_claim.local.json"
    fixed="synthetic_cycle_fixture.local.json"
    compute=[row for row in rows if wire.decode(row[5]).get("state")=="SAVED"
             and wire.decode(row[5]).get("stage")=="FIXED_COMPUTATION"]
    require((claim in inherited)==(fixed in inherited) and len(compute)==int(fixed in inherited),
            "RCV_CHECKPOINT_FIXED")
    fixed_proof=None
    if compute:
        row=compute[0]
        fixed_proof=dict(claim_sha256=inherited[claim],result_record_sha256=inherited[fixed],
            receipt=dict(seq=row[0],request_sha256=row[2],result_sha256=row[6]))
    decisions=[name for name in inherited if name.startswith("synthetic_cycle_")]
    decisions=[name for name in decisions if "/" in name]
    return dict(schema=1,kind="LOCAL_CHECKPOINT_CANDIDATE",authority="NOT_ESTABLISHED",
        profile_sha256=wire.PROFILE,pairing_id=pairing_id,session_id=session_id,
        contract_sha256=contract_sha256,session_record_sha256=hashlib.sha256(rebuilt[cycles.SESSION]).hexdigest(),
        queue_record_sha256=hashlib.sha256(wire.canonical(session["queue_record"])).hexdigest(),
        common_prefix_sha256=common["common_prefix_sha256"],committed=len(rows),
        snapshot_sha256=plan.snapshot_digest(rebuilt),original_mutation_limit=ceiling,
        saved_decisions=len(decisions),saved_analyses=sum(name.endswith("/analysis.local.json") for name in decisions),
        next_step=next_step,inheritable_records=inherited,fixed_result=fixed_proof,
        peer_verification="REQUIRED",kernel_compatibility="REQUIRED",
        storage_binding_verification="REQUIRED",budget_verification="REQUIRED",
        execution_approval="REQUIRED")


def audit_prefix(root, runtime, *, pairing_id, session_id, contract_sha256, describe=False):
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
    common=common_prefix_proof(pairing_id=pairing_id,session_id=session_id,
        contract_sha256=contract_sha256,entries=[
            dict(seq=row[0],request_sha256=row[2],result_sha256=row[6]) for row in rows])
    result=dict(base, state="PREFIX_VERIFIED_LOCAL_ONLY", reason=None,
        common_prefix_sha256=common["common_prefix_sha256"],
        last_state=logical, terminal=terminal, fixed_result_present=fixed,
        snapshot_sha256=plan.snapshot_digest(rebuilt),
        prefix_sha256=hashlib.sha256(wire.canonical(
            [[row[0],row[2],row[3],row[6]] for row in rows])).hexdigest())
    require(type(describe) is bool, "RCV_CHECKPOINT_MODE")
    if describe:
        require(revoked and not terminal, "RCV_CHECKPOINT_PARENT")
        result["checkpoint"]=_local_checkpoint(rebuilt,rows,session,runtime,
            pairing_id=pairing_id,session_id=session_id,contract_sha256=contract_sha256,
            ceiling=ceiling,common=common)
    return result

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

def finalize_remote_setup_stop(link, runtime, *, approved=False):
    """Isolated closure-only candidate, never called by installed GUI.

    Reuse the actual DesktopBinding, protected identity, existing evidence
    checks and common lock. A drained remote stop can close setup only; this
    cannot allocate a new root, issue consent, or resume a computation.
    """
    from runner_job_controller import _read, _once
    import runner_hlt_v2_desktop as desktop
    import runner_hlt_v2_trials as trials
    import runner_hlt_v2_pairing as pairing
    import runner_hlt_v2_control as control
    import runner_hlt_v2_contract as contract
    import runner_hlt_v2_evidence as evidence

    require(approved is True, "RCV_CLOSURE_APPROVAL")
    owner = link.owner
    require(owner.hlt_link is link, "RCV_CLOSURE_LINK")
    lock = owner.runner_execution_lock
    require(lock.acquire(blocking=False), "RCV_CLOSURE_BUSY")
    try:
        def inactive():
            return (owner.hlt_link is link and link.blocked and link.idle()
                    and not link.blocks_update() and not getattr(owner,"hlt_v2_queue_pending",False)
                    and (link.lifecycle is None or link.lifecycle.drained())
                    and not getattr(link,"root_error",False)
                    and link.root == trials.current_root(link.base))
        require(inactive(), "RCV_CLOSURE_NOT_DRAINED")
        root = link.root
        rec = pairing.load(root,crypto=link.crypto)
        require(rec is not None,"RCV_CLOSURE_PAIRING")
        pid,sid = rec["pairing_id"],rec["session_id"]
        expected_stop = dict(schema=2,pairing_id=pid,session_id=sid)
        path = root/desktop.SETUP_STOP
        # An existing latch is validated, never modified or removed.
        if os.path.lexists(path):
            require(_read(path)==expected_stop,"RCV_CLOSURE_LATCH")
            require(trials.previous_closed(root,crypto=link.crypto)=="EXECUTION_CLOSED",
                    "RCV_CLOSURE_EXISTING")
            return "ALREADY_CLOSED"
        require(_read(root/desktop.SETUP_CLAIM)==dict(schema=2,
            scope=pairing.legacy.SCOPE,profile_sha256=wire.PROFILE),"RCV_CLOSURE_SETUP_CLAIM")
        def verify():
            require(inactive(),"RCV_CLOSURE_NOT_DRAINED")
            require(pairing.load(root,crypto=link.crypto)==rec,"RCV_CLOSURE_PAIRING_CHANGED")
            trials._clean_database(root/control.NAME)
            with control._db(root) as db:
                _,state,_,sha=control._inspect(db,pid,sid)
            trials._clean_database(root/control.NAME)
            require(state=="CONFIRMED","RCV_CLOSURE_CONTROL")
            pin=contract.read_pin(root,bytes.fromhex(rec["key_hex"]),pid,sid)
            require(pin["body"]["contract"]["contract_sha256"]==sha,"RCV_CLOSURE_PIN")
            # Existing capture read-only validates session and setup/execution
            # consent, execution claim and any historical evidence envelope.
            evidence.capture(link.base,version=link.runtime["VERSION"],now=link.now(),
                read_only=True,crypto=link.crypto,trial_root=root)
            result=audit_prefix(root,runtime,pairing_id=pid,session_id=sid,contract_sha256=sha)
            require(classify_closure(root,result,setup_stop_verified=False,
                listener_drained=True)=="REMOTE_STOP_SETUP_LATCH_MISSING","RCV_CLOSURE_PROOF")
            session=records.RecordIO(root).read(root/cycles.SESSION)
            baseline=evidence.storage_binding(root,session,sha)
            return sha,result,baseline
        first=verify()
        require(verify()==first,"RCV_CLOSURE_CHANGED")
        # Only append the previously absent stop latch. Crash/partial write
        # remains fail-closed via the released previous_closed validator.
        _once(path,expected_stop)
        require(trials.previous_closed(root,crypto=link.crypto)=="EXECUTION_CLOSED",
                "RCV_CLOSURE_READBACK")
        return "CLOSED"
    finally:
        lock.release()
