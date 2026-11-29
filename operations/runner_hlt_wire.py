"""Lab-side HLT v1 candidate codec, aligned with Hub contract 017185de.

No listener, key provisioning, grant creation, journal, dispatch or AI access.
The trusted host must enforce replay/sequence, permission and persistence before
dispatch and independently check permission before sending any result context.
"""
import hashlib
import hmac
import json
import re

LIMIT = 65536
OPS = frozenset(('status', 'tick', 'receipt', 'stop'))
STAGES = frozenset(('PLAN', 'CRITIQUE', 'REVISION', 'REASSESS', 'ANALYSIS'))
FIELDS = frozenset(('v', 'kind', 'pairing_id', 'session_id', 'request_id',
                    'issued', 'op', 'seq', 'body', 'mac'))


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,
                      separators=(',', ':')).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _hex(value, length):
    return type(value) is str and re.fullmatch('[0-9a-f]{%d}' % length, value) is not None


def _positive(value):
    return type(value) is int and value > 0


def _object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('HLT_DUPLICATE_KEY')
        obj[key] = value
    return obj


def _invalid_constant(_):
    raise ValueError('HLT_NONFINITE')


def decode(raw):
    if type(raw) is not bytes or not 0 < len(raw) <= LIMIT:
        raise ValueError('HLT_SIZE')
    obj = json.loads(raw.decode('utf-8'), object_pairs_hook=_object,
                     parse_constant=_invalid_constant)
    if type(obj) is not dict:
        raise ValueError('HLT_OBJECT')
    # Reject finite-looking numeric spellings that overflow to infinity.
    if len(canonical(obj)) > LIMIT:
        raise ValueError('HLT_SIZE')
    return obj


def _mac(key, obj):
    if type(key) is not bytes or len(key) != 32:
        raise ValueError('HLT_KEY')
    return hmac.new(key, canonical(obj), hashlib.sha256).hexdigest()


def _body(op, seq, body):
    if type(body) is not dict:
        raise ValueError('HLT_BODY')
    if op == 'tick':
        if not _positive(seq) or seq > 40 or set(body) != {'response'}:
            raise ValueError('HLT_TICK')
        value = body['response']
        if value is not None and (type(value) is not dict or
                set(value) != {'cycle', 'stage', 'request_sha256', 'payload'} or
                type(value['cycle']) is not int or value['cycle'] not in (1, 2) or
                type(value['stage']) is not str or value['stage'] not in STAGES or
                not _hex(value['request_sha256'], 64) or type(value['payload']) is not dict):
            raise ValueError('HLT_DECISION')
    elif seq is not None:
        raise ValueError('HLT_READ_SEQ')
    elif op == 'receipt':
        if (set(body) != {'seq', 'request_sha256'} or
                not _positive(body['seq']) or body['seq'] > 40 or
                not _hex(body['request_sha256'], 64)):
            raise ValueError('HLT_RECEIPT')
    elif body:
        raise ValueError('HLT_BODY')


def verify_request(raw, *, key, pairing_id, session_id, now):
    """Return the verified unsigned request. Does not establish execution consent."""
    obj = decode(raw)
    if set(obj) != FIELDS or not _hex(obj.get('mac'), 64):
        raise ValueError('HLT_ENVELOPE')
    unsigned = dict(obj)
    mac = unsigned.pop('mac')
    if not hmac.compare_digest(mac, _mac(key, unsigned)):
        raise ValueError('HLT_AUTH')
    if (type(unsigned['v']) is not int or unsigned['v'] != 1 or
            unsigned['kind'] != 'request' or
            not _hex(pairing_id, 32) or not _hex(session_id, 32) or
            unsigned['pairing_id'] != pairing_id or unsigned['session_id'] != session_id or
            not _hex(unsigned['request_id'], 32) or
            type(now) is not int or not _positive(unsigned['issued']) or unsigned['issued'] > 2**63-1 or
            abs(now - unsigned['issued']) > 60 or
            type(unsigned['op']) is not str or unsigned['op'] not in OPS):
        raise ValueError('HLT_BINDING')
    _body(unsigned['op'], unsigned['seq'], unsigned['body'])
    return unsigned


def sign_response(request, body, *, key):
    """Trusted host only: bind an already authorized response to verified request."""
    if type(body) is not dict:
        raise ValueError('HLT_BODY')
    obj = dict(v=1, kind='response', pairing_id=request['pairing_id'],
               session_id=request['session_id'], request_id=request['request_id'],
               request_sha256=digest(request), op=request['op'], seq=request['seq'],
               body=body)
    obj['mac'] = _mac(key, obj)
    raw = canonical(obj)
    if len(raw) > LIMIT:
        raise ValueError('HLT_SIZE')
    return raw
