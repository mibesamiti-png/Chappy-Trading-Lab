"""Bundle trusted local modules into the existing signed desktop file.

No launcher/manifest allowlist expansion, external download or runtime install.
Run --check in CI to prove the embedded source matches reviewed module files.
"""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START = '# BEGIN REVIEWED CONTINUATION BUNDLE\n'
END = '# END REVIEWED CONTINUATION BUNDLE\n'
NAMES = ('runner_job_plan', 'runner_job_controller', 'runner_job_windows', 'runner_private_results',
         'runner_synthetic_cycles',
         'runner_continuation_runtime', 'runner_local_cycle_adapter',
         'runner_hlt_wire', 'runner_hlt_journal', 'runner_hlt_rpc', 'runner_hlt_http',
         'runner_hlt_host', 'runner_hlt_lifecycle', 'runner_hlt_pairing',
         'runner_hlt_desktop', 'runner_migration_preflight', 'runner_research_store',
         'runner_hlt_v2_wire',
         'runner_hlt_v2_contract',
         'runner_hlt_v2_plan',
         'runner_hlt_v2_validators',
         'runner_hlt_v2_journal',
         'runner_hlt_v2_receiver',
         'runner_hlt_v2_rpc',
         'runner_hlt_v2_host',
         'runner_hlt_v2_records',
         'runner_hlt_v2_pairing',
         'runner_hlt_v2_control',
         'runner_hlt_v2_desktop', 'runner_hlt_v2_evidence', 'runner_hlt_v2_trials')


def block():
    sources = {name: (ROOT / 'operations' / (name + '.py')).read_text(encoding='utf-8')
               for name in NAMES}
    offline_adapter = ROOT / 'operations/runner_synthetic_offline_cycles.py'
    offline_worker = ROOT / 'operations/runner_offline_installed.py'
    if offline_adapter.exists() or offline_worker.exists():
        if not (offline_adapter.is_file() and offline_worker.is_file()):
            raise ValueError('INSTALLED_OFFLINE_CLOSURE')
        from bundle_installed_offline_lab import bundled_offline_sources
        overlay = bundled_offline_sources(ROOT)
        if set(sources) & set(overlay):
            raise ValueError('INSTALLED_OFFLINE_MODULE_COLLISION')
        sources.update(overlay)
    return START + 'CONTINUATION_SOURCES = ' + repr(sources) + '\n' + END


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    source = ROOT / 'operations/runner_dist/START_GUI.pyw'
    raw = source.read_text(encoding='utf-8')
    expected = block()
    if START in raw:
        before, tail = raw.split(START, 1)
        _, after = tail.split(END, 1)
        updated = before + expected + after
    else:
        updated = raw.replace('def install_runner_controls(owner):',
                              expected + '\n\ndef install_runner_controls(owner):', 1)
    if args.check:
        if raw != updated:
            raise SystemExit('Runner continuation bundle differs from reviewed source')
        if (ROOT / 'operations/runner_offline_installed.py').exists():
            required = (
                "if __name__ == '__main__' and sys.argv[1:2] == ['--offline-lab-json']:",
                "sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))",
                "worker = continuation_modules()['runner_offline_installed']",
                "raise SystemExit(worker.cli(sys.argv[2:], globals()))",
                "and sys.argv[1:2] != ['--offline-lab-json']:",
            )
            if any(raw.count(anchor) != 1 for anchor in required):
                raise SystemExit('Installed offline worker dispatch differs from reviewed entry')
        print('Reviewed continuation modules match the signed desktop bundle')
        return
    source.write_bytes(updated.encode('utf-8'))
    manifest_path = ROOT / 'operations/runner_release.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    for name in ('START_GUI.pyw', 'app_version.py'):
        manifest['files'][name] = hashlib.sha256((source.parent / name).read_bytes()).hexdigest()
    manifest_path.write_bytes((json.dumps(manifest, indent=2, sort_keys=True) + '\n').encode())


if __name__ == '__main__':
    main()
