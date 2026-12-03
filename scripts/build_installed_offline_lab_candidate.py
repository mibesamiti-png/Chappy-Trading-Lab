"""Generate an unsigned isolated Lab candidate using the existing six payloads."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import subprocess

from bundle_runner_continuation import ROOT, START, END, block

BASELINE = "322d1ed64bc23aa10a17b6115b48250bf1c9d6bb"
OFFLINE_REVIEW = "99ee2b9c9a4cced2c7161715e93651826c7c2f12"
TARGET = "0.8.64"
MANIFEST = "operations/runner_release.json"
PAYLOAD_DIR = "operations/runner_dist/"
NAMES = frozenset(("START_GUI.pyw", "app_version.py", "api_bridge.py", "desktop.py",
                   "synthetic_mailbox.py", "vault.py"))


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def git_blob(commit, path):
    return subprocess.check_output(["git", "show", commit + ":" + path], cwd=ROOT)


def source(commit, path):
    return git_blob(commit, path).decode("utf-8")


def unique_replace(raw, old, new):
    if raw.count(old) != 1:
        raise ValueError("INSTALLED_LAB_BUILD_ANCHOR")
    return raw.replace(old, new, 1)


def bundled_offline_sources():
    path = "operations/runner_synthetic_offline_cycles.py"
    original = source(OFFLINE_REVIEW, path)
    legacy = source(BASELINE, "operations/runner_synthetic_cycles.py")
    tree = ast.parse(original)
    [candidate] = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                   and node.name == "_candidate_engine"]
    [patches] = [node.value for node in candidate.body if isinstance(node, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "patches" for t in node.targets)]
    names = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            key = node.targets[0].id
            if key in ("SCOPE", "SESSION", "REVOKED"):
                names[key] = ast.literal_eval(node.value)
    class Constants(ast.NodeTransformer):
        def visit_Name(self, node):
            if node.id not in names:
                raise ValueError("INSTALLED_LAB_UNKNOWN_BUILD_CONSTANT")
            return ast.copy_location(ast.Constant(names[node.id]), node)
    for old, new, *expected in ast.literal_eval(Constants().visit(patches)):
        if legacy.count(old) != (expected[0] if expected else 1):
            raise ValueError("INSTALLED_LAB_ENGINE_BUILD_ANCHOR")
        legacy = legacy.replace(old, new)
    legacy += ("\nfrom runner_synthetic_offline_cycles import "
               "_decision_entry, _decision_shape, _limit\n")
    lines = original.splitlines(keepends=True)
    start = candidate.decorator_list[0].lineno - 1
    original = "".join(lines[:start]) + (
        "def _candidate_engine():\n"
        "    from runner_offline_review_engine import create_session, revoke, tick\n"
        "    return dict(create_session=create_session, revoke=revoke, tick=tick)\n"
    ) + "".join(lines[candidate.end_lineno:])
    compile(original, "<installed-offline-adapter>", "exec")
    compile(legacy, "<installed-offline-engine>", "exec")
    return dict(runner_synthetic_offline_cycles=original, runner_offline_review_engine=legacy,
                runner_offline_installed=(ROOT / "operations/runner_offline_installed.py").read_text(encoding="utf-8"))


def payload():
    raw = source(BASELINE, PAYLOAD_DIR + "START_GUI.pyw")
    base = json.loads(git_blob(BASELINE, MANIFEST))
    if (base.get("version") != "0.8.63" or set(base["files"]) != NAMES or
            base.get("scope") != "SYNTHETIC_ONLY" or base.get("min_launcher") != 1):
        raise ValueError("INSTALLED_LAB_BASELINE")
    data = {name: git_blob(BASELINE, PAYLOAD_DIR + name) for name in sorted(NAMES)}
    if {name: digest(content) for name, content in data.items()} != base["files"]:
        raise ValueError("INSTALLED_LAB_BASELINE_HASH")
    before, tail = raw.split(START, 1)
    embedded, after = tail.split(END, 1)
    if START + embedded + END != block():
        raise ValueError("INSTALLED_LAB_BASELINE_EMBED")
    prefix = "CONTINUATION_SOURCES = "
    if not embedded.startswith(prefix):
        raise ValueError("INSTALLED_LAB_BASELINE_EMBED")
    modules = ast.literal_eval(embedded[len(prefix):].strip())
    new = bundled_offline_sources()
    if set(modules) & set(new):
        raise ValueError("INSTALLED_LAB_MODULE_COLLISION")
    modules.update(new)
    before = unique_replace(before, "from app_version import VERSION\n", (
        "if __name__ == '__main__' and sys.argv[1:2] == ['--offline-lab-json']:\n"
        "    # Only this allowlisted generation's adjacent files are loaded in -I mode.\n"
        "    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))\n"
        "from app_version import VERSION\n"))
    after = unique_replace(after, "def main():\n    session = ", (
        "def main():\n"
        "    if sys.argv[1:2] == ['--offline-lab-json']:\n"
        "        worker = continuation_modules()['runner_offline_installed']\n"
        "        raise SystemExit(worker.cli(sys.argv[2:], globals()))\n"
        "    session = "))
    before = unique_replace(before, "    for name,source in CONTINUATION_SOURCES.items():\n", (
        "    for name,source in CONTINUATION_SOURCES.items():\n"
        "        if name in ('runner_synthetic_offline_cycles','runner_offline_review_engine','runner_offline_installed') and sys.argv[1:2] != ['--offline-lab-json']:\n"
        "            continue\n"))
    candidate = before + START + prefix + repr(modules) + "\n" + END + after
    data["START_GUI.pyw"] = candidate.encode("utf-8")
    data["app_version.py"] = ("VERSION = " + repr(TARGET) + "\n").encode("ascii")
    for name, content in data.items():
        if len(content) > 2 * 1024 * 1024:
            raise ValueError("INSTALLED_LAB_PAYLOAD_TOO_LARGE")
        compile(content, name, "exec")
    manifest = dict(base, version=TARGET, files={name:digest(raw) for name,raw in data.items()})
    return data, manifest


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    out = args.out.resolve()
    if out.is_relative_to(ROOT) or ROOT.is_relative_to(out):
        raise ValueError("INSTALLED_LAB_OUTSIDE_CHECKOUT_REQUIRED")
    out.mkdir(parents=False, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError("INSTALLED_LAB_EMPTY_OUTPUT_REQUIRED")
    data, manifest = payload()
    dist = out / "runner_dist"
    dist.mkdir()
    for name, raw in data.items():
        (dist / name).write_bytes(raw)
    raw = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode("utf-8")
    (out / "runner_release.json").write_bytes(raw)
    print("LAB_INSTALLED_CANDIDATE unsigned fixture " + json.dumps(
        dict(version=TARGET, manifest_sha256=digest(raw), files=manifest["files"]), sort_keys=True))


if __name__ == "__main__":
    main()
