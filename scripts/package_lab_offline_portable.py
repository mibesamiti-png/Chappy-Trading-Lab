"""Build a deterministic, source-only Lab portable fixture at the exact pin."""
import argparse
import io
import json
from pathlib import Path
import subprocess
import zipfile

import lab_offline_portable as portable

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "lab/"


def git_blob(name):
    return subprocess.check_output(["git", "show", portable.PIN + ":" + name], cwd=ROOT)


def entries():
    files = {name: git_blob(name) for name in portable.SOURCE_FILES}
    files["lab_portable.py"] = Path(portable.__file__).read_bytes()
    # The exact historical payload, not the worktree's generated candidate.
    signed = json.loads(git_blob("operations/runner_release.json"))
    if (signed["version"] != "0.8.63" or signed["scope"] != "SYNTHETIC_ONLY"
            or portable.sha(files["operations/runner_dist/START_GUI.pyw"]) != signed["files"]["START_GUI.pyw"]):
        raise ValueError("PORTABLE_SIGNED_SOURCE_MISMATCH")
    manifest = {
        "schema": 1, "profile": portable.PROFILE, "source_sha": portable.PIN,
        "files": {name: portable.sha(raw) for name, raw in files.items()},
        "installed_update": False, "provider": "NONE",
        "research_access": "LOCKED", "holdout": "LOCKED",
    }
    files["portable_manifest.json"] = (json.dumps(
        manifest, sort_keys=True, indent=2, ensure_ascii=True) + "\n").encode("ascii")
    return {PREFIX + name: raw for name, raw in files.items()}


def archive(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as handle:
        for name, raw in sorted(files.items()):
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            handle.writestr(info, raw)
    return output.getvalue()


def verify(raw, files):
    with zipfile.ZipFile(io.BytesIO(raw)) as zipped:
        if (zipped.namelist() != sorted(files) or zipped.testzip() is not None
                or any(zipped.read(name) != data for name, data in files.items())):
            raise ValueError("PORTABLE_ARCHIVE_CHANGED")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    dest = args.out.resolve()
    if dest.suffix != ".zip" or dest.is_relative_to(ROOT):
        raise ValueError("PORTABLE_ARCHIVE_OUTSIDE_CHECKOUT_REQUIRED")
    files = entries()
    raw = archive(files)
    if archive(entries()) != raw:
        raise ValueError("PORTABLE_ARCHIVE_NONDETERMINISTIC")
    verify(raw, files)
    with dest.open("xb") as f:
        f.write(raw)
    verify(dest.read_bytes(), files)
    print("LAB_PORTABLE_ARCHIVE PASS source_sha=" + portable.PIN +
          " sha256=" + portable.sha(raw) + " members=" + str(len(files)))


if __name__ == "__main__":
    main()
