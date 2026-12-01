"""Trusted local HLT host binding candidate, synthetic scope only.

No pairing provisioning, GUI startup, new grant, external AI or science access.
Desktop owns lifecycle and supplies approved pairing, callbacks and common lock.
"""
import os
import threading

from runner_job_controller import _directory, _read
import runner_synthetic_cycles as cycles
from runner_local_cycle_adapter import controller_tick
import runner_hlt_journal as journal
from runner_hlt_rpc import dispatch, SCOPE
from runner_hlt_wire import digest
from runner_hlt_http import LoopbackServer


class LocalCycleHost:
    def __init__(self, root, runtime, *, key, pairing_id, session_id, now,
                 pairing_valid, execution_allowed, context_allowed,
                 execution_lock, cancel, app_version):
        self.root = _directory(root)
        self.runtime = runtime
        self.key = key
        self.pairing_id = pairing_id
        self.session_id = session_id
        self.now = now
        self.pairing_valid = pairing_valid
        self.execution_allowed = execution_allowed
        self.context_allowed = context_allowed
        self.execution_lock = execution_lock
        self.cancel = cancel
        self.app_version = app_version
        self.mutation_lock = threading.Lock()
        self.lab_storage = None
        self.lab_storage_state = 'NOT_BOUND'
        if type(key) is not bytes or len(key) != 32 or pairing_valid() is not True:
            raise ValueError('HLT_PAIRING')
        self.session = _read(self.root / cycles.SESSION)
        if (self.session.get('session_id') != session_id or
                self.session.get('scope') != SCOPE or
                self.session.get('research_access') != 'LOCKED' or
                self.session.get('holdout') != 'LOCKED'):
            raise ValueError('HLT_SESSION_BINDING')
        journal.status(self.root, pairing_id, session_id)

    def _same_session(self):
        return _read(self.root / cycles.SESSION) == self.session

    def _authorized(self):
        now = self.now()
        return (self.pairing_valid() is True and self._same_session() and
                not self.cancel.is_set() and
                not os.path.lexists(self.root / cycles.REVOKED) and
                type(now) is int and self.session['issued'] <= now < self.session['expires'] and
                self.execution_allowed(self.session) is True)

    def _readable(self):
        return self._authorized() and self.context_allowed(self.session) is True

    def _snapshot(self):
        # Only fixed saved metadata; no kernel tick or private result traversal.
        if not self._same_session():
            raise ValueError('HLT_SESSION_CHANGED')
        terminal = self.root / 'synthetic_cycle_terminal.local.json'
        state, reason, completed = 'WAITING', None, None
        if os.path.lexists(terminal):
            saved = _read(terminal)
            completed = saved.get('completed_cycles')
            if (type(completed) is not int or not 0 <= completed <= 2 or
                    saved.get('scope') != SCOPE or
                    saved.get('state') not in ('COMPLETE', 'STOPPED')):
                raise ValueError('HLT_TERMINAL_CHANGED')
            state, reason = saved['state'], saved['reason']
        return dict(state=state, reason=reason, completed_cycles=completed,
                    expires=self.session['expires'])

    def _transition(self, response):
        return controller_tick(self.root, self.runtime, now=self.now,
            authorized=lambda s: s == self.session and self._readable(),
            execution_lock=self.execution_lock, cancel=self.cancel, response=response)

    def _persist_lab_terminal_locked(self, store_path, *, storage_allowed, expected_binding=None):
        import runner_research_store as store
        def allowed():
            return storage_allowed() is True and self._readable()
        with self.execution_lock:
            if not allowed():
                raise ValueError('LAB_TERMINAL_AUTHORITY_OR_BUSY')
            counters=journal.status(self.root,self.pairing_id,self.session_id)
            last=counters['last_receipt']
            if counters['pending_claim'] or last is None:
                raise ValueError('LAB_TERMINAL_RECEIPT')
            found=journal.receipt(self.root,self.pairing_id,self.session_id,
                last['seq'],last['request_sha256'],can_read=allowed)
            terminal=_read(self.root/'synthetic_cycle_terminal.local.json')
            if found['state']!='FOUND' or digest(found['result'])!=digest(terminal):
                raise ValueError('LAB_TERMINAL_RECEIPT')
            return store.save_terminal(store_path,self.session_id,terminal,
                authorized=allowed,expected_binding=expected_binding)

    def persist_lab_terminal(self, store_path, *, storage_allowed):
        if storage_allowed() is not True or not self._readable() or not self.mutation_lock.acquire(blocking=False):
            raise ValueError('LAB_TERMINAL_AUTHORITY_OR_BUSY')
        try:
            return self._persist_lab_terminal_locked(store_path,storage_allowed=storage_allowed)
        finally:
            self.mutation_lock.release()

    def bind_lab_storage(self, path, *, storage_allowed, expected_binding):
        # Trusted desktop only; no path, callback or permission on the wire.
        self.lab_storage=(path,storage_allowed,expected_binding)
        self.lab_storage_state='PENDING'

    def inspect_saved_lab_terminal(self):
        """Local display only, even after expiry/revoke. No live authority grant."""
        if self.lab_storage is None:
            return "NOT_BOUND"
        self.lab_storage_state="UNKNOWN"
        try:
            import runner_research_store as store
            path,_,binding=self.lab_storage
            if self.pairing_valid() is not True or not self._same_session():
                return self.lab_storage_state
            terminal=_read(self.root/'synthetic_cycle_terminal.local.json')
            if not journal.local_terminal_matches(self.root,self.pairing_id,self.session_id,digest(terminal)):
                return self.lab_storage_state
            self.lab_storage_state=store.saved_terminal_status(path,self.session_id,terminal,expected_binding=binding)
        except Exception:
            pass
        return self.lab_storage_state

    def recover_lab_terminal(self):
        """Restore only a committed receipt under the same still-live consent.

        No kernel tick, new claim, computation, or new session. An incomplete
        HLT claim or SQLite sidecar remains review-only. Exact DB replay is safe.
        """
        if self.lab_storage is None:
            return 'NOT_BOUND'
        path,allowed,binding=self.lab_storage
        if not self._readable() or allowed() is not True:
            self.lab_storage_state='NEEDS_REVIEW'
            return self.lab_storage_state
        if not self.mutation_lock.acquire(blocking=False):
            return 'BUSY'
        try:
            self._persist_lab_terminal_locked(path,storage_allowed=allowed,expected_binding=binding)
            self.lab_storage_state='SAVED'
        except Exception:
            self.lab_storage_state='NEEDS_REVIEW'
        finally:
            self.mutation_lock.release()
        return self.lab_storage_state

    def _after_receipt(self, result):
        if self.lab_storage is None or result.get('scope')!=SCOPE or result.get('state') not in ('COMPLETE','STOPPED'):
            return
        path,allowed,binding=self.lab_storage
        try:
            self._persist_lab_terminal_locked(path,storage_allowed=allowed,expected_binding=binding)
            self.lab_storage_state='SAVED'
        except Exception:
            # Existing receipt is already durable; do not repeat computation.
            self.lab_storage_state='NEEDS_REVIEW'

    def _revoke(self):
        # Dispatcher latches cancel first. Do not claim a running worker has drained.
        if not self._same_session():
            raise ValueError('HLT_SESSION_CHANGED')
        cycles.revoke(self.root)
        saved = _read(self.root / cycles.REVOKED)
        if saved != {'session_sha256': digest(self.session)}:
            raise ValueError('HLT_REVOCATION_CHANGED')
        return not self.mutation_lock.locked()

    def rpc(self, raw):
        if self.pairing_valid() is not True:
            raise ValueError('HLT_PAIRING')
        return dispatch(raw, root=self.root, key=self.key, pairing_id=self.pairing_id,
            session_id=self.session_id, now=self.now,
            accept_fresh=lambda req: self.pairing_valid() is True and
                journal.accept_fresh(self.root, req, now=self.now()),
            authorized=self._authorized, can_read=self._readable,
            snapshot=self._snapshot, transition=self._transition, cancel=self.cancel,
            revoke=self._revoke, mutation_lock=self.mutation_lock,
            app_version=self.app_version, after_receipt=self._after_receipt)

    def listener(self, port):
        # Trusted caller starts/drains this server; no autonomous startup.
        if self.pairing_valid() is not True:
            raise ValueError('HLT_PAIRING')
        return LoopbackServer(port, self.rpc)
