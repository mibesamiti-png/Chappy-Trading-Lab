"""D4 bounded continuation candidate. No new authority, network or GUI.

Uses the existing V2 service in distinct private folders. The original twelve
jobs must be fully sealed and reconciled. A separately approved finite grant
can authorize one or two additional twelve-job windows on the same mailbox.
No automatic grant creation, quota reset or new mailbox discovery.
"""
import hashlib
import json
import os
import re
from pathlib import Path

from runner_job_controller import _directory, _read, _once

GRANT='continuation_grant.json'
REVOKED='continuation_revoked.json'
WINDOWS=2
JOBS=12
MARKERS=('CTL_REMOTE_SEQUENCE_READY_V2\n','CTL_REMOTE_SEQUENCE_COMMAND_V2\n','CTL_REMOTE_SEQUENCE_RESULT_V2\n')


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=True,
                           separators=(',',':')).encode()).hexdigest()


def _history(root,comments,prior,*,closed,partition,batch_path):
    """Recheck all three local seals against the current remote transcript."""
    history=dict(prior)
    _,rest=partition(comments,history)
    sessions=set()
    # Detect cross-window session reuse as well as within-window duplicates.
    for c in comments:
        if c['id'] in history and c['body'].startswith(MARKERS[0]):
            nonce=json.loads(c['body'].split('\n',2)[1])['session_id']
            if nonce in sessions:
                raise ValueError('WINDOW_SESSION_REUSED')
            sessions.add(nonce)
    for n in range(1,4):
        path=_directory(batch_path(root,n))
        saved=_read(path/'remote_sequence_v2_closed.local.json')
        items=saved.get('messages')
        if (type(items) is not list or len(items)!=9 or
                type(saved.get('session_id')) is not str or saved['session_id'] in sessions):
            raise ValueError('WINDOW_SEAL')
        fingerprints={}
        for f in items:
            if (type(f) is not dict or set(f)!={'id','body_sha256'} or
                    type(f['id']) is not int or f['id']<=0 or
                    type(f['body_sha256']) is not str or not re.fullmatch('[0-9a-f]{64}',f['body_sha256']) or
                    f['id'] in history or f['id'] in fingerprints):
                raise ValueError('WINDOW_SEAL')
            fingerprints[f['id']]=f
        current,rest=partition(rest,fingerprints)
        if closed(path,current)!=saved:
            raise ValueError('WINDOW_SEAL_CHANGED')
        sessions.add(saved['session_id'])
        history.update(fingerprints)
    return history


def _record(grant_id,issued,seconds,windows,previous):
    if (type(grant_id) is not str or not re.fullmatch('[0-9a-f]{32}',grant_id) or
            type(issued) is not int or not 1<=issued<=2**53-1 or
            type(seconds) is not int or not 1<=seconds<=86400 or
            type(windows) is not int or not 1<=windows<=WINDOWS or
            type(previous) is not str or not re.fullmatch('[0-9a-f]{64}',previous)):
        raise ValueError('WINDOW_GRANT')
    return dict(schema=1,scope='SYNTHETIC_ONLY',mailbox=47,
                grant_id=grant_id,issued=issued,expires=issued+seconds,
                windows=windows,max_commands=windows*JOBS,previous_sha256=previous,
                research_access='LOCKED',holdout='LOCKED')


def create_grant(root,comments,grant_id,issued,seconds,windows,*,approved,closed,partition,batch_path):
    """Must be called by a trusted local consent surface, not a remote command."""
    if approved is not True:
        raise ValueError('WINDOW_APPROVAL')
    root=_directory(root)
    # Refuse a second grant before inspecting a later or partial transcript.
    if os.path.lexists(root/GRANT) or os.path.lexists(root/REVOKED):
        raise FileExistsError('WINDOW_GRANT_ALREADY_BOUND')
    history=_history(root,comments,{},closed=closed,partition=partition,batch_path=batch_path)
    _,rest=partition(comments,history)
    if any(c['body'].startswith(MARKERS) for c in rest):
        raise ValueError('WINDOW_UNBOUND_HISTORY')
    grant=_record(grant_id,issued,seconds,windows,_digest(history))
    if len(comments)+27*windows>=100:
        raise ValueError('WINDOW_MAIL_CAPACITY')
    # One continuation grant for this legacy mailbox. Never overwrite to
    # refresh the budget. Any later mailbox requires separate reviewed design.
    _once(root/GRANT,grant)
    return grant


def revoke(root,grant):
    root=_directory(root)
    if _read(root/GRANT)!=grant:
        raise ValueError('WINDOW_GRANT_CHANGED')
    try:
        _once(root/REVOKED,{'grant_sha256':_digest(grant)})
    except FileExistsError:
        if _read(root/REVOKED)!={'grant_sha256':_digest(grant)}:
            raise ValueError('WINDOW_REVOKE_CHANGED')


def tick(root,grant,*,read,api,cancel,now,allowed,service,closed,partition,batch_path,mail_get):
    """One existing V2 tick, in one bounded window; never posts by itself.

    Trusted caller must bind API to PR47, check current owner authorization
    and hold the cooperating runner's single execution lock.
    """
    root=_directory(root)
    if type(grant) is not dict:
        raise ValueError('WINDOW_GRANT')
    expected=_record(grant.get('grant_id'),grant.get('issued'),
                     grant['expires']-grant['issued'],grant.get('windows'),grant.get('previous_sha256'))
    if grant!=expected or _read(root/GRANT)!=grant:
        raise ValueError('WINDOW_GRANT_CHANGED')
    def live():
        t=now()
        return (not cancel.is_set() and not (root/REVOKED).exists() and
                type(t) is int and grant['issued']<=t<grant['expires'] and
                _read(root/GRANT)==grant and allowed(grant) is True)
    if not live():
        return 'STOPPED',None
    raw=read()
    history=_history(root,raw,{},closed=closed,partition=partition,batch_path=batch_path)
    if _digest(history)!=grant['previous_sha256']:
        raise ValueError('WINDOW_PREVIOUS_CHANGED')
    class Gate:
        def is_set(self):
            return not live()
    gate=Gate()
    for index in range(1,grant['windows']+1):
        folder=root/('continuation_window_%02d'%index)
        seal=folder/'window_seal.json'
        if seal.exists():
            before=_digest(history)
            history=_history(folder,raw,history,closed=closed,partition=partition,batch_path=batch_path)
            if _read(seal)!=dict(schema=1,grant_sha256=_digest(grant),index=index,
                                 previous_sha256=before,history_sha256=_digest(history)):
                raise ValueError('WINDOW_SEAL_CHANGED')
            continue
        if any((root/('continuation_window_%02d'%n)).exists() for n in range(index+1,WINDOWS+1)):
            raise ValueError('WINDOW_GAP')
        if not live():
            return 'STOPPED',None
        _,remaining=partition(raw,history)
        if not folder.exists():
            if any(c['body'].startswith(MARKERS) for c in remaining):
                raise ValueError('WINDOW_ORPHAN')
            if len(raw)+27*(grant['windows']-index+1)>=100:
                raise ValueError('WINDOW_MAIL_CAPACITY')
            folder.mkdir()
        folder=_directory(folder)
        def scoped(endpoint,method='GET',body=None):
            if not live():
                raise ValueError('WINDOW_STOP')
            response=api(endpoint,method,body)
            if endpoint==mail_get and method=='GET':
                return partition(response,history)[1]
            return response
        state,n,_=service(folder,scoped,gate,approved=True)
        if type(n) is not int or not 0<=n<=JOBS:
            raise ValueError('WINDOW_COUNT')
        if state=='SAVED':
            if n!=JOBS:
                raise ValueError('WINDOW_COUNT')
            if not live():
                return 'STOPPED',None
            after=_history(folder,read(),history,closed=closed,partition=partition,batch_path=batch_path)
            _once(seal,dict(schema=1,grant_sha256=_digest(grant),index=index,
                            previous_sha256=_digest(history),history_sha256=_digest(after)))
            state='COMPLETE' if index==grant['windows'] else 'WAITING'
        return state,(index-1)*JOBS+n
    _,rest=partition(raw,history)
    if any(c['body'].startswith(MARKERS) for c in rest):
        raise ValueError('WINDOW_TRAILING')
    return 'COMPLETE',grant['max_commands']
