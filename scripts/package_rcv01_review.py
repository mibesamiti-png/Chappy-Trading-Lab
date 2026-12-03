"""Deterministic source review archive; NEVER an updater or installation package.

Only tracked public release sources and the reviewed in-memory RCV candidate
are admitted. No user files, runtime databases, credentials or test outputs.
"""
import argparse
import hashlib
import io
import json
import subprocess
import zipfile
from pathlib import Path
from bundle_runner_continuation import ROOT, unsigned_rcv01_review_source

DIST = "operations/runner_dist/"
BASELINE = "operations/runner_release.json"
NAMES = ("START_GUI.pyw", "api_bridge.py", "app_version.py", "desktop.py",
         "synthetic_mailbox.py", "vault.py")
MANIFEST = "review_manifest.json"
SCOPE = "RCV01_UNSIGNED_SOURCE_REVIEW_ONLY"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=True,
                       separators=(",", ":")) + "\n").encode("ascii")


def committed(path):
    return subprocess.check_output(["git", "show", "HEAD:" + path], cwd=ROOT)


def review_entries():
    baseline = committed(BASELINE)
    release = json.loads(baseline)
    if release["scope"] != "SYNTHETIC_ONLY" or set(release["files"]) != set(NAMES):
        raise ValueError("RCV_REVIEW_BASELINE_SCOPE")
    sources = {}
    for name in NAMES:
        raw = committed(DIST + name)
        if sha(raw) != release["files"][name]:
            raise ValueError("RCV_REVIEW_BASELINE_HASH:" + name)
        if (ROOT / DIST / name).read_text(encoding="utf-8") != raw.decode("utf-8"):
            raise ValueError("RCV_REVIEW_WORKTREE_CHANGED:" + name)
        sources[name] = raw
    if (ROOT / BASELINE).read_text(encoding="utf-8") != baseline.decode("utf-8"):
        raise ValueError("RCV_REVIEW_MANIFEST_CHANGED")
    # Readable text names deliberately cannot serve the released launcher.
    candidate = unsigned_rcv01_review_source().encode("utf-8")
    if candidate == sources["START_GUI.pyw"]:
        raise ValueError("RCV_REVIEW_MISSING_CANDIDATE")
    files = {"review_source/" + name + ".txt":
             (candidate if name == "START_GUI.pyw" else sources[name])
             for name in NAMES}
    files["README.txt"] = (
        "RCV-01 unsigned source review only. NOT AN INSTALLER OR UPDATE.\n"
        "No real provider, market, holdout or private research authority.\n"
        "Do not copy these files over the installed runner.\n"
        "Actual Windows GUI, protected storage and real PC acceptance remain separate.\n"
    ).encode("ascii")
    manifest = dict(schema=1, scope=SCOPE, authority="NOT_ESTABLISHED",
        installable=False, official_update=False, baseline_version=release["version"],
        baseline_manifest_sha256=sha(baseline),
        baseline_gui_sha256=sha(sources["START_GUI.pyw"]),
        checkout_sha=subprocess.check_output(["git", "rev-parse", "HEAD"],
            cwd=ROOT, text=True).strip(),
        files={name:sha(raw) for name,raw in files.items()})
    files[MANIFEST] = canonical(manifest)
    return files


def build(entries):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, raw in sorted(entries.items()):
            info = zipfile.ZipInfo(name, date_time=(1980,1,1,0,0,0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, raw)
    return stream.getvalue()


def verify(raw, expected):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if (archive.namelist() != sorted(expected) or archive.testzip() is not None
                or any(archive.read(name) != data for name,data in expected.items())):
            raise ValueError("RCV_REVIEW_ARCHIVE_MISMATCH")
        manifest = json.loads(archive.read(MANIFEST))
        if (manifest["scope"] != SCOPE or manifest["installable"] is not False
                or manifest["official_update"] is not False
                or manifest["authority"] != "NOT_ESTABLISHED"
                or manifest["files"] != {name:sha(archive.read(name))
                    for name in expected if name != MANIFEST}):
            raise ValueError("RCV_REVIEW_ARCHIVE_MANIFEST")
        for name in NAMES:
            if name.endswith((".py", ".pyw")):
                compile(archive.read("review_source/" + name + ".txt"), name, "exec")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    target = args.out.resolve()
    if target.is_relative_to(ROOT.resolve()) or target.suffix != ".zip":
        raise ValueError("RCV_REVIEW_OUTPUT_OUTSIDE_REPO_REQUIRED")
    entries = review_entries()
    raw = build(entries)
    if build(review_entries()) != raw:
        raise ValueError("RCV_REVIEW_NONDETERMINISTIC")
    verify(raw, entries)
    # Negative readback test: a changed source must fail the same verifier.
    changed = dict(entries)
    changed["README.txt"] += b"tamper"
    try:
        verify(build(changed), entries)
    except ValueError:
        pass
    else:
        raise ValueError("RCV_REVIEW_TAMPER_ACCEPTED")
    with target.open("xb") as file:
        file.write(raw)
    verify(target.read_bytes(), entries)
    print("RCV01_UNSIGNED_REVIEW_ARCHIVE PASS sha256=" + sha(raw)
          + " entries=" + str(len(entries)) + " installable=False")


if __name__ == "__main__":
    main()
