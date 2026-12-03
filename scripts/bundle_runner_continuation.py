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
    return START + 'CONTINUATION_SOURCES = ' + repr(sources) + '\n' + END


def unsigned_d3_review_source():
    """Review-only D3 binding repair; leave signed distribution untouched."""
    source = ROOT / 'operations/runner_dist/START_GUI.pyw'
    raw = source.read_text(encoding='utf-8')
    before, tail = raw.split(START, 1)
    existing, after = tail.split(END, 1)
    if START + existing + END != block():
        raise ValueError("D3_REVIEW_SIGNED_BASELINE_MISMATCH")
    sources = {name: (ROOT / 'operations' / (name + '.py')).read_text(encoding='utf-8')
               for name in NAMES}
    store = sources['runner_research_store']
    old = '        _cutover_read(db)\n    if ("table",TERMINAL_SCHEMA)'
    new = ('        cutover = _cutover_read(db)\n'
           '        p._require(cutover["baseline"] == _baseline_binding(db), "LAB_CUTOVER_BASELINE_CHANGED")\n'
           '    if ("table",TERMINAL_SCHEMA)')
    if store.count(old) != 1:
        raise ValueError("D3_REVIEW_PATCH_ANCHOR")
    store = store.replace(old, new, 1)
    # Optional readiness phase must be read from the same transaction as
    # the baseline and counts. Keep the existing store inspection contract.
    inspect_anchor = 'def inspect_store(path, *, verify_artifacts=False):'
    return_anchor = '            return _readback(db,verify_artifacts)'
    if store.count(inspect_anchor) != 1 or store.count(return_anchor) != 1:
        raise ValueError("D3_REVIEW_SNAPSHOT_ANCHOR")
    store = store.replace(inspect_anchor,
        'def inspect_store(path, *, verify_artifacts=False, include_cutover_phase=False):', 1)
    store = store.replace(return_anchor,
        '            report = _readback(db,verify_artifacts)\n'
        '            if include_cutover_phase:\n'
        '                cutover = _cutover_read(db)\n'
        '                report["cutover_phase"] = cutover["phase"] if cutover else "NONE"\n'
        '            return report', 1)
    sources['runner_research_store'] = store
    # Reuse the deployed fixed-endpoint transport. This internal review
    # entry is not a GUI command or a production authorization source.
    anchor = 'def dual_owned(obj,owner,deadline,claim_pr=DUAL_PR):'
    if before.count(anchor) != 1:
        raise ValueError("D3_REVIEW_TRANSPORT_ANCHOR")
    before = before.replace(anchor, '''def d3_review_cutover_transport(parent, store, *, api, authorized, retired,
                                approved=False, reconcile_only=False):
    if approved is not True or type(reconcile_only) is not bool:
        raise ValueError("D3_REVIEW_APPROVAL_REQUIRED")
    path = local_folder(str(parent)) / "research_store.sqlite"
    observe = lambda: dual_remote_lease(api)
    if reconcile_only:
        return store.reconcile_fence(path, observe=observe,
            authorized=authorized, retired=retired)
    return store.fence_once(path, observe=observe,
        compare_and_swap=lambda sha, record: dual_remote_write(api, sha, record),
        authorized=authorized, retired=retired)


''' + anchor, 1)
    # Surface the persisted local phase in the existing startup/status
    # report. This is read-only, not a fresh remote fence observation.
    def replace_once(raw, old, new):
        if raw.count(old) != 1:
            raise ValueError("D3_REVIEW_READINESS_ANCHOR")
        return raw.replace(old, new, 1)
    before = replace_once(before,
        "'input_metadata':'UNVERIFIED','base_dependencies':'UNVERIFIED',",
        "'input_metadata':'UNVERIFIED','base_dependencies':'UNVERIFIED',\n"
        "            'cutover_phase':'UNVERIFIED','store_blocker':'UNVERIFIED',")
    before = replace_once(before,
        "        result=store.inspect_store(parent/'research_store.sqlite')",
        "        result=store.inspect_store(parent/'research_store.sqlite',include_cutover_phase=True)")
    before = replace_once(before,
        "        report.update(store='PASS',artifacts=result['artifact_count'],",
        "        if (result.get('cutover_phase') not in ('NONE','PREPARED','REQUESTED','FENCED_LOCKED')\n"
        "                or any(result.get(k)!=v for k,v in (('authority','NONE'),('execution','LOCKED'),('holdout','LOCKED')))):\n"
        "            raise ValueError('D3_READINESS_CUTOVER')\n"
        "        report.update(cutover_phase=result['cutover_phase'],store='PASS',store_blocker='NONE',artifacts=result['artifact_count'],")
    # Classify only recognised local failures; never render exception text,
    # absolute paths, archived identities or digests in readiness output.
    before = replace_once(before,
        "    except Exception:\n        report['store']='FAIL'\n    try:\n        config=read_folders",
        "    except Exception as exc:\n"
        "        code=exc.args[0] if len(exc.args)==1 and type(exc.args[0]) is str else None\n"
        "        blockers={'LAB_CUTOVER_BASELINE_CHANGED':'CUTOVER_BASELINE_MISMATCH',\n"
        "                  'LAB_CUTOVER_RECORD':'CUTOVER_RECORD_INVALID',\n"
        "                  'D3_READINESS_CUTOVER':'CUTOVER_RECORD_INVALID',\n"
        "                  'ORIGIN_DATABASE_SIDECAR_PRESENT':'SQLITE_SIDECAR_PRESENT',\n"
        "                  'STORE_UNAVAILABLE_OR_INCOMPLETE':'STORE_UNAVAILABLE_OR_INCOMPLETE'}\n"
        "        report.update(store='FAIL',store_blocker=blockers.get(code,'STORE_CHECK_FAILED'))\n"
        "    try:\n        config=read_folders")
    before = replace_once(before,
        "            ' / このLabの旧経路停止・旧Work停止未確認・実行権なし・研究2026ロック中')",
        "            (' / 専用DBの確認項目 '+report['store_blocker'] if report['store']=='FAIL' else '')+\n"
        "            ' / 権限移行（保存記録のみ） '+report['cutover_phase']+\n"
        "            ' / このLabの旧経路停止・旧Work停止未確認・実行権なし・研究2026ロック中')")
    candidate = before + START + 'CONTINUATION_SOURCES = ' + repr(sources) + '\n' + END + after
    compile(candidate, '<unsigned-d3-review>', 'exec')
    return candidate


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
