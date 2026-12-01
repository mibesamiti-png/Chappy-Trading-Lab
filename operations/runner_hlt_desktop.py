"""Thin DataDesktop binding for the existing HLT host and finite synthetic kernel."""
import hashlib
import os
import threading
from pathlib import Path
from runner_job_controller import _directory, _read, _once
import runner_synthetic_cycles as cycles
import runner_hlt_journal as journal
import runner_hlt_pairing as pairing
from runner_hlt_wire import digest
from runner_hlt_lifecycle import ListenerLifecycle

CONSENT = 'hlt_desktop_consent.local.json'
SETUP = 'hlt_setup_claim.local.json'
LAB_STORAGE = 'hlt_lab_storage.local.json'
PORT = 47831

class PairingVault:
    """Reuse installed vault.dpapi/atomic; its token-only Vault rejects JSON."""
    def __init__(self, path):
        self.path = Path(path)
    def save(self, raw):
        from vault import dpapi, atomic
        pairing._record(__import__('json').loads(raw))
        atomic(self.path, dpapi(raw.encode('utf-8'), True))
    def load(self):
        from vault import dpapi
        with self.path.open('rb') as f:
            data = f.read(16385)
        if not 1 <= len(data) <= 16384:
            raise ValueError('HLT_PAIRING_SIZE')
        raw = dpapi(data, False).decode('utf-8')
        pairing._record(__import__('json').loads(raw))
        return raw

def auth_digest(token):
    if type(token) is not str or not token:
        raise ValueError('HLT_SAVED_AUTH')
    return hashlib.sha256(('hlt-desktop-auth-v1\0' + token).encode()).hexdigest()

def provision(root, runtime, queue_record, token, *, now, approved=False, port=PORT,
              vault_factory=PairingVault, storage_binding=None):
    if approved is not True:
        raise ValueError('HLT_SETUP_APPROVAL')
    root = _directory(root)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('HLT_PORT')
    auth = auth_digest(token)
    names = (SETUP, CONSENT, cycles.SESSION, cycles.REVOKED, journal.NAME, pairing.NAME, LAB_STORAGE)
    if any(os.path.lexists(root / n) for n in names):
        raise FileExistsError('HLT_SETUP_ALREADY_BOUND')
    # A partial setup is review-only; startup never fills or resets it.
    _once(root / SETUP, {'schema':1, 'scope':pairing.SCOPE})
    sid, pid = os.urandom(16).hex(), os.urandom(16).hex()
    session = cycles.create_session(root, sid, now, 1800, queue_record, approved=True)
    journal.provision(root, pid, sid, 40)
    record = dict(schema=1, app='Chappy-Trading-Lab', scope=pairing.SCOPE,
                  port=port, pairing_id=pid, session_id=sid, key_hex=os.urandom(32).hex())
    pairing.provision(root, vault_factory, record, approved=True)
    _once(root / CONSENT, dict(schema=1, scope=pairing.SCOPE,
          session_sha256=digest(session), auth_sha256=auth))
    if storage_binding is not None:
        _once(root / LAB_STORAGE, dict(schema=1,session_sha256=digest(session),baseline=storage_binding))
    return root / pairing.NAME


TRIALS = 'hlt_trials'
MAX_TRIALS = 15

def current_root(base):
    """Append-only trial directories. A missing/partial latest trial never falls back."""
    base = _directory(base)
    parent = base / TRIALS
    if not os.path.lexists(parent):
        return base
    parent = _directory(parent)
    entries = sorted(p.name for p in parent.iterdir())
    if not entries or len(entries)>MAX_TRIALS or entries != ['trial-%02d'%i for i in range(1,len(entries)+1)]:
        raise ValueError('HLT_TRIAL_INDEX')
    for name in entries:
        _directory(parent/name)
    return parent/entries[-1]

def previous_closed(root, vault_factory):
    """Require genuine immutable prior revocation, never reset an expired/unknown grant.
    A completed session may be explicitly permanently revoked using the existing stop action
    before starting another trial. No implicit grant recovery or receipt editing.
    """
    root = _directory(root)
    record = pairing.load(root,vault_factory)
    session = _read(root/cycles.SESSION)
    if (record is None or record['session_id']!=session.get('session_id') or
            session.get('scope')!=pairing.SCOPE or session.get('research_access')!='LOCKED' or
            session.get('holdout')!='LOCKED' or not os.path.lexists(root/CONSENT) or
            _read(root/CONSENT).get('session_sha256')!=digest(session)):
        raise ValueError('HLT_PREVIOUS_BINDING')
    journal.status(root,record['pairing_id'],record['session_id'])
    if not os.path.lexists(root/cycles.REVOKED):
        raise ValueError('HLT_PREVIOUS_NOT_REVOKED')
    if _read(root/cycles.REVOKED)!={'session_sha256':digest(session)}:
        raise ValueError('HLT_PREVIOUS_REVOCATION_CHANGED')
    return True

def provision_next(base, runtime, queue_record, token, *, now, approved=False, port=PORT,
                   vault_factory=PairingVault, storage_approved=False):
    """New independent finite approval. Prior folders, claims, receipts and keys remain untouched.
    Caller owns the existing desktop common execution lock and must have drained all workers.
    """
    if approved is not True:
        raise ValueError('HLT_SETUP_APPROVAL')
    base = _directory(base)
    if type(storage_approved) is not bool:
        raise ValueError('HLT_STORAGE_APPROVAL')
    binding=None
    if storage_approved:
        import runner_research_store as store
        binding=store.store_binding(base/'research_store.sqlite',require_capacity=True)
    active = current_root(base)
    if active==base and not os.path.lexists(base/SETUP):
        return provision(base,runtime,queue_record,token,now=now,approved=True,port=port,vault_factory=vault_factory,storage_binding=binding)
    previous_closed(active,vault_factory)
    parent = base/TRIALS
    if active==base:
        parent.mkdir(exist_ok=False)
        index=1
    else:
        index=int(active.name[-2:])+1
    if index>MAX_TRIALS:
        raise ValueError('HLT_TRIAL_LIMIT')
    _directory(parent)
    target=parent/('trial-%02d'%index)
    target.mkdir(exist_ok=False)
    return provision(target,runtime,queue_record,token,now=now,approved=True,port=port,vault_factory=vault_factory,storage_binding=binding)


EVIDENCE = 'hlt_final_evidence.local.json'

def evidence_roots(base):
    """Select only the fixed original and numbered local trials."""
    base=_directory(base)
    current=current_root(base)
    if current==base:
        return [base] if os.path.lexists(base/SETUP) else []
    return [base]+[_directory(base/TRIALS/('trial-%02d'%i))
                   for i in range(1,int(current.name[-2:])+1)]

def evidence_summary(report):
    """Explicit fixed projection, safe aggregate only; never a publish action."""
    import re
    enums={
        'scope':{pairing.SCOPE},
        'kind':{'TERMINAL','PARTIAL_STOP'},
        'runtime':{'COMPLETE','STOPPED','UNKNOWN'},
        'authority':{'ACTIVE_AT_CAPTURE','REVOKED','EXPIRED'},
        'receipt':{'COMMITTED','PENDING','NONE'},
        'db_save':{'SAVED','NOT_BOUND','NOT_SAVED','UNKNOWN'},
        'research_access':{'LOCKED'},'holdout':{'LOCKED'}}
    if type(report) is not dict or set(report)!=set(enums)|{
            'schema','capture_version','mutations','max_ticks','committed','completed_cycles'}:
        raise ValueError('HLT_EVIDENCE_SCHEMA')
    if type(report['schema']) is not int or report['schema']!=1:
        raise ValueError('HLT_EVIDENCE_SCHEMA')
    version=report['capture_version']
    if type(version) is not str or re.fullmatch(r'[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}',version) is None:
        raise ValueError('HLT_EVIDENCE_SCHEMA')
    for name,values in enums.items():
        if type(report[name]) is not str or report[name] not in values:
            raise ValueError('HLT_EVIDENCE_SCHEMA')
    n,limit,c=report['mutations'],report['max_ticks'],report['committed']
    if any(type(x) is not int for x in (n,limit,c)) or not 0<=c<=n<=limit<=40 or limit<1 or n-c>1:
        raise ValueError('HLT_EVIDENCE_SCHEMA')
    expected_receipt='PENDING' if n>c else ('COMMITTED' if c else 'NONE')
    if report['receipt']!=expected_receipt:
        raise ValueError('HLT_EVIDENCE_SCHEMA')
    cycles_done=report['completed_cycles']
    if report['kind']=='TERMINAL':
        if report['runtime'] not in ('COMPLETE','STOPPED') or report['receipt']!='COMMITTED' or type(cycles_done) is not int or not 0<=cycles_done<=2:
            raise ValueError('HLT_EVIDENCE_SCHEMA')
    elif cycles_done is not None or report['runtime'] not in ('STOPPED','UNKNOWN') or report['authority']=='ACTIVE_AT_CAPTURE' or report['db_save'] not in ('NOT_BOUND','UNKNOWN'):
        raise ValueError('HLT_EVIDENCE_SCHEMA')
    return {key:report[key] for key in sorted(report)}

def capture_final_evidence(base,root,vault_factory,*,version,now,read_only=False):
    """Immutable local point-in-time report; source journal/DB stay read-only.
    The caller must have drained the listener and hold the desktop execution lock.
    No new execution authority and no cross-store atomic snapshot claim.
    """
    import re
    base=_directory(base);root=_directory(root)
    if root not in evidence_roots(base):
        raise ValueError('HLT_EVIDENCE_SELECTION')
    record=pairing.load(root,vault_factory)
    session=_read(root/cycles.SESSION)
    if (record is None or session.get('session_id')!=record['session_id']
            or session.get('scope')!=pairing.SCOPE or session.get('research_access')!='LOCKED'
            or session.get('holdout')!='LOCKED'):
        raise ValueError('HLT_EVIDENCE_BINDING')
    sid=record['session_id'];session_hash=digest(session)
    consent=_read(root/CONSENT)
    if (type(consent) is not dict or set(consent)!={'schema','scope','session_sha256','auth_sha256'}
            or consent['schema']!=1 or consent['scope']!=pairing.SCOPE
            or consent['session_sha256']!=session_hash
            or type(consent['auth_sha256']) is not str or re.fullmatch('[0-9a-f]{64}',consent['auth_sha256']) is None):
        raise ValueError('HLT_EVIDENCE_BINDING')
    path=root/EVIDENCE
    def readback():
        saved=_read(path)
        if (type(saved) is not dict or set(saved)!={'session_id','session_sha256','report','report_sha256'}
                or saved['session_id']!=sid or saved['session_sha256']!=session_hash
                or digest(saved['report'])!=saved['report_sha256']):
            raise ValueError('HLT_EVIDENCE_CHANGED')
        return evidence_summary(saved['report'])
    if os.path.lexists(path):
        return 'REPLAY',readback()
    if read_only:
        return 'MISSING',None
    def observe():
        revoked=root/cycles.REVOKED
        if os.path.lexists(revoked):
            if _read(revoked)!={'session_sha256':session_hash}:
                raise ValueError('HLT_EVIDENCE_REVOCATION')
            authority='REVOKED'
        elif type(now) is int and type(session.get('expires')) is int and now>=session['expires']:
            authority='EXPIRED'
        elif type(now) is int and type(session.get('issued')) is int and session['issued']<=now<session['expires']:
            authority='ACTIVE_AT_CAPTURE'
        else:
            raise ValueError('HLT_EVIDENCE_CLOCK')
        terminal_path=root/'synthetic_cycle_terminal.local.json'
        terminal=_read(terminal_path) if os.path.lexists(terminal_path) else None
        marker=root/LAB_STORAGE
        binding=None
        if os.path.lexists(marker):
            raw=_read(marker)
            if (type(raw) is not dict or set(raw)!={'schema','session_sha256','baseline'} or raw['schema']!=1
                    or raw['session_sha256']!=session_hash or type(raw['baseline']) is not str
                    or re.fullmatch('[0-9a-f]{64}',raw['baseline']) is None):
                raise ValueError('HLT_EVIDENCE_STORAGE')
            binding=raw['baseline']
        counts=journal.local_evidence_counts(root,record['pairing_id'],sid,
                    digest(terminal) if terminal is not None else None)
        matched=counts['terminal_match']
        if matched:
            import runner_research_store as store
            store._terminal(terminal)  # exact existing terminal contract
            runtime=terminal['state'];done=terminal['completed_cycles'];kind='TERMINAL'
            db='NOT_BOUND' if binding is None else store.saved_terminal_status(
                base/'research_store.sqlite',sid,terminal,expected_binding=binding)
        else:
            if authority=='ACTIVE_AT_CAPTURE':
                return None
            kind='PARTIAL_STOP';runtime='STOPPED' if terminal is None and not counts['pending'] else 'UNKNOWN'
            done=None;db='NOT_BOUND' if binding is None else 'UNKNOWN'
        report=dict(schema=1,capture_version=version,scope=pairing.SCOPE,kind=kind,
            runtime=runtime,authority=authority,receipt='PENDING' if counts['pending'] else
                ('COMMITTED' if counts['committed'] else 'NONE'),db_save=db,
            mutations=counts['mutations'],max_ticks=counts['max_ticks'],committed=counts['committed'],
            completed_cycles=done,research_access='LOCKED',holdout='LOCKED')
        if _read(root/cycles.SESSION)!=session or _read(root/CONSENT)!=consent or not pairing.valid(root,vault_factory,record):
            raise ValueError('HLT_EVIDENCE_CHANGED')
        return evidence_summary(report)
    report=observe()
    if report is None:
        return 'NOT_FINAL',None
    if observe()!=report:
        raise ValueError('HLT_EVIDENCE_CHANGED')
    envelope=dict(session_id=sid,session_sha256=session_hash,report=report,report_sha256=digest(report))
    try:
        _once(path,envelope)
    except FileExistsError:
        if readback()!=report:
            raise ValueError('HLT_EVIDENCE_CHANGED')
        return 'REPLAY',report
    if readback()!=report:
        raise ValueError('HLT_EVIDENCE_CHANGED')
    return 'SAVED',report

def consent_valid(root, session, token):
    expected = dict(schema=1, scope=pairing.SCOPE,
                    session_sha256=digest(session), auth_sha256=auth_digest(token))
    return _read(Path(root) / CONSENT) == expected

class DesktopLink:
    """GUI thread owns flags; HTTP workers use immutable consent and live booleans."""
    def __init__(self, owner, runtime, *, vault_factory=PairingVault, now=None):
        import time
        self.owner, self.runtime = owner, runtime
        self.base = _directory(Path(owner.path).parent)
        root_error=False
        try:self.root=current_root(self.base)
        except (ValueError,OSError):self.root=self.base;root_error=True
        self.vault_factory = vault_factory
        self.now = now or (lambda:int(time.time()))
        self.lifecycle = None
        self.attempted = False
        self.blocked = root_error
        self.auth_valid = False
        self.expected_token = None
        self.status = '試験記録要確認 / 自動再作成なし' if root_error else '未設定 / 研究ロック中'
        self.reserved = False
        self.evidence_state = 'NOT_FINAL'
        self.cancel = threading.Event()

    def idle(self):
        o = self.owner
        return not (o.busy or o.resident or o.parquet_busy or o.catalog_busy or
                    o.folder_dialog is not None or o.closing)

    def live(self, session):
        o = self.owner
        return (self.auth_valid and not self.blocked and not o.closing and
                o.saved_token == self.expected_token and
                consent_valid(self.root, session, o.saved_token))

    def progress_text(self, host, snapshot, *, inactive=False):
        """Display durable mutation slots, never HTTP count or inferred results."""
        counters = journal.status(self.root, host.pairing_id, host.session_id)
        pending = counters['pending_claim']
        consumed = counters['next_seq'] - (0 if pending else 1)
        if pending:
            state = ('処理中' if host.mutation_lock.locked() else
                     '記録要確認 / 自動再実行なし')
            if inactive:
                state += ' / 権限終了'
        elif snapshot['state'] in ('COMPLETE', 'STOPPED'):
            state = '終了済み / 保存済み結果保持'
            if inactive:
                state += ' / 権限終了'
        elif inactive:
            state = '取消・期限外 / 結果と上限保持'
        else:
            state = '接続待受'
        return '%s / 状態変更枠 %d/%d / 人工サイクル %s/2' % (
            state, consumed, counters['max_ticks'],
            snapshot['completed_cycles'] if snapshot['completed_cycles'] is not None else '—')

    @staticmethod
    def storage_text(state):
        return {'SAVED':'研究DB保存済み','NOT_SAVED':'研究DB保存要確認 / 未保存',
                'UNKNOWN':'研究DB保存要確認 / 不明','NEEDS_REVIEW':'研究DB保存要確認',
                'PENDING':'研究DB保存待ち','NOT_BOUND':'研究DB保存未設定'}.get(state,'研究DB保存要確認 / 不明')

    def capture_evidence(self):
        if not self.owner.runner_execution_lock.acquire(blocking=False):
            self.evidence_state='NEEDS_REVIEW'
            return
        try:
            self.evidence_state,_=capture_final_evidence(self.base,self.root,self.vault_factory,
                version=self.runtime['VERSION'],now=self.now())
        except Exception:
            self.evidence_state='NEEDS_REVIEW'
        finally:
            self.owner.runner_execution_lock.release()
        if self.evidence_state in ('SAVED','REPLAY'):
            self.status += ' / ローカル証拠保存済み'
        elif self.evidence_state=='NEEDS_REVIEW':
            self.status += ' / ローカル証拠保存要確認'

    def poll(self):
        o = self.owner
        # Read Tk state on its owning thread, never in an HTTP callback.
        self.auth_valid = bool(o.saved_token) and o.token.get().strip() == o.saved_token
        if self.lifecycle is not None:
            if self.lifecycle.drained():
                self.lifecycle = None
                self.capture_evidence()
                if self.reserved:
                    o.busy = o.parquet_busy = False
                    self.reserved = False
                    o.buttons()
                return
            try:
                host = self.lifecycle.host
                snapshot = host._snapshot()
                inactive = not host._authorized()
                self.status = self.progress_text(host, snapshot, inactive=inactive)
                if inactive or snapshot['state'] in ('COMPLETE','STOPPED'):
                    # The terminal file precedes its receipt and optional DB commit.
                    # Do not cancel an authorized worker merely because Tk observed it.
                    if not inactive and host.mutation_lock.locked():
                        return
                    if host.lab_storage_state!='NOT_BOUND':
                        if inactive and not host.mutation_lock.locked():
                            host.inspect_saved_lab_terminal()
                        self.status += ' / '+self.storage_text(host.lab_storage_state)
                    self.shutdown()
            except Exception:
                self.blocked = True
                self.status = '記録要確認 / 自動再実行なし'
                self.shutdown()
            return
        if self.attempted or self.blocked or not self.idle():
            return
        self.attempted = True
        stage='PAIRING'
        try:
            record = pairing.load(self.root, self.vault_factory)
            if record is None:
                if self.root!=self.base or os.path.lexists(self.root / SETUP):
                    raise ValueError('HLT_SETUP_INCOMPLETE')
                return
            stage='AUTH_OR_RECORD'
            session = _read(self.root / cycles.SESSION)
            self.expected_token = o.saved_token
            if not self.live(session):
                raise ValueError('HLT_DESKTOP_AUTHORITY')
            restored = pairing.restore_host(self.root, self.vault_factory, self.runtime,
                now=self.now, execution_allowed=self.live, context_allowed=self.live,
                execution_lock=o.runner_execution_lock, cancel=self.cancel,
                app_version=self.runtime['VERSION'])
            host, port = restored
            stage='STORAGE_OR_RECORD'
            marker=self.root/LAB_STORAGE
            if os.path.lexists(marker):
                record=_read(marker)
                import re
                if (type(record) is not dict or set(record)!={'schema','session_sha256','baseline'}
                    or type(record['schema']) is not int or record['schema']!=1
                    or record['session_sha256']!=digest(session)
                    or type(record['baseline']) is not str or re.fullmatch('[0-9a-f]{64}',record['baseline']) is None):
                    raise ValueError('HLT_STORAGE_CONSENT')
                host.bind_lab_storage(self.base/'research_store.sqlite',
                    storage_allowed=lambda: self.live(session) and _read(marker)==record,
                    expected_binding=record['baseline'])
            snapshot = host._snapshot()
            inactive = not host._authorized()
            self.status = self.progress_text(host, snapshot, inactive=inactive)
            if inactive or snapshot['state'] in ('COMPLETE','STOPPED'):
                if host.lab_storage_state!='NOT_BOUND':
                    # One bounded recovery attempt at startup, only for a
                    # committed terminal under the original live authority.
                    # No listener restart or automatic new grant.
                    if not inactive and snapshot['state'] in ('COMPLETE','STOPPED'):
                        host.recover_lab_terminal()
                    elif inactive:
                        host.inspect_saved_lab_terminal()
                    self.status += ' / '+self.storage_text(host.lab_storage_state)
                self.capture_evidence()
                return
            lifecycle = ListenerLifecycle(host, port)
            # Exclude the existing desktop jobs and updater for the entire listener lifetime.
            o.busy = o.parquet_busy = True
            self.reserved = True
            o.buttons()
            self.lifecycle = lifecycle
            stage='LISTENER'
            lifecycle.start()
            stage='RECORD'
            self.status = self.progress_text(host, snapshot)
        except Exception as exc:
            import errno
            self.blocked = True
            if stage=='LISTENER' and isinstance(exc,OSError) and (
                    exc.errno==errno.EADDRINUSE or getattr(exc,'winerror',None)==10048):
                self.status='[PORT_BUSY] 接続ポート使用中 / 他の連携を停止して確認 / 自動再作成なし'
            elif stage=='LISTENER':
                self.status='[LISTENER] 待受開始失敗 / 接続設定を確認 / 自動再作成なし'
            elif str(exc)=='HLT_SETUP_INCOMPLETE':
                self.status='[PARTIAL] 接続設定が不完全 / 記録を確認 / 自動再作成なし'
            elif str(exc)=='HLT_DESKTOP_AUTHORITY':
                self.status='[AUTH] 保存済み認証・同意を確認 / 自動再作成なし'
            else:
                self.status='[RECORD] 接続設定・認証・保存記録を要確認'
            if self.lifecycle is not None:
                self.shutdown()
            elif self.reserved:
                o.busy = o.parquet_busy = False
                self.reserved = False
                o.buttons()

    def blocks_update(self):
        return self.reserved or (self.lifecycle is not None and self.lifecycle.blocks_update())

    def shutdown(self):
        # Exit/update preserves the grant. The next process must restore exact records.
        self.cancel.set()
        if self.lifecycle is not None:
            self.lifecycle.begin_drain()

    def revoke_inactive(self, *, approved=False):
        """Explicit local stop of a verified saved trial with no live listener.
        Never provisions a replacement; a later new grant needs separate approval.
        """
        if approved is not True:
            raise ValueError('HLT_STOP_APPROVAL')
        if not self.idle() or self.blocks_update() or self.root!=current_root(self.base):
            raise ValueError('HLT_STOP_BUSY_OR_CHANGED')
        with self.owner.runner_execution_lock:
            if not self.idle() or self.blocks_update() or self.root!=current_root(self.base):
                raise ValueError('HLT_STOP_BUSY_OR_CHANGED')
            try:
                previous_closed(self.root,self.vault_factory)
                return
            except ValueError as exc:
                if str(exc)!='HLT_PREVIOUS_NOT_REVOKED':
                    raise
            self.stop()
            previous_closed(self.root,self.vault_factory)
        self.capture_evidence()

    def stop(self):
        # Owner stop is persistent and distinct from a normal application close.
        self.blocked = True
        self.cancel.set()
        if os.path.lexists(self.root / cycles.SESSION):
            cycles.revoke(self.root)
        self.status = '取消済み / 保存済み結果保持'
        self.shutdown()
