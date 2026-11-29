"""One bounded controller tick over V2. Transport/approval are injected.
Never import an AI SDK, open market files, or acquire research rights.
"""
import json
import os
from pathlib import Path
import stat

from runner_job_plan import next_action

READY='CTL_REMOTE_SEQUENCE_READY_V2\n'
COMMAND='CTL_REMOTE_SEQUENCE_COMMAND_V2\n'
RESULT='CTL_REMOTE_SEQUENCE_RESULT_V2\n'


def session_comments(comments, record, *, scan, max_sessions=3):
    """Validate every visible earlier complete session; never skip unknown history."""
    if type(max_sessions) is not int or max_sessions not in (3,6,9):
        raise ValueError('CONTROLLER_SESSION_LIMIT')
    if type(comments) is not list or len(comments)>=100:
        raise ValueError('CONTROLLER_MAIL_LIMIT')
    batches=[]
    last=0
    seen=set()
    for item in comments:
        if (type(item) is not dict or type(item.get('id')) is not int or
                item['id']<=last or type(item.get('body')) is not str):
            raise ValueError('CONTROLLER_MAIL_ORDER')
        last=item['id']
        body=item['body']
        if body.startswith(READY):
            try:
                rec=json.loads(body.split('\n',2)[1])
                nonce=rec['session_id']
            except (ValueError,KeyError,TypeError,IndexError):
                raise ValueError('CONTROLLER_READY')
            if type(nonce) is not str or nonce in seen or len(batches)>=max_sessions:
                raise ValueError('CONTROLLER_SESSIONS')
            seen.add(nonce)
            batches.append((rec,[item]))
        elif body.startswith((COMMAND,RESULT)):
            if not batches:
                raise ValueError('CONTROLLER_ORPHAN')
            batches[-1][1].append(item)
    if not batches:
        return []
    for rec,items in batches[:-1]:
        ready,cmds,replies=scan(items,rec)
        if ready is None or len(cmds)!=4 or len(replies)!=4:
            raise ValueError('CONTROLLER_PRIOR_INCOMPLETE')
    rec,items=batches[-1]
    if rec!=record:
        raise ValueError('CONTROLLER_STALE_SESSION')
    scan(items,record)
    return items


def _read(path):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or getattr(info,'st_file_attributes',0)&0x400:
        raise ValueError('CONTROLLER_FILE')
    with path.open('rb') as f:
        raw=f.read(8193)
    if len(raw)>8192:
        raise ValueError('CONTROLLER_SIZE')
    return json.loads(raw)


def _once(path,value):
    raw=json.dumps(value,sort_keys=True,ensure_ascii=True,allow_nan=False).encode()
    if len(raw)>8192:
        raise ValueError('CONTROLLER_SIZE')
    with path.open('xb') as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())


def _directory(path):
    path=Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('CONTROLLER_LOCAL_ROOT')
    for p in reversed((path,*path.parents)):
        info=p.lstat()
        if not stat.S_ISDIR(info.st_mode) or p.is_symlink() or getattr(info,'st_file_attributes',0)&0x400:
            raise ValueError('CONTROLLER_LOCAL_ROOT')
    return path


def controller_tick(root,plan,record,*,read,post,live_record,allowed,now,parse,scan,digest,max_sessions=3):
    """Return one state; at most one POST. The caller owns trusted auth and transport.

    root must be a persistent private shared directory for cooperating controllers.
    allowed(plan,record) must check the actual owner's current grant.
    live_record(record) must independently re-fetch and validate queue and lease.
    read/post are bound to the fixed authorized PR #47, never model-provided URLs.
    max_sessions is a trusted caller-supplied bound (3 legacy; 6 or 9 only
    for an explicitly authorized continuation). It is not permission.
    """
    def guard():
        if allowed(plan,record) is not True:
            raise ValueError('CONTROLLER_APPROVAL')
        if digest(live_record(record))!=digest(record):
            raise ValueError('CONTROLLER_LIVE_CHANGED')
    guard()
    items=session_comments(read(),record,scan=scan,max_sessions=max_sessions)
    action=next_action(plan,record,items,now(),parse=parse,scan=scan,digest=digest)
    if action['state'] in ('STOPPED','WAIT_READY'):
        return action
    root=_directory(root)
    folder=root/record['session_id']
    folder.mkdir(exist_ok=True)
    folder=_directory(folder)
    binding=folder/'plan.json'
    try:
        _once(binding,plan)
    except FileExistsError:
        pass
    if digest(_read(binding))!=digest(plan):
        raise ValueError('CONTROLLER_PLAN_BOUND')
    _,commands,replies=scan(items,record)
    # A local intent precedes each post. Existing remote commands without
    # a matching local intent cannot be adopted by an active controller.
    for i,(_,cmd) in enumerate(commands,1):
        marker=folder/('send_%d.json'%i)
        if _read(marker)!={'plan_sha256':plan['plan_sha256'],'command_sha256':digest(cmd)}:
            raise ValueError('CONTROLLER_INTENT_MISMATCH')
    if action['state']!='PROPOSE_COMMAND':
        return action
    command=action['command']
    marker=folder/('send_%d.json'%command['sequence'])
    intent={'plan_sha256':plan['plan_sha256'],'command_sha256':digest(command)}
    # Revalidate immediately before claiming; if an earlier attempt has
    # an uncertain post, never send another command automatically.
    guard()
    current=session_comments(read(),record,scan=scan,max_sessions=max_sessions)
    fresh=next_action(plan,record,current,now(),parse=parse,scan=scan,digest=digest)
    if current!=items or fresh!=action:
        raise ValueError('CONTROLLER_TRANSCRIPT_CHANGED')
    try:
        _once(marker,intent)
    except FileExistsError:
        if _read(marker)!=intent:
            raise ValueError('CONTROLLER_INTENT_MISMATCH')
        return {'state':'POST_UNCERTAIN','command':None}
    # If interruption or revoke occurs after claim, the claim stays.
    guard()
    if session_comments(read(),record,scan=scan,max_sessions=max_sessions)!=items:
        raise ValueError('CONTROLLER_TRANSCRIPT_CHANGED')
    if next_action(plan,record,items,now(),parse=parse,scan=scan,digest=digest)!=action:
        return {'state':'STOPPED','command':None}
    body=COMMAND+json.dumps(command,sort_keys=True,ensure_ascii=True,separators=(',',':'))
    try:
        response=post(body)
    except Exception:
        return {'state':'POST_UNCERTAIN','command':None}
    after=session_comments(read(),record,scan=scan,max_sessions=max_sessions)
    _,seen,results=scan(after,record)
    n=command['sequence']
    if (type(response) is not dict or type(response.get('id')) is not int or
            len(seen)!=n or seen[-1]!=(response['id'],command)):
        return {'state':'POST_UNCERTAIN','command':None}
    return {'state':'POSTED','command':None,'comment_id':response['id']}
