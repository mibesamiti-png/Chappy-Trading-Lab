"""Independent Lab control endpoint for the reviewed Hub control proposal.

Setup consent and execution consent are independent. This module never
creates a research session, mutation ledger or execution grant. One durable
initial intent; ambiguous setup remains review-only. Reconnect challenges
are process-local, single-use and expire after 60 seconds.
"""
import hmac
import os
import secrets
import threading

from runner_job_controller import _directory
from runner_hlt_journal import _connection_path
import runner_hlt_v2_contract as contract
import runner_hlt_v2_wire as wire
from runner_hlt_v2_host import Handler, LoopbackServer

PATH="/hlt/v2/control"
LIMIT=8192
NAME="hlt_v2_control.local.sqlite3"
MAX_REQUESTS=256  # Proposed bounded control metadata, not an AI text limit.
OPS={
    "OFFER":({"hub"},{"lab","lab_confirmation"}),
    "CONFIRM":({"hub","lab","hub_confirmation","lab_confirmation"},{"contract_sha256"}),
    "RECONNECT":({"challenge"},{"proof","challenge"}),
    "PROVE":({"proof"},{"contract_sha256"})
}

def _require(ok,reason):
    if not ok:raise ValueError(reason)

def _db(root,write=False):
    return _connection_path(_directory(root)/NAME,write=write)

def provision(root,pairing,session,*,approved=False):
    _require(approved is True,"UNAUTHORIZED:CONTROL_SETUP")
    _require(wire._hex(pairing,32) and wire._hex(session,32),"MALFORMED:CONTROL_ID")
    path=_directory(root)/NAME
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    os.close(fd)
    with _db(root,True) as db:
        db.execute("CREATE TABLE identity(pairing TEXT,session TEXT,profile TEXT,clock INTEGER,state TEXT,offer_sha TEXT,contract_sha TEXT)")
        db.execute("INSERT INTO identity VALUES (?,?,?,0,'NEW',NULL,NULL)",(pairing,session,wire.PROFILE))
        db.execute("CREATE TABLE seen(request_id TEXT PRIMARY KEY,issued INTEGER NOT NULL)")

def _inspect(db,pairing,session):
    rows=db.execute("SELECT pairing,session,profile,clock,state,offer_sha,contract_sha FROM identity").fetchall()
    _require(len(rows)==1 and rows[0][:3]==(pairing,session,wire.PROFILE),"PROFILE_MISMATCH:CONTROL_DB")
    clock,state,offer_sha,sha=rows[0][3:]
    _require(type(clock) is int and clock>=0 and (
        (state=="NEW" and offer_sha is None and sha is None) or
        (state=="PENDING" and wire._hex(offer_sha,64) and sha is None) or
        (state=="CONFIRMED" and wire._hex(offer_sha,64) and wire._hex(sha,64))),
        "UNCERTAIN_COMMIT:CONTROL_DB")
    return clock,state,offer_sha,sha

def _shape(value,pairing,session,kind):
    fields={"schema","protocol","kind","pairing_id","session_id","request_id","op","body"}
    fields.add("issued" if kind=="request" else "request_sha256")
    _require(type(value) is dict and set(value)==fields and type(value["schema"]) is int
        and value["schema"]==1 and value["protocol"]==contract.PROTOCOL and value["kind"]==kind
        and value["pairing_id"]==pairing and value["session_id"]==session
        and wire._hex(value["request_id"],32) and type(value["op"]) is str
        and value["op"] in OPS and type(value["body"]) is dict
        and set(value["body"])==OPS[value["op"]][0 if kind=="request" else 1],
        "MALFORMED:CONTROL_ENVELOPE")
    if kind=="request":
        _require(type(value["issued"]) is int and 1<=value["issued"]<2**63,"STALE:CONTROL_TIME")
    else:
        _require(wire._hex(value["request_sha256"],64),"MALFORMED:CONTROL_BINDING")

def verify_request(raw,key,pairing,session,now):
    _require(type(raw) is bytes and 0<len(raw)<=LIMIT,"CAPACITY:CONTROL")
    value=wire.decode(raw)
    mac=value.pop("mac",None)
    _require(wire._hex(mac,64) and hmac.compare_digest(mac,contract.tag(key,contract.PROTOCOL,value)),
             "UNAUTHENTICATED:CONTROL")
    _shape(value,pairing,session,"request")
    _require(type(now) is int and 1<=now<2**63 and abs(now-value["issued"])<=60,"STALE:CONTROL_TIME")
    return value

def sign_response(req,key,body):
    value=dict(schema=1,protocol=contract.PROTOCOL,kind="response",pairing_id=req["pairing_id"],
        session_id=req["session_id"],request_id=req["request_id"],op=req["op"],
        request_sha256=contract.digest(req),body=body)
    _shape(value,req["pairing_id"],req["session_id"],"response")
    raw=wire.canonical(dict(value,mac=contract.tag(key,contract.PROTOCOL,value)))
    _require(len(raw)<=LIMIT,"CAPACITY:CONTROL")
    return raw

class ControlHandler(Handler):
    route=PATH
    ceiling=LIMIT

class ControlHost:
    def __init__(self,root,key,pairing,session,*,allowed,now,fixture_ephemeral=False):
        self.root=_directory(root);self.key=key;self.pairing=pairing;self.session=session
        self.allowed=allowed;self.now=now;self.fixture_ephemeral=fixture_ephemeral
        self._lock=threading.Lock()
        self.connection=contract.Connection(self.root,key,pairing,session)
        self._offer=None;self._offer_until=None;self._challenge_until=None
        _require(type(key) is bytes and len(key)==32 and type(fixture_ephemeral) is bool,
                 "MALFORMED:CONTROL_CONFIG")
        with _db(self.root) as db:_inspect(db,pairing,session)

    def _check(self):
        _require(self.allowed() is True,"UNAUTHORIZED:CONTROL_SETUP")

    def _reserve(self,req,now):
        with _db(self.root,True) as db:
            clock,state,offer_sha,sha=_inspect(db,self.pairing,self.session)
            _require(now>=clock,"STALE:CONTROL_CLOCK")
            _require(db.execute("SELECT COUNT(*) FROM seen").fetchone()[0]<MAX_REQUESTS,"CAPACITY:CONTROL_REPLAY")
            _require(db.execute("SELECT 1 FROM seen WHERE request_id=?",(req["request_id"],)).fetchone() is None,
                     "STALE:CONTROL_REPLAY")
            self._check()
            db.execute("INSERT INTO seen VALUES (?,?)",(req["request_id"],req["issued"]))
            db.execute("UPDATE identity SET clock=?",(now,))
            return state,offer_sha,sha

    def read_binding(self):
        with self._lock:
            self._check()
            with _db(self.root) as db:_,state,_,sha=_inspect(db,self.pairing,self.session)
            _require(state=="CONFIRMED","UNCERTAIN_COMMIT:CONTROL_SETUP")
            out=self.connection.read()
            _require(out["contract_sha256"]==sha,"PROFILE_MISMATCH:CONTROL_PIN")
            return out

    def dispatch(self,raw):
        now=self.now()
        req=verify_request(raw,self.key,self.pairing,self.session,now)
        _require(self._lock.acquire(blocking=False),"STALE:CONTROL_BUSY")
        try:
            self._check()
            state,offer_sha,sha=self._reserve(req,now)
            op,body=req["op"],req["body"]
            if op=="OFFER":
                _require(state=="NEW" and not os.path.lexists(self.root/contract.NAME),"UNCERTAIN_COMMIT:CONTROL_SETUP")
                h=body["hub"];l=contract.offer(secrets.token_hex(16))
                t=contract.transcript(h,l,self.pairing,self.session)
                lc=contract.confirmation(self.key,"LAB",t)
                pending=dict(hub=h,lab=l,lab_confirmation=lc)
                with _db(self.root,True) as db:
                    _require(_inspect(db,self.pairing,self.session)[1]=="NEW","STALE:CONTROL_SETUP")
                    self._check()
                    db.execute("UPDATE identity SET state='PENDING',offer_sha=?",(contract.digest(pending),))
                self._offer=wire.decode(wire.canonical(pending));self._offer_until=now+60
                out=dict(lab=l,lab_confirmation=lc)
            elif op=="CONFIRM":
                pending=self._offer;deadline=self._offer_until
                self._offer=self._offer_until=None
                _require(state=="PENDING" and pending is not None and now<=deadline
                    and contract.digest(pending)==offer_sha
                    and all(body[k]==pending[k] for k in pending),"UNCERTAIN_COMMIT:CONTROL_SETUP")
                record=contract.candidate(self.key,body["hub"],body["lab"],self.pairing,self.session,
                                          body["hub_confirmation"],body["lab_confirmation"])
                sha=record["body"]["contract"]["contract_sha256"]
                self._check()
                contract.save_pin(self.root,self.key,self.pairing,self.session,record)
                with _db(self.root,True) as db:
                    _require(_inspect(db,self.pairing,self.session)[1:]==("PENDING",offer_sha,None),
                             "UNCERTAIN_COMMIT:CONTROL_SETUP")
                    self._check()
                    db.execute("UPDATE identity SET state='CONFIRMED',contract_sha=?",(sha,))
                out=dict(contract_sha256=sha)
            elif op=="RECONNECT":
                _require(state=="CONFIRMED" and wire._hex(body["challenge"],32),"PROFILE_MISMATCH:CONTROL_SETUP")
                p=contract.read_pin(self.root,self.key,self.pairing,self.session)
                _require(p["body"]["contract"]["contract_sha256"]==sha,"PROFILE_MISMATCH:CONTROL_PIN")
                challenge=self.connection.begin()
                self._challenge_until=now+60
                out=dict(proof=contract.proof(self.root,self.key,self.pairing,self.session,body["challenge"]),
                         challenge=challenge)
            else:
                deadline=self._challenge_until
                self._challenge_until=None
                _require(state=="CONFIRMED" and deadline is not None and now<=deadline,"STALE:CONTROL_CHALLENGE")
                binding=self.connection.accept(body["proof"])
                _require(binding["contract_sha256"]==sha,"PROFILE_MISMATCH:CONTROL_PIN")
                out=dict(contract_sha256=sha)
            self._check()
            return sign_response(req,self.key,out)
        except BaseException:
            self.connection.invalidate();self._challenge_until=None
            raise
        finally:self._lock.release()

    def listener(self,port):
        self._check()
        return LoopbackServer(port,self.dispatch,fixture_ephemeral=self.fixture_ephemeral,
                              handler=ControlHandler)


class CombinedHandler(Handler):
    """Exact paths only. Each route retains its original independent ceiling."""
    def _route(self):
        if self.path==PATH:
            return PATH,LIMIT,self.server.control_dispatch
        return self.route,self.ceiling,self.server.dispatch


class CombinedHost:
    """One listener, two independently authorized routes.

    The desktop owns explicit setup and execution consent, and must hold
    its existing all-writer exclusion for this listener lifetime.
    Attaching a previously provisioned data host never creates authority.
    No v1 fallback; local owner stop remains a separate desktop operation.
    """
    def __init__(self,control):
        from runner_hlt_v2_host import Host
        if not isinstance(control,ControlHost):
            raise ValueError("MALFORMED:CONTROL_HOST")
        self.control=control
        self._data=None
        self._lock=threading.Lock()

    def attach(self,host,*,approved=False):
        from runner_hlt_v2_host import Host
        _require(approved is True and isinstance(host,Host),"UNAUTHORIZED:DATA_ATTACH")
        with self._lock:
            _require(self._data is None,"STALE:DATA_ALREADY_BOUND")
            _require(host._args["root"]==self.control.root
                and host._args["key"]==self.control.key
                and host._args["pin"]()==self.control.read_binding()
                and host._args["authorized"]() is True,"UNAUTHORIZED:DATA_BINDING")
            # Same live proof reader is required, not a cached binding.
            _require(host._pin==self.control.read_binding,"PROFILE_MISMATCH:DATA_PIN_READER")
            self._data=host

    def dispatch(self,raw):
        with self._lock:host=self._data
        _require(host is not None,"UNAUTHORIZED:DATA_NOT_BOUND")
        # Do not hold attachment lock across a tick or stop.
        _require(host.read_binding()==self.control.read_binding(),"PROFILE_MISMATCH:DATA_PIN")
        return host.dispatch(raw)

    def listener(self,port):
        self.control._check()
        server=LoopbackServer(port,self.dispatch,fixture_ephemeral=self.control.fixture_ephemeral,
                              handler=CombinedHandler)
        server.control_dispatch=self.control.dispatch
        return server
