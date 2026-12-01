"""Append-only v2 trial selection and closure validation (Issue #97).

This candidate is intentionally not wired into the distributed GUI yet.
All callers that allocate a root must hold the common execution lock and
prove every previous listener has drained. No credentials or grants are
created here. Original hlt_v2 stays at its released path.
"""
import os
from runner_job_controller import _directory, _read
import runner_hlt_v2_desktop as desktop
import runner_hlt_v2_pairing as pairing
import runner_hlt_v2_control as control
import runner_hlt_v2_contract as contract
import runner_hlt_v2_wire as wire
import runner_hlt_v2_journal as journal
import runner_hlt_v2_records as records
import runner_hlt_v2_evidence as evidence
import runner_synthetic_cycles as cycles
from runner_private_results import _digest

TRIALS = "hlt_v2_trials"
MAX_TRIALS = desktop.legacy.MAX_TRIALS

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def roots(base):
    """Fixed ordered roots only; a missing or invalid index never falls back."""
    base = _directory(base)
    original = base / desktop.FOLDER
    parent = base / TRIALS
    if not os.path.lexists(parent):
        return (_directory(original),) if os.path.lexists(original) else ()
    original = _directory(original)
    parent = _directory(parent)
    names = sorted(p.name for p in parent.iterdir())
    require(0 < len(names) <= MAX_TRIALS and
            names == ["trial-%02d" % i for i in range(1, len(names)+1)],
            "V2_TRIAL_INDEX")
    return (original,) + tuple(_directory(parent / name) for name in names)

def current_root(base):
    base = _directory(base)
    history = roots(base)
    return history[-1] if history else base / desktop.FOLDER

def _clean_database(path):
    require(not any(os.path.lexists(str(path)+suffix)
                    for suffix in ("-wal", "-shm", "-journal")),
            "V2_PREVIOUS_DATABASE_DIRTY")

def previous_closed(root, *, crypto=pairing._crypto):
    """Verify immutable closure without modifying any old file.

    A setup-only stop needs neither execution claim nor journal. Any partial
    execution, unresolved control handshake or pending mutation is review-only.
    """
    root = _directory(root)
    rec = pairing.load(root, crypto=crypto)
    require(rec is not None, "V2_PREVIOUS_PAIRING")
    pid, sid = rec["pairing_id"], rec["session_id"]
    setup = _read(root / desktop.SETUP_CONSENT)
    expected = desktop.setup_record(rec, "historical-only")
    expected["auth_sha256"] = setup.get("auth_sha256")
    require(wire._hex(expected["auth_sha256"], 64) and setup == expected
            and _read(root / desktop.SETUP_CLAIM) == dict(schema=2,
                scope=pairing.legacy.SCOPE, profile_sha256=wire.PROFILE),
            "V2_PREVIOUS_SETUP")
    require(_read(root / desktop.SETUP_STOP) ==
            dict(schema=2, pairing_id=pid, session_id=sid),
            "V2_PREVIOUS_STOP")
    db_path = root / control.NAME
    _clean_database(db_path)
    with control._db(root) as db:
        _, state, _, sha = control._inspect(db, pid, sid)
    _clean_database(db_path)
    require(state in ("NEW", "CONFIRMED"), "V2_PREVIOUS_CONTROL_PARTIAL")
    if state == "NEW":
        require(not os.path.lexists(root / contract.NAME), "V2_PREVIOUS_PIN")
    else:
        pin = contract.read_pin(root, bytes.fromhex(rec["key_hex"]), pid, sid)
        require(pin["body"]["contract"]["contract_sha256"] == sha, "V2_PREVIOUS_PIN")
    required = (desktop.EXECUTION_CLAIM, desktop.EXECUTION_CONSENT,
                cycles.SESSION, cycles.REVOKED, journal.NAME)
    present = [os.path.lexists(root / name) for name in required]
    if not any(present):
        require(not any(os.path.lexists(root / name) for name in
                    (evidence.STORAGE, evidence.NAME,
                     "synthetic_cycle_terminal.local.json")),
                "V2_PREVIOUS_PARTIAL_EXECUTION")
        return "SETUP_ONLY_CLOSED"
    require(all(present) and state == "CONFIRMED", "V2_PREVIOUS_PARTIAL_EXECUTION")
    io = records.RecordIO(root)
    session = io.read(root / cycles.SESSION)
    session_hash = _digest(session)
    require(session.get("session_id") == sid and session.get("scope") == pairing.legacy.SCOPE
            and session.get("research_access") == session.get("holdout") == "LOCKED"
            and session.get("max_cycles") == 2 and session.get("max_revisions") == 1
            and type(session.get("issued")) is int and type(session.get("expires")) is int
            and 1 <= session["expires"] - session["issued"] <= 1800,
            "V2_PREVIOUS_SESSION")
    consent = desktop.execution_record(rec, session, dict(contract_sha256=sha), "historical-only")
    consent["auth_sha256"] = expected["auth_sha256"]
    require(_read(root / desktop.EXECUTION_CONSENT) == consent
            and _read(root / desktop.EXECUTION_CLAIM) ==
            dict(schema=2, contract_sha256=sha, session_sha256=session_hash)
            and io.read(root / cycles.REVOKED) == dict(session_sha256=session_hash),
            "V2_PREVIOUS_EXECUTION_BINDING")
    _clean_database(root / journal.NAME)
    status = journal.status(root, pid, sid, wire.PROFILE, contract_sha256=sha)
    _clean_database(root / journal.NAME)
    require(not status["pending_claim"], "V2_PREVIOUS_PENDING")
    evidence.storage_binding(root, session, sha)
    return "EXECUTION_CLOSED"

def allocate_next(base, *, approved=False, drained=False, crypto=pairing._crypto):
    """Reserve a new directory only under the caller's common lock.

    Failure after reservation leaves a partial root; never delete or reuse it.
    The caller must provision pairing and setup consent separately.
    """
    require(approved is True and drained is True, "V2_TRIAL_APPROVAL")
    base = _directory(base)
    history = roots(base)
    if not history:
        target = base / desktop.FOLDER
    else:
        # Verify all prior roots, not just the newest. No hidden old grant.
        for root in history:
            previous_closed(root, crypto=crypto)
        index = len(history)
        require(index <= MAX_TRIALS, "V2_TRIAL_LIMIT")
        parent = base / TRIALS
        if index == 1:
            parent.mkdir(exist_ok=False)
        _directory(parent)
        target = parent / ("trial-%02d" % index)
    target.mkdir(exist_ok=False)
    return _directory(target)
