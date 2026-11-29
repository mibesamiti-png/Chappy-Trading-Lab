"""Fixed, reviewed synthetic GitHub job bridge. No research inputs or shared DB."""
import base64
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib import request, error

REPO = 'mibesamiti-png/Chappy-Trading-Lab'
REF = 'd053e07f742e8de8bf5665241e0b3f3fad22f2d6'
SOURCE = 'operations/runner_pilot.py'
DIGEST = 'e55c0f20133760487aba9a50707d63d2aeb6eed7528d9d8f61d4b7b1dabf5577'
BLOB = '548f3d28c2ccbe03223798fde0ecb0277871472e'
BASE = 'https://api.github.com/repos/' + REPO
GET_URL = BASE + '/contents/' + SOURCE + '?ref=' + REF
POST_URL = BASE + '/issues/7/comments'
LIMIT = 65536
USER_URL = 'https://api.github.com/user'
ISSUE_URL = BASE + '/issues/7'
AUTH_GETS = {USER_URL, ISSUE_URL}

class Blocked(Exception):
    pass

class HTTPBlocked(Blocked):
    def __init__(self, code, category, permissions, rate_limited=False):
        super().__init__('HTTP_' + str(code))
        self.code = code
        self.category = category
        self.permissions = permissions
        self.rate_limited = rate_limited


def safe_http_error(exc):
    # Never display arbitrary server response text, headers, URLs, or identity.
    headers = exc.headers or {}
    try:
        raw = exc.read(LIMIT + 1)
        obj = json.loads(raw) if len(raw) <= LIMIT else {}
    except (ValueError, OSError):
        obj = {}
    msg = obj.get('message', '') if isinstance(obj, dict) else ''
    msg = msg.lower() if isinstance(msg, str) else ''
    remaining = headers.get('X-RateLimit-Remaining', '')
    limited = (exc.code == 429 or (exc.code == 403 and (remaining == '0'
               or bool(headers.get('Retry-After')) or 'rate limit' in msg or 'abuse detection' in msg)))
    if limited:
        category = 'RATE_LIMIT'
    elif exc.code == 401 or 'bad credentials' in msg:
        category = 'BAD_CREDENTIALS'
    elif headers.get('X-GitHub-SSO') or 'saml' in msg or 'sso' in msg:
        category = 'SSO_OR_ORG_POLICY'
    elif 'resource not accessible by personal access token' in msg:
        category = 'RESOURCE_NOT_ACCESSIBLE_BY_PAT'
    elif 'resource not accessible by integration' in msg:
        category = 'RESOURCE_NOT_ACCESSIBLE_BY_INTEGRATION'
    elif 'locked' in msg:
        category = 'CONVERSATION_LOCKED'
    elif 'archived' in msg:
        category = 'REPOSITORY_ARCHIVED'
    elif 'permission' in msg:
        category = 'PERMISSION_REJECTED'
    elif exc.code == 404:
        category = 'NOT_FOUND_OR_HIDDEN'
    else:
        category = 'UNCLASSIFIED_HTTP_ERROR'
    # Only known permission tokens from the GitHub documented header.
    header = headers.get('X-Accepted-GitHub-Permissions', '')
    groups = []
    if isinstance(header, str) and len(header) <= 512:
        for group in header.split(';'):
            fields = [field.strip().lower() for field in group.split(',')]
            if fields and all(re.fullmatch(r'(issues|pull_requests|metadata|contents)=(read|write|admin)', f) for f in fields):
                groups.append(', '.join(fields))
    return HTTPBlocked(exc.code, category, ' OR '.join(groups) or 'NOT_ADVERTISED_OR_UNRECOGNIZED', limited)


def show_http_error(label, exc):
    print(label + ': ' + str(exc))
    if isinstance(exc, HTTPBlocked):
        print('  category: ' + exc.category)
        print('  accepted_permissions: ' + exc.permissions)


def diagnose_post(exc, token, transport=None):
    print('--- SAFE AUTH DIAGNOSTICS ---')
    show_http_error('POST error', exc)
    if not isinstance(exc, HTTPBlocked) or exc.code not in (401, 403, 404) or exc.rate_limited:
        print('Additional authentication checks: SKIPPED')
        return
    transport = transport or api
    try:
        obj = transport('GET', USER_URL, token=token)
        login = obj.get('login')
        if not isinstance(login, str) or not login:
            print('Token authentication: UNCONFIRMED')
            return
        matches = login.lower() == REPO.split('/')[0].lower()
        print('Token authentication: PASS')
        print('Token owner matches expected account: ' + ('YES' if matches else 'NO'))
    except Blocked as auth_error:
        show_http_error('Token authentication', auth_error)
        return
    if not matches:
        return
    try:
        obj = transport('GET', ISSUE_URL, token=token)
        if obj.get('number') != 7 or not isinstance(obj.get('pull_request'), dict):
            print('PR #7 read: UNCONFIRMED')
            return
        print('PR #7 read: PASS (does not prove write permission)')
        print('PR #7 locked: ' + {True: 'YES', False: 'NO'}.get(obj.get('locked') if type(obj.get('locked')) is bool else None, 'UNKNOWN'))
    except Blocked as read_error:
        show_http_error('PR #7 read', read_error)


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise Blocked('REDIRECT_REFUSED')


def api(method, url, body=None, token=None):
    if (method, url) not in {('GET', GET_URL), ('POST', POST_URL)} | {('GET', x) for x in AUTH_GETS}:
        raise Blocked('ENDPOINT_REFUSED')
    if method == 'GET' and url == GET_URL and (body is not None or token is not None):
        raise Blocked('GET_MUST_BE_ANONYMOUS')
    if method == 'GET' and url in AUTH_GETS and (body is not None or not token):
        raise Blocked('DIAGNOSTIC_GET_REQUIRES_AUTH')
    if method == 'POST' and (not token or not isinstance(body, dict)):
        raise Blocked('AUTH_REQUIRED')
    headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'CTL-fixed-pilot-bridge/0.3', 'X-GitHub-Api-Version': '2022-11-28'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    data = None if body is None else json.dumps(body).encode('utf-8')
    if data is not None:
        headers['Content-Type'] = 'application/json'
    req = request.Request(url, data=data, headers=headers, method=method)
    try:
        with request.build_opener(NoRedirect()).open(req, timeout=20) as response:
            if response.status != (200 if method == 'GET' else 201):
                raise Blocked('HTTP_STATUS_UNEXPECTED')
            raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise Blocked('RESPONSE_TOO_LARGE')
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise Blocked('RESPONSE_NOT_OBJECT')
        return obj
    except error.HTTPError as exc:
        raise safe_http_error(exc) from None
    except (OSError, ValueError):
        raise Blocked('NETWORK_OR_JSON_ERROR') from None


def verified_source(obj):
    if (not isinstance(obj, dict) or obj.get('type') != 'file' or obj.get('path') != SOURCE
            or obj.get('encoding') != 'base64' or obj.get('sha') != BLOB):
        raise Blocked('SOURCE_METADATA_MISMATCH')
    try:
        raw = base64.b64decode(''.join(obj['content'].split()), validate=True)
    except (KeyError, AttributeError, ValueError, TypeError):
        raise Blocked('SOURCE_ENCODING_INVALID') from None
    if len(raw) != obj.get('size') or hashlib.sha256(raw).hexdigest() != DIGEST:
        raise Blocked('SOURCE_HASH_MISMATCH')
    return raw


def expected_report():
    return {'job': 'CTL-RUNNER-PILOT-001', 'protocol': 'synthetic-session-aggregation-v1',
            'source_sha256': DIGEST, 'scope': 'SYNTHETIC_ONLY', 'status': 'PASS',
            'horizons': {str(h): {'windows': 120//h, 'signed_sum': 60, 'absolute_sum': 60}
                         for h in (1, 5, 15, 30)},
            'market_data': 'NOT_READ', 'holdout': 'NOT_ACCESSED', 'real_lease': 'NOT_ACQUIRED'}


def validate_report(report):
    # Strict JSON comparison rejects extra fields, booleans and float substitutions.
    expected = expected_report()
    if json.dumps(report, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise Blocked('REPORT_NOT_EXPECTED_SYNTHETIC_RESULT')
    return expected


def execute(raw):
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise Blocked('SOURCE_HASH_MISMATCH')
    with tempfile.TemporaryDirectory(prefix='ctl_fixed_pilot_') as directory:
        source = Path(directory) / 'runner_pilot.py'
        source.write_bytes(raw)
        try:
            run = subprocess.run([sys.executable, '-I', '-B', str(source)], cwd=directory,
                                 capture_output=True, timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise Blocked('PILOT_EXECUTION_FAILED') from None
    if run.returncode or run.stderr or len(run.stdout) > LIMIT:
        raise Blocked('PILOT_EXECUTION_FAILED')
    try:
        marker, payload = run.stdout.decode('utf-8').split('\n', 1)
        if marker.strip() != '--- SANITIZED PILOT REPORT ---':
            raise ValueError
        report = json.loads(payload)
    except (ValueError, UnicodeError):
        raise Blocked('PILOT_OUTPUT_INVALID') from None
    return validate_report(report)


def comment_body(report):
    safe = validate_report(report)
    return '## Fixed GitHub API pilot — owner PC report\nPinned commit: `' + REF + '`\nSynthetic only; no real research or lease.\n```json\n' + json.dumps(safe, indent=2, sort_keys=True) + '\n```'


def publish(report, token, transport=api):
    body = comment_body(report)
    obj = transport('POST', POST_URL, {'body': body}, token)
    cid = obj.get('id')
    if type(cid) is not int or cid <= 0 or obj.get('body') != body:
        raise Blocked('POST_UNCONFIRMED_CHECK_PR_7_BEFORE_RETRY')
    return cid


def valid_token(value):
    return bool(re.fullmatch(r'github_pat_[A-Za-z0-9_]+', value))


class TokenDialog:
    def __init__(self, root, tk, ttk):
        self.root, self.tk = root, tk
        self.result = None
        root.title('CTL API Bridge - GitHub authentication')
        root.resizable(False, False)
        root.protocol('WM_DELETE_WINDOW', self.cancel)
        frame = ttk.Frame(root, padding=20)
        frame.grid(sticky='nsew')
        ttk.Label(frame, text='Post synthetic result to PR #7?', font=('TkDefaultFont', 13, 'bold')).grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 12))
        ttk.Label(frame, text='GitHub fine-grained personal access token').grid(row=1, column=0, columnspan=2, sticky='w')
        self.entry = ttk.Entry(frame, show='*', width=56, exportselection=False)
        self.entry.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(5, 8))
        ttk.Button(frame, text='Paste from clipboard', command=self.paste).grid(row=3, column=0, sticky='w')
        self.message = ttk.Label(frame, text='Token is masked and not saved.', wraplength=420)
        self.message.grid(row=4, column=0, columnspan=2, sticky='w', pady=(8, 4))
        ttk.Label(frame, text='Only the fixed synthetic report will be posted publicly.\nNo market data or research files are sent.', wraplength=420).grid(row=5, column=0, columnspan=2, sticky='w', pady=(0, 12))
        buttons = ttk.Frame(frame)
        buttons.grid(row=6, column=0, columnspan=2, sticky='e')
        ttk.Button(buttons, text='Cancel', command=self.cancel).pack(side='left', padx=(0, 8))
        ttk.Button(buttons, text='Authenticate and post', command=self.submit).pack(side='left')
        root.bind('<Escape>', lambda event: self.cancel())
        root.bind('<Return>', lambda event: self.submit())
        root.after_idle(self.entry.focus_set)

    def paste(self):
        try:
            value = self.root.clipboard_get().strip()
        except self.tk.TclError:
            self.message.configure(text='Clipboard unavailable. Copy the token again.')
            return
        if not valid_token(value):
            self.message.configure(text='Clipboard does not contain a fine-grained token.')
            return
        self.entry.delete(0, 'end')
        self.entry.insert(0, value)
        self.message.configure(text='Token pasted. Click Authenticate and post to confirm.')

    def submit(self):
        value = self.entry.get().strip()
        if not valid_token(value):
            self.message.configure(text='Enter a valid fine-grained token (github_pat_...).')
            return
        self.result = value
        self.close()

    def cancel(self):
        self.result = None
        self.close()

    def close(self):
        self.entry.delete(0, 'end')
        self.root.destroy()


def ask_token_gui():
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError:
        raise Blocked('TKINTER_UNAVAILABLE_NO_TOKEN_REQUESTED') from None
    try:
        root = tk.Tk()
    except tk.TclError:
        raise Blocked('GUI_UNAVAILABLE_NO_TOKEN_REQUESTED') from None
    try:
        dialog = TokenDialog(root, tk, ttk)
        root.mainloop()
        return dialog.result
    except tk.TclError:
        raise Blocked('GUI_FAILED_NO_POST') from None
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def main():
    try:
        print('CTL API bridge 0.3 / fixed synthetic job only')
        raw = verified_source(api('GET', GET_URL))
        print('GitHub API fetch: PASS / pinned SHA-256: PASS')
        report = execute(raw)
        print('--- SANITIZED API PILOT REPORT ---')
        print(json.dumps(report, indent=2, sort_keys=True))
        token = ask_token_gui()
        if token is None:
            print('POST: SKIPPED. Copy only the report above if needed.')
            return 0
        try:
            cid = publish(report, token)
        except Blocked as exc:
            print('POST: NOT CONFIRMED / ' + str(exc))
            diagnose_post(exc, token)
            print('Check PR #7 before retrying. No automatic retry.')
            return 2
        finally:
            del token
        print('POST: PASS / https://github.com/' + REPO + '/pull/7#issuecomment-' + str(cid))
        return 0
    except (Blocked, EOFError, KeyboardInterrupt) as exc:
        print('BLOCKED: ' + (str(exc) if isinstance(exc, Blocked) else 'CANCELLED'))
        return 2

if __name__ == '__main__':
    raise SystemExit(main())
