"""Finite, controller-neutral planning over an existing validated V2 session.
No network, execution, credentials, private data or authority grants.
"""
import json
import re


OPS = ('adjacent-pair-missingness-v1', 'session-boundary-v1',
       'horizon-completeness-v1', 'descriptive-pattern-v1')


def _int(value, low, high):
    return type(value) is int and low <= value <= high


def build_plan(record, steps, issued, seconds, *, parse, digest):
    if (type(record) is not dict or not _int(record.get('schema'), 2, 2) or
            record.get('operation') != 'SEQUENTIAL_SYNTHETIC' or
            record.get('scope') != 'SYNTHETIC_ONLY' or
            record.get('market_access') != 'LOCKED' or record.get('holdout') != 'LOCKED' or
            type(record.get('session_id')) is not str or not re.fullmatch(r'[0-9a-f]{32}', record['session_id']) or
            type(record.get('queue_sha256')) is not str or not re.fullmatch(r'[0-9a-f]{64}', record['queue_sha256']) or
            type(record.get('operations')) is not list or tuple(record['operations']) not in (OPS[:3], OPS) or
            not _int(record.get('max_commands'), 4, 4)):
        raise ValueError('PLAN_SESSION')
    if not _int(issued, 1, 2**53-1) or not _int(seconds, 1, 600):
        raise ValueError('PLAN_BUDGET')
    if type(steps) is not list or not 1 <= len(steps) <= 4:
        raise ValueError('PLAN_LENGTH')
    clean = []
    for n, step in enumerate(steps, 1):
        if type(step) is not dict or set(step) != {'operation', 'parameters'}:
            raise ValueError('PLAN_STEP')
        cmd = dict(schema=2, session_id=record['session_id'], queue_sha256=record['queue_sha256'],
                   sequence=n, previous_result_sha256=None if n == 1 else '0'*64, **step)
        parsed = parse(json.dumps(cmd, allow_nan=False), record, n, cmd['previous_result_sha256'])
        clean.append({k: parsed[k] for k in ('operation', 'parameters')})
    if len({digest(step) for step in clean}) != len(clean):
        raise ValueError('PLAN_DUPLICATE_STEP')
    plan = dict(schema=1, scope='SYNTHETIC_ONLY', session_id=record['session_id'],
                queue_sha256=record['queue_sha256'], issued=issued, expires=issued+seconds,
                steps=clean, ready_sha256=digest(record))
    return dict(plan, plan_sha256=digest(plan))


def next_action(plan, record, comments, now, *, parse, scan, digest):
    if type(plan) is not dict or not _int(plan.get('issued'), 1, 2**53-1) or not _int(plan.get('expires'), 2, 2**53+600):
        raise ValueError('PLAN_FORMAT')
    expected = build_plan(record, plan.get('steps'), plan['issued'], plan['expires']-plan['issued'], parse=parse, digest=digest)
    if digest(plan) != digest(expected):
        raise ValueError('PLAN_CHANGED')
    if not _int(now, plan['issued'], plan['expires']-1):
        return {'state': 'STOPPED', 'reason': 'PLAN_EXPIRED_OR_CLOCK', 'command': None}
    ready, commands, replies = scan(comments, record)
    if ready is None:
        return {'state': 'WAIT_READY', 'command': None}
    if len(commands) > len(plan['steps']) or len(replies) > len(commands) or len(commands)-len(replies) > 1:
        raise ValueError('PLAN_HISTORY')
    for index, (_, command) in enumerate(commands):
        if {k: command[k] for k in ('operation', 'parameters')} != plan['steps'][index]:
            raise ValueError('PLAN_HISTORY_CHANGED')
    if len(commands) != len(replies):
        return {'state': 'WAIT_RESULT', 'command': None}
    if len(replies) == len(plan['steps']):
        return {'state': 'COMPLETE', 'command': None}
    previous = digest(replies[-1][1]) if replies else None
    cmd = dict(schema=2, session_id=record['session_id'], queue_sha256=record['queue_sha256'],
               sequence=len(replies)+1, previous_result_sha256=previous, **plan['steps'][len(replies)])
    cmd = parse(json.dumps(cmd, allow_nan=False), record, len(replies)+1, previous)
    return {'state': 'PROPOSE_COMMAND', 'command': cmd}
