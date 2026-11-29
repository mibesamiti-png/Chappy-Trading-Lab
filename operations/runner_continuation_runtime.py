"""Trusted Runner adapter for the existing finite continuation service.

This module never grants permission, opens a dialog, stores credentials,
starts a timer or creates a replacement state DB. The desktop host supplies
its existing runtime, saved authentication and exclusive execution lock.
The reviewed sources are bundled into the existing signed six-file release.
"""
import os

from runner_job_controller import _directory, _read
from runner_job_windows import GRANT, REVOKED, _record, tick
from runner_private_results import save_continuation_results

BASE = '/repos/mibesamiti-png/Chappy-Trading-Lab'
MAIL_POST = BASE + '/issues/47/comments'
MAIL_GET = MAIL_POST + '?per_page=100&page=1'
QUEUE_GET = BASE + '/contents/TASK_QUEUE.json?ref=main'
LEASE_GET = BASE + '/contents/coordination/lease.json?ref=coordination%2Flease'


def runner_tick(root, runtime, *, api, cancel, now, authorized, execution_lock):
    """Restore one saved finite grant and execute at most one service tick.

    authorized(grant) must check the host's current scoped consent and saved
    authentication; True is required before each network operation. The host's
    common execution_lock must exclude its other computation/update paths.
    Neither callback may be supplied by a remote command. Exceptions propagate
    to the host's existing latched error/stop handler, with no retry here.
    """
    with execution_lock:
        root = _directory(root)
        if (cancel.is_set() or not os.path.lexists(root / GRANT) or
                os.path.lexists(root / REVOKED)):
            return 'STOPPED', None
        grant = _read(root / GRANT)
        if type(grant) is not dict:
            raise ValueError('RUNTIME_GRANT')
        issued, expires = grant.get('issued'), grant.get('expires')
        if type(issued) is not int or type(expires) is not int:
            raise ValueError('RUNTIME_GRANT')
        expected = _record(grant.get('grant_id'), issued, expires - issued,
                           grant.get('windows'), grant.get('previous_sha256'))
        if grant != expected:
            raise ValueError('RUNTIME_GRANT')

        def live():
            moment = now()
            return (not cancel.is_set() and not os.path.lexists(root / REVOKED) and
                    type(moment) is int and issued <= moment < expires and
                    _read(root / GRANT) == grant and authorized(grant) is True)

        if not live():
            return 'STOPPED', None
        # Reject incompatible host wiring before any transport access.
        if runtime['MAIL_GET'] != MAIL_GET or runtime['MAIL_POST'] != MAIL_POST:
            raise ValueError('RUNTIME_MAILBOX')

        def transport(endpoint, method='GET', body=None):
            if not live():
                raise ValueError('RUNTIME_STOP')
            if method == 'GET' and endpoint in (MAIL_GET, QUEUE_GET, LEASE_GET) and body is None:
                return api(endpoint, method, body)
            if (method == 'POST' and endpoint == MAIL_POST and type(body) is dict and
                    set(body) == {'body'} and type(body['body']) is str and
                    body['body'].startswith(('CTL_REMOTE_SEQUENCE_READY_V2\n',
                                              'CTL_REMOTE_SEQUENCE_RESULT_V2\n'))):
                return api(endpoint, method, body)
            raise ValueError('RUNTIME_ENDPOINT')

        state,count = tick(root, grant, read=lambda: transport(MAIL_GET), api=transport,
                    cancel=cancel, now=now, allowed=lambda _: live(),
                    service=runtime['seq_service_tick'],
                    closed=runtime['seq_batch_closed'],
                    partition=runtime['seq_batch_partition'],
                    batch_path=runtime['seq_batch_path'], mail_get=MAIL_GET)
        if live():
            save_continuation_results(root,grant,runtime)
        return state,count
