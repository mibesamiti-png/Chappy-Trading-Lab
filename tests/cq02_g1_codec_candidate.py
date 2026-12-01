"""G1 isolated codec candidate. Not imported by the released runner.

The reviewed G0 candidate is pinned here for synthetic verification only.
No network, journal mutation, negotiation, grant, or automatic v1 fallback.
Activation requires separate joint acceptance.
"""
import hashlib
import hmac
import json
import re
import runner_hlt_wire as legacy

PROFILE = "3867576122e5775d84b4084f80399326696ca36e25f59a8250ca1111d285a22a"
LIMIT = 65536
PAYLOAD_LIMIT = 32768
REQUEST_FIELDS = legacy.FIELDS | {"profile_sha256"}
RESPONSE_FIELDS = (REQUEST_FIELDS - {"issued"}) | {"request_sha256"}


def _validate(value, depth=0):
    if type(value) in (dict, list):
        depth += 1
        if depth > 32:
            raise ValueError("MALFORMED:DEPTH")
        if type(value) is dict:
            for key, item in value.items():
                if type(key) is not str:
                    raise ValueError("MALFORMED:KEY")
                key.encode("utf-8", "strict")
                _validate(item, depth)
        else:
            for item in value:
                _validate(item, depth)
    elif type(value) is str:
        value.encode("utf-8", "strict")
    elif type(value) is int:
        if not -(2**63) <= value < 2**63:
            raise ValueError("MALFORMED:INT64")
    elif value is not None and type(value) is not bool:
        raise ValueError("MALFORMED:TYPE")


def canonical(value):
    _validate(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def decode(raw):
    if type(raw) is not bytes or not 0 < len(raw) <= LIMIT:
        raise ValueError("CAPACITY:FRAME")
    text = raw.decode("utf-8", "strict")
    depth = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == chr(92):
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > 32:
                raise ValueError("MALFORMED:DEPTH")
        elif char in "]}":
            depth -= 1
            if depth < 0:
                raise ValueError("MALFORMED:DEPTH")
    obj = json.loads(text, object_pairs_hook=legacy._object,
                     parse_constant=legacy._invalid_constant)
    if type(obj) is not dict or canonical(obj) != raw:
        raise ValueError("MALFORMED:CANONICAL")
    return obj


def _hex(value, length):
    return type(value) is str and re.fullmatch("[0-9a-f]{%d}" % length, value) is not None


def _domain(name, value):
    return ("CQ01-HLT-V2-" + name).encode("ascii") + bytes([0]) + canonical(value)


def request_digest(unsigned):
    return hashlib.sha256(_domain("REQUEST-ID", unsigned)).hexdigest()


def journal_result_digest(value):
    return hashlib.sha256(_domain("JOURNAL-RESULT", value)).hexdigest()


def _mac(key, role, value):
    if type(key) is not bytes or len(key) != 32:
        raise ValueError("UNAUTHENTICATED:KEY")
    return hmac.new(key, _domain(role.upper(), value), hashlib.sha256).hexdigest()


def _verify(raw, role, key, pairing_id, session_id):
    obj = decode(raw)
    fields = REQUEST_FIELDS if role == "request" else RESPONSE_FIELDS
    if set(obj) != fields or not _hex(obj.get("mac"), 64):
        raise ValueError("MALFORMED:ENVELOPE")
    unsigned = dict(obj)
    mac = unsigned.pop("mac")
    if not hmac.compare_digest(mac, _mac(key, role, unsigned)):
        raise ValueError("UNAUTHENTICATED:MAC")
    if type(unsigned["v"]) is not int or unsigned["v"] != 2 or unsigned["kind"] != role:
        raise ValueError("MALFORMED:VERSION_ROLE")
    if unsigned["profile_sha256"] != PROFILE:
        raise ValueError("PROFILE_MISMATCH")
    if (not _hex(pairing_id, 32) or not _hex(session_id, 32)
            or unsigned["pairing_id"] != pairing_id or unsigned["session_id"] != session_id
            or not _hex(unsigned["request_id"], 32)
            or type(unsigned["op"]) is not str or unsigned["op"] not in legacy.OPS
            or type(unsigned["body"]) is not dict):
        raise ValueError("MALFORMED:BINDING")
    return unsigned


def verify_request(raw, *, key, pairing_id, session_id, now):
    unsigned = _verify(raw, "request", key, pairing_id, session_id)
    if (type(now) is not int or type(unsigned["issued"]) is not int
            or not 0 < unsigned["issued"] < 2**63
            or abs(now - unsigned["issued"]) > 60):
        raise ValueError("STALE:ISSUED")
    # Reuse existing typed HLT v1 operation and stage envelope validation.
    legacy._body(unsigned["op"], unsigned["seq"], unsigned["body"])
    if unsigned["op"] == "tick":
        decision = unsigned["body"]["response"]
        if decision is not None and len(canonical(decision["payload"])) > PAYLOAD_LIMIT:
            raise ValueError("CAPACITY:PAYLOAD")
    return unsigned


def sign(unsigned, role, *, key):
    if role not in ("request", "response") or "mac" in unsigned:
        raise ValueError("MALFORMED:SIGN_ROLE")
    raw = canonical(dict(unsigned, mac=_mac(key, role, unsigned)))
    if len(raw) > LIMIT:
        raise ValueError("CAPACITY:FRAME")
    return raw


def verify_response(raw, request, *, key, pairing_id, session_id):
    response = _verify(raw, "response", key, pairing_id, session_id)
    if (response["request_id"] != request["request_id"]
            or response["request_sha256"] != request_digest(request)
            or response["op"] != request["op"]
            or type(response["seq"]) is not type(request["seq"])
            or response["seq"] != request["seq"]):
        raise ValueError("MALFORMED:RESPONSE_BINDING")
    # Response-body semantics and pin/grant checks belong to G2/G4.
    return response
