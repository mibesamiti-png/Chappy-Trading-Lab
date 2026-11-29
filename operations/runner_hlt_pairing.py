"""Pairing persistence candidate using the existing desktop Vault interface.

The host supplies Vault at a distinct fixed local filename. Real DPAPI
compatibility and same-user provisioning must be tested on installed Windows.
No plaintext key file, automatic pairing, remote grant, or key export.
"""
import os
import re
from runner_job_controller import _directory
from runner_hlt_wire import canonical, decode

NAME = 'hlt_pairing.dpapi'
SCOPE = 'LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY'


def _hex(value, n):
    return type(value) is str and re.fullmatch('[0-9a-f]{%d}' % n, value) is not None


def _record(value):
    if (type(value) is not dict or set(value) != {
            'schema','app','scope','port','pairing_id','session_id','key_hex'} or
            type(value['schema']) is not int or value['schema'] != 1 or
            value['app'] != 'Chappy-Trading-Lab' or value['scope'] != SCOPE or
            type(value['port']) is not int or not 1 <= value['port'] <= 65535 or
            not _hex(value['pairing_id'],32) or not _hex(value['session_id'],32) or
            not _hex(value['key_hex'],64)):
        raise ValueError('HLT_PAIRING_RECORD')
    return value


def _path(root):
    path = _directory(root) / NAME
    if os.path.lexists(path):
        import stat
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or path.is_symlink() or getattr(info,'st_file_attributes',0)&0x400:
            raise ValueError('HLT_PAIRING_FILE')
    return path


def load(root, vault_factory):
    path = _path(root)
    if not os.path.lexists(path):
        return None
    raw = vault_factory(path).load()
    if type(raw) is not str or not raw or len(raw) > 2048:
        raise ValueError('HLT_PAIRING_UNREADABLE')
    return _record(decode(raw.encode('utf-8')))


def provision(root, vault_factory, record, *, approved=False):
    """Explicit owner setup only; caller controls single trusted setup lock.

    The record arrives through separately reviewed local provisioning, never
    a network request/model. This does not create a compute session or journal.
    """
    if approved is not True:
        raise ValueError('HLT_PAIRING_APPROVAL')
    record = _record(record)
    path = _path(root)
    if os.path.lexists(path):
        raise FileExistsError('HLT_PAIRING_ALREADY_BOUND')
    vault_factory(path).save(canonical(record).decode('utf-8'))
    if load(root,vault_factory) != record:
        raise ValueError('HLT_PAIRING_SAVE')
    return True


def valid(root, vault_factory, expected):
    """Recheck exact saved identity; no silent reset on loss or corruption."""
    try:
        return load(root,vault_factory) == _record(expected)
    except Exception:
        return False


def restore_host(root, vault_factory, runtime, *, now, execution_allowed,
                 context_allowed, execution_lock, cancel, app_version):
    """Restore only an existing pairing + existing authorized host state.

    No implicit session or journal provisioning. Caller owns desktop gates
    and must verify actual OS-protected Vault compatibility before enabling.
    """
    from runner_hlt_host import LocalCycleHost
    record = load(root, vault_factory)
    if record is None:
        return None
    host = LocalCycleHost(root, runtime, key=bytes.fromhex(record['key_hex']),
        pairing_id=record['pairing_id'], session_id=record['session_id'], now=now,
        pairing_valid=lambda: valid(root, vault_factory, record),
        execution_allowed=execution_allowed, context_allowed=context_allowed,
        execution_lock=execution_lock, cancel=cancel, app_version=app_version)
    return host, record['port']
