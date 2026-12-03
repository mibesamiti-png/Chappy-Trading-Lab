"""Explicit standalone artificial-only Lab review runner, not the installed app."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys

PROFILE = "LAB_OFFLINE_SYNTHETIC_PORTABLE_ONLY"
PIN = "99ee2b9c9a4cced2c7161715e93651826c7c2f12"
SOURCE_FILES = (
    "operations/runner_dist/START_GUI.pyw",
    "operations/runner_job_controller.py",
    "operations/runner_job_plan.py",
    "operations/runner_private_results.py",
    "operations/runner_synthetic_cycles.py",
    "operations/runner_synthetic_offline_cycles.py",
    "tests/test_runner_zip_plan_proposals.py",
    "tests/test_runner_zip_synthetic_offline_cycles.py",
)
BUNDLE_FILES = (*SOURCE_FILES, "lab_portable.py")
HALT = "portable_lab_pause.local.json"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def verify_bundle(base):
    manifest = json.loads((base / "portable_manifest.json").read_bytes())
    if (set(manifest) != {"schema", "profile", "source_sha", "files", "installed_update",
                         "provider", "research_access", "holdout"}
            or manifest["schema"] != 1 or manifest["profile"] != PROFILE
            or manifest["source_sha"] != PIN or manifest["installed_update"] is not False
            or manifest["provider"] != "NONE" or manifest["research_access"] != "LOCKED"
            or manifest["holdout"] != "LOCKED" or set(manifest["files"]) != set(BUNDLE_FILES)):
        raise ValueError("PORTABLE_MANIFEST")
    for name, expected in manifest["files"].items():
        f = base / name
        linking = [f, *(p for p in f.parents if p != base and p.is_relative_to(base))]
        if any(p.is_symlink() or getattr(p.lstat(), "st_file_attributes", 0) & 0x400
               for p in linking) or not f.is_file() or sha(f.read_bytes()) != expected:
            raise ValueError("PORTABLE_PAYLOAD_CHANGED")
    return manifest


@contextmanager
def root_lock(root, *, create=False):
    # Lock beside the fixture root so an initial trial can require an empty
    # directory. The OS releases this lock on process exit or interruption.
    lst = root.with_name("." + root.name + ".lab-portable.lock")
    if lst.exists() or lst.is_symlink() or not create:
        info = lst.lstat()
        if lst.is_symlink() or not lst.is_file() or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("PORTABLE_LOCK_PATH")
    flags = os.O_CREAT | os.O_RDWR if create else os.O_RDWR
    flags |= getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(lst, flags, 0o600), "r+b") as handle:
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    p = parser.add_subparsers(dest="action", required=True)
    for name in ("start", "status", "advance", "pause", "resume", "recover", "revoke"):
        command = p.add_parser(name)
        command.add_argument("--root", type=Path, required=True)
        if name == "start":
            command.add_argument("--max-cycles", type=int, choices=range(1, 6), default=2)
            command.add_argument("--confirm-synthetic", action="store_true", required=True)
        if name in ("advance", "resume"):
            command.add_argument("--through", type=int, choices=range(1, 6))
    args = parser.parse_args(argv)
    base = Path(__file__).resolve().parent
    verify_bundle(base)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(base / "tests"))
    from test_runner_zip_synthetic_offline_cycles import OfflineFixture
    from runner_job_controller import _directory, _once, _read
    from runner_synthetic_offline_cycles import REVOKED, TERMINAL

    root = args.root.absolute()
    if (not root.name or root == root.parent or root.is_relative_to(base)
            or base.is_relative_to(root)):
        parser.error("use a separate disposable trial directory")
    _directory(root.parent)
    if args.action == "start" and not os.path.lexists(root):
        root.mkdir()
    _directory(root)

    with root_lock(root, create=args.action == "start"):
        ctx = (OfflineFixture(root, max_cycles=args.max_cycles, session_id=secrets.token_hex(16))
               if args.action == "start" else OfflineFixture(root, resume=True))
        with ctx as lab:
            result = lab.status()
            pause = root / HALT
            paused = os.path.lexists(pause)
            identity = {"session_id": lab.session_id, "scope": result["scope"]}
            if paused and _read(pause) != identity:
                raise ValueError("PORTABLE_PAUSE_CHANGED")
            revoked = os.path.lexists(root / REVOKED)
            terminal = _read(root / TERMINAL) if os.path.lexists(root / TERMINAL) else None
            if args.action == "pause" and not paused and not revoked and terminal is None:
                _once(pause, identity)
                paused = True
            elif args.action == "revoke":
                lab.revoke()
                revoked = True
            elif args.action in ("advance", "resume"):
                through = args.through if args.through is not None else result["max_cycles"]
                if not 1 <= through <= result["max_cycles"] or through < result["completed_cycles"]:
                    raise ValueError("PORTABLE_REQUEST_LIMIT")
                if revoked:
                    raise ValueError("PORTABLE_REVOKED")
                if args.action == "advance" and paused:
                    raise ValueError("PORTABLE_PAUSED")
                if args.action == "resume" and paused:
                    pause.unlink()
                    paused = False
                if through == result["max_cycles"]:
                    terminal = lab.drive()
                elif through > result["completed_cycles"]:
                    terminal = lab.drive(stop_after=through)
                result = lab.status()
            state = ("REVOKED" if revoked else "PAUSED" if paused else
                     terminal["state"] if terminal and terminal["state"] in ("COMPLETE", "STOPPED") else "READY")
            print(json.dumps(dict(result, state=state,
                                  new_computations=lab.computations,
                                  profile=PROFILE, provider="NONE"), sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        # Fixed codes only: no paths, exception detail, or underlying data.
        code = exc.args[0] if exc.args and type(exc.args[0]) is str and exc.args[0].isupper() else "PORTABLE_REFUSED"
        print(code, file=sys.stderr)
        raise SystemExit(2)
