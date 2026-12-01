"""Read-only historical v2 evidence and exclusive local summary save.

Caller must hold the existing desktop execution lock and drain all workers.
This is not a live peer proof, new authority, scientific result or publication.
Only the fixed v2 private root is selected; no legacy fallback.
"""
import os
from runner_job_controller import _directory, _read, _once
import runner_hlt_v2_desktop as desktop
import runner_hlt_desktop as legacy
import runner_hlt_v2_pairing as pairing
import runner_hlt_v2_contract as contract
import runner_hlt_v2_wire as wire
import runner_hlt_v2_journal as journal
import runner_hlt_v2_records as records
import runner_synthetic_cycles as cycles
import runner_research_store as store
from runner_private_results import _digest

NAME="hlt_v2_final_evidence.local.json"
STORAGE="hlt_v2_storage_consent.local.json"

def require(ok):
    if not ok:raise ValueError("UNCERTAIN_COMMIT:EVIDENCE")

def counts(root,pid,sid,sha,terminal):
    """Read only, with v2 digest domain and exact final receipt equality."""
    path=journal._path(root)
    def clean():
        return not any(os.path.lexists(str(path)+suffix) for suffix in ("-wal","-shm","-journal"))
    require(clean())
    if terminal is not None:store._terminal(terminal)
    with journal._connection(root) as db:
        ceiling,_,rows=journal._inspect(db,pid,sid,wire.PROFILE,sha)
        pending=bool(rows and rows[-1][5] is None)
        result=dict(max_ticks=ceiling,mutations=len(rows),committed=len(rows)-int(pending),
                    pending=pending,terminal_match=bool(rows and not pending and terminal is not None
                        and rows[-1][6]==wire.journal_result_digest(terminal)
                        and wire.decode(rows[-1][5])==terminal))
        require(clean())
        return result

def storage_record(session,sha,baseline):
    require(wire._hex(sha,64) and wire._hex(baseline,64))
    return dict(schema=2,profile_sha256=wire.PROFILE,contract_sha256=sha,
                session_sha256=_digest(session),baseline=baseline)

def storage_binding(root,session,sha):
    path=_directory(root)/STORAGE
    if not os.path.lexists(path):return None
    value=_read(path)
    require(type(value) is dict and value==storage_record(session,sha,value.get("baseline")))
    return value["baseline"]

def persist_terminal(root,db_path,pid,session,sha,*,authorized):
    """Caller owns mutation + common execution locks and current consent.

    One committed fixed synthetic terminal only. No tick, new authority,
    data import, automatic repair or retry after ambiguous failure.
    """
    root=_directory(root)
    baseline=storage_binding(root,session,sha)
    if baseline is None:return "NOT_BOUND"
    io=records.RecordIO(root)
    sid=session["session_id"]
    def allowed():
        try:
            return (authorized() is True and io.read(root/cycles.SESSION)==session
                    and storage_binding(root,session,sha)==baseline
                    and not io.exists(root/cycles.REVOKED))
        except Exception:return False
    require(allowed())
    terminal=io.read(root/"synthetic_cycle_terminal.local.json")
    require(counts(root,pid,sid,sha,terminal)["terminal_match"])
    if store.saved_terminal_status(db_path,sid,terminal,expected_binding=baseline)=="SAVED":
        require(allowed())
        return "SAVED"
    result=store.save_terminal(db_path,sid,terminal,authorized=allowed,expected_binding=baseline)
    require(result["receipt"] in ("SAVED","REPLAY"))
    require(store.saved_terminal_status(db_path,sid,terminal,expected_binding=baseline)=="SAVED")
    return "SAVED"

def capture(base,*,version,now,read_only=False,crypto=pairing._crypto,trial_root=None):
    import runner_hlt_v2_trials as trials
    history=trials.roots(base)
    root=trials.current_root(base) if trial_root is None else trial_root
    require(root in history)
    root=_directory(root)
    if not os.path.lexists(root/desktop.EXECUTION_CONSENT):
        if trials.previous_closed(root,crypto=crypto)=="SETUP_ONLY_CLOSED":
            return "NOT_FINAL",None
    io=records.RecordIO(root)
    record=pairing.load(root,crypto=crypto)
    require(record is not None)
    pid,sid=record["pairing_id"],record["session_id"]
    key=bytes.fromhex(record["key_hex"])
    pin=contract.read_pin(root,key,pid,sid)
    sha=pin["body"]["contract"]["contract_sha256"]
    binding=dict(contract_sha256=sha)
    session=io.read(root/cycles.SESSION)
    require(session["session_id"]==sid and session["scope"]==pairing.legacy.SCOPE
            and session["research_access"]==session["holdout"]=="LOCKED"
            and session["max_cycles"]==2 and session["max_revisions"]==1
            and type(session["issued"]) is int and type(session["expires"]) is int
            and 1<=session["expires"]-session["issued"]<=1800)
    setup=_read(root/desktop.SETUP_CONSENT)
    consent=_read(root/desktop.EXECUTION_CONSENT)
    expected_setup=desktop.setup_record(record,"historical-only")
    expected_consent=desktop.execution_record(record,session,binding,"historical-only")
    auth=setup.get("auth_sha256")
    require(wire._hex(auth,64))
    expected_setup["auth_sha256"]=expected_consent["auth_sha256"]=auth
    require(setup==expected_setup and consent==expected_consent)
    session_hash=_digest(session)
    require(_read(root/desktop.EXECUTION_CLAIM)==dict(schema=2,contract_sha256=sha,session_sha256=session_hash))
    path=root/NAME
    identity=dict(schema=2,profile_sha256=wire.PROFILE,contract_sha256=sha,
                  session_id=sid,session_sha256=session_hash)
    def readback():
        saved=_read(path)
        require(type(saved) is dict and set(saved)==set(identity)|{"report","report_sha256"}
                and all(saved[k]==v for k,v in identity.items())
                and contract.digest(saved["report"])==saved["report_sha256"])
        return legacy.evidence_summary(saved["report"])
    if os.path.lexists(path):return "REPLAY",readback()
    if read_only:return "MISSING",None

    def observe():
        require(type(now) is int and now>=session["issued"])
        if io.exists(root/cycles.REVOKED):
            require(io.read(root/cycles.REVOKED)==dict(session_sha256=session_hash))
            authority="REVOKED"
        elif now>=session["expires"]:authority="EXPIRED"
        else:authority="ACTIVE_AT_CAPTURE"
        terminal_path=root/"synthetic_cycle_terminal.local.json"
        terminal=io.read(terminal_path) if io.exists(terminal_path) else None
        stat=counts(root,pid,sid,sha,terminal)
        baseline=storage_binding(root,session,sha)
        db_save="NOT_BOUND" if baseline is None else "UNKNOWN"
        if stat["terminal_match"]:
            if baseline is not None:
                db_save=store.saved_terminal_status(_directory(base)/"research_store.sqlite",
                    sid,terminal,expected_binding=baseline)
                # A recoverable opted-in DB save must not be frozen as final
                # evidence by manual capture or a different desktop process.
                # After durable revoke/expiry there is no such recovery.
                if authority=="ACTIVE_AT_CAPTURE" and db_save!="SAVED":
                    return None
            kind="TERMINAL";runtime=terminal["state"];done=terminal["completed_cycles"]
        else:
            if authority=="ACTIVE_AT_CAPTURE":return None
            kind="PARTIAL_STOP";done=None
            runtime="STOPPED" if terminal is None and not stat["pending"] else "UNKNOWN"
        require(pairing.load(root,crypto=crypto)==record
                and contract.read_pin(root,key,pid,sid)==pin
                and io.read(root/cycles.SESSION)==session
                and _read(root/desktop.SETUP_CONSENT)==setup
                and _read(root/desktop.EXECUTION_CONSENT)==consent)
        return legacy.evidence_summary(dict(schema=1,capture_version=version,scope=pairing.legacy.SCOPE,
            kind=kind,runtime=runtime,authority=authority,
            receipt="PENDING" if stat["pending"] else ("COMMITTED" if stat["committed"] else "NONE"),
            db_save=db_save,mutations=stat["mutations"],max_ticks=stat["max_ticks"],
            committed=stat["committed"],completed_cycles=done,research_access="LOCKED",holdout="LOCKED"))
    report=observe()
    if report is None:return "NOT_FINAL",None
    require(observe()==report)
    envelope=dict(identity,report=report,report_sha256=contract.digest(report))
    try:_once(path,envelope)
    except FileExistsError:
        require(readback()==report);return "REPLAY",report
    require(readback()==report)
    return "SAVED",report
