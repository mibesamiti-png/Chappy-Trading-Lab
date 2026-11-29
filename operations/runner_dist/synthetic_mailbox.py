"""Bounded synthetic mailbox. Remote JSON is data, never executable code."""
import base64
import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path
from urllib import request, error
import api_bridge as bridge

BRANCH = 'chat/synthetic-job-mailbox-20261128'
PATH = 'operations/synthetic_mailbox.json'
URL = bridge.BASE + '/contents/' + PATH + '?ref=' + BRANCH
LIMIT = 8192


def strict_object(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise bridge.Blocked('DUPLICATE_JSON_KEY')
        result[k] = v
    return result


def decode(raw):
    if len(raw) > LIMIT:
        raise bridge.Blocked('MANIFEST_TOO_LARGE')
    try:
        obj = json.loads(raw, object_pairs_hook=strict_object)
    except (ValueError, UnicodeError, RecursionError):
        raise bridge.Blocked('MANIFEST_INVALID_JSON') from None
    if not isinstance(obj, dict) or set(obj) != {'schema','job','scope','operation','sessions','horizons'}:
        raise bridge.Blocked('MANIFEST_SCHEMA')
    if type(obj['schema']) is not int or obj['schema'] != 1 or obj['scope'] != 'SYNTHETIC_ONLY' or obj['operation'] != 'session_aggregation_v1':
        raise bridge.Blocked('MANIFEST_SCOPE')
    if not isinstance(obj['job'], str) or not re.fullmatch(r'CTL-SYNTH-[0-9]{3,6}', obj['job']):
        raise bridge.Blocked('MANIFEST_JOB_ID')
    hs = obj['horizons']
    if not isinstance(hs, list) or not 1 <= len(hs) <= 4 or any(type(h) is not int or h not in (1,5,15,30) for h in hs) or len(set(hs)) != len(hs):
        raise bridge.Blocked('MANIFEST_HORIZONS')
    ss = obj['sessions']
    if not isinstance(ss, list) or not 1 <= len(ss) <= 8:
        raise bridge.Blocked('MANIFEST_SESSIONS')
    for s in ss:
        if not isinstance(s, dict) or set(s) != {'start','step','minutes'} or any(type(v) is not int for v in s.values()):
            raise bridge.Blocked('MANIFEST_SESSION_SCHEMA')
        if not (1 <= s['start'] <= 1000000 and -100 <= s['step'] <= 100 and 30 <= s['minutes'] <= 240 and s['start'] + s['step']*s['minutes'] >= 1):
            raise bridge.Blocked('MANIFEST_SESSION_BOUNDS')
    return obj


def unpack(obj):
    if not isinstance(obj, dict) or obj.get('path') != PATH or obj.get('type') != 'file' or obj.get('encoding') != 'base64':
        raise bridge.Blocked('MANIFEST_METADATA')
    try:
        raw = base64.b64decode(''.join(obj['content'].split()), validate=True)
    except (ValueError, KeyError, AttributeError, TypeError):
        raise bridge.Blocked('MANIFEST_ENCODING') from None
    if len(raw) != obj.get('size') or len(raw) > LIMIT or hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest() != obj.get('sha'):
        raise bridge.Blocked('MANIFEST_BLOB_MISMATCH')
    return raw


def fetch():
    req = request.Request(URL, headers={'Accept':'application/vnd.github+json','User-Agent':'CTL-synthetic-mailbox/0.4','X-GitHub-Api-Version':'2022-11-28'})
    try:
        with request.build_opener(bridge.NoRedirect()).open(req, timeout=20) as res:
            raw = res.read(65537)
            if res.status != 200 or len(raw) > 65536:
                raise bridge.Blocked('MAILBOX_RESPONSE')
        return unpack(json.loads(raw))
    except error.HTTPError as e:
        raise bridge.safe_http_error(e) from None
    except (OSError, ValueError):
        raise bridge.Blocked('MAILBOX_NETWORK_OR_JSON') from None


def identity(raw):
    return hashlib.sha256(raw).hexdigest()


def calculate(obj, digest):
    ss = [[s['start']+s['step']*i for i in range(s['minutes']+1)] for s in obj['sessions']]
    values = {}
    for h in obj['horizons']:
        changes = [p[i+h]-p[i] for p in ss for i in range(0,len(p)-h,h)]
        values[str(h)] = {'windows':len(changes),'signed_sum':sum(changes),'absolute_sum':sum(map(abs,changes))}
    result = {'job':obj['job'],'protocol':obj['operation'],'manifest_sha256':digest,'scope':'SYNTHETIC_ONLY','status':'PASS','horizons':values,'market_data':'NOT_READ','holdout':'NOT_ACCESSED','real_lease':'NOT_ACQUIRED'}
    validate_result(obj,digest,result)
    return result


def validate_result(obj,digest,result):
    # Formula oracle; independent of price-list/window enumeration.
    expected = {'job':obj['job'],'protocol':obj['operation'],'manifest_sha256':digest,'scope':'SYNTHETIC_ONLY','status':'PASS','market_data':'NOT_READ','holdout':'NOT_ACCESSED','real_lease':'NOT_ACQUIRED','horizons':{str(h):{'windows':sum(s['minutes']//h for s in obj['sessions']),'signed_sum':sum((s['minutes']//h)*h*s['step'] for s in obj['sessions']),'absolute_sum':sum((s['minutes']//h)*h*abs(s['step']) for s in obj['sessions'])} for h in obj['horizons']}}
    if json.dumps(result,sort_keys=True) != json.dumps(expected,sort_keys=True):
        raise bridge.Blocked('RESULT_MISMATCH')
    return expected


class Ledger:
    def __init__(self,path):
        self.db = sqlite3.connect(path,timeout=5,isolation_level=None)
        self.db.execute('CREATE TABLE IF NOT EXISTS synthetic_jobs (job TEXT PRIMARY KEY, digest TEXT NOT NULL, state TEXT NOT NULL, report TEXT, comment_id INTEGER)')
    def close(self): self.db.close()
    def lookup(self,job,digest):
        row = self.db.execute('SELECT digest,state,report,comment_id FROM synthetic_jobs WHERE job=?',(job,)).fetchone()
        if row and row[0]!=digest: raise bridge.Blocked('JOB_ID_REUSED_WITH_DIFFERENT_MANIFEST')
        return row
    def claim(self,job,digest):
        try: self.db.execute('INSERT INTO synthetic_jobs VALUES (?,?,\'COMPUTING\',NULL,NULL)',(job,digest))
        except sqlite3.IntegrityError: raise bridge.Blocked('JOB_ALREADY_CLAIMED') from None
    def transition(self,job,digest,before,after,report=None,comment_id=None):
        cur=self.db.execute('UPDATE synthetic_jobs SET state=?,report=COALESCE(?,report),comment_id=COALESCE(?,comment_id) WHERE job=? AND digest=? AND state=?',(after,report,comment_id,job,digest,before))
        if cur.rowcount!=1: raise bridge.Blocked('LEDGER_STATE_CONFLICT')


def publish(obj,digest,result,token,transport=bridge.api):
    safe=validate_result(obj,digest,result)
    body='## Synthetic mailbox result — owner PC report\nSynthetic only; no real research or lease.\n```json\n'+json.dumps(safe,indent=2,sort_keys=True)+'\n```'
    res=transport('POST',bridge.POST_URL,{'body':body},token)
    cid=res.get('id')
    if type(cid) is not int or cid<=0 or res.get('body')!=body: raise bridge.Blocked('POST_UNCONFIRMED')
    return cid


def run(raw,ledger,approve=input,token_prompt=bridge.ask_token_gui,transport=bridge.api):
    obj=decode(raw); digest=identity(raw); job=obj['job']
    row=ledger.lookup(job,digest)
    if row and row[1]=='POSTED':
        print('ALREADY_POSTED / comment ID:',row[3]); return 0
    if row and row[1] not in ('COMPUTED',):
        raise bridge.Blocked('PREVIOUS_RUN_UNRESOLVED_'+row[1]+'_DO_NOT_RETRY')
    print('--- SYNTHETIC JOB PREVIEW ---'); print(json.dumps(obj,indent=2)); print('Manifest SHA-256:',digest)
    if row is None:
        if approve('Approve this exact synthetic job? [y/N]: ').strip().lower()!='y':
            print('NOT_APPROVED'); return 0
        ledger.claim(job,digest)
        report=calculate(obj,digest)
        ledger.transition(job,digest,'COMPUTING','COMPUTED',json.dumps(report,sort_keys=True))
    else:
        report=validate_result(obj,digest,json.loads(row[2])); print('REUSED_COMPUTED_RESULT')
    print('--- SANITIZED MAILBOX REPORT ---'); print(json.dumps(report,indent=2,sort_keys=True))
    token=token_prompt()
    if token is None: print('POST_SKIPPED / result retained locally'); return 0
    ledger.transition(job,digest,'COMPUTED','POST_PENDING')
    try:
        cid=publish(obj,digest,report,token,transport)
    except bridge.Blocked as exc:
        bridge.diagnose_post(exc,token,transport); print('POST_UNCONFIRMED / no automatic retry; check PR #7'); return 2
    finally: del token
    ledger.transition(job,digest,'POST_PENDING','POSTED',comment_id=cid)
    print('POST: PASS / https://github.com/'+bridge.REPO+'/pull/7#issuecomment-'+str(cid)); return 0


def main():
    ledger=None
    try:
        print('CTL API Bridge 0.4 / declarative synthetic mailbox only')
        raw=fetch(); print('GitHub mailbox fetch: PASS / blob integrity: PASS')
        directory=Path(os.environ.get('LOCALAPPDATA') or str(Path.home()))/'CTL_Synthetic_Mailbox_v1'
        directory.mkdir(exist_ok=True,parents=True)
        ledger=Ledger(directory/'jobs.sqlite3')
        return run(raw,ledger)
    except (bridge.Blocked,sqlite3.Error,OSError,EOFError,KeyboardInterrupt) as e:
        print('BLOCKED:',str(e) if isinstance(e,bridge.Blocked) else 'LOCAL_ERROR_OR_CANCELLED'); return 2
    finally:
        if ledger: ledger.close()

if __name__=='__main__': raise SystemExit(main())
