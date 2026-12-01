"""Explicit version-2 protected pairing record, no grant or auto migration.

Compatible with Hub's proposed schema2 import. Existing Windows current-user
DPAPI is reused. The trusted caller owns the setup lock and supplies a fresh
dedicated root; this function never creates a session, journal or pin.
"""
import os
import stat
from runner_job_controller import _directory
import runner_hlt_pairing as legacy
import runner_hlt_v2_wire as wire

NAME="hlt_v2_pairing.dpapi"
FIELDS={"schema","app","scope","port","pairing_id","session_id","key_hex","profile_sha256"}

def record(value):
    if (type(value) is not dict or set(value)!=FIELDS or type(value["schema"]) is not int
            or value["schema"]!=2 or value["profile_sha256"]!=wire.PROFILE):
        raise ValueError("PROFILE_MISMATCH:PAIRING")
    # Reuse exact v1 identity, scope, port and key type checks.
    legacy._record(dict({k:v for k,v in value.items() if k!="profile_sha256"},schema=1))
    return dict(value)

def _path(root):
    path=_directory(root)/NAME
    if os.path.lexists(path):
        info=path.lstat()
        if not stat.S_ISREG(info.st_mode) or path.is_symlink() or getattr(info,"st_file_attributes",0)&0x400:
            raise ValueError("MALFORMED:PAIRING_FILE")
    return path

def _crypto(data,protect):
    from vault import dpapi
    return dpapi(data,protect)

def load(root,*,crypto=_crypto):
    path=_path(root)
    if not os.path.lexists(path):return None
    with path.open("rb") as stream:data=stream.read(16385)
    if not 1<=len(data)<=16384:raise ValueError("MALFORMED:PAIRING_SIZE")
    try:
        raw=crypto(data,False)
        if type(raw) is not bytes or not 1<=len(raw)<=2048:raise ValueError()
        return record(wire.decode(raw))
    except Exception:
        raise ValueError("MALFORMED:PAIRING_UNREADABLE") from None

def provision(root,value,*,approved=False,crypto=_crypto):
    if approved is not True:raise ValueError("UNAUTHORIZED:PAIRING_SETUP")
    value=record(value)
    root=_directory(root)
    if os.path.lexists(root/legacy.NAME):raise ValueError("PROFILE_MISMATCH:LEGACY_PAIRING")
    path=_path(root)
    if os.path.lexists(path):raise FileExistsError("PAIRING_ALREADY_BOUND")
    data=crypto(wire.canonical(value),True)
    if type(data) is not bytes or not 1<=len(data)<=16384:raise ValueError("MALFORMED:PROTECTED_BLOB")
    # Exclusive creation. A partial write is review-only, never reset.
    with path.open("xb") as stream:
        stream.write(data);stream.flush();os.fsync(stream.fileno())
    if load(root,crypto=crypto)!=value:raise ValueError("UNCERTAIN_COMMIT:PAIRING")
    return path
