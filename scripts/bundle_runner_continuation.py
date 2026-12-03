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


def unsigned_rcv01_review_source():
    """In-memory review-only source; never update signed files or manifest.

    Preserve the normal bundle exactly except narrow ordinary-path exclusion
    and appended reviewed RCV modules. No recovery GUI activation, real grant,
    release, executable download or runtime installation. The signed --check
    path above is unchanged.
    """
    source=ROOT/'operations/runner_dist/START_GUI.pyw'
    raw=source.read_text(encoding='utf-8')
    if raw.split(START,1)[1].split(END,1)[0] != block().split(START,1)[1].split(END,1)[0]:
        raise ValueError("RCV_REVIEW_SIGNED_BASELINE_MISMATCH")
    sources={name:(ROOT/'operations'/(name+'.py')).read_text(encoding='utf-8') for name in NAMES}
    desktop=sources['runner_hlt_v2_desktop']
    def replace_once(value,old,new):
        if value.count(old)!=1:raise ValueError("RCV_REVIEW_PATCH_ANCHOR")
        return value.replace(old,new,1)
    # One conservative marker check for candidate setup/restore/UI. Never
    # allocate an unusable ordinary trial over retained recovery evidence.
    desktop=replace_once(desktop,'def prepare_setup(owner,*,approved=False,',
        '''def recovery_review_artifacts_present(base):
    from runner_rcv01_checkpoint_audit import (_local_approval_path,_proposal_path,
        _command_path,_ack_path,_anchor_path,_activation_registry_path,_closure_path,STAGE_FOLDER)
    registry=_activation_registry_path(base)
    paths=(_local_approval_path(base),_proposal_path(base),_command_path(base),
        _ack_path(base),_anchor_path(base),registry,_closure_path(base),base/STAGE_FOLDER)
    return (any(os.path.lexists(p) for p in paths)
        or any(os.path.lexists(str(registry)+s) for s in ("-wal","-shm","-journal")))

def prepare_setup(owner,*,approved=False,''')
    desktop=replace_once(desktop,
        '        base=_directory(Path(owner.path).parent)\n        old=legacy.current_root(base)',
        '        base=_directory(Path(owner.path).parent)\n'
        '        require(not recovery_review_artifacts_present(base),"RCV_SETUP_REVIEW_REQUIRED")\n'
        '        old=legacy.current_root(base)')
    desktop=replace_once(desktop,
        '            self.sample_auth();self.token=self.owner.saved_token\n            self.record=pairing.load',
        '            require(not recovery_review_artifacts_present(self.base),"RCV_SETUP_REVIEW_REQUIRED")\n'
        '            self.sample_auth();self.token=self.owner.saved_token\n            self.record=pairing.load')
    # Reuse existing common lock at fresh grant/attach; the ordinary path
    # must not bypass an intent committed before any child record exists.
    desktop=replace_once(desktop,
        '            binding=self.control.read_binding()\n            moment=self.now()',
        '            from runner_rcv01_checkpoint_audit import require_ordinary_path_fixture\n'
        '            require_ordinary_path_fixture(self.base,self.root,self.record["session_id"],fresh=True)\n'
        '            binding=self.control.read_binding()\n            moment=self.now()')
    desktop=replace_once(desktop,
        '            self.io=RecordIO(self.root)\n            self.binding=self.control.read_binding()',
        '            from runner_rcv01_checkpoint_audit import require_ordinary_path_fixture\n'
        '            require_ordinary_path_fixture(self.base,self.root,self.record["session_id"])\n'
        '            self.io=RecordIO(self.root)\n            self.binding=self.control.read_binding()')
    # Defense in depth: existing ordinary host authority cannot stay valid
    # if its child appears in the recovery registry.
    desktop=replace_once(desktop,
        '    def execution_allowed(self):\n        try:\n            moment=self.now()',
        '    def execution_allowed(self):\n        try:\n'
        '            from runner_rcv01_checkpoint_audit import require_ordinary_path_fixture\n'
        '            require_ordinary_path_fixture(self.base,self.root,self.record["session_id"])\n'
        '            moment=self.now()')
    desktop=replace_once(desktop,
        '    def poll(self):\n        self.sample_auth()',
        '''    def approve_recovery_review(self,*,approved=False,hub_consent=None,challenge=None,**args):
        from runner_rcv01_checkpoint_audit import approve_local_recovery_review
        require(approved is True,"RCV_LOCAL_APPROVAL_REQUIRED")
        require(hub_consent is not None,"RCV_HUB_CONSENT_REQUIRED")
        require(challenge is not None,"RCV_LOCAL_CONTEXT_CHALLENGE")
        return approve_local_recovery_review(self,self.runtime,approved=True,hub_consent=hub_consent,challenge=challenge,**args)

    def recovery_waiting_start(self):
        # Process-local UX guard only, not an approval or execution grant.
        # A restart must still HOLD; never infer a new wait from saved files.
        deadline=getattr(self,"recovery_start_deadline",None)
        now=self.now()
        return (type(deadline) is int and type(now) is int
            and now<deadline and not self.blocked and not self.cancel.is_set()
            and not getattr(self,"recovery_command_attempted",False))

    def start_recovery_review(self):
        from runner_rcv01_checkpoint_audit import RecoveryControllerFixture,queue_activation_command_review
        require(getattr(self,"recovery_review",None) is None
            and not getattr(self,"recovery_command_attempted",False),"RCV_CONTROLLER_ALREADY_ATTEMPTED")
        # An invalid or ambiguous command is never silently reread.
        self.recovery_command_attempted=True
        try:
            require(self.idle() and not self.blocks_update() and not self.blocked
                and self.lifecycle is not None and self.lifecycle.drained(),"RCV_CHILD_NOT_DRAINED")
            args=queue_activation_command_review(self,self.runtime)
            record=pairing.load(self.root,crypto=self.crypto)
            require(record is not None,"RCV_CONTROLLER_PAIRING")
            controller=RecoveryControllerFixture(self,self.runtime)
            self.recovery_review=controller
            return controller.start(approved=True,protected_approval=True,
                port=record["port"],**args)
        except BaseException:
            self.status='RCV-01 HOLD_REVIEW / 保存結果保持'
            self.blocked=True
            raise

    def poll(self):
        recovery=getattr(self,"recovery_review",None)
        if recovery is not None:
            try:
                self.status='RCV-01 '+recovery.poll()
            except Exception:
                self.status='RCV-01 HOLD_REVIEW / 保存結果保持'
                self.blocked=True
            return
        # On application restart never restore a recovery listener as an
        # ordinary setup/grant. Separate reviewed recovery is required.
        from runner_rcv01_checkpoint_audit import _local_approval_path,_proposal_path,_command_path,_ack_path,_anchor_path,_activation_registry_path,STAGE_FOLDER,read_activation_proposal_review,review_activation_proposal
        if recovery_review_artifacts_present(self.base):
            if self.lifecycle is None or self.blocked or getattr(self,"recovery_command_attempted",False):
                self.blocked=True
                self.status='RCV-01 HOLD_REVIEW / 自動再開なし'
                # An earlier invalid/early proposal may already have
                # requested shutdown. Preserve evidence and release only
                # after the existing listener has completely drained.
                if self.lifecycle is not None and self.reserved:
                    if not self.lifecycle.drained():
                        self.shutdown()
                    else:
                        self.capture_evidence()
                        lock=self.owner.runner_execution_lock
                        if lock.acquire(blocking=False):
                            try:
                                if self.lifecycle.drained() and self.reserved:
                                    self.reserved=False
                                    self.owner.busy=self.owner.parquet_busy=False
                                    self.owner.buttons()
                            finally:lock.release()
                return
            if getattr(self,"recovery_proposal_prompt",False):
                return
            if (getattr(self,"recovery_start_deadline",None) is not None
                    and not self.recovery_waiting_start()):
                self.blocked=True
                self.status='RCV-01 HOLD_REVIEW / 復帰命令の期限終了'
                self.shutdown()
                return
            if (os.path.lexists(_proposal_path(self.base))
                    and not os.path.lexists(_local_approval_path(self.base))):
                if os.path.lexists(_command_path(self.base)) or os.path.lexists(_ack_path(self.base)):
                    self.blocked=True;self.status='RCV-01 HOLD_REVIEW / 同意なし'
                    self.shutdown();return
                if not self.lifecycle.drained():
                    # Only a confirmed setup-only listener may be drained.
                    # Ordinary grant already refuses a surviving proposal.
                    try:
                        from runner_hlt_v2_records import RecordIO
                        self.sample_auth()
                        proposal=read_activation_proposal_review(self)
                        require(self.host is None and self.reserved and self.setup_allowed()
                            and self.control.read_binding()==proposal["child"]
                            and not RecordIO(self.root).snapshot()
                            and not any(os.path.lexists(self.root/n) for n in
                                (EXECUTION_CLAIM,EXECUTION_CONSENT,journal.NAME,SETUP_STOP)),
                            "RCV_PROPOSAL_NOT_SETUP_ONLY")
                        self.lifecycle.begin_drain()
                    except Exception:
                        self.blocked=True;self.status='RCV-01 HOLD_REVIEW / 提案要確認'
                        self.shutdown()
                    return
                if self.reserved:
                    # Fall through to the released drained-reservation path.
                    pass
                elif self.idle() and not self.blocks_update():
                    if getattr(self,"recovery_proposal_attempted",False):
                        self.blocked=True;self.status='RCV-01 HOLD_REVIEW / 再同意なし';return
                    self.recovery_proposal_attempted=True
                    self.recovery_proposal_prompt=True
                    try:
                        approval=review_activation_proposal(self,self.runtime,
                            getattr(self.owner,"hlt_recovery_review_confirm",None))
                        self.recovery_start_deadline=min(approval["expires"],
                            approval["context"]["challenge"]["expires"])
                        self.status='RCV-01 認証付き復帰命令待ち'
                    except Exception:
                        self.blocked=True;self.status='RCV-01 HOLD_REVIEW / 同意なし・期限切れ・変更'
                    finally:self.recovery_proposal_prompt=False
                    return
            if self.lifecycle.drained() and self.idle() and not self.blocks_update():
                if os.path.lexists(_command_path(self.base)):
                    try:self.status='RCV-01 '+self.start_recovery_review()
                    except Exception:self.status='RCV-01 HOLD_REVIEW / 保存結果保持'
                else:self.status='RCV-01 認証付き復帰命令待ち'
                return
        self.sample_auth()''')
    desktop=replace_once(desktop,
        '    def shutdown(self):\n        self.blocked=True;self.cancel.set()',
        '''    def shutdown(self):
        recovery=getattr(self,"recovery_review",None)
        if recovery is not None:
            self.blocked=True;self.cancel.set()
            if recovery.listener is not None and recovery.listener.lifecycle is not None:
                recovery.stop()
            return
        self.blocked=True;self.cancel.set()''')
    desktop=replace_once(desktop,
        '    def stop(self,*,approved=False):\n        require(approved is True,"UNAUTHORIZED:DESKTOP_STOP")',
        '''    def stop(self,*,approved=False):
        require(approved is True,"UNAUTHORIZED:DESKTOP_STOP")
        if getattr(self,"recovery_review",None) is not None:
            self.shutdown()
            return''')
    sources['runner_hlt_v2_desktop']=desktop
    for name in ('runner_rcv01_manifest','runner_rcv01_checkpoint_audit'):
        sources[name]=(ROOT/'operations'/(name+'.py')).read_text(encoding='utf-8')
    before,tail=raw.split(START,1)
    _,after=tail.split(END,1)
    before=replace_once(before,
        "        if name.startswith('runner_hlt_v2_') and not include_v2:",
        "        if name.startswith(('runner_hlt_v2_','runner_rcv01_')) and not include_v2:")
    after=replace_once(after,'    def hlt_v2_settings(self):',
        '''    def hlt_recovery_review_confirm(self,summary):
        # Called only by owner-thread recovery review after local validation.
        # No lock held across dialog; controller revalidates after return.
        if self.closing or getattr(self,'hlt_setup_prompt',False):return False
        self.hlt_setup_prompt=True
        try:
            a=summary["allowances"]
            b=summary["original_budget"]
            expiry=time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(summary["expires"]))
            proposal_expiry=time.strftime('%H:%M:%S',time.localtime(summary["proposal_expires"]))
            text=("保存済みの人工研究を一度だけ継承します。\\n"
                "残存枠：状態変更 %d / AI判断 %d / トークン %d / API予約 %d\\n"
                "元の上限：状態変更 %d / AI判断 %d / トークン %d / API予約 %d\\n"
                "期限：%s（提案の同意期限 %s）\\n"
                "市場・2026年評価・私有研究DBは対象外。\\n"
                "未署名検証候補：実AI送信・正式な実行権限の付与は行いません。\\n"
                "この有限の復帰準備に同意しますか？")%(
                    a["mutations"],a["judgments"],a["tokens"],a["reservations"],
                    b["mutations_limit"],b["judgments_limit"],b["tokens_limit"],b["reservations_limit"],
                    expiry,proposal_expiry)
            return messagebox.askyesno('RCV-01 復帰準備の同意',text,parent=self.root) is True
        finally:self.hlt_setup_prompt=False

    def hlt_v2_settings(self):''')
    # Tk's modal loop can run scheduled update callbacks while the
    # setup listener is already drained. Defer update application only
    # during the recovery proposal; do not block normal idle/HOLD updates.
    after=replace_once(after,
        '        if link is not None and link.blocks_update():\n            return False\n        if self.folder_dialog',
        '        if link is not None and (link.blocks_update() or getattr(link,"recovery_proposal_prompt",False) or getattr(link,"recovery_waiting_start",lambda:False)()):\n            return False\n        if self.folder_dialog')
    # The normal Stop action (also called by the base close path) must
    # cancel a recovery modal even when it has no listener reservation.
    after=replace_once(after,
        '        if link is not None and link.blocks_update():\n            try:\n                if getattr(self,\'hlt_v2_selected\',False):link.stop(approved=True)',
        '        if link is not None and (link.blocks_update() or getattr(link,"recovery_proposal_prompt",False) or getattr(link,"recovery_waiting_start",lambda:False)()):\n            try:\n                if getattr(self,\'hlt_v2_selected\',False):link.stop(approved=True)')
    # Keep the existing settings entry useful for status and explicit
    # cancellation without offering ordinary setup over retained RCV files.
    after=replace_once(after,
        "    def hlt_v2_settings(self):\n        link=self.hlt_link\n        if self.closing or getattr(self,'hlt_setup_prompt',False):return",
        '''    def hlt_v2_settings(self):
        link=self.hlt_link
        if self.closing or getattr(self,'hlt_setup_prompt',False):return
        module=self.hlt_modules['runner_hlt_v2_desktop']
        try:retained=module.recovery_review_artifacts_present(link.base)
        except (ValueError,OSError):
            self.hlt_diagnostic('PARTIAL');return
        if retained:
            active=link.blocks_update() or link.recovery_waiting_start()
            if not active:
                self.log('RCV-01：保存結果保持 / 通常の新規接続・自動再開なし。')
                return
            self.hlt_setup_prompt=True
            try:
                if (messagebox.askyesno('RCV-01 停止',
                    '復帰処理を停止し、保存結果を保持しますか？',parent=self.root)
                    and not self.closing and self.hlt_link is link
                    and (link.blocks_update() or link.recovery_waiting_start())):
                    link.stop(approved=True)
            except Exception:self.log('RCV-01：停止記録を確認できません。')
            finally:self.hlt_setup_prompt=False
            return''')
    candidate=before+START+'CONTINUATION_SOURCES = '+repr(sources)+'\n'+END+after
    compile(candidate,'<unsigned-rcv01-review>','exec')
    return candidate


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
    return _apply_d3_review(before, after, sources)


def _apply_d3_review(before, after, sources):
    sources = dict(sources)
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

def unsigned_product_review_source():
    """Compose the independently reviewed RCV and D3 patches.
    Only the RCV generator's trusted in-memory output is accepted.
    This is not a release or installation artifact.
    """
    import ast
    raw = unsigned_rcv01_review_source()
    before, tail = raw.split(START, 1)
    existing, after = tail.split(END, 1)
    prefix = 'CONTINUATION_SOURCES = '
    if not existing.startswith(prefix):
        raise ValueError("PRODUCT_REVIEW_BUNDLE")
    sources = ast.literal_eval(existing[len(prefix):].strip())
    expected = set(NAMES) | {'runner_rcv01_manifest', 'runner_rcv01_checkpoint_audit'}
    if type(sources) is not dict or set(sources) != expected or any(type(v) is not str for v in sources.values()):
        raise ValueError("PRODUCT_REVIEW_MODULES")
    return _apply_d3_review(before, after, sources)
