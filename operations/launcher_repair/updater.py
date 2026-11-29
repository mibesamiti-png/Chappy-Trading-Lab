"""Stable launcher update channel. Anonymous HTTPS, signed commit, exact file hashes.
No GitHub posting token is used by the updater. No ZIP extraction or arbitrary paths.
"""
import hashlib, json, os, re, shutil, tempfile, time
from pathlib import Path
from urllib import request, error

REPO='mibesamiti-png/Chappy-Trading-Lab'
OWNER_ID=290672948
BRANCH='chat/runner-source-releases-20261128'
MANIFEST='operations/runner_release.json'
PREFIX='operations/runner_dist/'
RAW='https://raw.githubusercontent.com/'+REPO+'/'
API='https://api.github.com/repos/'+REPO+'/commits/'
VERSION='0.7.0'
FILES=frozenset(('START_GUI.pyw','desktop.py','api_bridge.py','synthetic_mailbox.py','vault.py','app_version.py'))
# The GUI exceeded 256 KiB at v0.8.32. Keep finite, separate limits.
MAX_FILE=2*1024*1024
MAX_COMMIT=4*1024*1024
MAX_MANIFEST=8192
class UpdateError(Exception): pass
class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): raise UpdateError('REDIRECT_REFUSED')
def get(url, limit):
    # URLs constructed from constants, validated SHA and filenames only.
    req=request.Request(url,headers={'User-Agent':'CTL-Runner-Updater/1.1','Cache-Control':'no-cache','Pragma':'no-cache','Accept':'application/vnd.github+json' if url.startswith(API) else '*/*'})
    try:
        with request.build_opener(NoRedirect()).open(req,timeout=15) as r:
            data=r.read(limit+1)
            if r.status!=200 or len(data)>limit: raise UpdateError('RESPONSE_LIMIT')
            return data
    except (OSError,ValueError) as e: raise UpdateError('UPDATE_NETWORK') from None

def version(s):
    if not isinstance(s,str) or not re.fullmatch(r'0\.(?:0|[1-9][0-9]{0,2})\.(?:0|[1-9][0-9]{0,2})',s): raise UpdateError('VERSION_INVALID')
    return tuple(map(int,s.split('.')))
def unique(pairs):
    d={}
    for k,v in pairs:
        if k in d: raise UpdateError('DUPLICATE_KEY')
        d[k]=v
    return d
def parse(raw):
    try: m=json.loads(raw,object_pairs_hook=unique)
    except (ValueError,UnicodeError,RecursionError): raise UpdateError('MANIFEST_INVALID') from None
    if not isinstance(m,dict) or set(m)!={'schema','version','min_launcher','files','scope'} or type(m['schema']) is not int or m['schema']!=1 or type(m['min_launcher']) is not int or m['min_launcher']!=1 or m['scope']!='SYNTHETIC_ONLY': raise UpdateError('MANIFEST_SCHEMA')
    version(m['version'])
    if not isinstance(m['files'],dict) or (m['files'] and set(m['files'])!=FILES) or any(not isinstance(v,str) or not re.fullmatch('[0-9a-f]{64}',v) for v in m['files'].values()): raise UpdateError('FILE_ALLOWLIST')
    return m

def check(current, fetch=get, local_dir=None):
    hint=parse(fetch(RAW+BRANCH+'/'+MANIFEST,MAX_MANIFEST))
    if version(hint['version'])<=version(current): return None
    if not hint['files']: raise UpdateError('RELEASE_NOT_READY')
    try: c=json.loads(fetch(API+BRANCH,MAX_COMMIT)); sha=c['sha']; v=c['commit']['verification']; author=c['author']
    except (ValueError,KeyError,TypeError): raise UpdateError('COMMIT_METADATA') from None
    if not isinstance(sha,str) or not re.fullmatch('[0-9a-f]{40}',sha) or not isinstance(author,dict) or not isinstance(v,dict) or author.get('id')!=OWNER_ID or author.get('login')!=REPO.split('/')[0] or v.get('verified') is not True or v.get('reason')!='valid': raise UpdateError('UNVERIFIED_RELEASE_COMMIT')
    pinned=parse(fetch(RAW+sha+'/'+MANIFEST,MAX_MANIFEST))
    # The branch hint is advisory; GitHub may advance between the two reads.
    # Never mix releases: every byte below is fetched at the verified SHA.
    # Reject stale commit metadata and a conflicting same-version manifest.
    if version(pinned['version'])<version(hint['version']) or (pinned['version']==hint['version'] and pinned!=hint):
        raise UpdateError('RELEASE_CHANGED')
    if not pinned['files']: raise UpdateError('RELEASE_NOT_READY')
    if version(pinned['version'])<=version(current): return None
    bundle={}
    for name,digest in sorted(pinned['files'].items()):
        data=None
        if local_dir is not None:
            try:
                with (Path(local_dir)/name).open('rb') as f: candidate=f.read(MAX_FILE+1)
                if len(candidate)<=MAX_FILE and hashlib.sha256(candidate).hexdigest()==digest: data=candidate
            except OSError: pass
        if data is None: data=fetch(RAW+sha+'/'+PREFIX+name,MAX_FILE)
        if len(data)>MAX_FILE: raise UpdateError('RESPONSE_LIMIT')
        if hashlib.sha256(data).hexdigest()!=digest: raise UpdateError('HASH_MISMATCH')
        try: compile(data,name,'exec')
        except (SyntaxError,ValueError): raise UpdateError('INVALID_PYTHON') from None
        bundle[name]=data
    if bundle['app_version.py']!=('VERSION = '+repr(pinned['version'])+'\n').encode(): raise UpdateError('VERSION_FILE_MISMATCH')
    return pinned,bundle

def write_atomic(path, data):
    path=Path(path); fd,name=tempfile.mkstemp(prefix='.update-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        try: os.unlink(name)
        except FileNotFoundError: pass

def stage(root, release):
    m,bundle=release; ver=m['version']; version(ver)
    if set(bundle)!=FILES or set(m['files'])!=FILES: raise UpdateError('FILE_ALLOWLIST')
    root=Path(root); root.mkdir(parents=True,exist_ok=True)
    tmp=Path(tempfile.mkdtemp(prefix='.staged-',dir=root))
    try:
        for name in sorted(FILES):
            data=bundle[name]
            if len(data)>MAX_FILE: raise UpdateError('RESPONSE_LIMIT')
            if hashlib.sha256(data).hexdigest()!=m['files'][name]: raise UpdateError('HASH_MISMATCH')
            (tmp/name).write_bytes(data)
        (tmp/'manifest.json').write_text(json.dumps(m),encoding='utf-8')
        dest=root/(ver+'-'+hashlib.sha256(json.dumps(m,sort_keys=True).encode()).hexdigest()[:16])
        if dest.exists():
            validate_stage(dest,ver); shutil.rmtree(tmp)
        else: tmp.rename(dest)
        return dest
    finally:
        if tmp.exists(): shutil.rmtree(tmp)

def validate_stage(path, ver):
    path=Path(path)
    with (path/'manifest.json').open('rb') as f: raw=f.read(MAX_MANIFEST+1)
    if len(raw)>MAX_MANIFEST: raise UpdateError('RESPONSE_LIMIT')
    m=parse(raw)
    if m['version']!=ver or set(m['files'])!=FILES: raise UpdateError('STAGE_MANIFEST')
    for name,digest in m['files'].items():
        with (path/name).open('rb') as f: data=f.read(MAX_FILE+1)
        if len(data)>MAX_FILE: raise UpdateError('RESPONSE_LIMIT')
        if hashlib.sha256(data).hexdigest()!=digest: raise UpdateError('STAGE_HASH')
    return m
