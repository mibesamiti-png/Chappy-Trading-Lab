"""Transport-neutral D5 host adapter; no grant creation, transport or AI SDK.

Only trusted desktop host code may bind root/runtime/clock/cancel/authority/lock.
The eventual IPC layer must authenticate its peer and validate data/AI permissions
before exposing any context. This candidate does not implement that IPC layer.
"""
import os

from runner_job_controller import _directory, _read
import runner_synthetic_cycles as cycles


def controller_tick(root, runtime, *, now, authorized, execution_lock, cancel,
                    response=None):
    """Restore the existing session; delegate one bounded transition.

    An absent session never creates a grant. The kernel owns the supplied
    common execution lock and validates the exact saved session again inside
    that lock. Exceptions must latch the desktop's existing stop handler.
    No callback or path is supplied by a controller message.
    """
    root = _directory(root)
    path = root / cycles.SESSION
    if not os.path.lexists(path):
        return dict(state='STOPPED', reason='SESSION_NOT_AUTHORIZED',
                    completed_cycles=None)
    session = _read(path)

    def allowed(value):
        return not cancel.is_set() and authorized(value) is True

    out = cycles.tick(root, session, runtime, now=now, authorized=allowed,
                      execution_lock=execution_lock, response=response)
    if out['state'] == 'NEED_DECISION':
        # Do not expose a pending context after authority was lost during tick.
        moment = now()
        if (cancel.is_set() or os.path.lexists(root / cycles.REVOKED) or
                type(moment) is not int or
                not session['issued'] <= moment < session['expires'] or
                _read(path) != session or not allowed(session)):
            return dict(state='STOPPED', reason='AUTHORITY_INACTIVE',
                        completed_cycles=out['completed_cycles'],
                        saved_results='PRESERVED')
    return out
