"""G2 isolated pure projection for the frozen fixed artificial HLT scope.

No filesystem or SQLite access, no live grant, no scientific computation.
Reuses the existing extracted transition/validation code with virtual records.
A fixed typed result is a bounded fixture contract, not a general forecast.
The eventual host must verify authority and snapshot identity under its
mutation synchronization before durable claim and single real transition.
"""
import hashlib
import threading
import types

import cq02_g1_codec_candidate as codec
import runner_synthetic_cycles as cycles

FILES = frozenset(
    [cycles.SESSION, cycles.REVOKED, "synthetic_cycle_terminal.local.json",
     "synthetic_cycle_fixture.local.json", "synthetic_cycle_fixture_claim.local.json"]
    + [f"synthetic_cycle_{n:02d}/{stage}.local.json"
       for n in (1, 2) for stage in ("plan","critique","revision","reassess","analysis")]
)


def snapshot_digest(records):
    if type(records) is not dict or not set(records) <= FILES:
        raise ValueError("MALFORMED:SNAPSHOT")
    for name, raw in records.items():
        if type(raw) is not bytes:
            raise ValueError("MALFORMED:RECORD")
        codec.decode(raw)
    return hashlib.sha256(codec.canonical(
        {name: hashlib.sha256(raw).hexdigest() for name,raw in records.items()}
    )).hexdigest()


def _envelope(req, body):
    return dict(v=2, kind="response", pairing_id=req["pairing_id"],
        session_id=req["session_id"], profile_sha256=codec.PROFILE,
        request_id=req["request_id"], request_sha256=codec.request_digest(req),
        op=req["op"], seq=req["seq"], body=body)


def _capacity(req, result, key):
    direct = codec.sign(_envelope(req,result),"response",key=key)
    # The authenticated receipt request has a separate ID; its hex length
    # is fixed. The embedded digest is the mutation request's exact digest.
    receipt_req = dict(req,op="receipt",seq=None,body={
        "seq":req["seq"],"request_sha256":codec.request_digest(req)})
    body=dict(state="FOUND",seq=req["seq"],
              request_sha256=codec.request_digest(req),result=result)
    receipt=codec.sign(_envelope(receipt_req,body),"response",key=key)
    if len(codec.canonical(result))>codec.LIMIT:
        raise ValueError("CAPACITY:JOURNAL_RESULT")
    return max(len(direct),len(receipt))


def project(records, session, runtime, request, *, now, authorized, key,
            fixed_result_bound=None):
    """Pure candidate plan: return bytes/effects, never execute them.

    runtime must be the isolated trusted extracted fixture validators, not
    arbitrary callbacks. The only result schema supported is the fixed
    existing pilot result, independently checked by the real kernel.
    """
    base = snapshot_digest(records)
    if authorized is not True or type(now) is not int:
        raise ValueError("UNAUTHORIZED")
    if request["profile_sha256"] != codec.PROFILE or request["op"]!="tick":
        raise ValueError("PROFILE_MISMATCH")
    if codec.decode(records[cycles.SESSION])!=session:
        raise ValueError("STALE:SESSION")
    if not session["issued"]<=now<session["expires"] or cycles.REVOKED in records:
        raise ValueError("UNAUTHORIZED")
    if codec.verify_request(codec.sign(request,"request",key=key),key=key,
            pairing_id=request["pairing_id"],session_id=session["session_id"],now=now)!=request:
        raise ValueError("MALFORMED:REQUEST")

    state=dict(records)
    effects=[]
    compute_intents=[]
    class VPath:
        def __init__(self,name=""): self.name=name
        def __truediv__(self,part):
            return VPath((self.name+"/" if self.name else "")+part)
        def exists(self): return self.name in state
        def mkdir(self,exist_ok=False):
            if self.name not in ("synthetic_cycle_01","synthetic_cycle_02"):
                raise ValueError("MALFORMED:PATH")
    def read(path):
        return codec.decode(state[path.name])
    def once(path,value):
        if path.name not in FILES:
            raise ValueError("MALFORMED:PATH")
        if path.name in state:
            raise FileExistsError(path.name)
        raw=codec.canonical(value)
        if len(raw)>codec.LIMIT:raise ValueError("CAPACITY:RECORD")
        state[path.name]=raw
        effects.append((path.name,raw))
    def bounded_compute():
        if fixed_result_bound is None:
            raise ValueError("UNSUPPORTED_CAPABILITY:RESULT_BOUND")
        # Exact fixed result is the only supported bound in this profile.
        expected=runtime["pilot_expected"]()
        if codec.canonical(fixed_result_bound)!=codec.canonical(expected):
            raise ValueError("UNSUPPORTED_CAPABILITY:RESULT_BOUND")
        compute_intents.append("FIXED_COMPUTATION")
        return codec.decode(codec.canonical(expected))
    class Json:
        def dumps(self,obj,**kwargs):
            import json
            kwargs.setdefault("ensure_ascii",False)
            return json.dumps(obj,**kwargs)
    scope=dict(vars(cycles),_directory=lambda p:p,_read=read,_once=once,
        os=types.SimpleNamespace(path=types.SimpleNamespace(lexists=lambda p:p.exists())),
        json=Json())
    tick=types.FunctionType(cycles.tick.__code__,scope,cycles.tick.__name__,
                            cycles.tick.__defaults__)
    tick.__kwdefaults__=cycles.tick.__kwdefaults__
    rt=dict(runtime,pilot_compare=bounded_compute)
    def run(answer):
        return tick(VPath(),session,rt,now=lambda:now,authorized=lambda _:authorized,
                    execution_lock=threading.Lock(),response=answer)
    result=run(request["body"]["response"])
    if result["state"]=="STOPPED" and "reason" not in result:
        result=dict(result,reason="STOP_REASON_UNAVAILABLE")
    maximum=_capacity(request,result,key)
    planned=tuple(effects)
    intents=tuple(compute_intents)
    # Lookahead is pure; only the first transition's effects are returned.
    # Use a worst-case two-digit mutation sequence for the next tick wrapper.
    later=result
    next_req=dict(request,seq=40,request_id="f"*32,body={"response":None})
    for _ in range(3):
        if later["state"]!="SAVED":break
        later=run(None)
        maximum=max(maximum,_capacity(next_req,later,key))
    else:
        if later["state"]=="SAVED":raise ValueError("UNSUPPORTED_CAPABILITY:LOOKAHEAD")
    return dict(snapshot_sha256=base,request_sha256=codec.request_digest(request),
                result=result,writes=planned,compute_intents=intents,
                max_envelope=maximum,next_state=later["state"])


def revalidate(plan, records, request, *, authorized):
    if authorized is not True:
        raise ValueError("UNAUTHORIZED")
    if (snapshot_digest(records)!=plan["snapshot_sha256"]
            or codec.request_digest(request)!=plan["request_sha256"]):
        raise ValueError("STALE:PLAN")
    return True
