"""Version 2 contract confirmation and local pin storage.

Source candidate only; no automatic pairing, grant creation or activation.
A verified contract is not execution authority. Callers must supply an
existing trusted key and separately enforce current execution consent.
"""
import hashlib
import hmac
import os
import secrets
import stat
from runner_job_controller import _directory
import runner_hlt_v2_wire as codec

PROTOCOL="CQ01-HLT-V2-NEGOTIATION"
CONFIRM="CQ01-HLT-V2-CONFIRM"
RECONNECT="CQ01-HLT-V2-RECONNECT"
PROFILE={"id":"CQ01-P1-UTF8-C32K","sha256":codec.PROFILE}
NAME="hlt_v2_contract_candidate.local.json"

def require(ok):
    if not ok:raise ValueError("PROFILE_MISMATCH:CONTROL")

def digest(value):
    return hashlib.sha256(codec.canonical(value)).hexdigest()

def tag(key,domain,body):
    require(type(key) is bytes and len(key)==32)
    return hmac.new(key,domain.encode("ascii")+b"\0"+codec.canonical(body),
                    hashlib.sha256).hexdigest()

def offer(nonce):
    require(codec._hex(nonce,32))
    return dict(schema=1,protocol=PROTOCOL,role="LAB",nonce=nonce,profiles=[dict(PROFILE)])

def transcript(hub,lab,pairing,session):
    for obj,role in ((hub,"HUB"),(lab,"LAB")):
        require(type(obj) is dict and set(obj)=={"schema","protocol","role","nonce","profiles"})
        require(type(obj["schema"]) is int and obj["schema"]==1 and obj["protocol"]==PROTOCOL
                and obj["role"]==role and codec._hex(obj["nonce"],32) and obj["profiles"]==[PROFILE])
    require(codec._hex(pairing,32) and codec._hex(session,32) and hub["nonce"]!=lab["nonce"])
    return dict(schema=1,protocol=PROTOCOL,pairing_id=pairing,session_id=session,
                hub_offer_sha256=digest(hub),lab_offer_sha256=digest(lab),
                profile=dict(PROFILE),authority="NOT_ESTABLISHED",production_execution=False)

def confirmation(key,role,t):
    require(role in ("HUB","LAB"))
    body=dict(domain=CONFIRM,role=role,transcript_sha256=digest(t))
    return dict(body,mac=tag(key,CONFIRM,body))

def check_proof(actual,expected):
    require(type(actual) is dict and set(actual)==set(expected)
            and all(type(actual[k]) is type(v) and actual[k]==v for k,v in expected.items() if k!="mac")
            and codec._hex(actual.get("mac"),64) and hmac.compare_digest(actual["mac"],expected["mac"]))

def candidate(key,hub,lab,pairing,session,hc,lc):
    t=transcript(hub,lab,pairing,session)
    check_proof(hc,confirmation(key,"HUB",t))
    check_proof(lc,confirmation(key,"LAB",t))
    body=dict(schema=1,role="LAB",hub=hub,lab=lab,hub_confirmation=hc,lab_confirmation=lc,
              contract=dict(transcript=t,contract_sha256=digest(t),state="CONFIRMED",
                            authority="NOT_ESTABLISHED",production_execution=False))
    return codec.decode(codec.canonical(dict(body=body,sha256=digest(body))))

def validate(record,key,pairing,session):
    require(type(record) is dict and set(record)=={"body","sha256"} and digest(record["body"])==record["sha256"])
    b=record["body"]
    expected=candidate(key,b["hub"],b["lab"],pairing,session,b["hub_confirmation"],b["lab_confirmation"])
    require(codec.canonical(record)==codec.canonical(expected))
    return expected

def read_pin(root,key,pairing,session):
    path=_directory(root)/NAME
    info=path.lstat()
    require(stat.S_ISREG(info.st_mode) and not path.is_symlink()
            and not (getattr(info,'st_file_attributes',0)&0x400))
    with path.open("rb") as stream:raw=stream.read(codec.LIMIT+1)
    return validate(codec.decode(raw),key,pairing,session)

def save_pin(root,key,pairing,session,record):
    expected=validate(record,key,pairing,session)
    path=_directory(root)/NAME
    try:
        with path.open("xb") as stream:
            stream.write(codec.canonical(expected));stream.flush();os.fsync(stream.fileno())
    except FileExistsError:
        pass
    require(read_pin(root,key,pairing,session)==expected)
    return expected

def proof(root,key,pairing,session,challenge):
    require(codec._hex(challenge,32))
    p=read_pin(root,key,pairing,session)
    body=dict(domain=RECONNECT,role="LAB",challenge=challenge,
              contract_sha256=p["body"]["contract"]["contract_sha256"])
    return dict(body,mac=tag(key,RECONNECT,body))

class Connection:
    def __init__(self,root,key,pairing,session):
        self.root=root;self.key=key;self.pairing=pairing;self.session=session
        self.invalidate()

    def invalidate(self):
        self.challenge=None;self.verified=None

    def begin(self):
        self.invalidate();self.challenge=secrets.token_hex(16)
        return self.challenge

    def accept(self,peer):
        challenge=self.challenge
        self.invalidate()
        require(challenge is not None)
        pin=read_pin(self.root,self.key,self.pairing,self.session)
        sha=pin["body"]["contract"]["contract_sha256"]
        body=dict(domain=RECONNECT,role="HUB",challenge=challenge,contract_sha256=sha)
        check_proof(peer,dict(body,mac=tag(self.key,RECONNECT,body)))
        self.verified=sha
        return self.read()

    def read(self):
        p=read_pin(self.root,self.key,self.pairing,self.session)
        require(self.verified is not None and p["body"]["contract"]["contract_sha256"]==self.verified)
        return dict(profile_sha256=codec.PROFILE,contract_sha256=self.verified,
                    pairing_id=self.pairing,session_id=self.session)
