"""Unsigned, offline-only review adapter for the existing local cycle engine.

This module is not bundled by the launcher or imported by live HLT. The
caller supplies a trusted local fixture runtime, clock and execution lock.
It neither obtains authority nor connects to any provider or market.
"""
from contextlib import nullcontext
from functools import lru_cache
import os
from pathlib import Path
import re

from runner_job_controller import _directory, _once, _read
from runner_private_results import _digest

SCOPE = "LOCAL_CONFIGURABLE_SYNTHETIC_CYCLES_ONLY"
SESSION = "offline_cycle_session.local.json"
BINDING = "offline_cycle_binding.local.json"
REVOKED = "offline_cycle_revoked.local.json"
TERMINAL = "synthetic_cycle_terminal.local.json"
_HEX64 = re.compile(r"[0-9a-f]{64}")
_SESSION_FIELDS = {
    "schema", "scope", "session_id", "issued", "expires", "max_cycles",
    "max_revisions", "queue_record", "independent_review", "research_access", "holdout",
}


def _limit(value):
    if type(value) is not int or not 1 <= value <= 5:
        raise ValueError("OFFLINE_CYCLE_LIMIT")
    return value


def _analysis_binding(session, cycle, entry):
    return _digest({
        "session_sha256": _digest(session), "cycle": cycle,
        "request_sha256": entry["request_sha256"], "value": entry["value"],
    })


def _decision_entry(session, cycle, stage, request_sha256, value):
    entry = dict(request_sha256=request_sha256, value=value)
    if stage == "ANALYSIS":
        entry["analysis_binding"] = _analysis_binding(session, cycle, entry)
    return entry


def _decision_shape(session, cycle, stage, saved):
    if type(saved) is not dict:
        return False
    keys = {"request_sha256", "value"}
    if stage != "ANALYSIS":
        return set(saved) == keys
    if set(saved) != keys | {"analysis_binding"}:
        return False
    value = saved["value"]
    return (type(saved["request_sha256"]) is str
            and _HEX64.fullmatch(saved["request_sha256"]) is not None
            and type(value) is dict and value.get("state") in ("CYCLE_STOPPED", "NEXT_HYPOTHESIS_DRAFT_ONLY")
            and saved["analysis_binding"] == _analysis_binding(session, cycle, saved))


@lru_cache(maxsize=1)
def _candidate_engine():
    # Exact anchors adapt the actual existing algorithms in memory. Any
    # upstream source drift at this boundary fails instead of using a fallback.
    src = Path(__file__).with_name("runner_synthetic_cycles.py").read_text(encoding="utf-8")
    patches = (
        ("synthetic_cycle_session.local.json", SESSION),
        ("synthetic_cycle_revoked.local.json", REVOKED),
        ("LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY", SCOPE, 2),
        ("queue_record,*,approved=False):", "queue_record,*,approved=False,max_cycles=2):"),
        ("max_cycles=2,max_revisions=1,", "max_cycles=max_cycles,max_revisions=1,"),
        ("not 0<=completed<=2", "not 0<=completed<=session['max_cycles']"),
        ("session.get('max_cycles')!=2", "_limit(session.get('max_cycles'))!=session['max_cycles']"),
        ("for cycle in (1,2):", "for cycle in range(1,session['max_cycles']+1):"),
        ("finish('COMPLETE',2,", "finish('COMPLETE',session['max_cycles'],"),
        ("set(saved)!={'request_sha256','value'}",
         "not _decision_shape(session,cycle,stage,saved)"),
        ("once(path,dict(request_sha256=request['request_sha256'],value=value))",
         "once(path,_decision_entry(session,cycle,stage,request['request_sha256'],value))"),
    )
    for original, replacement, *count in patches:
        if src.count(original) != (count[0] if count else 1):
            raise ValueError("OFFLINE_CYCLE_REVIEW_ANCHOR")
        src = src.replace(original, replacement)
    env = dict(_decision_entry=_decision_entry, _decision_shape=_decision_shape, _limit=_limit)
    exec(compile(src, "<offline-cycle-review-engine>", "exec"), env)
    return env


def _binding(session):
    return dict(scope=SCOPE, session_id=session["session_id"],
                max_cycles=session["max_cycles"], session_sha256=_digest(session))


def _session(root):
    session = _read(root / SESSION)
    if (type(session) is not dict or set(session) != _SESSION_FIELDS
            or type(session["schema"]) is not int or session["schema"] != 1
            or session["scope"] != SCOPE or session["research_access"] != "LOCKED"
            or session["holdout"] != "LOCKED" or session["independent_review"] != "UNVERIFIED"
            or type(session["session_id"]) is not str
            or re.fullmatch(r"[0-9a-f]{32}", session["session_id"]) is None
            or type(session["max_revisions"]) is not int or session["max_revisions"] != 1
            or type(session["issued"]) is not int or session["issued"] < 1
            or type(session["expires"]) is not int
            or not 1 <= session["expires"] - session["issued"] <= 1800):
        raise ValueError("OFFLINE_CYCLE_SESSION")
    _limit(session["max_cycles"])
    q = session["queue_record"]
    if (type(q) is not dict or q.get("scope") != "PROPOSAL_ONLY"
            or q.get("research_access") != "LOCKED" or q.get("holdout") != "LOCKED"):
        raise ValueError("OFFLINE_CYCLE_SCOPE")
    saved = _read(root / BINDING)
    if type(saved) is not dict or type(saved.get("max_cycles")) is not int or saved != _binding(session):
        raise ValueError("OFFLINE_CYCLE_BINDING_CHANGED")
    if os.path.lexists(root / REVOKED) and _read(root / REVOKED) != {"session_sha256": _digest(session)}:
        raise ValueError("OFFLINE_CYCLE_REVOKE_CHANGED")
    return session


def _projection(root, session):
    limit = session["max_cycles"]
    completed = 0
    ended = False
    for name in root.iterdir():
        if re.fullmatch(r"synthetic_cycle_[0-9]+", name.name):
            n = int(name.name.rsplit("_", 1)[1])
            if not 1 <= n <= limit or name.name != "synthetic_cycle_%02d" % n:
                raise ValueError("OFFLINE_CYCLE_OVERRUN")
            _directory(name)
    for cycle in range(1, limit + 1):
        record = root / ("synthetic_cycle_%02d" % cycle) / "analysis.local.json"
        if not os.path.lexists(record):
            continue
        if ended or cycle != completed + 1:
            raise ValueError("OFFLINE_CYCLE_PREFIX")
        saved = _read(record)
        if not _decision_shape(session, cycle, "ANALYSIS", saved):
            raise ValueError("OFFLINE_CYCLE_ANALYSIS_CHANGED")
        completed = cycle
        ended = saved["value"]["state"] == "CYCLE_STOPPED"
    if os.path.lexists(root / TERMINAL):
        saved = _read(root / TERMINAL)
        if (type(saved) is not dict or saved.get("scope") != SCOPE
                or type(saved.get("completed_cycles")) is not int or saved["completed_cycles"] != completed
                or saved.get("state") not in ("STOPPED", "COMPLETE")
                or (saved["state"] == "COMPLETE" and completed != limit)
                or saved.get("research_access") != "LOCKED" or saved.get("holdout") != "LOCKED"):
            raise ValueError("OFFLINE_CYCLE_TERMINAL_CHANGED")
    return dict(scope=SCOPE, session_id=session["session_id"], max_cycles=limit,
                completed_cycles=completed, remaining_cycles=limit-completed,
                research_access="LOCKED", holdout="LOCKED")


def create_session(root, session_id, issued, seconds, queue_record, *, approved=False, max_cycles=2):
    """Create one approved offline trial in a new empty private fixture root."""
    _limit(max_cycles)
    root = _directory(root)
    if any(root.iterdir()):
        raise FileExistsError("OFFLINE_CYCLE_ROOT_NOT_EMPTY")
    session = _candidate_engine()["create_session"](
        root, session_id, issued, seconds, queue_record, approved=approved, max_cycles=max_cycles)
    _once(root / BINDING, _binding(session))
    return session


def status(root, *, execution_lock):
    """Recover a bounded, metadata-only projection without running a decision."""
    with execution_lock:
        root = _directory(root)
        return _projection(root, _session(root))


def revoke(root, *, execution_lock):
    """Stop this saved trial; its consumed budget is not reset."""
    with execution_lock:
        root = _directory(root)
        session = _session(root)
        _projection(root, session)
        _candidate_engine()["revoke"](root)


def tick(root, runtime, *, now, authorized, execution_lock, response=None):
    """Advance using an explicit offline-only context, never a peer-supplied cap."""
    with execution_lock:
        root = _directory(root)
        session = _session(root)
        progress = _projection(root, session)
        if response is not None:
            if os.path.lexists(root / TERMINAL) or progress["remaining_cycles"] == 0:
                raise ValueError("OFFLINE_CYCLE_BUDGET_EXHAUSTED")
            if (type(response) is not dict or set(response) != {"cycle", "stage", "request_sha256", "payload"}
                    or type(response["cycle"]) is not int
                    or response["cycle"] != progress["completed_cycles"] + 1):
                raise ValueError("OFFLINE_CYCLE_RESPONSE")
        out = _candidate_engine()["tick"](
            root, session, runtime, now=now, authorized=authorized,
            execution_lock=nullcontext(), response=response)
        return dict(out, **_projection(root, _session(root)))
