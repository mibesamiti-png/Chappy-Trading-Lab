"""Trusted desktop binding for an already approved v2 fixed synthetic session.

Explicit local setup and finite consent only; no automatic grant, scheduler or GUI auto-start.
The desktop owns all writer exclusion and the existing execution lock.
Only the GUI thread samples token entry widgets; HTTP workers never use Tk.
"""
import os
import secrets
import threading
from pathlib import Path

from runner_job_controller import _directory, _read, _once
import runner_hlt_desktop as legacy
import runner_synthetic_cycles as cycles
import runner_hlt_v2_wire as wire
import runner_hlt_v2_pairing as pairing
import runner_hlt_v2_contract as contract
import runner_hlt_v2_journal as journal
import runner_hlt_v2_validators as validators
from runner_hlt_v2_records import RecordIO
from runner_hlt_v2_host import Host
from runner_hlt_v2_control import ControlHost, CombinedHost, provision as provision_control
from runner_hlt_lifecycle import ListenerLifecycle
from runner_private_results import _digest

SETUP_CONSENT="hlt_v2_setup_consent.local.json"
EXECUTION_CONSENT="hlt_v2_execution_consent.local.json"
FOLDER="hlt_v2"
SETUP_STOP="hlt_v2_setup_stopped.local.json"
SETUP_CLAIM="hlt_v2_setup_claim.local.json"
EXECUTION_CLAIM="hlt_v2_execution_claim.local.json"

def require(ok,reason):
    if not ok:raise ValueError(reason)

def setup_record(record,token):
    # Bind identity without putting plaintext keys or tokens into consent files.
    return dict(schema=2,scope=pairing.legacy.SCOPE,profile_sha256=wire.PROFILE,
        pairing_id=record["pairing_id"],session_id=record["session_id"],port=record["port"],
        key_sha256=contract.digest(record["key_hex"]),auth_sha256=legacy.auth_digest(token))

def execution_record(record,session,binding,token):
    return dict(schema=2,scope=pairing.legacy.SCOPE,profile_sha256=wire.PROFILE,
        pairing_id=record["pairing_id"],session_id=record["session_id"],
        contract_sha256=binding["contract_sha256"],session_sha256=_digest(session),
        auth_sha256=legacy.auth_digest(token))

def prepare_setup(owner,*,approved=False,port=legacy.PORT,crypto=pairing._crypto,fresh=False):
    """Explicit local setup only. No execution session, journal or grant.

    The owner thread must have excluded all other writers. A partial setup
    is preserved, never completed or overwritten by a second call.
    """
    require(approved is True,"UNAUTHORIZED:DESKTOP_SETUP")
    def idle():
        return not (owner.busy or owner.resident or owner.parquet_busy or owner.catalog_busy
                    or owner.folder_dialog is not None or owner.closing)
    def auth():
        return bool(owner.saved_token) and owner.token.get().strip()==owner.saved_token
    require(idle() and auth(),"UNAUTHORIZED:DESKTOP_SETUP")
    lock=owner.runner_execution_lock
    require(lock.acquire(blocking=False),"STALE:DESKTOP_BUSY")
    try:
        require(idle() and auth(),"UNAUTHORIZED:DESKTOP_SETUP")
        base=_directory(Path(owner.path).parent)
        old=legacy.current_root(base)
        if os.path.lexists(old/legacy.SETUP):
            require(legacy.previous_closed(old,legacy.PairingVault),"UNAUTHORIZED:LEGACY_ACTIVE")
        require(type(port) is int and 1<=port<=65535,"MALFORMED:PORT")
        import runner_hlt_v2_trials as trials
        require(type(fresh) is bool,"MALFORMED:TRIAL_MODE")
        history=trials.roots(base)
        if fresh:
            link=getattr(owner,"hlt_link",None)
            require(bool(history) and link is not None and link.root==history[-1]
                and not link.blocks_update() and link.idle()
                and not getattr(owner,"hlt_v2_queue_pending",False),
                "STALE:PREVIOUS_LISTENER")
        else:
            require(not history,"UNAUTHORIZED:EXISTING_SETUP")
        root=trials.allocate_next(base,approved=True,drained=True,crypto=crypto)
        record=dict(schema=2,app="Chappy-Trading-Lab",scope=pairing.legacy.SCOPE,
            port=port,pairing_id=secrets.token_hex(16),session_id=secrets.token_hex(16),
            key_hex=secrets.token_hex(32),profile_sha256=wire.PROFILE)
        _once(root/SETUP_CLAIM,dict(schema=2,scope=pairing.legacy.SCOPE,
            profile_sha256=wire.PROFILE))
        pairing.provision(root,record,approved=True,crypto=crypto)
        provision_control(root,record["pairing_id"],record["session_id"],approved=True)
        require(auth(),"UNAUTHORIZED:DESKTOP_SETUP")
        _once(root/SETUP_CONSENT,setup_record(record,owner.saved_token))
        return root/pairing.NAME
    finally:lock.release()

class DesktopBinding:
    def __init__(self,owner,runtime,*,now,crypto=pairing._crypto,auto_restore=False):
        self.owner=owner;self.runtime=validators.bind_runtime(runtime)
        self.base=_directory(Path(owner.path).parent)
        import runner_hlt_v2_trials as trials
        self.root=self.base/FOLDER
        try:
            self.root=trials.current_root(self.base)
            _directory(self.root);root_error=False
        except (ValueError,OSError):root_error=True
        self.root_error=root_error
        self.now=now;self.crypto=crypto
        self.auth_valid=False;self.token=None;self.record=None
        self.cancel=threading.Event();self.lifecycle=None;self.reserved=False
        self.control=None;self.combined=None;self.host=None
        self.session=None;self.binding=None;self.blocked=root_error
        self.storage_state='NOT_BOUND';self.storage_attempted=False
        self.evidence_state='NOT_FINAL';self.evidence_attempted=False
        self.auto_restore=auto_restore is True;self.attempted=False
        self.status='v2 設定要確認 / 自動再作成なし' if root_error else 'v2 接続準備中'

    def idle(self):
        o=self.owner
        return not (o.busy or o.resident or o.parquet_busy or o.catalog_busy or
                    o.folder_dialog is not None or o.closing)

    def sample_auth(self):
        o=self.owner
        self.auth_valid=bool(o.saved_token) and o.token.get().strip()==o.saved_token

    def setup_allowed(self):
        try:
            import runner_hlt_v2_trials as trials
            return (self.auth_valid and not self.blocked and not self.owner.closing
                and self.root==trials.current_root(self.base)
                and self.owner.saved_token==self.token and self.record is not None
                and not os.path.lexists(self.root/SETUP_STOP)
                and pairing.load(self.root,crypto=self.crypto)==self.record
                and _read(self.root/SETUP_CONSENT)==setup_record(self.record,self.token))
        except Exception:return False

    def execution_allowed(self):
        try:
            moment=self.now()
            return (self.setup_allowed() and not self.cancel.is_set() and self.reserved
                and self.session is not None and self.binding is not None
                and type(moment) is int and self.session["issued"]<=moment<self.session["expires"]
                and not os.path.lexists(self.root/cycles.REVOKED)
                and self.io.read(self.root/cycles.SESSION)==self.session
                and _read(self.root/EXECUTION_CONSENT)==execution_record(
                    self.record,self.session,self.binding,self.token))
        except Exception:return False

    def start(self,*,approved=False):
        require(approved is True and not self.blocked and self.idle() and not self.reserved and self.lifecycle is None,
                "UNAUTHORIZED:DESKTOP_SETUP")
        # The legacy listener cannot be running, nor can an unrevoked old trial
        # be silently superseded. The caller must drain every existing writer.
        old=legacy.current_root(self.base)
        if os.path.lexists(old/legacy.SETUP):
            require(legacy.previous_closed(old,legacy.PairingVault),"UNAUTHORIZED:LEGACY_ACTIVE")
        lock=self.owner.runner_execution_lock
        require(lock.acquire(blocking=False),"STALE:DESKTOP_BUSY")
        try:
            self.sample_auth();self.token=self.owner.saved_token
            self.record=pairing.load(self.root,crypto=self.crypto)
            require(self.setup_allowed(),"UNAUTHORIZED:DESKTOP_SETUP")
            self.control=ControlHost(self.root,bytes.fromhex(self.record["key_hex"]),
                self.record["pairing_id"],self.record["session_id"],allowed=self.setup_allowed,now=self.now)
            self.combined=CombinedHost(self.control)
            self.lifecycle=ListenerLifecycle(self.combined,self.record["port"])
            self.owner.busy=self.owner.parquet_busy=True;self.reserved=True
            self.owner.buttons()
            self.lifecycle.start()
            self.attempted=True;self.status='v2 接続認証待ち / 実行権限は別途'
        except BaseException:
            self.blocked=True
            if self.lifecycle is not None and self.lifecycle.blocks_update():
                self.lifecycle.begin_drain()
            elif self.reserved:
                self.owner.busy=self.owner.parquet_busy=False;self.reserved=False
                self.owner.buttons()
            raise
        finally:lock.release()

    def authorize_execution(self,queue_record,*,approved=False,seconds=1800,storage_approved=False):
        """Explicit owner approval for one finite synthetic session.

        A trusted desktop caller supplies its already verified queue record.
        No remote approval, renewal, fallback or implicit recovery. This
        saves consent only; attach_existing is a separate operation.
        """
        require(approved is True and self.reserved and self.host is None
                and self.setup_allowed() and not self.cancel.is_set()
                and self.lifecycle is not None and self.lifecycle.blocks_update(),
                "UNAUTHORIZED:DESKTOP_EXECUTION")
        lock=self.owner.runner_execution_lock
        require(lock.acquire(blocking=False),"STALE:DESKTOP_BUSY")
        try:
            self.sample_auth()
            require(self.setup_allowed(),"UNAUTHORIZED:DESKTOP_EXECUTION")
            binding=self.control.read_binding()
            moment=self.now()
            require(type(moment) is int and moment>=1 and type(seconds) is int
                and 1<=seconds<=1800 and type(queue_record) is dict
                and queue_record.get("scope")=="PROPOSAL_ONLY"
                and queue_record.get("research_access")=="LOCKED"
                and queue_record.get("holdout")=="LOCKED","MALFORMED:EXECUTION_SCOPE")
            import runner_hlt_v2_evidence as evidence
            import runner_research_store as store
            require(type(storage_approved) is bool,"MALFORMED:STORAGE_CONSENT")
            names=(EXECUTION_CLAIM,EXECUTION_CONSENT,cycles.SESSION,cycles.REVOKED,journal.NAME,evidence.STORAGE)
            baseline=store.store_binding(self.base/"research_store.sqlite",require_capacity=True) if storage_approved else None
            require(not any(os.path.lexists(self.root/name) for name in names),
                "UNCERTAIN_COMMIT:EXECUTION_ALREADY_BOUND")
            session=dict(schema=1,scope=pairing.legacy.SCOPE,session_id=self.record["session_id"],
                issued=moment,expires=moment+seconds,max_cycles=2,max_revisions=1,
                queue_record=queue_record,independent_review="UNVERIFIED",
                research_access="LOCKED",holdout="LOCKED")
            # Check canonical size before creating any execution files.
            wire.decode(wire.canonical(session))
            io=RecordIO(self.root)
            # The standard fresh grant MUST NOT adopt pre-existing logical
            # records, including an interrupted continuation import. It
            # provisions 40 ticks, not the inherited remaining allowance.
            # Continuation activation requires a separate reviewed gate.
            require(not io.snapshot(),"UNCERTAIN_COMMIT:NONEMPTY_FRESH_BASELINE")
            _once(self.root/EXECUTION_CLAIM,dict(schema=2,contract_sha256=binding["contract_sha256"],
                session_sha256=_digest(session)))
            io.once(self.root/cycles.SESSION,session)
            journal.provision(self.root,self.record["pairing_id"],self.record["session_id"],40,
                profile=wire.PROFILE,contract_sha256=binding["contract_sha256"])
            require(self.setup_allowed() and self.control.read_binding()==binding,
                "UNAUTHORIZED:DESKTOP_EXECUTION")
            if baseline is not None:
                _once(self.root/evidence.STORAGE,evidence.storage_record(session,binding["contract_sha256"],baseline))
            _once(self.root/EXECUTION_CONSENT,execution_record(self.record,session,binding,self.token))
            require(io.read(self.root/cycles.SESSION)==session,"UNCERTAIN_COMMIT:SESSION")
            return session
        finally:lock.release()

    def attach_existing(self,*,approved=False):
        require(approved is True and self.reserved and self.host is None and self.setup_allowed()
                and self.lifecycle is not None and self.lifecycle.blocks_update(),
                "UNAUTHORIZED:DESKTOP_EXECUTION")
        lock=self.owner.runner_execution_lock
        require(lock.acquire(blocking=False),"STALE:DESKTOP_BUSY")
        try:
            self.io=RecordIO(self.root)
            self.binding=self.control.read_binding()
            self.session=self.io.read(self.root/cycles.SESSION)
            s=self.session
            require(s["session_id"]==self.record["session_id"]
                and s["scope"]==pairing.legacy.SCOPE and s["research_access"]=="LOCKED"
                and s["holdout"]=="LOCKED" and s["max_cycles"]==2 and s["max_revisions"]==1
                and type(s["issued"]) is int and type(s["expires"]) is int
                and 1<=s["expires"]-s["issued"]<=1800,
                "PROFILE_MISMATCH:DESKTOP_SESSION")
            require(self.execution_allowed(),"UNAUTHORIZED:DESKTOP_EXECUTION")
            host=Host(root=self.root,key=bytes.fromhex(self.record["key_hex"]),
                pairing=self.record["pairing_id"],session=s,runtime=self.runtime,now=self.now,
                pin=self.control.read_binding,authorized=self.execution_allowed,
                can_read=self.execution_allowed,snapshot=self.io.snapshot,transition=self.transition,
                mutation_lock=threading.Lock(),cancel=self.cancel,revoke=self.revoke,
                public_status=self.public_status,app_version=self.runtime["VERSION"],
                fixed_result_bound=self.runtime["pilot_expected"]())
            self.combined.attach(host,approved=True);self.host=host
            self.status='v2 研究通信待受 / 保存済み許可'
        finally:lock.release()

    def transition(self,response):
        return cycles.tick(self.root,self.session,self.runtime,now=self.now,
            authorized=lambda s:s==self.session and self.execution_allowed(),
            execution_lock=self.owner.runner_execution_lock,response=response,record_io=self.io)

    def public_status(self):
        path=self.root/"synthetic_cycle_terminal.local.json"
        if not self.io.exists(path):
            return dict(state="WAITING",reason=None,completed_cycles=None)
        saved=self.io.read(path)
        require(saved["scope"]==pairing.legacy.SCOPE and saved["state"] in ("COMPLETE","STOPPED")
            and type(saved["completed_cycles"]) is int and 0<=saved["completed_cycles"]<=2,
            "UNCERTAIN_COMMIT:TERMINAL")
        return {k:saved[k] for k in ("state","reason","completed_cycles")}

    def revoke(self):
        # Local owner stop must not depend on a currently authenticated peer.
        self.cancel.set()
        require(self.session is not None and self.io.read(self.root/cycles.SESSION)==self.session,
                "STALE:DESKTOP_SESSION")
        path=self.root/cycles.REVOKED
        value=dict(session_sha256=_digest(self.session))
        try:self.io.once(path,value)
        except FileExistsError:require(self.io.read(path)==value,"UNCERTAIN_COMMIT:REVOCATION")
        return self.host is None or not self.host._args["mutation_lock"].locked()

    def revoke_inactive(self,*,approved=False):
        """Owner-only permanent stop without a listener or fresh peer proof.

        Revocation reduces authority; a changed GitHub token must not prevent
        it. Verify protected identity and immutable setup binding, not a new
        token. Never provision or repair a partial setup.
        """
        require(approved is True and self.idle() and not self.blocks_update(),
                "UNAUTHORIZED:DESKTOP_STOP")
        lock=self.owner.runner_execution_lock
        require(lock.acquire(blocking=False),"STALE:DESKTOP_BUSY")
        try:
            require(self.idle() and not self.blocks_update(),"STALE:DESKTOP_BUSY")
            self.cancel.set();self.blocked=True
            root=_directory(self.root)
            record=pairing.load(root,crypto=self.crypto)
            require(record is not None,"STALE:DESKTOP_SETUP")
            saved=_read(root/SETUP_CONSENT)
            expected=setup_record(record,"revocation-check-only")
            expected["auth_sha256"]=saved.get("auth_sha256")
            require(wire._hex(expected["auth_sha256"],64) and saved==expected,
                    "PROFILE_MISMATCH:SETUP_CONSENT")
            value=dict(schema=2,pairing_id=record["pairing_id"],session_id=record["session_id"])
            # Latch setup stop first. Even if the session is damaged, no
            # subsequent startup may reactivate it.
            try:_once(root/SETUP_STOP,value)
            except FileExistsError:require(_read(root/SETUP_STOP)==value,"UNCERTAIN_COMMIT:SETUP_STOP")
            self.record=record
            if os.path.lexists(root/cycles.SESSION):
                self.io=RecordIO(root)
                self.session=self.io.read(root/cycles.SESSION)
                require(self.session.get("session_id")==record["session_id"]
                    and self.session.get("scope")==pairing.legacy.SCOPE,
                    "PROFILE_MISMATCH:DESKTOP_SESSION")
                self.revoke()
            self.status='v2 取消済み / 保存結果保持'
        finally:lock.release()

    def stop(self,*,approved=False):
        require(approved is True,"UNAUTHORIZED:DESKTOP_STOP")
        self.cancel.set()
        try:
            if self.session is None and os.path.lexists(self.root/cycles.SESSION):
                self.io=RecordIO(self.root)
                self.session=self.io.read(self.root/cycles.SESSION)
                require(self.record is not None and self.session['session_id']==self.record['session_id'],
                        'STALE:DESKTOP_SESSION')
            if self.session is not None:self.revoke()
            if self.record is not None:
                value=dict(schema=2,pairing_id=self.record['pairing_id'],session_id=self.record['session_id'])
                try:_once(self.root/SETUP_STOP,value)
                except FileExistsError:require(_read(self.root/SETUP_STOP)==value,'UNCERTAIN_COMMIT:SETUP_STOP')
            self.status='v2 取消済み / 保存結果保持'
        finally:self.shutdown()

    def shutdown(self):
        self.blocked=True;self.cancel.set()
        if self.lifecycle is not None:self.lifecycle.begin_drain()

    def blocks_update(self):
        return self.reserved or (self.lifecycle is not None and self.lifecycle.blocks_update())

    def capture_evidence(self):
        """Only after drain, or while inactive with common lock held."""
        if self.evidence_attempted or not os.path.lexists(self.root/EXECUTION_CONSENT):return
        lock=self.owner.runner_execution_lock
        if not lock.acquire(blocking=False):return
        try:
            import runner_hlt_v2_evidence as evidence
            if (os.path.lexists(self.root/evidence.STORAGE) and not self.storage_attempted
                    and not os.path.lexists(self.root/cycles.REVOKED) and self.session is not None
                    and self.now()<self.session["expires"]):
                return
            self.evidence_attempted=True
            self.evidence_state,report=evidence.capture(self.base,version=self.runtime["VERSION"],
                now=self.now(),crypto=self.crypto,trial_root=self.root)
            if self.evidence_state in ("SAVED","REPLAY"):
                self.storage_state=report["db_save"]
                self.status+=" / "+legacy.DesktopLink.storage_text(self.storage_state)+" / ローカル証拠保存済み"
        except Exception:
            self.evidence_state="NEEDS_REVIEW"
            self.status+=" / ローカル証拠保存要確認"
        finally:lock.release()

    def save_committed_terminal(self):
        """Run once after the receipt is committed; never run a kernel tick.

        A busy worker is not a failed attempt. After acquiring both locks,
        preserve an ambiguous outcome for review rather than retry in a loop.
        """
        if self.storage_attempted:return self.storage_state
        if self.host is None:return "PENDING"
        mutation=self.host._args["mutation_lock"]
        if not mutation.acquire(blocking=False):return "PENDING"
        lock=self.owner.runner_execution_lock
        if not lock.acquire(blocking=False):
            mutation.release();return "PENDING"
        try:
            import runner_hlt_v2_evidence as evidence
            baseline=evidence.storage_binding(self.root,self.session,self.binding["contract_sha256"])
            if baseline is None:
                self.storage_attempted=True;self.storage_state="NOT_BOUND";return self.storage_state
            terminal=self.io.read(self.root/"synthetic_cycle_terminal.local.json")
            if not evidence.counts(self.root,self.record["pairing_id"],self.record["session_id"],
                    self.binding["contract_sha256"],terminal)["terminal_match"]:
                return "PENDING"
            self.storage_attempted=True
            def allowed():
                return (self.execution_allowed() and self.control.read_binding()==self.binding
                    and not journal.stopped(self.root,self.record["pairing_id"],self.record["session_id"],
                        wire.PROFILE,contract_sha256=self.binding["contract_sha256"]))
            self.storage_state=evidence.persist_terminal(self.root,self.base/"research_store.sqlite",
                self.record["pairing_id"],self.session,self.binding["contract_sha256"],authorized=allowed)
        except Exception:
            self.storage_attempted=True;self.storage_state="NEEDS_REVIEW"
        finally:
            lock.release();mutation.release()
        return self.storage_state

    def poll(self):
        self.sample_auth()
        if self.lifecycle is None:
            # Restore only previously approved setup; never create authority.
            if self.auto_restore and not self.attempted and not self.blocked and self.idle() and self.auth_valid:
                self.attempted=True
                if os.path.lexists(self.root/SETUP_STOP) or os.path.lexists(self.root/cycles.REVOKED):
                    self.status='v2 取消済み / 保存結果保持';self.blocked=True
                    self.capture_evidence()
                    return
                try:self.start(approved=True)
                except Exception:
                    self.status='v2 設定要確認 / 自動再作成なし';self.blocked=True
            return
        if self.lifecycle.drained():
            if self.reserved:
                self.capture_evidence()
                self.owner.busy=self.owner.parquet_busy=False;self.reserved=False
                self.owner.buttons()
            return
        if not self.setup_allowed():
            self.status='v2 接続停止 / 設定・認証を確認'
            self.shutdown();return
        try:
            if self.host is None:
                # The connection proof is process-local. Missing proof is
                # normal until Hub reconnects. No new consent is inferred.
                try:self.control.read_binding()
                except (ValueError,OSError):return
                if not os.path.lexists(self.root/EXECUTION_CONSENT):
                    self.status='v2 接続認証済み / 実行同意待ち'
                    if any(os.path.lexists(self.root/n) for n in (EXECUTION_CLAIM,cycles.SESSION,journal.NAME)):
                        raise ValueError('UNCERTAIN_COMMIT:PARTIAL_EXECUTION')
                    return
                self.attach_existing(approved=True)
            if not self.execution_allowed():
                self.status='v2 実行権限終了 / 保存結果保持'
                self.shutdown();return
            counters=journal.status(self.root,self.record['pairing_id'],self.record['session_id'],
                wire.PROFILE,contract_sha256=self.binding['contract_sha256'])
            pending=counters['pending_claim']
            snap=self.public_status()
            state='処理中' if pending and self.host._args['mutation_lock'].locked() else (
                '記録要確認 / 自動再実行なし' if pending else (
                '終了済み / 保存結果保持' if snap['state'] in ('COMPLETE','STOPPED') else '研究通信待受'))
            self.status='v2 '+state+' / 状態変更枠 %d/%d'%(
                counters['next_seq']-(0 if pending else 1),counters['max_ticks'])
            if not pending and snap['state'] in ('COMPLETE','STOPPED'):
                self.status+=' / '+legacy.DesktopLink.storage_text(self.save_committed_terminal())
        except Exception:
            self.status='v2 記録要確認 / 自動再実行なし';self.shutdown()
