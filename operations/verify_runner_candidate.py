"""One-shot, read-only-source verification of the pinned v0.8.40 candidate."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

COMMIT = '55739cf4d11fdcedd57ede57aed7288046e9167f'
BASE = 'https://raw.githubusercontent.com/mibesamiti-png/Chappy-Trading-Lab/' + COMMIT + '/'
FILES = {
    'operations/runner_release.json': 'c8e2d15e800711b709674d835910865c847ee506',
    'operations/runner_dist/START_GUI.pyw': 'e6a1326caadaba423efd65b0ca7df1fe12c1df98',
    'operations/runner_dist/app_version.py': '6e79c95b06df67b465cb3e19056d833e7ae3f5e1',
    'tests/test_runner_zip_plan_proposals.py': '7079ba70291d68f45ce2cdb2bf5cd7a2bb636e6d',
}
LIMIT = 1024 * 1024
EXPECTED = 80


def verified_bytes(path, checkout=None):
    if path not in FILES:
        raise ValueError('FILE_NOT_ALLOWED')
    if checkout is None:
        url = BASE + path
        with urllib.request.urlopen(url, timeout=20) as response:
            if response.geturl() != url:
                raise ValueError('UNEXPECTED_REDIRECT')
            raw = response.read(LIMIT + 1)
    else:
        with (checkout / path).open('rb') as f:
            raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError('FILE_TOO_LARGE')
    git_hash = hashlib.sha1(('blob %d\0' % len(raw)).encode('ascii') + raw).hexdigest()
    if git_hash != FILES[path]:
        raise ValueError('PINNED_BLOB_MISMATCH')
    return raw


def verify(checkout=None):
    report = {'version': '0.8.40', 'commit': COMMIT, 'scope': 'TARGETED_SYNTHETIC_TESTS',
              'pinned_files': 0, 'tests': 0, 'status': 'ERROR', 'full_ci': 'NOT_RUN',
              'live_hub_pc': 'NOT_TESTED'}
    try:
        with tempfile.TemporaryDirectory(prefix='ctl_candidate_') as tmp:
            root = Path(tmp)
            for path in FILES:
                raw = verified_bytes(path, checkout)
                dest = root / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(raw)
                report['pinned_files'] += 1
            manifest = json.loads((root / 'operations/runner_release.json').read_bytes())
            if manifest['version'] != '0.8.40' or manifest['scope'] != 'SYNTHETIC_ONLY':
                raise ValueError('MANIFEST_SCOPE')
            for name in ('START_GUI.pyw', 'app_version.py'):
                raw = (root / 'operations/runner_dist' / name).read_bytes()
                if hashlib.sha256(raw).hexdigest() != manifest['files'][name]:
                    raise ValueError('MANIFEST_HASH')
                compile(raw, name, 'exec')
            p = subprocess.run([sys.executable, '-I', '-B', '-m', 'unittest', 'discover',
                                '-s', str(root / 'tests'), '-p', 'test_runner_zip_plan_proposals.py', '-q'],
                               cwd=root, capture_output=True, text=True, errors='replace', timeout=180)
            counts = re.findall(r'^Ran (\d+) tests? in ', p.stderr, re.M)
            report['tests'] = int(counts[-1]) if len(counts) == 1 else 0
            report['status'] = ('PASS' if p.returncode == 0 and report['tests'] == EXPECTED
                                and p.stderr.rstrip().endswith('\nOK') else 'FAIL')
            if report['status'] != 'PASS':
                print(p.stderr, file=sys.stderr)
    except Exception as e:
        report['error_type'] = type(e).__name__
        print('Verification stopped; no release was installed.', file=sys.stderr)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkout', type=Path, help='Optional exact raw-byte checkout of the pinned candidate; no download.')
    args = parser.parse_args()
    result = verify(args.checkout)
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
