"""Explicit installed artificial fixture worker; no real research or transport."""
import argparse
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import re
import sys
import time

from runner_job_controller import _directory, _once, _read
import runner_synthetic_offline_cycles as offline

PAUSED = "installed_offline_pause.local.json"
RUNTIME = (
    "plan_validate", "plan_evaluate", "critique_record", "critique_evaluate",
    "revision_record", "revision_evaluate", "reassess_record", "reassess_evaluate",
    "pilot_expected", "pilot_compare", "PLAN_PILOT_PROTOCOL", "pilot_receipt",
    "pilot_analysis_record", "pilot_analysis_evaluate",
)


def trial_record(g):
    tasks = [dict(id="CTL-%03d" % i, priority=i, status="completed") for i in range(1, 7)]
    tasks[0]["status"] = "blocked"
    tasks[4]["decision"] = "no_go_for_new_predictive_models_on_this_branch"
    tasks[5]["status"] = "approval_required"
    q = dict(schema_version=1, revision=2, holdout=dict(year=2026, status="locked"), tasks=tasks)
    lease = dict(schema_version=1, status="idle", owner=None, task_ids=[], expires_utc=None)
    return g["plan_record"](g["job_snapshot"](q, lease))


def answer(g, record, request):
    n, stage, ctx = request["cycle"], request["stage"], request["context"]
    question = "What does the fixed invented session fixture show in synthetic round %d?"
    method = "Compare the same invented session-boundary measurements."
    evidence = "Counts from the fixed invented fixture only."
    stop = "Stop after the existing fixed synthetic comparison."
    if stage == "PLAN":
        value = g["plan_template"](record)
        value.update(kind="synthetic_method", question=question % n, method=method,
                     novelty="Local artificial comparison only.", expected_evidence=evidence,
                     stop_condition=stop, budget_minutes=5, max_tests=1, prior_tasks=[])
    elif stage == "CRITIQUE":
        value = g["critique_template"](ctx["record"])
        for review in value["assessments"].values():
            review.update(status="supported", evidence="Checked against artificial-only rules and inputs.")
        value["improvement"] = "Keep all results labeled as an artificial fixture."
    elif stage == "ANALYSIS":
        value = g["pilot_analysis_template"](ctx["record"])
        value.update(interpretation="Compare previously saved invented session-boundary counts.",
                     limitations="No real or independent review evidence.",
                     decision="propose", next_question=question % (n + 1), next_method=method,
                     next_expected_evidence=evidence, next_stop_condition=stop,
                     budget_minutes=5, max_tests=1)
    else:
        raise ValueError("OFFLINE_LAB_UNEXPECTED_STAGE")
    return dict(cycle=n, stage=stage, request_sha256=request["request_sha256"], payload=value)


@contextmanager
def lock(base, token, create):
    path = base / ("." + token + ".lock")
    if os.path.lexists(path):
        if path.is_symlink() or not path.is_file() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
            raise ValueError("OFFLINE_LAB_LOCK_PATH")
    flags = os.O_RDWR | (os.O_CREAT if create else 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags, 0o600), "r+b") as handle:
        if os.name == "nt":
            import msvcrt
            if os.fstat(handle.fileno()).st_size == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def run(args, g):
    base = _directory(Path(os.environ["LOCALAPPDATA"]))
    for part in ("CTL_Runner_v2", "offline_synthetic"):
        child = base / part
        if args.action == "start":
            child.mkdir(exist_ok=True)
        base = _directory(child)
    root = base / args.trial_id
    clock = lambda: int(time.time())
    guard = nullcontext()
    with lock(base, args.trial_id, args.action == "start"):
        record = trial_record(g)
        if args.action == "start":
            root.mkdir()
            offline.create_session(root, args.trial_id, clock(), 1800, record,
                                   approved=True, max_cycles=args.max_cycles)
        root = _directory(root)
        snapshot = offline.status(root, execution_lock=guard)
        session = offline._session(root)
        if snapshot["session_id"] != args.trial_id or session["queue_record"] != record:
            raise ValueError("OFFLINE_LAB_BINDING")
        pause = root / PAUSED
        identity = dict(scope=offline.SCOPE, session_id=args.trial_id,
                        max_cycles=snapshot["max_cycles"])
        paused = os.path.lexists(pause)
        if paused and _read(pause) != identity:
            raise ValueError("OFFLINE_LAB_PAUSE_CHANGED")
        revoked = os.path.lexists(root / offline.REVOKED)
        expired = not (session["issued"] <= clock() < session["expires"])
        terminal = None
        if os.path.lexists(root / offline.TERMINAL):
            terminal = _read(root / offline.TERMINAL)["state"]
        if args.action == "pause" and not (paused or revoked or terminal or expired):
            _once(pause, identity)
            paused = True
        elif args.action == "revoke" and terminal is None:
            offline.revoke(root, execution_lock=guard)
            revoked = True
        elif args.action == "resume":
            if revoked or terminal or expired:
                raise ValueError("OFFLINE_LAB_NOT_RESUMABLE")
            if paused:
                pause.unlink()
                paused = False
        elif args.action == "tick" and not (paused or revoked or terminal or expired):
            runtime = {name: g[name] for name in RUNTIME}
            before = snapshot["completed_cycles"]
            def step(response=None):
                return offline.tick(root, runtime, now=clock, authorized=lambda candidate: candidate == session,
                                    execution_lock=guard, response=response)
            for _ in range(16):
                outcome = step()
                if outcome["state"] == "NEED_DECISION":
                    outcome = step(answer(g, record, outcome["request"]))
                snapshot = offline.status(root, execution_lock=guard)
                if outcome["state"] in ("COMPLETE", "STOPPED"):
                    terminal = outcome["state"] if os.path.lexists(root / offline.TERMINAL) else None
                    break
                if snapshot["completed_cycles"] > before:
                    if snapshot["remaining_cycles"] == 0:
                        terminal = step()["state"]
                    break
            else:
                raise ValueError("OFFLINE_LAB_TRANSITION_BOUND")
            expired = not (session["issued"] <= clock() < session["expires"])
        snapshot = offline.status(root, execution_lock=guard)
        # Expiry/revocation prevents new execution, not historical evidence readback.
        state = terminal or ("STOPPED" if revoked or expired else "PAUSED" if paused else "READY")
        proof = dict(session_id=args.trial_id, max_cycles=snapshot["max_cycles"], analysis=[])
        prefixes = []
        for n in range(1, snapshot["completed_cycles"] + 1):
            evidence = _read(root / ("synthetic_cycle_%02d" % n) / "analysis.local.json")
            proof["analysis"].append(evidence["analysis_binding"])
            prefixes.append(offline._digest(proof))
        fixture = root / "synthetic_cycle_fixture.local.json"
        computed = 0
        if os.path.lexists(fixture):
            claim = root / "synthetic_cycle_fixture_claim.local.json"
            if (_read(fixture) != g["pilot_expected"]() or
                    _read(claim) != {"protocol": g["PLAN_PILOT_PROTOCOL"]}):
                raise ValueError("OFFLINE_LAB_FIXTURE_CHANGED")
            computed = 1
        return dict(snapshot, state=state, provider="NONE", evidence_sha256=offline._digest(proof),
                    cycle_prefix_sha256=prefixes, fixed_computations=computed)


def cli(argv, g):
    p = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    sub = p.add_subparsers(dest="action", required=True)
    for action in ("start", "status", "tick", "pause", "resume", "revoke"):
        command = sub.add_parser(action, add_help=False, allow_abbrev=False, exit_on_error=False)
        command.add_argument("--trial-id", required=True)
        if action == "start":
            command.add_argument("--max-cycles", type=int, choices=range(1, 6), default=2)
    try:
        # Exact argument shape prevents argparse from reflecting unknown values.
        if (len(argv) not in (3, 5) or argv[0] not in ("start", "status", "tick", "pause", "resume", "revoke")
                or argv[1] != "--trial-id" or re.fullmatch(r"[0-9a-f]{32}", argv[2]) is None
                or (len(argv) == 5 and (argv[0] != "start" or argv[3] != "--max-cycles"
                                       or re.fullmatch("[1-5]", argv[4]) is None))):
            raise ValueError("OFFLINE_LAB_OPTIONS")
        result = run(p.parse_args(argv), g)
        output = (json.dumps(result, sort_keys=True) + "\n").encode("ascii")
        os.write(1, output)
        return 0
    except (argparse.ArgumentError, ValueError, RuntimeError, OSError, KeyError):
        os.write(2, b"OFFLINE_LAB_REFUSED\n")
        return 2
