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


def _next_step(next_result):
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
    return next_step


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
    next_step=_next_step(next_result)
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
    """Original first-generation audit, with no inherited starting records."""
    return _audit_prefix(root,runtime,pairing_id=pairing_id,session_id=session_id,
        contract_sha256=contract_sha256,describe=describe)


def _audit_prefix(root, runtime, *, pairing_id, session_id, contract_sha256,
                  describe=False, baseline=None):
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
    require(baseline is None or (describe is False and type(baseline) is dict
        and baseline.get(cycles.SESSION)==actual[cycles.SESSION]
        and cycles.REVOKED not in baseline
        and "synthetic_cycle_terminal.local.json" not in baseline
        and all(actual.get(name)==raw for name,raw in baseline.items())),
        "RCV_INHERITED_BASELINE")
    rebuilt = {cycles.SESSION: actual[cycles.SESSION]} if baseline is None else dict(baseline)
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

def preview_child_baseline(root,runtime,*,pairing_id,session_id,contract_sha256,
                           evidence,candidate,child_session,now):
    """Offline V2 compatibility preview only; caller excludes all writers.

    No copy/import, actual compute, authentication, claim, or new authority.
    Provider/kernel/storage digests remain independently verified inputs.
    Never use this summary to authorize any execution.
    """
    import runner_rcv01_manifest as manifest
    args=dict(pairing_id=pairing_id,session_id=session_id,contract_sha256=contract_sha256)
    parent=audit_prefix(root,runtime,describe=True,**args)
    require(parent["state"]=="PREFIX_VERIFIED_LOCAL_ONLY","RCV_PREVIEW_PARENT")
    cp=parent["checkpoint"]
    require(type(evidence) is dict and evidence.get("schema")==2
            and type(candidate) is dict and candidate.get("schema")==2,
            "RCV_PREVIEW_V2")
    common=dict(schema=1,committed=cp["committed"],common_prefix_sha256=cp["common_prefix_sha256"])
    expected=manifest.checkpoint_evidence(cp,common=common,
        provider_lineage_sha256=evidence["provider_lineage_sha256"],
        kernel_sha256=evidence["kernel_sha256"],storage_binding_sha256=evidence["storage_binding_sha256"],
        budget=evidence["budget"],schema=2)
    require(wire.canonical(expected)==wire.canonical(evidence),"RCV_PREVIEW_EVIDENCE")
    # Empty claim set is for pure projection ONLY, not registry validation.
    auth=manifest.child_authorization(expected,candidate["child"],
        consent_sha256=candidate["consent_sha256"],issued=candidate["issued"],expires=candidate["expires"],
        allowances=candidate["allowances"],now=now,consumed_parent_ids=frozenset())
    require(wire.canonical(auth)==wire.canonical(candidate),"RCV_PREVIEW_CANDIDATE")
    actual=records.RecordIO(root).snapshot()
    old=wire.decode(actual[cycles.SESSION])
    historical={n:raw for n,raw in actual.items() if n!=cycles.REVOKED}
    require(plan.snapshot_digest(historical)==cp["snapshot_sha256"]
        and wire.decode(actual[cycles.REVOKED])=={"session_sha256":_digest(old)},
        "RCV_PREVIEW_CHANGED")
    require(type(child_session) is dict and set(child_session)==set(old),
        "RCV_PREVIEW_CHILD_SESSION")
    expected_child=dict(old,session_id=auth["child"]["session_id"],
        issued=auth["issued"],expires=auth["expires"])
    require(wire.canonical(child_session)==wire.canonical(expected_child)
        and old["issued"]<=auth["issued"]<=now<auth["expires"]<=old["expires"],
        "RCV_PREVIEW_CHILD_SESSION")
    inherited={n:raw for n,raw in historical.items() if n!=cycles.SESSION}
    require({n:hashlib.sha256(raw).hexdigest() for n,raw in inherited.items()}
        ==cp["inheritable_records"],"RCV_PREVIEW_RECORDS")
    memory=dict(inherited,**{cycles.SESSION:wire.canonical(child_session)})
    req=dict(v=2,kind="request",profile_sha256=wire.PROFILE,
        pairing_id=auth["child"]["pairing_id"],session_id=auth["child"]["session_id"],
        request_id="0"*32,issued=now,op="tick",seq=1,body={"response":None})
    step=plan.project(memory,child_session,runtime,req,now=now,authorized=True,
        key=b"\x00"*32,fixed_result_bound=runtime["pilot_expected"]())
    next_step=_next_step(step["result"])
    require(next_step==cp["next_step"],"RCV_PREVIEW_STAGE")
    if next_step["kind"]=="NEED_DECISION":
        require(not step["writes"] and not step["compute_intents"],"RCV_PREVIEW_QUESTION_EFFECT")
    require(cp["fixed_result"] is None or not step["compute_intents"],"RCV_PREVIEW_RECOMPUTE")
    # Minimum to make the next meaningful step, not a forecast of all
    # future decisions. A question requires one read/acquisition tick plus
    # one answer tick, even if the question was already asked by parent.
    needed=2 if next_step["kind"]=="NEED_DECISION" else 1
    repeated=int(parent["last_state"]=="NEED_DECISION")
    require(not repeated or next_step["kind"]=="NEED_DECISION","RCV_PREVIEW_STAGE")
    require(auth["allowances"]["mutations"]>=needed,"RCV_PREVIEW_INSUFFICIENT_NEXT_TICKS")
    require(audit_prefix(root,runtime,describe=True,**args)==parent
        and records.RecordIO(root).snapshot()==actual,"RCV_PREVIEW_CHANGED")
    return dict(schema=1,state="BASELINE_PREVIEW_ONLY",authority="NOT_ESTABLISHED",
        baseline_sha256=plan.snapshot_digest(memory),inherited_count=len(inherited),
        parent_use_sha256=auth["parent_use_sha256"],next_step=next_step,
        minimum_next_mutations=needed,repeated_question_ticks=repeated,
        fixed_result_reused=cp["fixed_result"] is not None,
        remaining_full_run="NOT_ESTABLISHED")

def _observe_closed_root(base,root,runtime,*,crypto,version,now):
    import runner_hlt_v2_trials as trials
    import runner_hlt_v2_pairing as pairing
    import runner_hlt_v2_contract as contract
    import runner_hlt_v2_evidence as evidence
    require(trials.previous_closed(root,crypto=crypto)=="EXECUTION_CLOSED",
        "RCV_PARENT_NOT_EXECUTION_CLOSED")
    rec=pairing.load(root,crypto=crypto)
    require(rec is not None,"RCV_PARENT_PAIRING")
    pid,sid=rec["pairing_id"],rec["session_id"]
    pin=contract.read_pin(root,bytes.fromhex(rec["key_hex"]),pid,sid)
    sha=pin["body"]["contract"]["contract_sha256"]
    captured=evidence.capture(base,version=version,now=now,
        read_only=True,crypto=crypto,trial_root=root)
    result=audit_prefix(root,runtime,pairing_id=pid,session_id=sid,
        contract_sha256=sha,describe=True)
    require(result["state"]=="PREFIX_VERIFIED_LOCAL_ONLY"
        and not result["pending"] and result["revoked"] and not result["terminal"],
        "RCV_PARENT_PREFIX")
    session=records.RecordIO(root).read(root/cycles.SESSION)
    baseline=evidence.storage_binding(root,session,sha)
    require(trials.previous_closed(root,crypto=crypto)=="EXECUTION_CLOSED"
        and pairing.load(root,crypto=crypto)==rec
        and contract.read_pin(root,bytes.fromhex(rec["key_hex"]),pid,sid)==pin,
        "RCV_PARENT_CHANGED")
    return dict(schema=1,state="CLOSED_PARENT_LOCAL_ONLY",authority="NOT_ESTABLISHED",
        checkpoint=result["checkpoint"],lab_issued=session["issued"],lab_expires=session["expires"],
        storage_binding_sha256=baseline,storage_live_verification="REQUIRED" if baseline is not None else "NOT_BOUND",
        journal_stopped=result["journal_stopped"],historical_evidence_state=captured[0],
        peer_verification="REQUIRED",child_eligibility="NOT_ESTABLISHED")


def closed_parent_checkpoint(link,runtime):
    """Read-only local candidate proof with released closure/pin validators.

    Requires the current stopped DesktopBinding and common execution lock.
    No proof of peer accounting, live database identity or child eligibility.
    Never copy credentials, allocate a new root, renew a grant or write files.
    """
    import runner_hlt_v2_trials as trials
    import runner_hlt_v2_pairing as pairing
    import runner_hlt_v2_contract as contract
    import runner_hlt_v2_evidence as evidence
    owner=link.owner
    require(owner.hlt_link is link,"RCV_PARENT_LINK")
    lock=owner.runner_execution_lock
    require(lock.acquire(blocking=False),"RCV_PARENT_BUSY")
    try:
        def observe():
            require(owner.hlt_link is link and link.blocked and link.idle()
                and not link.blocks_update() and not getattr(owner,"hlt_v2_queue_pending",False)
                and (link.lifecycle is None or link.lifecycle.drained())
                and not getattr(link,"root_error",False)
                and link.root==trials.current_root(link.base),"RCV_PARENT_NOT_DRAINED")
            return _observe_closed_root(link.base,link.root,runtime,crypto=link.crypto,
                version=link.runtime["VERSION"],now=link.now())
        first=observe()
        require(observe()==first,"RCV_PARENT_CHANGED")
        return first
    finally:
        lock.release()

def preview_storage_baseline(base,root,session,contract_sha256):
    """Offline local fixture: compare original opted-in storage baseline.

    Caller must have established parent closure and exclusive access. Use
    only the released fixed database path and existing read-only validator;
    no arbitrary path, artifact scan, repair, migration, write or grant.
    This proves baseline metadata identity, NOT physical file identity or
    full artifact byte equality. No production call site.
    """
    import os
    from runner_job_controller import _directory
    import runner_hlt_v2_trials as trials
    import runner_hlt_v2_evidence as evidence
    import runner_research_store as store
    base=_directory(base)
    require(root==trials.current_root(base),"RCV_STORAGE_ROOT")
    def observe():
        require(root==trials.current_root(base)
            and records.RecordIO(root).read(root/cycles.SESSION)==session,
            "RCV_STORAGE_SESSION")
        baseline=evidence.storage_binding(root,session,contract_sha256)
        if baseline is None:
            return dict(state="NOT_BOUND",storage_binding_sha256=None,
                authority="NOT_ESTABLISHED",physical_file_identity="NOT_VERIFIED")
        path=base/"research_store.sqlite"
        require(not any(os.path.lexists(str(path)+s) for s in ("-wal","-shm","-journal")),
            "RCV_STORAGE_DIRTY")
        try:
            observed=store.store_binding(path)
        except Exception as exc:
            raise ValueError("RCV_STORAGE_UNAVAILABLE") from exc
        require(observed==baseline,"RCV_STORAGE_BASELINE_CHANGED")
        require(not any(os.path.lexists(str(path)+s) for s in ("-wal","-shm","-journal"))
            and evidence.storage_binding(root,session,contract_sha256)==baseline,
            "RCV_STORAGE_CHANGED")
        return dict(state="BASELINE_MATCH_LOCAL_ONLY",storage_binding_sha256=baseline,
            authority="NOT_ESTABLISHED",physical_file_identity="NOT_VERIFIED")
    first=observe()
    require(observe()==first,"RCV_STORAGE_CHANGED")
    return first

def _preview_after_child_setup_locked(link,runtime,*,prior_parent,evidence,candidate,child_session):
    import os
    from runner_job_controller import _read
    import runner_hlt_v2_trials as trials
    import runner_hlt_v2_pairing as pairing
    import runner_hlt_v2_contract as contract
    import runner_hlt_v2_control as control
    import runner_hlt_v2_desktop as desktop
    import runner_hlt_v2_evidence as storage
    owner=link.owner
    def observe():
        history=trials.roots(link.base)
        require(len(history)>=2 and link.root==history[-1]
            and owner.hlt_link is link and link.idle()
            and not link.blocks_update() and not getattr(link,"root_error",False)
            and link.lifecycle is not None and link.lifecycle.drained()
            and not getattr(owner,"hlt_v2_queue_pending",False),
            "RCV_CHILD_NOT_DRAINED")
        child_root=history[-1];parent_root=history[-2]
        # Earlier trials also remain closed. Do not select arbitrary roots.
        for root in history[:-1]:
            trials.previous_closed(root,crypto=link.crypto)
        require(not any(os.path.lexists(child_root/n) for n in (
            desktop.SETUP_STOP,desktop.EXECUTION_CLAIM,desktop.EXECUTION_CONSENT,
            journal.NAME,storage.STORAGE,storage.NAME))
            and not records.RecordIO(child_root).snapshot(),"RCV_CHILD_NOT_SETUP_ONLY")
        rec=pairing.load(child_root,crypto=link.crypto)
        old=pairing.load(parent_root,crypto=link.crypto)
        require(rec is not None and old is not None
            and all(rec[k]!=old[k] for k in ("pairing_id","session_id","key_hex")),
            "RCV_CHILD_FRESH_PAIRING")
        require(bool(owner.saved_token) and owner.token.get().strip()==owner.saved_token
            and _read(child_root/desktop.SETUP_CONSENT)==desktop.setup_record(rec,owner.saved_token)
            and _read(child_root/desktop.SETUP_CLAIM)==dict(schema=2,
                scope=pairing.legacy.SCOPE,profile_sha256=wire.PROFILE),
            "RCV_CHILD_SETUP_CONSENT")
        path=child_root/control.NAME
        trials._clean_database(path)
        with control._db(child_root) as db:
            _,state,_,sha=control._inspect(db,rec["pairing_id"],rec["session_id"])
        trials._clean_database(path)
        require(state=="CONFIRMED","RCV_CHILD_CONTROL")
        pin=contract.read_pin(child_root,bytes.fromhex(rec["key_hex"]),
            rec["pairing_id"],rec["session_id"])
        require(pin["body"]["contract"]["contract_sha256"]==sha,"RCV_CHILD_PIN")
        identity=dict(profile_sha256=wire.PROFILE,pairing_id=rec["pairing_id"],
            session_id=rec["session_id"],contract_sha256=sha)
        require(type(candidate) is dict and candidate.get("child")==identity,
            "RCV_CHILD_IDENTITY")
        now=link.now()
        parent=_observe_closed_root(link.base,parent_root,runtime,crypto=link.crypto,
            version=link.runtime["VERSION"],now=now)
        require(parent==prior_parent,"RCV_CHILD_PARENT_CHANGED")
        require(parent["storage_binding_sha256"] is None
            and type(evidence) is dict and evidence.get("storage_binding_sha256") is None,
            "RCV_CHILD_STORAGE_REVIEW")
        cp=parent["checkpoint"]
        preview=preview_child_baseline(parent_root,runtime,pairing_id=cp["pairing_id"],
            session_id=cp["session_id"],contract_sha256=cp["contract_sha256"],
            evidence=evidence,candidate=candidate,child_session=child_session,now=now)
        return dict(state="SETUP_CHILD_PREVIEW_ONLY",authority="NOT_ESTABLISHED",
            child=identity,preview=preview,storage="NOT_BOUND")
    first=observe()
    require(observe()==first,"RCV_CHILD_CHANGED")
    return first

def preview_after_child_setup(link,runtime,*,prior_parent,evidence,candidate,child_session):
    """Offline revalidation after fresh setup-only child, listener drained.

    Only the immediately preceding closed root is eligible. Existing
    protected pairing and confirmed pin are rechecked under common lock.
    Initial scope is storage-unbound; no claim, import, wire or authority.
    """
    owner=link.owner
    require(owner.hlt_link is link,"RCV_CHILD_LINK")
    lock=owner.runner_execution_lock
    require(lock.acquire(blocking=False),"RCV_CHILD_BUSY")
    try:
        return _preview_after_child_setup_locked(link,runtime,prior_parent=prior_parent,
            evidence=evidence,candidate=candidate,child_session=child_session)
    finally:lock.release()

STAGE_MARKER="fixture-stage.json"
STAGE_FOLDER="rcv01-stage-fixture"

def _stage_header(prior_parent,evidence,candidate,preview,challenge,hold,now):
    import runner_rcv01_manifest as manifest
    parent=evidence["parent_use_sha256"]
    manifest._validate_challenges({parent:challenge})
    require(challenge["state"]=="CONSUMED"
        and challenge["candidate_sha256"]==manifest.digest("RCV01-CHILD-AUTHORIZATION-V2",candidate),
        "RCV_STAGE_CHALLENGE")
    expected=manifest.fixture_claim_record({},evidence,candidate["child"],
        consent_sha256=candidate["consent_sha256"],issued=candidate["issued"],
        expires=candidate["expires"],allowances=candidate["allowances"],now=now)
    require(wire.canonical(expected)==wire.canonical(hold),"RCV_STAGE_HOLD")
    hashes=prior_parent["checkpoint"]["inheritable_records"]
    require(type(hashes) is dict and set(hashes)<=plan.FILES-{cycles.SESSION,cycles.REVOKED,"synthetic_cycle_terminal.local.json"}
        and all(wire._hex(v,64) for v in hashes.values()),"RCV_STAGE_RECORD_SET")
    return dict(schema=1,purpose="RCV01_DISPOSABLE_STAGE_FIXTURE",authority="NOT_ESTABLISHED",
        parent_use_sha256=parent,candidate_sha256=hold["child_candidate_sha256"],
        hold_sha256=hold["record_sha256"],records=dict(hashes),
        baseline_sha256=preview["preview"]["baseline_sha256"])

def inspect_stage_fixture(root,header,child_session):
    """Read only; exact allowlist and completion marker; no activation."""
    import os,stat
    from runner_job_controller import _directory
    root=_directory(root)
    def raw(path):
        info=path.lstat()
        require(stat.S_ISREG(info.st_mode) and not path.is_symlink()
            and not getattr(info,"st_file_attributes",0)&0x400,"RCV_STAGE_RECORD_FILE")
        with path.open("rb") as stream:value=stream.read(wire.LIMIT+1)
        require(len(value)<=wire.LIMIT,"RCV_STAGE_RECORD_SIZE")
        return value
    marker=root/STAGE_MARKER
    require(os.path.lexists(marker),"RCV_STAGE_INCOMPLETE")
    require(raw(marker)==wire.canonical(header),"RCV_STAGE_HEADER")
    hashes=header["records"]
    require(type(hashes) is dict and set(hashes)<=plan.FILES-{cycles.SESSION,cycles.REVOKED,"synthetic_cycle_terminal.local.json"},
        "RCV_STAGE_RECORD_SET")
    folders={name.split("/")[0] for name in hashes if "/" in name}
    expected=set(hashes)|{STAGE_MARKER}|folders
    actual=set()
    for path in root.iterdir():
        name=path.name;actual.add(name)
        if name in folders:
            _directory(path)
            for item in path.iterdir():actual.add(name+"/"+item.name)
    require(actual==expected,"RCV_STAGE_RECORD_SET")
    copied={name:raw(root/name) for name in hashes}
    require({name:hashlib.sha256(value).hexdigest() for name,value in copied.items()}==hashes,
        "RCV_STAGE_RECORD_DIGEST")
    require(plan.snapshot_digest(dict(copied,**{cycles.SESSION:wire.canonical(child_session)}))
        ==header["baseline_sha256"],"RCV_STAGE_BASELINE")
    return copied

def stage_child_fixture(link,runtime,*,prior_parent,evidence,candidate,child_session,challenge,hold):
    """Disposable staging only, no production claim storage or activation.

    Caller supplies read-back fixture challenge/HOLD records. Their shapes
    are checked but durable provenance is NOT established here. Never write
    in a trial root. One attempt only; partial directory remains for review.
    """
    import os
    from runner_job_controller import _directory
    import runner_hlt_v2_trials as trials
    owner=link.owner
    require(owner.hlt_link is link,"RCV_CHILD_LINK")
    lock=owner.runner_execution_lock
    require(lock.acquire(blocking=False),"RCV_CHILD_BUSY")
    try:
        args=dict(prior_parent=prior_parent,evidence=evidence,candidate=candidate,child_session=child_session)
        preview=_preview_after_child_setup_locked(link,runtime,**args)
        header=_stage_header(prior_parent,evidence,candidate,preview,challenge,hold,link.now())
        parent=trials.roots(link.base)[-2]
        source=records.RecordIO(parent).snapshot()
        inherited={name:source[name] for name in header["records"]}
        require({name:hashlib.sha256(raw).hexdigest() for name,raw in inherited.items()}==header["records"],
            "RCV_STAGE_RECORD_DIGEST")
        require(plan.snapshot_digest(dict(inherited,**{cycles.SESSION:wire.canonical(child_session)}))
            ==header["baseline_sha256"],"RCV_STAGE_BASELINE")
        root=_directory(link.base)/STAGE_FOLDER
        require(not os.path.lexists(root),"RCV_STAGE_EXISTS")
        root.mkdir(exist_ok=False)
        _directory(root)
        def write_once(path,value):
            with path.open("xb") as stream:
                stream.write(value);stream.flush();os.fsync(stream.fileno())
        for name,raw in sorted(inherited.items()):
            path=root/name
            if path.parent!=root:
                path.parent.mkdir(exist_ok=True)
                _directory(path.parent)
            write_once(path,raw)
        require(_preview_after_child_setup_locked(link,runtime,**args)==preview
            and records.RecordIO(parent).snapshot()==source,"RCV_STAGE_PARENT_CHANGED")
        write_once(root/STAGE_MARKER,wire.canonical(header))
        require(inspect_stage_fixture(root,header,child_session)==inherited,"RCV_STAGE_READBACK")
        return header
    finally:lock.release()

def audit_staged_child_fixture(parent_root,stage_root,child_root,runtime,*,
                              evidence,candidate,child_session,challenge,hold,header):
    """Audit a disposable child from an independently reverified stage.

    Historical comparison uses original challenge issuance, not a renewal.
    No authority, second-generation descriptor, repair or provider accounting.
    Caller excludes all writers. Existing first-generation audit is unchanged.
    """
    import runner_rcv01_manifest as manifest
    require(type(challenge) is dict and type(challenge.get("issued")) is int,
        "RCV_CHILD_CHALLENGE")
    moment=challenge["issued"]
    p=manifest.identity(evidence["parent"]);c=manifest.identity(candidate["child"])
    args=dict(pairing_id=p["pairing_id"],session_id=p["session_id"],
        contract_sha256=p["contract_sha256"])
    def observe():
        parent=audit_prefix(parent_root,runtime,describe=True,**args)
        require(parent["state"]=="PREFIX_VERIFIED_LOCAL_ONLY","RCV_CHILD_PARENT")
        require(evidence["storage_binding_sha256"] is None,"RCV_CHILD_STORAGE_REVIEW")
        preview=preview_child_baseline(parent_root,runtime,evidence=evidence,
            candidate=candidate,child_session=child_session,now=moment,**args)
        expected=_stage_header(parent,evidence,candidate,dict(preview=preview),
            challenge,hold,moment)
        require(wire.canonical(expected)==wire.canonical(header),"RCV_CHILD_STAGE_HEADER")
        inherited=inspect_stage_fixture(stage_root,expected,child_session)
        baseline=dict(inherited,**{cycles.SESSION:wire.canonical(child_session)})
        info=_audit_prefix(child_root,runtime,pairing_id=c["pairing_id"],
            session_id=c["session_id"],contract_sha256=c["contract_sha256"],
            baseline=baseline)
        require(info["max_ticks"]==candidate["allowances"]["mutations"],"RCV_CHILD_CEILING")
        total=evidence["budget"]["mutations_used"]+info["mutations"]
        require(total<=evidence["budget"]["mutations_limit"],"RCV_CHILD_CUMULATIVE")
        if info["pending"]:
            return dict(state="HOLD_REVIEW",reason="PENDING_MUTATION",
                authority="NOT_ESTABLISHED",cumulative_mutations=total,
                provider_accounting="REQUIRED",further_continuation="NOT_AUTHORIZED")
        actual=records.RecordIO(child_root).snapshot()
        new=set(actual)-set(baseline)-{cycles.REVOKED,"synthetic_cycle_terminal.local.json"}
        decisions=sum("/" in name for name in new)
        require(decisions<=candidate["allowances"]["judgments"]
            and evidence["budget"]["judgments_used"]+decisions<=evidence["budget"]["judgments_limit"],
            "RCV_CHILD_JUDGMENT_LIMIT")
        require(inspect_stage_fixture(stage_root,expected,child_session)==inherited
            and audit_prefix(parent_root,runtime,describe=True,**args)==parent,
            "RCV_CHILD_LINEAGE_CHANGED")
        return dict(state="INHERITED_PREFIX_VERIFIED_LOCAL_ONLY",authority="NOT_ESTABLISHED",
            child_prefix=info,baseline_sha256=expected["baseline_sha256"],
            cumulative_mutations=total,cumulative_saved_decisions=evidence["budget"]["judgments_used"]+decisions,
            inherited_records=len(inherited),new_saved_decisions=decisions,
            provider_accounting="REQUIRED",further_continuation="NOT_AUTHORIZED")
    first=observe()
    require(observe()==first,"RCV_CHILD_AUDIT_CHANGED")
    return first

def require_empty_fresh_baseline(root):
    """Candidate guard for the future integrated ordinary fresh grant path.

    Caller must hold common execution lock. No write, grant or installed
    call site. The distributed baseline remains unchanged pending review.
    """
    require(not records.RecordIO(root).snapshot(),"UNCERTAIN_COMMIT:NONEMPTY_FRESH_BASELINE")

ACTIVATION_REGISTRY_FIXTURE="rcv01-activation-intent-fixture.sqlite3"
ACTIVATION_ANCHOR_FIXTURE="rcv01-activation-intent-fixture.dpapi"

def _anchor_path(base):
    from runner_job_controller import _directory
    return _directory(base)/ACTIVATION_ANCHOR_FIXTURE

def _anchor_record(intent):
    return dict(schema=1,purpose="RCV01_ACTIVATION_ANCHOR_FIXTURE",
        authority="NOT_ESTABLISHED",parent_use_sha256=intent["parent_use_sha256"],
        child=intent["child"],intent_sha256=intent["record_sha256"],
        candidate_sha256=intent["candidate_sha256"])

def _verify_activation_anchor(link,intent):
    """Exact protected intent binding; never repair or recreate."""
    import stat
    path=_anchor_path(link.base)
    require(os.path.lexists(path),"RCV_ACTIVATION_ANCHOR_MISSING")
    info=path.lstat()
    require(stat.S_ISREG(info.st_mode) and not path.is_symlink()
        and not getattr(info,"st_file_attributes",0)&0x400,"RCV_ACTIVATION_ANCHOR_FILE")
    with path.open("rb") as stream:blob=stream.read(16385)
    require(1<=len(blob)<=16384,"RCV_ACTIVATION_ANCHOR_SIZE")
    try:
        raw=link.crypto(blob,False)
        require(type(raw) is bytes and raw==wire.canonical(_anchor_record(intent)),
            "RCV_ACTIVATION_ANCHOR_MISMATCH")
    except Exception:
        raise ValueError("RCV_ACTIVATION_ANCHOR_MISMATCH") from None

def _write_activation_anchor(link,intent):
    # A committed anchor with no DB row is review-only, never a new grant.
    path=_anchor_path(link.base)
    require(not os.path.lexists(path),"RCV_ACTIVATION_ANCHOR_EXISTS")
    blob=link.crypto(wire.canonical(_anchor_record(intent)),True)
    require(type(blob) is bytes and 1<=len(blob)<=16384,"RCV_ACTIVATION_ANCHOR_SIZE")
    with path.open("xb") as stream:
        stream.write(blob);stream.flush();os.fsync(stream.fileno())
    _verify_activation_anchor(link,intent)

_ACTIVATION_SCHEMA="CREATE TABLE activation_intent (parent TEXT PRIMARY KEY, child TEXT UNIQUE NOT NULL, raw BLOB NOT NULL)"
_INSTALL_SCHEMA="CREATE TABLE activation_install (parent TEXT NOT NULL, phase TEXT NOT NULL, raw BLOB NOT NULL, PRIMARY KEY(parent,phase))"

def _activation_registry_path(base):
    from runner_job_controller import _directory
    return _directory(base)/ACTIVATION_REGISTRY_FIXTURE

def provision_activation_registry_fixture(base,*,approved=False):
    """Explicit disposable registry setup; never recreate an existing file."""
    from runner_hlt_journal import _connection_path
    require(approved is True,"RCV_ACTIVATION_APPROVAL")
    require(not os.path.lexists(_anchor_path(base)),"RCV_ACTIVATION_ANCHOR_EXISTS")
    path=_activation_registry_path(base)
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    os.close(fd)
    with _connection_path(path,write=True) as db:
        db.execute(_ACTIVATION_SCHEMA)
        db.execute(_INSTALL_SCHEMA)

def _activation_rows(db):
    import runner_rcv01_manifest as manifest
    require(set(db.execute("SELECT type,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall())
        =={("table",_ACTIVATION_SCHEMA),("table",_INSTALL_SCHEMA)},"RCV_ACTIVATION_SCHEMA")
    rows={}
    children=set()
    for parent,child,raw in db.execute("SELECT parent,child,raw FROM activation_intent"):
        row=wire.decode(raw)
        require(type(row) is dict and set(row)=={
            "schema","purpose","state","authority","parent_use_sha256","child",
            "candidate_sha256","hold_sha256","stage_sha256","consent_sha256",
            "baseline_sha256","issued","expires","allowances","record_sha256"}
            and type(row["schema"]) is int and row["schema"]==1
            and row["purpose"]=="RCV01_ACTIVATION_INTENT_FIXTURE"
            and row["state"]=="HOLD_REVIEW" and row["authority"]=="NOT_ESTABLISHED"
            and row["parent_use_sha256"]==parent and wire._hex(parent,64)
            and manifest.identity(row["child"])==row["child"]
            and row["child"]["session_id"]==child and child not in children
            and all(wire._hex(row[k],64) for k in ("candidate_sha256","hold_sha256",
                "stage_sha256","consent_sha256","baseline_sha256"))
            and manifest.integer(row["issued"],1,2**63-1)
            and manifest.integer(row["expires"],row["issued"]+1,min(row["issued"]+1800,2**63-1))
            and type(row["allowances"]) is dict
            and set(row["allowances"])=={"mutations","judgments","tokens","reservations"}
            and all(manifest.integer(row["allowances"][k],1,n) for k,n in
                (("mutations",40),("judgments",10),("tokens",30000),("reservations",11)))
            and row["record_sha256"]==manifest.digest("RCV01-ACTIVATION-INTENT-FIXTURE-V1",
                {k:v for k,v in row.items() if k!="record_sha256"}),
            "RCV_ACTIVATION_RECORD")
        rows[parent]=row;children.add(child)
    return rows

def reserve_activation_intent_fixture(link,runtime,*,prior_parent,evidence,candidate,
        child_session,challenge,hold,header,approved=False):
    """Permanent local HOLD only, using real SQLite and existing common lock.

    Candidate design for review, not a protected owner consent or live
    activation protocol. Caller-supplied fixture proof records are not
    authenticated production provenance. No trial files, grant or retry.
    """
    from runner_hlt_journal import _connection_path
    import runner_rcv01_manifest as manifest
    require(approved is True,"RCV_ACTIVATION_APPROVAL")
    owner=link.owner
    require(owner.hlt_link is link,"RCV_CHILD_LINK")
    lock=owner.runner_execution_lock
    require(lock.acquire(blocking=False),"RCV_CHILD_BUSY")
    try:
        args=dict(prior_parent=prior_parent,evidence=evidence,candidate=candidate,child_session=child_session)
        path=_activation_registry_path(link.base)
        require(not any(os.path.lexists(str(path)+s) for s in ("-wal","-shm","-journal")),
            "RCV_ACTIVATION_DIRTY")
        with _connection_path(path,write=True) as db:
            rows=_activation_rows(db)
            preview=_preview_after_child_setup_locked(link,runtime,**args)
            now=link.now()
            expected=_stage_header(prior_parent,evidence,candidate,preview,challenge,hold,now)
            require(wire.canonical(header)==wire.canonical(expected),"RCV_ACTIVATION_STAGE")
            inspect_stage_fixture(link.base/STAGE_FOLDER,expected,child_session)
            parent=expected["parent_use_sha256"];child=candidate["child"]
            require(parent not in rows and all(row["child"]["session_id"]!=child["session_id"]
                for row in rows.values()),"RCV_ACTIVATION_ALREADY_RESERVED")
            row=dict(schema=1,purpose="RCV01_ACTIVATION_INTENT_FIXTURE",
                state="HOLD_REVIEW",authority="NOT_ESTABLISHED",parent_use_sha256=parent,
                child=dict(child),candidate_sha256=expected["candidate_sha256"],
                hold_sha256=expected["hold_sha256"],
                stage_sha256=manifest.digest("RCV01-ACTIVATION-STAGE-FIXTURE-V1",expected),
                consent_sha256=candidate["consent_sha256"],baseline_sha256=expected["baseline_sha256"],
                issued=now,expires=candidate["expires"],allowances=dict(candidate["allowances"]))
            row["record_sha256"]=manifest.digest("RCV01-ACTIVATION-INTENT-FIXTURE-V1",row)
            _write_activation_anchor(link,row)
            db.execute("INSERT INTO activation_intent VALUES (?,?,?)",
                (parent,child["session_id"],wire.canonical(row)))
            require(_activation_rows(db)[parent]==row,"RCV_ACTIVATION_READBACK")
        return row
    finally:lock.release()

def read_activation_intent_fixture(base,parent_use_sha256):
    """Read-only local HOLD reconciliation. Missing registry is not repaired."""
    from runner_hlt_journal import _connection_path
    require(wire._hex(parent_use_sha256,64),"RCV_ACTIVATION_PARENT")
    path=_activation_registry_path(base)
    require(not any(os.path.lexists(str(path)+s) for s in ("-wal","-shm","-journal")),
        "RCV_ACTIVATION_DIRTY")
    with _connection_path(path) as db:
        return _activation_rows(db).get(parent_use_sha256)

def activation_status_fixture(link,*,parent_use_sha256,candidate_sha256,challenge,issued):
    """Authenticated readback proposal for existing local HOLD only.

    Uses the current drained setup-only child's protected key and durable
    registry. No new claim, grant, response to an absent row, or live wire.
    A peer must generate and track its own single-use challenge; this
    fixture does not implement request transport or challenge consumption.
    Readback after expiry remains diagnostic and cannot renew authority.
    """
    import hmac
    import runner_rcv01_manifest as manifest
    import runner_hlt_v2_trials as trials
    import runner_hlt_v2_pairing as pairing
    import runner_hlt_v2_contract as contract
    import runner_hlt_v2_control as control
    import runner_hlt_v2_desktop as desktop
    from runner_job_controller import _read
    require(wire._hex(parent_use_sha256,64) and wire._hex(candidate_sha256,64)
        and wire._hex(challenge,32) and challenge!="0"*32
        and type(issued) is int,"RCV_ACTIVATION_STATUS_REQUEST")
    owner=link.owner
    lock=owner.runner_execution_lock
    require(lock.acquire(blocking=False),"RCV_CHILD_BUSY")
    try:
        def observe():
            history=trials.roots(link.base)
            now=link.now()
            require(type(now) is int and 1<=issued<=now<2**63
                and now-issued<=60,"RCV_ACTIVATION_STATUS_TIME")
            require(len(history)>=2 and history[-1]==link.root
                and owner.hlt_link is link and link.idle() and not link.blocks_update()
                and link.lifecycle is not None and link.lifecycle.drained()
                and not getattr(link,"root_error",False)
                and not getattr(owner,"hlt_v2_queue_pending",False),
                "RCV_CHILD_NOT_DRAINED")
            rec=pairing.load(link.root,crypto=link.crypto)
            require(rec is not None and bool(owner.saved_token)
                and owner.token.get().strip()==owner.saved_token
                and _read(link.root/desktop.SETUP_CONSENT)==desktop.setup_record(rec,owner.saved_token),
                "RCV_ACTIVATION_STATUS_PAIRING")
            path=link.root/control.NAME
            trials._clean_database(path)
            with control._db(link.root) as db:
                _,state,_,sha=control._inspect(db,rec["pairing_id"],rec["session_id"])
            trials._clean_database(path)
            key=bytes.fromhex(rec["key_hex"])
            pin=contract.read_pin(link.root,key,rec["pairing_id"],rec["session_id"])
            require(state=="CONFIRMED" and pin["body"]["contract"]["contract_sha256"]==sha,
                "RCV_CHILD_PIN")
            identity=dict(profile_sha256=wire.PROFILE,pairing_id=rec["pairing_id"],
                session_id=rec["session_id"],contract_sha256=sha)
            row=read_activation_intent_fixture(link.base,parent_use_sha256)
            require(row is not None and row["child"]==identity
                and row["candidate_sha256"]==candidate_sha256,
                "RCV_ACTIVATION_STATUS_MISMATCH")
            _verify_activation_anchor(link,row)
            body=dict(schema=1,purpose="RCV01_ACTIVATION_STATUS_FIXTURE",authority="NOT_ESTABLISHED",
                parent_use_sha256=parent_use_sha256,candidate_sha256=candidate_sha256,
                child=identity,challenge=challenge,request_issued=issued,
                intent_sha256=row["record_sha256"],state="HOLD_REVIEW",
                automatic_retry=False)
            tag=hmac.new(key,b"RCV01-ACTIVATION-STATUS-FIXTURE-V1\x00"+wire.canonical(body),
                hashlib.sha256).hexdigest()
            return dict(body=body,mac=tag)
        first=observe()
        require(observe()==first,"RCV_ACTIVATION_STATUS_CHANGED")
        return first
    finally:lock.release()

def _install_row(intent,phase,attempt=None):
    import runner_rcv01_manifest as manifest
    require(phase in ("INSTALL_ATTEMPT","READY"),"RCV_INSTALL_PHASE")
    row=dict(schema=1,purpose="RCV01_ACTIVATION_INSTALL_FIXTURE",
        authority="NOT_ESTABLISHED",state=phase,parent_use_sha256=intent["parent_use_sha256"],
        intent_sha256=intent["record_sha256"],child=intent["child"],
        baseline_sha256=intent["baseline_sha256"],ceiling=intent["allowances"]["mutations"],
        attempt_sha256=None if attempt is None else attempt["record_sha256"])
    row["record_sha256"]=manifest.digest("RCV01-ACTIVATION-INSTALL-FIXTURE-V1",row)
    return row

def _install_rows(db,intents):
    rows={}
    for parent,phase,raw in db.execute("SELECT parent,phase,raw FROM activation_install ORDER BY parent,phase"):
        require(parent in intents and phase in ("INSTALL_ATTEMPT","READY","READY_CONSENT","READY_HOST_ATTEMPT"),"RCV_INSTALL_RECORD")
        group=rows.setdefault(parent,{})
        attempt=group.get("INSTALL_ATTEMPT")
        if phase=="READY_HOST_ATTEMPT":
            require("READY_CONSENT" in group,"RCV_INSTALL_ORDER")
            expected=_host_attempt_row(intents[parent],group["READY_CONSENT"],wire.decode(raw))
        elif phase=="READY_CONSENT":
            require("READY" in group,"RCV_INSTALL_ORDER")
            saved=wire.decode(raw)
            expected=_ready_consent_row(intents[parent],group["READY"],saved)
        else:
            require((phase=="INSTALL_ATTEMPT" and attempt is None)
                or (phase=="READY" and attempt is not None),"RCV_INSTALL_ORDER")
            expected=_install_row(intents[parent],phase,attempt)
        require(raw==wire.canonical(expected),"RCV_INSTALL_RECORD")
        group[phase]=expected
    return rows

def read_install_fixture(base,parent_use_sha256):
    """Historical local state; READY is not permission to run."""
    from runner_hlt_journal import _connection_path
    require(wire._hex(parent_use_sha256,64),"RCV_ACTIVATION_PARENT")
    path=_activation_registry_path(base)
    require(not any(os.path.lexists(str(path)+s) for s in ("-wal","-shm","-journal")),
        "RCV_ACTIVATION_DIRTY")
    with _connection_path(path) as db:
        intents=_activation_rows(db)
        require(parent_use_sha256 in intents,"RCV_INSTALL_NO_INTENT")
        group=_install_rows(db,intents).get(parent_use_sha256,{})
        return dict(state="READY" if "READY" in group else "HOLD_REVIEW",
            authority="NOT_ESTABLISHED",automatic_retry=False,records=group)

def install_ready_fixture(link,runtime,*,prior_parent,evidence,candidate,child_session,
                          challenge,hold,header,approved=False):
    """Install a baseline into a disposable actual setup-only child root.

    Not an installed application entry point. Permanent attempt is committed
    before any child write. No retry/repair, execution claim, consent or host.
    Old desktop cannot be used as a continuation attach path.
    """
    from runner_hlt_journal import _connection_path
    import runner_rcv01_manifest as manifest
    import runner_hlt_v2_desktop as desktop
    import runner_hlt_v2_trials as trials
    import runner_hlt_v2_evidence as storage
    require(approved is True,"RCV_INSTALL_APPROVAL")
    owner=link.owner
    require(owner.hlt_link is link,"RCV_CHILD_LINK")
    lock=owner.runner_execution_lock
    require(lock.acquire(blocking=False),"RCV_CHILD_BUSY")
    try:
        path=_activation_registry_path(link.base)
        require(not any(os.path.lexists(str(path)+s) for s in ("-wal","-shm","-journal")),
            "RCV_ACTIVATION_DIRTY")
        parent=evidence["parent_use_sha256"]
        args=dict(prior_parent=prior_parent,evidence=evidence,candidate=candidate,child_session=child_session)
        with _connection_path(path,write=True) as db:
            intents=_activation_rows(db)
            require(parent in intents,"RCV_INSTALL_NO_INTENT")
            require(parent not in _install_rows(db,intents),"RCV_INSTALL_ALREADY_ATTEMPTED")
            intent=intents[parent]
            _verify_activation_anchor(link,intent)
            preview=_preview_after_child_setup_locked(link,runtime,**args)
            now=link.now()
            expected=_stage_header(prior_parent,evidence,candidate,preview,challenge,hold,now)
            require(wire.canonical(header)==wire.canonical(expected)
                and intent["child"]==candidate["child"]
                and intent["candidate_sha256"]==expected["candidate_sha256"]
                and intent["hold_sha256"]==expected["hold_sha256"]
                and intent["stage_sha256"]==manifest.digest("RCV01-ACTIVATION-STAGE-FIXTURE-V1",expected)
                and intent["consent_sha256"]==candidate["consent_sha256"]
                and intent["baseline_sha256"]==expected["baseline_sha256"]
                and intent["allowances"]==candidate["allowances"]
                and intent["expires"]==candidate["expires"]
                and intent["issued"]<=now<intent["expires"],"RCV_INSTALL_INTENT_MISMATCH")
            inherited=inspect_stage_fixture(link.base/STAGE_FOLDER,expected,child_session)
            attempt=_install_row(intent,"INSTALL_ATTEMPT")
            db.execute("INSERT INTO activation_install VALUES (?,?,?)",
                (parent,"INSTALL_ATTEMPT",wire.canonical(attempt)))
        # The permanent attempt is committed. Any exception leaves HOLD.
        # Recheck the untouched child and original parent before first write.
        require(_preview_after_child_setup_locked(link,runtime,**args)==preview,
            "RCV_INSTALL_PARENT_CHANGED")
        root=link.root
        io=records.RecordIO(root)
        io.once(root/cycles.SESSION,child_session)
        for name,raw in sorted(inherited.items()):
            target=root/name
            if target.parent!=root:io.mkdir(target.parent)
            io.once(target,wire.decode(raw))
        child=candidate["child"]
        journal.provision(root,child["pairing_id"],child["session_id"],
            intent["allowances"]["mutations"],profile=wire.PROFILE,
            contract_sha256=child["contract_sha256"])
        require(io.snapshot()==dict(inherited,**{cycles.SESSION:wire.canonical(child_session)})
            and plan.snapshot_digest(io.snapshot())==intent["baseline_sha256"],
            "RCV_INSTALL_BASELINE")
        clean_db(root)
        with journal._connection(root) as db:
            ceiling,_,rows=journal._inspect(db,child["pairing_id"],child["session_id"],
                wire.PROFILE,child["contract_sha256"])
            require(ceiling==intent["allowances"]["mutations"] and not rows
                and not journal._stop_value(db),"RCV_INSTALL_JOURNAL")
        require(not any(os.path.lexists(root/n) for n in (desktop.EXECUTION_CLAIM,
            desktop.EXECUTION_CONSENT,desktop.SETUP_STOP,storage.STORAGE,storage.NAME,cycles.REVOKED)),
            "RCV_INSTALL_UNEXPECTED_AUTHORITY")
        cp=prior_parent["checkpoint"]
        p=trials.roots(link.base)[-2]
        require(_observe_closed_root(link.base,p,runtime,crypto=link.crypto,
            version=link.runtime["VERSION"],now=link.now())==prior_parent
            and inspect_stage_fixture(link.base/STAGE_FOLDER,expected,child_session)==inherited
            and intent["issued"]<=link.now()<intent["expires"],"RCV_INSTALL_PARENT_CHANGED")
        with _connection_path(path,write=True) as db:
            intents=_activation_rows(db)
            _verify_activation_anchor(link,intent)
            require(intents[parent]==intent and _install_rows(db,intents).get(parent)=={"INSTALL_ATTEMPT":attempt},
                "RCV_INSTALL_REGISTRY_CHANGED")
            ready=_install_row(intent,"READY",attempt)
            db.execute("INSERT INTO activation_install VALUES (?,?,?)",
                (parent,"READY",wire.canonical(ready)))
        return ready
    finally:lock.release()

def _ready_consent_row(intent,ready,source):
    """Canonical finite consent-binding candidate; not a product grant."""
    import runner_rcv01_manifest as manifest
    require(type(source) is dict
        and wire._hex(source.get("session_sha256"),64)
        and wire._hex(source.get("setup_consent_sha256"),64)
        and manifest.integer(source.get("issued"),intent["issued"],intent["expires"]-1),
        "RCV_READY_CONSENT_FIELDS")
    row=dict(schema=1,purpose="RCV01_READY_CONSENT_FIXTURE",
        state="READY_CONSENT",authority="NOT_ESTABLISHED",
        parent_use_sha256=intent["parent_use_sha256"],
        intent_sha256=intent["record_sha256"],ready_sha256=ready["record_sha256"],
        candidate_sha256=intent["candidate_sha256"],consent_sha256=intent["consent_sha256"],
        child=intent["child"],baseline_sha256=intent["baseline_sha256"],
        session_sha256=source["session_sha256"],setup_consent_sha256=source["setup_consent_sha256"],
        issued=source["issued"],expires=intent["expires"],allowances=intent["allowances"])
    row["record_sha256"]=manifest.digest("RCV01-READY-CONSENT-FIXTURE-V1",row)
    return row

def bind_ready_consent_fixture(link,runtime,*,evidence,candidate,child_session,challenge,
                               hold,header,approved=False):
    """One-shot fixture consent binding after verified READY.

    The explicit trusted fixture approval is not proof of real owner
    authorization. No normal consent/claim files, listener, dispatch,
    production authority or automatic retry. Requires independent Hub
    accounting and a separately reviewed attach gate before product use.
    """
    import runner_rcv01_manifest as manifest
    import runner_hlt_v2_trials as trials
    import runner_hlt_v2_pairing as pairing
    import runner_hlt_v2_contract as contract
    import runner_hlt_v2_control as control
    import runner_hlt_v2_desktop as desktop
    import runner_hlt_v2_evidence as storage
    from runner_hlt_journal import _connection_path
    from runner_job_controller import _read
    require(approved is True,"RCV_READY_CONSENT_APPROVAL")
    owner=link.owner
    require(owner.hlt_link is link,"RCV_CHILD_LINK")
    lock=owner.runner_execution_lock
    require(lock.acquire(blocking=False),"RCV_CHILD_BUSY")
    try:
        parent=evidence["parent_use_sha256"]
        path=_activation_registry_path(link.base)
        require(not any(os.path.lexists(str(path)+s) for s in ("-wal","-shm","-journal")),
            "RCV_ACTIVATION_DIRTY")
        with _connection_path(path,write=True) as db:
            intents=_activation_rows(db)
            require(parent in intents,"RCV_INSTALL_NO_INTENT")
            intent=intents[parent];group=_install_rows(db,intents).get(parent,{})
            _verify_activation_anchor(link,intent)
            require("READY" in group,"RCV_READY_REQUIRED")
            require("READY_CONSENT" not in group,"RCV_READY_CONSENT_ALREADY_BOUND")
            ready=group["READY"]
            def observe():
                history=trials.roots(link.base);now=link.now()
                require(len(history)>=2 and history[-1]==link.root
                    and owner.hlt_link is link and link.idle() and not link.blocks_update()
                    and link.lifecycle is not None and link.lifecycle.drained()
                    and not getattr(link,"root_error",False)
                    and not getattr(owner,"hlt_v2_queue_pending",False),
                    "RCV_CHILD_NOT_DRAINED")
                require(type(now) is int and intent["issued"]<=now<intent["expires"],
                    "RCV_READY_CONSENT_EXPIRED")
                require(not any(os.path.lexists(link.root/n) for n in
                    (desktop.EXECUTION_CLAIM,desktop.EXECUTION_CONSENT,desktop.SETUP_STOP,
                     storage.STORAGE,storage.NAME,cycles.REVOKED)),
                    "RCV_READY_CONSENT_UNEXPECTED_AUTHORITY")
                for root in history[:-1]:trials.previous_closed(root,crypto=link.crypto)
                rec=pairing.load(link.root,crypto=link.crypto)
                require(rec is not None and bool(owner.saved_token)
                    and owner.token.get().strip()==owner.saved_token,
                    "RCV_READY_CONSENT_PAIRING")
                setup=_read(link.root/desktop.SETUP_CONSENT)
                require(setup==desktop.setup_record(rec,owner.saved_token)
                    and _read(link.root/desktop.SETUP_CLAIM)==dict(schema=2,
                        scope=pairing.legacy.SCOPE,profile_sha256=wire.PROFILE),
                    "RCV_READY_CONSENT_PAIRING")
                trials._clean_database(link.root/control.NAME)
                with control._db(link.root) as control_db:
                    _,state,_,sha=control._inspect(control_db,rec["pairing_id"],rec["session_id"])
                trials._clean_database(link.root/control.NAME)
                pin=contract.read_pin(link.root,bytes.fromhex(rec["key_hex"]),
                    rec["pairing_id"],rec["session_id"])
                identity=dict(profile_sha256=wire.PROFILE,pairing_id=rec["pairing_id"],
                    session_id=rec["session_id"],contract_sha256=sha)
                require(state=="CONFIRMED" and pin["body"]["contract"]["contract_sha256"]==sha
                    and identity==intent["child"]==candidate["child"],
                    "RCV_READY_CONSENT_PIN")
                expected=manifest.child_authorization(evidence,identity,
                    consent_sha256=candidate["consent_sha256"],issued=candidate["issued"],
                    expires=candidate["expires"],allowances=candidate["allowances"],now=now,
                    consumed_parent_ids=frozenset())
                require(wire.canonical(expected)==wire.canonical(candidate)
                    and intent["candidate_sha256"]==manifest.digest("RCV01-CHILD-AUTHORIZATION-V2",candidate)
                    and intent["consent_sha256"]==candidate["consent_sha256"]
                    and intent["expires"]==candidate["expires"]
                    and intent["allowances"]==candidate["allowances"]
                    and intent["stage_sha256"]==manifest.digest("RCV01-ACTIVATION-STAGE-FIXTURE-V1",header)
                    and intent["hold_sha256"]==hold["record_sha256"],
                    "RCV_READY_CONSENT_INTENT")
                audit=audit_staged_child_fixture(history[-2],link.base/STAGE_FOLDER,link.root,runtime,
                    evidence=evidence,candidate=candidate,child_session=child_session,
                    challenge=challenge,hold=hold,header=header)
                info=audit["child_prefix"]
                require(audit["state"]=="INHERITED_PREFIX_VERIFIED_LOCAL_ONLY"
                    and audit["baseline_sha256"]==intent["baseline_sha256"]
                    and info["snapshot_sha256"]==intent["baseline_sha256"]
                    and info["mutations"]==info["committed"]==0
                    and info["max_ticks"]==intent["allowances"]["mutations"]
                    and not info["journal_stopped"] and not info["revoked"],
                    "RCV_READY_CONSENT_BASELINE")
                return dict(session_sha256=_digest(child_session),setup_consent_sha256=_digest(setup))
            first=observe()
            require(observe()==first,"RCV_READY_CONSENT_CHANGED")
            first["issued"]=link.now()
            row=_ready_consent_row(intent,ready,first)
            db.execute("INSERT INTO activation_install VALUES (?,?,?)",
                (parent,"READY_CONSENT",wire.canonical(row)))
            require(_install_rows(db,intents)[parent]["READY_CONSENT"]==row,
                "RCV_READY_CONSENT_READBACK")
        return row
    finally:lock.release()

def _host_attempt_row(intent,bound,source):
    import runner_rcv01_manifest as manifest
    require(type(source) is dict
        and manifest.integer(source.get("issued"),bound["issued"],intent["expires"]-1),
        "RCV_HOST_ATTEMPT_TIME")
    row=dict(schema=1,purpose="RCV01_READY_HOST_ATTEMPT_FIXTURE",
        state="READY_HOST_ATTEMPT",authority="NOT_ESTABLISHED",
        parent_use_sha256=intent["parent_use_sha256"],child=intent["child"],
        intent_sha256=intent["record_sha256"],ready_consent_sha256=bound["record_sha256"],
        baseline_sha256=intent["baseline_sha256"],issued=source["issued"],
        expires=intent["expires"],allowances=intent["allowances"])
    row["record_sha256"]=manifest.digest("RCV01-READY-HOST-ATTEMPT-FIXTURE-V1",row)
    return row

def build_ready_host_fixture(link,runtime,*,evidence,candidate,child_session,challenge,
                             hold,header,approved=False,local_approval=None):
    """One isolated authenticated synthetic Host. Not a product attach/grant.

    Caller explicitly owns a disposable fixture directory and all writers,
    including listener lifetime. Permanent host attempt before construction;
    no automatic reattach, actual provider dispatch, real consent or DB.
    Only the existing bounded kernel and signed v2 dispatcher are reused.
    """
    import threading
    import runner_rcv01_manifest as manifest
    import runner_hlt_v2_trials as trials
    import runner_hlt_v2_pairing as pairing
    import runner_hlt_v2_contract as contract
    import runner_hlt_v2_control as control
    import runner_hlt_v2_desktop as desktop
    import runner_hlt_v2_evidence as storage
    from runner_hlt_v2_host import Host
    from runner_hlt_journal import _connection_path
    from runner_job_controller import _read
    require(approved is True,"RCV_HOST_APPROVAL")
    owner=link.owner;lock=owner.runner_execution_lock
    require(owner.hlt_link is link,"RCV_CHILD_LINK")
    require(lock.acquire(blocking=False),"RCV_CHILD_BUSY")
    try:
        parent=evidence["parent_use_sha256"]
        path=_activation_registry_path(link.base)
        require(not any(os.path.lexists(str(path)+s) for s in ("-wal","-shm","-journal")),
            "RCV_ACTIVATION_DIRTY")
        history=trials.roots(link.base)
        require(len(history)>=2 and history[-1]==link.root and link.idle()
            and not link.blocks_update() and link.lifecycle is not None and link.lifecycle.drained()
            and not getattr(link,"root_error",False) and not getattr(owner,"hlt_v2_queue_pending",False),
            "RCV_CHILD_NOT_DRAINED")
        root=link.root;io=records.RecordIO(root)
        if local_approval is not None or os.path.lexists(_local_approval_path(link.base)):
            require(local_approval is not None and _read_local_approval(link,evidence,candidate,child_session)==local_approval,
                "RCV_LOCAL_APPROVAL_REQUIRED")
        rec=pairing.load(root,crypto=link.crypto)
        require(rec is not None,"RCV_HOST_PAIRING")
        key=bytes.fromhex(rec["key_hex"])
        child=manifest.identity(candidate["child"])
        link.sample_auth() # trusted owner thread only
        token=owner.saved_token
        def pin():
            require(pairing.load(root,crypto=link.crypto)==rec
                and rec["pairing_id"]==child["pairing_id"] and rec["session_id"]==child["session_id"],
                "RCV_HOST_PAIRING")
            trials._clean_database(root/control.NAME)
            with control._db(root) as control_db:
                _,state,_,sha=control._inspect(control_db,rec["pairing_id"],rec["session_id"])
            trials._clean_database(root/control.NAME)
            record=contract.read_pin(root,key,rec["pairing_id"],rec["session_id"])
            require(state=="CONFIRMED" and sha==child["contract_sha256"]
                and record["body"]["contract"]["contract_sha256"]==sha,"RCV_HOST_PIN")
            return dict(child)
        forbidden=(desktop.EXECUTION_CLAIM,desktop.EXECUTION_CONSENT,desktop.SETUP_STOP,
            storage.STORAGE,storage.NAME)
        setup=_read(root/desktop.SETUP_CONSENT)
        def local_binding():
            return (owner.hlt_link is link and trials.current_root(link.base)==root
                and not owner.closing and bool(token) and owner.saved_token==token
                and link.auth_valid
                and not getattr(owner,"hlt_v2_queue_pending",False)
                and _read(root/desktop.SETUP_CONSENT)==setup==desktop.setup_record(rec,token)
                and _read(root/desktop.SETUP_CLAIM)==dict(schema=2,
                    scope=pairing.legacy.SCOPE,profile_sha256=wire.PROFILE)
                and not any(os.path.lexists(root/n) for n in forbidden))
        with _connection_path(path,write=True) as db:
            intents=_activation_rows(db)
            require(parent in intents,"RCV_INSTALL_NO_INTENT")
            intent=intents[parent];group=_install_rows(db,intents).get(parent,{})
            _verify_activation_anchor(link,intent)
            require("READY_CONSENT" in group,"RCV_HOST_CONSENT_REQUIRED")
            require("READY_HOST_ATTEMPT" not in group,"RCV_HOST_ALREADY_ATTEMPTED")
            bound=group["READY_CONSENT"];now=link.now()
            require(local_binding() and pin()==child and bound["child"]==child
                and bound["issued"]<=now<bound["expires"]
                and bound["session_sha256"]==_digest(child_session)
                and bound["setup_consent_sha256"]==_digest(setup)
                and bound["candidate_sha256"]==manifest.digest("RCV01-CHILD-AUTHORIZATION-V2",candidate),
                "RCV_HOST_BINDING")
            proof=audit_staged_child_fixture(history[-2],link.base/STAGE_FOLDER,root,runtime,
                evidence=evidence,candidate=candidate,child_session=child_session,
                challenge=challenge,hold=hold,header=header)
            info=proof["child_prefix"]
            require(proof["state"]=="INHERITED_PREFIX_VERIFIED_LOCAL_ONLY"
                and info["mutations"]==0 and info["snapshot_sha256"]==bound["baseline_sha256"]
                and info["max_ticks"]==bound["allowances"]["mutations"]
                and not info["revoked"] and not info["journal_stopped"],"RCV_HOST_BASELINE")
            baseline=io.snapshot()
            attempt=_host_attempt_row(intent,bound,dict(issued=now))
            db.execute("INSERT INTO activation_install VALUES (?,?,?)",
                (parent,"READY_HOST_ATTEMPT",wire.canonical(attempt)))
            require(_install_rows(db,intents)[parent]["READY_HOST_ATTEMPT"]==attempt,
                "RCV_HOST_READBACK")
        # Do not write standard consent/claim or attach to desktop. A caller
        # cannot convert this disposable host into an ordinary 40-tick grant.
        cancel=threading.Event()
        def live():
            try:
                moment=link.now()
                if cancel.is_set() or not bound["issued"]<=moment<bound["expires"] or not local_binding():
                    return False
                if pin()!=child or io.exists(root/cycles.REVOKED):return False
                current=io.snapshot()
                if any(current.get(n)!=v for n,v in baseline.items()):return False
                _verify_activation_anchor(link,intent)
                if local_approval is not None and _read_local_approval(link,evidence,candidate,child_session)!=local_approval:return False
                if local_approval is None and os.path.lexists(_local_approval_path(link.base)):return False
                observed=read_install_fixture(link.base,parent)["records"]
                return observed.get("READY_HOST_ATTEMPT")==attempt and observed.get("READY_CONSENT")==bound
            except Exception:return False
        def transition(response):
            # This local guard is not proof of provider accounting. A
            # violation after journal claim remains pending, never repaired.
            if response is not None:
                current=io.snapshot()
                decisions=sum("/" in n for n in set(current)-set(baseline))
                require(decisions<bound["allowances"]["judgments"],"RCV_HOST_JUDGMENT_LIMIT")
            return cycles.tick(root,child_session,runtime,now=link.now,
                authorized=lambda s:s==child_session and live(),
                execution_lock=lock,response=response,record_io=io)
        def revoke():
            cancel.set()
            value=dict(session_sha256=_digest(child_session))
            try:io.once(root/cycles.REVOKED,value)
            except FileExistsError:require(io.read(root/cycles.REVOKED)==value,"RCV_HOST_REVOKE")
            return not mutation_lock.locked()
        def public_status():
            terminal=root/"synthetic_cycle_terminal.local.json"
            if not io.exists(terminal):return dict(state="WAITING",reason=None,completed_cycles=None)
            saved=io.read(terminal)
            return {k:saved[k] for k in ("state","reason","completed_cycles")}
        mutation_lock=threading.Lock()
        require(live(),"RCV_HOST_INACTIVE")
        host=Host(root=root,key=key,pairing=child["pairing_id"],session=child_session,
            runtime=runtime,now=link.now,pin=pin,authorized=live,can_read=live,
            snapshot=io.snapshot,transition=transition,mutation_lock=mutation_lock,cancel=cancel,
            revoke=revoke,public_status=public_status,app_version=link.runtime["VERSION"],
            fixed_result_bound=runtime["pilot_expected"](),fixture_ephemeral=True)
        host._rcv_fixture_link=link
        host._rcv_fixture_lifecycle_started=False
        return host
    finally:lock.release()

class ReadyListenerFixture:
    """Owner-thread adapter for the existing finite listener lifecycle.

    Disposable only: no installed GUI path, grant, automatic restoration,
    reattach or ordinary desktop poll while reserved. The caller uses this
    adapter's poll on the owner thread and drains on exit. A failed drain
    deliberately keeps the existing busy/update gate reserved.
    """
    def __init__(self,link,host):
        self.link=link
        self.host=host
        self.lifecycle=None
        self.started=False
        self.released=False
        self.control=None
        self.combined=None
        self.data_attached=False

    def start(self,*,approved=False,port=0,fresh_reconnect=False):
        from runner_hlt_lifecycle import ListenerLifecycle
        link=self.link;owner=link.owner
        require(approved is True and type(fresh_reconnect) is bool,"RCV_LISTENER_APPROVAL")
        lock=owner.runner_execution_lock
        require(lock.acquire(blocking=False),"RCV_CHILD_BUSY")
        try:
            require(not self.started and not getattr(self.host,"_rcv_fixture_lifecycle_started",True)
                and getattr(self.host,"_rcv_fixture_link",None) is link
                and owner.hlt_link is link and link.idle() and not link.blocks_update()
                and link.lifecycle is not None and link.lifecycle.drained()
                and not link.reserved and not getattr(owner,"hlt_v2_queue_pending",False),
                "RCV_LISTENER_BUSY")
            link.sample_auth()
            require(self.host._args["authorized"]() is True,"RCV_HOST_INACTIVE")
            self.started=True
            self.host._rcv_fixture_lifecycle_started=True
            listener_host=self.host
            if fresh_reconnect:
                # Reuse the released two-route host. Its data route stays
                # unbound until a new process-local mutual proof succeeds.
                from runner_hlt_v2_control import ControlHost,CombinedHost
                args=self.host._args
                token=owner.saved_token
                def setup_allowed():
                    # No control DB reads from its own write transaction,
                    # no UI widget access on the HTTP worker.
                    moment=link.now()
                    return (not args["cancel"].is_set() and link.auth_valid
                        and owner.hlt_link is link and not owner.closing
                        and bool(token) and owner.saved_token==token
                        and not getattr(owner,"hlt_v2_queue_pending",False)
                        and type(moment) is int
                        and args["session"]["issued"]<=moment<args["session"]["expires"])
                self.control=ControlHost(args["root"],args["key"],args["pairing"],
                    args["session"]["session_id"],allowed=setup_allowed,now=link.now,
                    fixture_ephemeral=True)
                self.combined=CombinedHost(self.control)
                listener_host=self.combined
            self.lifecycle=ListenerLifecycle(listener_host,port)
            link.lifecycle=self.lifecycle
            # Existing owner reservation protects all normal writer paths;
            # no legacy execution consent or desktop Host is created.
            link.reserved=True
            owner.busy=owner.parquet_busy=True
            try:
                owner.buttons()
                self.lifecycle.start()
            except BaseException:
                self.host._args["cancel"].set()
                # Ambiguous startup must retain the gate; explicit drain or
                # review is required. No restart or new grant.
                if self.lifecycle.blocks_update():
                    self.lifecycle.begin_drain()
                raise
        finally:lock.release()

    def stop(self):
        require(self.started and self.lifecycle is not None,"RCV_LISTENER_NOT_STARTED")
        self.host._args["cancel"].set()
        self.lifecycle.begin_drain()

    def poll(self):
        """Only owner thread may sample UI; never HTTP worker."""
        require(self.started and self.lifecycle is not None,"RCV_LISTENER_NOT_STARTED")
        if self.released:return "DRAINED"
        link=self.link;owner=link.owner
        link.sample_auth()
        if not self.lifecycle.drained():
            if self.host._args["authorized"]() is not True:self.stop()
            if self.host._args["cancel"].is_set():return "DRAINING"
            if self.control is not None:
                try:
                    binding=self.control.read_binding()
                except (ValueError,OSError):
                    if self.data_attached:
                        self.stop()
                        return "DRAINING"
                    return "WAITING_FRESH_PROOF"
                if not self.data_attached:
                    from runner_hlt_v2_host import Host
                    lock=owner.runner_execution_lock
                    if not lock.acquire(blocking=False):return "WAITING_FRESH_PROOF"
                    try:
                        require(binding==self.host.read_binding()
                            and self.host._args["authorized"]() is True,"RCV_FRESH_PROOF_BINDING")
                        # Same callbacks, mutation lock, cancellation and
                        # existing journal. The raw fixture host is never
                        # served on this listener; attach the freshly pinned
                        # data route exactly once.
                        args=dict(self.host._args,pin=self.control.read_binding)
                        data=Host(**args,fixture_ephemeral=True)
                        self.combined.attach(data,approved=True)
                        self.data_attached=True
                    except BaseException:
                        self.stop()
                        raise
                    finally:lock.release()
            return "ACTIVE"
        lock=owner.runner_execution_lock
        if not lock.acquire(blocking=False):return "DRAINING"
        try:
            require(owner.hlt_link is link and link.lifecycle is self.lifecycle
                and link.reserved and self.lifecycle.drained(),"RCV_LISTENER_CHANGED")
            self.host._args["cancel"].set()
            link.reserved=False
            owner.busy=owner.parquet_busy=False
            self.released=True
            owner.buttons()
            return "DRAINED"
        finally:lock.release()

def require_ordinary_path_fixture(base,root,session_id,*,fresh=False):
    """Ordinary path exclusion for the unsigned integration candidate.

    Reject any current child with a durable recovery intent, even before
    INSTALL_ATTEMPT/session writes. Never use the normal 40-tick grant or
    ordinary attach for recovery. Malformed/dirty registry fails closed.
    First-generation exclusion while any recovery anchor or stage survives.
    Complete rollback/removal of all independent evidence is not detectable.
    """
    from runner_hlt_journal import _connection_path
    require(type(fresh) is bool and wire._hex(session_id,32),"RCV_ORDINARY_IDENTITY")
    path=_activation_registry_path(base)
    require(not any(os.path.lexists(str(path)+s) for s in ("-wal","-shm","-journal")),
        "RCV_ACTIVATION_DIRTY")
    if os.path.lexists(path):
        with _connection_path(path) as db:
            rows=_activation_rows(db)
            _install_rows(db,rows)
            require(all(row["child"]["session_id"]!=session_id for row in rows.values()),
                "UNCERTAIN_COMMIT:RCV_ORDINARY_PATH")
    require(not os.path.lexists(_anchor_path(base))
        and not os.path.lexists(_local_approval_path(base))
        and not os.path.lexists(_proposal_path(base))
        and not os.path.lexists(_command_path(base))
        and not os.path.lexists(_ack_path(base))
        and not os.path.lexists(_closure_path(base))
        and not os.path.lexists(_activation_registry_path(base).parent/STAGE_FOLDER),
        "UNCERTAIN_COMMIT:RCV_ORDINARY_PATH")
    if fresh:require_empty_fresh_baseline(root)


class RecoveryControllerFixture:
    """Single owner-thread recovery command for the unsigned review build.

    Existing independently verified synthetic stages only. The trusted
    fixture caller supplies explicit approval and both fresh proofs; this
    is NOT a real owner-consent UI, provider authorization or installed
    command transport. No retry, automatic reattach or new trial allocation.
    All calls occur on the same owner thread; each existing stage takes
    the common writer lock. No nested GUI event loop between stages.
    """
    def __init__(self,link,runtime):
        import threading
        self.link=link
        self.runtime=runtime
        self.owner_thread=threading.get_ident()
        self.attempted=False
        self.listener=None
        self.state="IDLE"
        self.header=None
        self.intent=None
        self.ready=None
        self.bound=None
        self.closure=None
        self.closure_attempted=False
        self._closure_context=None

    def _owner(self):
        import threading
        require(threading.get_ident()==self.owner_thread
            and self.link.owner.hlt_link is self.link,"RCV_CONTROLLER_OWNER")

    def start(self,*,prior_parent,evidence,candidate,child_session,challenge,
              hub_proof,lab_proof,approved=False,port=0,protected_approval=False):
        import runner_rcv01_manifest as manifest
        import runner_hlt_v2_pairing as pairing
        self._owner()
        require(approved is True,"RCV_CONTROLLER_APPROVAL")
        require(not self.attempted,"RCV_CONTROLLER_ALREADY_ATTEMPTED")
        require(type(port) is int and 0<=port<=65535,"RCV_CONTROLLER_PORT")
        link=self.link
        require(type(protected_approval) is bool,"RCV_LOCAL_APPROVAL_REQUIRED")
        local_approval=None
        if protected_approval:
            local_approval=_read_local_approval(link,evidence,candidate,child_session)
        else:
            require(not os.path.lexists(_local_approval_path(link.base)),"RCV_LOCAL_APPROVAL_REQUIRED")
        # A partial earlier attempt cannot become a new controller run.
        require(not any(os.path.lexists(p) for p in
            (_anchor_path(link.base),_activation_registry_path(link.base),
             _activation_registry_path(link.base).parent/STAGE_FOLDER)),
            "RCV_CONTROLLER_EXISTING_ATTEMPT")
        args=dict(prior_parent=prior_parent,evidence=evidence,candidate=candidate,
            child_session=child_session)
        preview=preview_after_child_setup(link,self.runtime,**args)
        rec=pairing.load(link.root,crypto=link.crypto)
        require(rec is not None and preview["child"]==candidate["child"]
            and rec["pairing_id"]==candidate["child"]["pairing_id"]
            and rec["session_id"]==candidate["child"]["session_id"],
            "RCV_CONTROLLER_PAIRING")
        # Verify proof envelopes rather than trusting caller-supplied
        # consumed/HOLD rows. Local durable single-use intent is still
        # required before any child installation or host construction.
        parent=evidence["parent_use_sha256"]
        used,hold=manifest.fixture_verify_hold_records({parent:challenge},{},
            evidence,candidate,key=bytes.fromhex(rec["key_hex"]),
            hub_proof=hub_proof,lab_proof=lab_proof,now=link.now())
        self.attempted=True
        self.state="PREPARING"
        try:
            staged=dict(args,challenge=used,hold=hold)
            self.header=stage_child_fixture(link,self.runtime,**staged)
            provision_activation_registry_fixture(link.base,approved=True)
            activation=dict(staged,header=self.header)
            self.intent=reserve_activation_intent_fixture(link,self.runtime,
                approved=True,**activation)
            self.ready=install_ready_fixture(link,self.runtime,approved=True,**activation)
            consent=dict(evidence=evidence,candidate=candidate,child_session=child_session,
                challenge=used,hold=hold,header=self.header)
            self.bound=bind_ready_consent_fixture(link,self.runtime,approved=True,**consent)
            host=build_ready_host_fixture(link,self.runtime,approved=True,local_approval=local_approval,**consent)
            self.listener=ReadyListenerFixture(link,host)
            if protected_approval:
                self._closure_context=wire.decode(wire.canonical(consent))
            self.listener.start(approved=True,port=port,fresh_reconnect=True)
            self.state="WAITING_FRESH_PROOF"
            return self.state
        except BaseException:
            self.state="HOLD_REVIEW"
            if self.listener is not None and self.listener.started and self.listener.lifecycle is not None:
                self.listener.stop()
            raise

    def poll(self):
        self._owner()
        if self.listener is None:return self.state
        try:
            state=self.listener.poll()
        except BaseException:
            self.state="HOLD_REVIEW"
            self.listener.stop()
            raise
        if self.state=="HOLD_REVIEW":
            # Drain without upgrading a failed start to success.
            return self.state
        if state=="DRAINED" and self._closure_context is not None and not self.closure_attempted:
            self.closure_attempted=True
            try:
                self.closure=finalize_recovery_closure_review(self)
            except Exception:
                self.state="HOLD_REVIEW"
                return self.state
        self.state=state
        return state

    def stop(self):
        self._owner()
        require(self.listener is not None and self.listener.started
            and self.listener.lifecycle is not None,"RCV_CONTROLLER_NOT_STARTED")
        self.listener.stop()
        if self.state!="HOLD_REVIEW":self.state="DRAINING"


LOCAL_APPROVAL_REVIEW="rcv01-local-owner-approval-review.dpapi"

def _local_approval_path(base):
    from runner_job_controller import _directory
    return _directory(base)/LOCAL_APPROVAL_REVIEW

def _local_approval_record(link,evidence,candidate,child_session,issued,hub_consent=None,context=None):
    import runner_rcv01_manifest as manifest
    import runner_hlt_v2_desktop as desktop
    from runner_job_controller import _read
    require(manifest.integer(issued,candidate["issued"],candidate["expires"]-1),
        "RCV_LOCAL_APPROVAL_TIME")
    row=dict(schema=1,purpose="RCV01_LOCAL_OWNER_APPROVAL_REVIEW",
        authority="NOT_ESTABLISHED",scope="ONE_STORAGE_UNBOUND_SYNTHETIC_CONTINUATION",
        parent_use_sha256=evidence["parent_use_sha256"],
        candidate_sha256=manifest.digest("RCV01-CHILD-AUTHORIZATION-V2",candidate),
        evidence_sha256=candidate["checkpoint_evidence_sha256"],
        hub_consent_sha256=candidate["consent_sha256"],child=candidate["child"],
        session_sha256=_digest(child_session),
        setup_consent_sha256=_digest(_read(link.root/desktop.SETUP_CONSENT)),
        original_budget=evidence["budget"],allowances=candidate["allowances"],
        issued=issued,expires=candidate["expires"])
    if hub_consent is not None:
        row["hub_consent"]=verify_hub_consent_review(hub_consent,evidence,candidate)
    if context is not None:
        require(manifest.exact(context,"prior_parent evidence candidate child_session challenge")
            and context["evidence"]==evidence and context["candidate"]==candidate
            and context["child_session"]==child_session,"RCV_LOCAL_CONTEXT")
        parent=evidence["parent_use_sha256"]
        challenge=context["challenge"]
        manifest._validate_challenges({parent:challenge})
        require(challenge["state"]=="ISSUED"
            and challenge["candidate_sha256"]==row["candidate_sha256"]
            and challenge["issued"]<=issued<challenge["expires"],"RCV_LOCAL_CONTEXT_CHALLENGE")
        row["context"]=context
    return row

def _load_local_approval(link):
    """Read-only exact protected approval; not proof of real human action."""
    import stat
    path=_local_approval_path(link.base)
    require(os.path.lexists(path),"RCV_LOCAL_APPROVAL_MISSING")
    info=path.lstat()
    require(stat.S_ISREG(info.st_mode) and not path.is_symlink()
        and not getattr(info,"st_file_attributes",0)&0x400,"RCV_LOCAL_APPROVAL_FILE")
    with path.open("rb") as stream:blob=stream.read(16385)
    require(1<=len(blob)<=16384,"RCV_LOCAL_APPROVAL_SIZE")
    try:
        raw=link.crypto(blob,False)
        return wire.decode(raw)
    except Exception:
        raise ValueError("RCV_LOCAL_APPROVAL_MISMATCH") from None

def _read_local_approval(link,evidence,candidate,child_session):
    row=_load_local_approval(link)
    try:
        require(wire.canonical(row)==wire.canonical(_local_approval_record(link,evidence,candidate,
            child_session,row["issued"],row.get("hub_consent"),row.get("context")))
            and row["issued"]<=link.now()<row["expires"],"RCV_LOCAL_APPROVAL_MISMATCH")
        return row
    except Exception:
        raise ValueError("RCV_LOCAL_APPROVAL_MISMATCH") from None

def approve_local_recovery_review(link,runtime,*,prior_parent,evidence,candidate,
                                  child_session,approved=False,hub_consent=None,challenge=None):
    """Trusted local owner-thread approval boundary for unsigned review.

    A reviewed UI/caller must obtain actual finite owner approval before
    invoking it. Not remotely callable, not a grant, no automatic approval.
    The fixture test simulates this trusted event; real UI is not wired.
    """
    require(approved is True,"RCV_LOCAL_APPROVAL_REQUIRED")
    owner=link.owner;lock=owner.runner_execution_lock
    require(owner.hlt_link is link,"RCV_CONTROLLER_OWNER")
    require(lock.acquire(blocking=False),"RCV_CHILD_BUSY")
    try:
        path=_local_approval_path(link.base)
        require(not any(os.path.lexists(x) for x in
            (path,_command_path(link.base),_ack_path(link.base),_anchor_path(link.base),_activation_registry_path(link.base),
             _activation_registry_path(link.base).parent/STAGE_FOLDER)),
            "RCV_LOCAL_APPROVAL_ALREADY_BOUND")
        _preview_after_child_setup_locked(link,runtime,prior_parent=prior_parent,
            evidence=evidence,candidate=candidate,child_session=child_session)
        context=None if challenge is None else dict(prior_parent=prior_parent,evidence=evidence,
            candidate=candidate,child_session=child_session,challenge=challenge)
        row=_local_approval_record(link,evidence,candidate,child_session,link.now(),hub_consent,context)
        blob=link.crypto(wire.canonical(row),True)
        require(type(blob) is bytes and 1<=len(blob)<=16384,"RCV_LOCAL_APPROVAL_SIZE")
        with path.open("xb") as stream:
            stream.write(blob);stream.flush();os.fsync(stream.fileno())
        require(_read_local_approval(link,evidence,candidate,child_session)==row,
            "RCV_LOCAL_APPROVAL_READBACK")
        return row
    finally:lock.release()


ACTIVATION_COMMAND_REVIEW="rcv01-activation-command-review.json"
ACTIVATION_ACK_REVIEW="rcv01-activation-ack-review.json"
ACTIVATION_START_BYTES=8192
_START_DOMAIN="RCV01-ACTIVATION-START-REVIEW-V1"
_ACK_DOMAIN="RCV01-ACTIVATION-ACK-REVIEW-V1"

def _ack_path(base):
    from runner_job_controller import _directory
    return _directory(base)/ACTIVATION_ACK_REVIEW

def _command_path(base):
    from runner_job_controller import _directory
    return _directory(base)/ACTIVATION_COMMAND_REVIEW

def verify_hub_consent_review(envelope,evidence,candidate):
    """Independently compare the Hub finite consent proposal, not authority."""
    import runner_rcv01_manifest as manifest
    require(manifest.exact(envelope,"body sha256"),"RCV_HUB_CONSENT_SHAPE")
    body=envelope["body"]
    require(manifest.exact(body,"schema purpose authority parent_use_sha256 checkpoint_evidence_sha256 child parent_consent_sha256 roles provider_identity policy issued expires allowances")
        and type(body["schema"]) is int and body["schema"]==1
        and body["purpose"]=="RCV01_FINITE_OWNER_CONSENT_FIXTURE"
        and body["authority"]=="NOT_ESTABLISHED"
        and body["parent_use_sha256"]==evidence["parent_use_sha256"]==candidate["parent_use_sha256"]
        and body["checkpoint_evidence_sha256"]==candidate["checkpoint_evidence_sha256"]
        and body["child"]==candidate["child"] and body["policy"]==evidence["budget"]["policy"]
        and body["issued"]==candidate["issued"] and body["expires"]==candidate["expires"]
        and wire.canonical(body["allowances"])==wire.canonical(candidate["allowances"])
        and wire._hex(body["parent_consent_sha256"],64)
        and type(body["roles"]) is dict and set(body["roles"])==wire.legacy.STAGES,
        "RCV_HUB_CONSENT_BINDING")
    require(all(manifest.exact(x,"provider model") and x["provider"] in ("GPT","DeepSeek")
        and type(x["model"]) is str and 0<len(x["model"])<=128 for x in body["roles"].values()),
        "RCV_HUB_CONSENT_ROLES")
    ids=body["provider_identity"]
    require(type(ids) is dict and set(ids)=={x["provider"] for x in body["roles"].values()}
        and all(wire._hex(x,64) for x in ids.values()),"RCV_HUB_CONSENT_IDENTITY")
    require(envelope["sha256"]==candidate["consent_sha256"]==
        manifest.digest("RCV01-FINITE-OWNER-CONSENT-FIXTURE-V1",body),"RCV_HUB_CONSENT_DIGEST")
    return envelope


def read_activation_command_review(link):
    """Verify Hub's narrow START ticket against local protected context.

    No command arguments, paths, grants or owner approval from the peer.
    Read-only; owner-thread enqueue is the separate durable ACK step.
    """
    import hmac,stat
    import runner_rcv01_manifest as manifest
    import runner_hlt_v2_pairing as pairing
    path=_command_path(link.base)
    info=path.lstat()
    require(stat.S_ISREG(info.st_mode) and not path.is_symlink()
        and not getattr(info,"st_file_attributes",0)&0x400,"RCV_COMMAND_FILE")
    with path.open("rb") as stream:raw=stream.read(ACTIVATION_START_BYTES+1)
    require(len(raw)<=ACTIVATION_START_BYTES,"RCV_ACTIVATION_FRAME")
    envelope=wire.decode(raw)
    require(manifest.exact(envelope,"body mac") and wire._hex(envelope["mac"],64),
        "RCV_COMMAND_SHAPE")
    body=envelope["body"]
    require(manifest.exact(body,"schema purpose child parent_use_sha256 candidate_sha256 consent_sha256 challenge_sha256 hub_proof lab_proof request_id issued expires")
        and type(body["schema"]) is int and body["schema"]==1
        and body["purpose"]=="RCV01_ACTIVATION_START_REVIEW"
        and wire._hex(body["request_id"],32) and body["request_id"]!="0"*32,
        "RCV_COMMAND_SHAPE")
    now=link.now()
    require(manifest.integer(body["issued"],max(1,now-60),now)
        and manifest.integer(body["expires"],now+1,body["issued"]+60),"RCV_COMMAND_TIME")
    rec=pairing.load(link.root,crypto=link.crypto)
    require(rec is not None,"RCV_COMMAND_PAIRING")
    child=manifest.identity(body["child"])
    require(child["pairing_id"]==rec["pairing_id"] and child["session_id"]==rec["session_id"],
        "RCV_COMMAND_PAIRING")
    key=bytes.fromhex(rec["key_hex"])
    expected=hmac.new(key,_START_DOMAIN.encode("ascii")+bytes([0])+wire.canonical(body),
        hashlib.sha256).hexdigest()
    require(hmac.compare_digest(expected,envelope["mac"]),"RCV_COMMAND_MAC")
    row=_load_local_approval(link)
    require(type(row.get("context")) is dict and "hub_consent" in row,"RCV_LOCAL_CONTEXT")
    context=row["context"]
    require(manifest.exact(context,"prior_parent evidence candidate child_session challenge"),"RCV_LOCAL_CONTEXT")
    evidence=context["evidence"];candidate=context["candidate"];challenge=context["challenge"]
    saved=_read_local_approval(link,evidence,candidate,context["child_session"])
    require(saved==row and child==candidate["child"]
        and body["parent_use_sha256"]==saved["parent_use_sha256"]
        and body["candidate_sha256"]==saved["candidate_sha256"]
        and body["consent_sha256"]==saved["hub_consent_sha256"]
        and body["challenge_sha256"]==challenge["record_sha256"]
        and body["expires"]==min(candidate["expires"],challenge["expires"],body["issued"]+60)
        and challenge["issued"]<=body["issued"],"RCV_COMMAND_BINDING")
    manifest.fixture_verify_hold_records({body["parent_use_sha256"]:challenge},{},
        evidence,candidate,key=key,hub_proof=body["hub_proof"],lab_proof=body["lab_proof"],now=now)
    args=dict(context,hub_proof=body["hub_proof"],lab_proof=body["lab_proof"])
    return args

def queue_activation_command_review(link,runtime):
    """One durable QUEUED_REVIEW ACK before the owner starts the controller.

    No grant is implied. Missing ACK, stale ticket or partial durable file
    is HOLD, not a new send or retry. Caller is the trusted owner thread.
    """
    import hmac
    import runner_rcv01_manifest as manifest
    import runner_hlt_v2_pairing as pairing
    lock=link.owner.runner_execution_lock
    require(lock.acquire(blocking=False),"RCV_CHILD_BUSY")
    try:
        path=_ack_path(link.base)
        require(not os.path.lexists(path),"RCV_ACTIVATION_ALREADY_QUEUED")
        args=read_activation_command_review(link)
        _preview_after_child_setup_locked(link,runtime,
            **{k:args[k] for k in ("prior_parent","evidence","candidate","child_session")})
        with _command_path(link.base).open("rb") as stream:raw=stream.read(ACTIVATION_START_BYTES+1)
        body=wire.decode(raw)["body"]
        # A second complete observation checks the retained exact ticket.
        require(read_activation_command_review(link)==args,"RCV_COMMAND_CHANGED")
        with _command_path(link.base).open("rb") as stream:
            require(stream.read(ACTIVATION_START_BYTES+1)==raw,"RCV_COMMAND_CHANGED")
        require(link.now()<body["expires"],"RCV_COMMAND_TIME")
        rec=pairing.load(link.root,crypto=link.crypto)
        key=bytes.fromhex(rec["key_hex"])
        ack=dict(schema=1,purpose="RCV01_ACTIVATION_ACK_REVIEW",child=body["child"],
            parent_use_sha256=body["parent_use_sha256"],
            request_sha256=manifest.digest(_START_DOMAIN,body),state="QUEUED_REVIEW",
            authority="NOT_ESTABLISHED",automatic_retry=False)
        encoded=wire.canonical(dict(body=ack,mac=hmac.new(key,_ACK_DOMAIN.encode("ascii")
            +bytes([0])+wire.canonical(ack),hashlib.sha256).hexdigest()))
        with path.open("xb") as stream:
            stream.write(encoded);stream.flush();os.fsync(stream.fileno())
        require(path.read_bytes()==encoded,"RCV_ACTIVATION_ACK_READBACK")
        return args
    finally:lock.release()


ACTIVATION_PROPOSAL_REVIEW="rcv01-activation-proposal-review.json"
_PROPOSAL_DOMAIN="RCV01-ACTIVATION-PROPOSAL-REVIEW-V1"
ACTIVATION_PROPOSAL_BYTES=16384

def _proposal_path(base):
    from runner_job_controller import _directory
    return _directory(base)/ACTIVATION_PROPOSAL_REVIEW

def read_activation_proposal_review(link):
    """Verify a non-authorizing proposal from the authenticated paired peer.

    No remote path, approval flag, previous-root descriptor or authority.
    No writes or UI operations. Caller must re-preview actual local parent.
    """
    import hmac,stat
    import runner_rcv01_manifest as manifest
    import runner_hlt_v2_pairing as pairing
    path=_proposal_path(link.base)
    info=path.lstat()
    require(stat.S_ISREG(info.st_mode) and not path.is_symlink()
        and not getattr(info,"st_file_attributes",0)&0x400,"RCV_PROPOSAL_FILE")
    with path.open("rb") as stream:raw=stream.read(ACTIVATION_PROPOSAL_BYTES+1)
    require(len(raw)<=ACTIVATION_PROPOSAL_BYTES,"RCV_PROPOSAL_FRAME")
    envelope=wire.decode(raw)
    require(manifest.exact(envelope,"body mac") and wire._hex(envelope["mac"],64),"RCV_PROPOSAL_SHAPE")
    body=envelope["body"]
    require(manifest.exact(body,"schema purpose child issued expires request_id evidence candidate child_session challenge hub_consent")
        and type(body["schema"]) is int and body["schema"]==1
        and body["purpose"]=="RCV01_ACTIVATION_PROPOSAL_REVIEW"
        and wire._hex(body["request_id"],32) and body["request_id"]!="0"*32,
        "RCV_PROPOSAL_SHAPE")
    rec=pairing.load(link.root,crypto=link.crypto)
    require(rec is not None,"RCV_PROPOSAL_PAIRING")
    child=manifest.identity(body["child"])
    require(child["pairing_id"]==rec["pairing_id"] and child["session_id"]==rec["session_id"],
        "RCV_PROPOSAL_PAIRING")
    key=bytes.fromhex(rec["key_hex"])
    mac=hmac.new(key,_PROPOSAL_DOMAIN.encode("ascii")+bytes([0])+wire.canonical(body),
        hashlib.sha256).hexdigest()
    require(hmac.compare_digest(mac,envelope["mac"]),"RCV_PROPOSAL_MAC")
    now=link.now();e=body["evidence"];c=body["candidate"];ch=body["challenge"]
    require(manifest.integer(body["issued"],max(1,now-60),now)
        and manifest.integer(body["expires"],now+1,body["issued"]+60)
        and body["expires"]==min(c["expires"],ch["expires"],body["issued"]+60),
        "RCV_PROPOSAL_TIME")
    require(c["child"]==child and e["storage_binding_sha256"] is None,
        "RCV_PROPOSAL_BINDING")
    expected=manifest.child_authorization(e,child,consent_sha256=c["consent_sha256"],
        issued=c["issued"],expires=c["expires"],allowances=c["allowances"],
        now=now,consumed_parent_ids=frozenset())
    require(wire.canonical(c)==wire.canonical(expected),"RCV_PROPOSAL_CANDIDATE")
    verify_hub_consent_review(body["hub_consent"],e,c)
    manifest._validate_challenges({e["parent_use_sha256"]:ch})
    require(ch["state"]=="ISSUED" and ch["candidate_sha256"]==
        manifest.digest("RCV01-CHILD-AUTHORIZATION-V2",c)
        and ch["issued"]<=body["issued"]<=now<ch["expires"],"RCV_PROPOSAL_CHALLENGE")
    return body

def preview_activation_proposal_review(link,runtime):
    """Derive the actual local parent, never accept a remote descriptor."""
    import runner_hlt_v2_trials as trials
    lock=link.owner.runner_execution_lock
    require(lock.acquire(blocking=False),"RCV_CHILD_BUSY")
    try:
        body=read_activation_proposal_review(link)
        history=trials.roots(link.base)
        require(len(history)>=2 and history[-1]==link.root,"RCV_CHILD_LINK")
        parent=_observe_closed_root(link.base,history[-2],runtime,crypto=link.crypto,
            version=link.runtime["VERSION"],now=link.now())
        args=dict(prior_parent=parent,evidence=body["evidence"],candidate=body["candidate"],
            child_session=body["child_session"])
        _preview_after_child_setup_locked(link,runtime,**args)
        require(read_activation_proposal_review(link)==body,"RCV_PROPOSAL_CHANGED")
        return body,args
    finally:lock.release()

def review_activation_proposal(link,runtime,confirm):
    """Owner thread only, exactly one explicit local confirmation.

    No lock held during the modal UI. The caller owns the reentrancy latch.
    Re-read all local and peer evidence after the prompt, before writing.
    A declined/expired proposal is retained; never silently refresh it.
    """
    require(callable(confirm),"RCV_PROPOSAL_UI")
    require(not link.blocked and not link.cancel.is_set(),"RCV_PROPOSAL_CANCELLED")
    body,args=preview_activation_proposal_review(link,runtime)
    c=body["candidate"];e=body["evidence"]
    summary=dict(scope="ONE_STORAGE_UNBOUND_SYNTHETIC_CONTINUATION",
        original_budget=e["budget"],allowances=c["allowances"],
        expires=c["expires"],proposal_expires=body["expires"],
        roles=body["hub_consent"]["body"]["roles"])
    require(confirm(summary) is True,"RCV_PROPOSAL_DECLINED")
    require(not link.blocked and not link.cancel.is_set(),"RCV_PROPOSAL_CANCELLED")
    require(preview_activation_proposal_review(link,runtime)==(body,args),
        "RCV_PROPOSAL_CHANGED")
    return approve_local_recovery_review(link,runtime,approved=True,
        hub_consent=body["hub_consent"],challenge=body["challenge"],**args)


RECOVERY_CLOSURE_REVIEW="rcv01-recovery-closure-review.json"
_CLOSURE_DOMAIN="RCV01-RECOVERY-CLOSURE-REVIEW-V1"

def _closure_path(base):
    from runner_job_controller import _directory
    return _directory(base)/RECOVERY_CLOSURE_REVIEW

def finalize_recovery_closure_review(controller):
    """One final local closure after signed stop and complete listener drain.

    Reuse the inherited-prefix audit; do not compute, repair, renew consent
    or write into either trial. A signed report is not a provider accounting
    proof, second-generation continuation, or ordinary-trial authorization.
    An unsigned local cancellation or pending mutation is HOLD.
    """
    import hmac
    import runner_hlt_v2_trials as trials
    import runner_hlt_v2_pairing as pairing
    import runner_hlt_v2_contract as contract
    import runner_hlt_v2_desktop as desktop
    import runner_hlt_v2_evidence as storage
    controller._owner()
    link=controller.link;owner=link.owner
    lock=owner.runner_execution_lock
    require(lock.acquire(blocking=False),"RCV_CHILD_BUSY")
    try:
        require(controller.listener is not None and controller.listener.released
            and controller.listener.lifecycle.drained() and link.idle()
            and not link.blocks_update() and not getattr(owner,"hlt_v2_queue_pending",False),
            "RCV_CLOSURE_NOT_DRAINED")
        path=_closure_path(link.base)
        require(not os.path.lexists(path),"RCV_CLOSURE_ALREADY_RECORDED")
        args=controller._closure_context
        require(type(args) is dict,"RCV_LOCAL_CONTEXT")
        e=args["evidence"];candidate=args["candidate"];child=candidate["child"]
        history=trials.roots(link.base)
        require(len(history)>=2 and history[-1]==link.root,"RCV_CHILD_LINK")
        parent=e["parent_use_sha256"]
        def observe():
            intent=read_activation_intent_fixture(link.base,parent)
            require(intent==controller.intent,"RCV_CLOSURE_INTENT")
            _verify_activation_anchor(link,intent)
            group=read_install_fixture(link.base,parent)["records"]
            require(group.get("READY")==controller.ready
                and group.get("READY_CONSENT")==controller.bound
                and "READY_HOST_ATTEMPT" in group,"RCV_CLOSURE_INTENT")
            # Historical approval stays verifiable after the finite deadline.
            approval=_load_local_approval(link)
            require(wire.canonical(approval)==wire.canonical(_local_approval_record(
                link,e,candidate,args["child_session"],approval["issued"],
                approval.get("hub_consent"),approval.get("context"))),
                "RCV_CLOSURE_APPROVAL")
            require(approval["context"]["candidate"]==candidate
                and approval["context"]["child_session"]==args["child_session"],
                "RCV_CLOSURE_APPROVAL")
            rec=pairing.load(link.root,crypto=link.crypto)
            require(rec is not None and rec["pairing_id"]==child["pairing_id"]
                and rec["session_id"]==child["session_id"],"RCV_CLOSURE_PAIRING")
            key=bytes.fromhex(rec["key_hex"])
            pin=contract.read_pin(link.root,key,child["pairing_id"],child["session_id"])
            require(pin["body"]["contract"]["contract_sha256"]==child["contract_sha256"],
                "RCV_CLOSURE_PIN")
            require(not any(os.path.lexists(link.root/n) for n in
                (desktop.EXECUTION_CLAIM,desktop.EXECUTION_CONSENT,storage.STORAGE,storage.NAME)),
                "RCV_CLOSURE_UNEXPECTED_AUTHORITY")
            audit=audit_staged_child_fixture(history[-2],link.base/STAGE_FOLDER,link.root,
                controller.runtime,**args)
            require(audit["state"]=="INHERITED_PREFIX_VERIFIED_LOCAL_ONLY",
                "RCV_CLOSURE_PENDING")
            info=audit["child_prefix"]
            require(info["journal_stopped"] and info["revoked"] and not info["pending"]
                and info["mutations"]==info["committed"],"RCV_CLOSURE_STOP_REQUIRED")
            io=records.RecordIO(link.root)
            # Shared closure contract: hash only the committed logical
            # projection. STOP's revocation is verified separately above,
            # not a tick receipt or a logical research result. Explicitly
            # bind the live readback to that exact digest domain.
            actual=io.snapshot()
            require(wire.decode(actual[cycles.REVOKED])=={
                "session_sha256":_digest(args["child_session"])},
                "RCV_CLOSURE_REVOCATION")
            logical={name:raw for name,raw in actual.items() if name!=cycles.REVOKED}
            require(plan.snapshot_digest(logical)==info["snapshot_sha256"],
                "RCV_CLOSURE_SNAPSHOT")
            terminal=None
            if info["terminal"]:
                terminal=io.read(link.root/"synthetic_cycle_terminal.local.json")
                require(terminal["state"] in ("COMPLETE","STOPPED"),"RCV_CLOSURE_TERMINAL")
            body=dict(schema=1,purpose="RCV01_RECOVERY_CLOSURE_REVIEW",
                authority="NOT_ESTABLISHED",state="CLOSED_LOCAL_ONLY",
                parent_use_sha256=parent,child=child,intent_sha256=intent["record_sha256"],
                ready_host_sha256=group["READY_HOST_ATTEMPT"]["record_sha256"],
                baseline_sha256=audit["baseline_sha256"],
                common_prefix_sha256=info["common_prefix_sha256"],
                snapshot_sha256=info["snapshot_sha256"],
                committed=info["committed"],max_ticks=info["max_ticks"],
                cumulative_mutations=audit["cumulative_mutations"],
                cumulative_saved_decisions=audit["cumulative_saved_decisions"],
                last_state=info["last_state"],terminal_sha256=None if terminal is None else _digest(terminal),
                provider_accounting="REQUIRED",further_continuation="NOT_AUTHORIZED",
                automatic_retry=False)
            return dict(body=body,mac=hmac.new(key,_CLOSURE_DOMAIN.encode("ascii")+bytes([0])
                +wire.canonical(body),hashlib.sha256).hexdigest())
        result=observe()
        require(observe()==result,"RCV_CLOSURE_CHANGED")
        raw=wire.canonical(result)
        require(len(raw)<=8192,"RCV_CLOSURE_SIZE")
        with path.open("xb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        require(path.read_bytes()==raw,"RCV_CLOSURE_READBACK")
        return result
    finally:lock.release()
