"""HLT v1 trusted dispatcher candidate; no HTTP listener or pairing creation.

All callbacks and local paths come from the trusted host, not wire messages.
Host must provide durable freshness/replay guard and independent read/execute
consent, cancellation, and existing D5 adapter binding. Never acquire the
kernel execution lock here; the kernel owns it.
"""
from runner_hlt_wire import verify_request, sign_response, digest
import runner_hlt_journal as journal

SCOPE = 'LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY'


def dispatch(raw, *, root, key, pairing_id, session_id, now, accept_fresh,
             authorized, can_read, snapshot, transition, cancel, revoke,
             mutation_lock, app_version, after_receipt=None):
    req = verify_request(raw, key=key, pairing_id=pairing_id,
                         session_id=session_id, now=now())
    if accept_fresh(req) is not True:
        raise ValueError('HLT_REPLAY')
    op = req['op']

    def signed(body):
        return sign_response(req, body, key=key)

    def live():
        return not cancel.is_set() and authorized() is True

    def readable():
        return live() and can_read() is True

    if op == 'stop':
        # Never wait for the calculation lock before latching cancellation.
        cancel.set()
        try:
            done = revoke() is True
            return signed(dict(state='STOPPED' if done else 'STOP_PENDING',
                               reason='REVOKED' if done else 'REVOCATION_PENDING'))
        except Exception:
            return signed(dict(state='NEEDS_REVIEW', reason='REVOCATION_UNCERTAIN'))

    if op == 'status':
        # Host snapshot must be read-only and contain no private data.
        current = snapshot()
        counters = journal.status(root, pairing_id, session_id)
        pending = counters['pending_claim']
        active = live()
        state = 'NEEDS_REVIEW' if pending else current['state']
        reason = 'PENDING_CLAIM' if pending else current['reason']
        if not active and not pending:
            state, reason = 'STOPPED', 'AUTHORITY_INACTIVE'
        return signed(dict(state=state, app='Chappy-Trading-Lab', app_version=app_version,
                           capabilities=['status','tick','receipt','stop'], scope=SCOPE,
                           authorized=active, expires=current['expires'],
                           max_ticks=counters['max_ticks'], next_seq=counters['next_seq'],
                           completed_cycles=current['completed_cycles'],
                           last_receipt=counters['last_receipt'], reason=reason,
                           research_access='LOCKED', holdout='LOCKED'))

    if op == 'receipt':
        seq, sha = req['body']['seq'], req['body']['request_sha256']
        try:
            body = journal.receipt(root, pairing_id, session_id, seq, sha,
                                   can_read=readable)
        except Exception:
            body = dict(state='NEEDS_REVIEW', seq=seq, request_sha256=sha,
                        reason='RECEIPT_UNCERTAIN')
        if body['state'] == 'FOUND' and not readable():
            body = dict(state='METADATA_ONLY', seq=seq, request_sha256=sha)
        return signed(body)

    def blocked(state, reason, count=None):
        return signed(dict(state=state, reason=reason, completed_cycles=count))

    if not mutation_lock.acquire(blocking=False):
        return blocked('BLOCKED', 'MUTATION_BUSY')
    try:
        if not readable():
            return blocked('STOPPED', 'AUTHORITY_INACTIVE')
        try:
            journal.claim(root, req, now=now(), authorized=readable)
        except Exception:
            return blocked('NEEDS_REVIEW', 'CLAIM_REFUSED')
        try:
            if not readable():
                return blocked('NEEDS_REVIEW', 'AUTHORITY_LOST_AFTER_CLAIM')
            result = transition(req['body']['response'])
            if type(result) is not dict:
                raise ValueError('HLT_RESULT')
            if result.get('state') == 'STOPPED' and 'reason' not in result:
                result = dict(result, reason='STOP_REASON_UNAVAILABLE')
            if not readable():
                result = dict(state='STOPPED', reason='AUTHORITY_INACTIVE',
                              completed_cycles=result.get('completed_cycles'),
                              saved_results='PRESERVED')
            # Both the direct response and later receipt wrapper must fit
            # before persistence. No truncation of signed results.
            signed(result)
            receipt_req = dict(req, op='receipt', seq=None)
            sign_response(receipt_req, dict(state='FOUND', seq=req['seq'],
                          request_sha256=digest(req), result=result), key=key)
            journal.save_receipt(root, req, result)
            if after_receipt is not None:
                after_receipt(result)
            if not readable():
                return blocked('STOPPED', 'AUTHORITY_INACTIVE',
                               result.get('completed_cycles'))
            return signed(result)
        except Exception:
            return blocked('NEEDS_REVIEW', 'TRANSITION_UNCERTAIN')
    finally:
        mutation_lock.release()
