"""Trusted desktop binding for an already approved v2 fixed synthetic session.

No new grant, pairing, journal, consent, scheduler, or GUI auto-start here.
The desktop owns all writer exclusion and the existing execution lock.
Only the GUI thread samples token entry widgets; HTTP workers never use Tk.
"""
import os
import threading
from pathlib import Path

from runner_job_controller import _directory, _read
import runner_hlt_desktop as legacy
import runner_synthetic_cycles as cycles
import runner_hlt_v2_wire as wire
import runner_hlt_v2_pairing as pairing
import runner_hlt_v2_contract as contract
import runner_hlt_v2_journal as journal
import runner_hlt_v2_validators as validators
from runner_hlt_v2_records import RecordIO
from runner_hlt_v2_host import Host
from runner_hlt_v2_control import ControlHost, CombinedHost
from runner_hlt_lifecycle import ListenerLifecycle
from runner_private_results import _digest

SETUP_CONSENT="hlt_v2_setup_consent.local.json"
EXECUTION_CONSENT="hlt_v2_execution_consent.local.json"
FOLDER="hlt_v2"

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

class DesktopBinding:
    def __init__(self,owner,runtime,*,now,crypto=pairing._crypto):
        self.owner=owner;self.runtime=validators.bind_runtime(runtime)
        self.base=_directory(Path(owner.path).parent)
        self.root=_directory(self.base/FOLDER)
        self.now=now;self.crypto=crypto
        self.auth_valid=False;self.token=None;self.record=None
        self.cancel=threading.Event();self.lifecycle=None;self.reserved=False
        self.control=None;self.combined=None;self.host=None
        self.session=None;self.binding=None;self.blocked=False

    def idle(self):
        o=self.owner
        return not (o.busy or o.resident or o.parquet_busy or o.catalog_busy or
                    o.folder_dialog is not None or o.closing)

    def sample_auth(self):
        o=self.owner
        self.auth_valid=bool(o.saved_token) and o.token.get().strip()==o.saved_token

    def setup_allowed(self):
        try:
            return (self.auth_valid and not self.blocked and not self.owner.closing
                and self.owner.saved_token==self.token and self.record is not None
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
        require(approved is True and self.idle() and not self.reserved and self.lifecycle is None,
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
        except BaseException:
            self.blocked=True
            if self.lifecycle is not None and self.lifecycle.blocks_update():
                self.lifecycle.begin_drain()
            elif self.reserved:
                self.owner.busy=self.owner.parquet_busy=False;self.reserved=False
                self.owner.buttons()
            raise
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

    def stop(self,*,approved=False):
        require(approved is True,"UNAUTHORIZED:DESKTOP_STOP")
        self.cancel.set()
        try:
            if self.session is not None:self.revoke()
        finally:self.shutdown()

    def shutdown(self):
        self.blocked=True;self.cancel.set()
        if self.lifecycle is not None:self.lifecycle.begin_drain()

    def blocks_update(self):
        return self.reserved or (self.lifecycle is not None and self.lifecycle.blocks_update())

    def poll(self):
        self.sample_auth()
        if self.lifecycle is None:return
        if self.lifecycle.drained():
            if self.reserved:
                self.owner.busy=self.owner.parquet_busy=False;self.reserved=False
                self.owner.buttons()
            return
        if not self.setup_allowed():self.shutdown()
