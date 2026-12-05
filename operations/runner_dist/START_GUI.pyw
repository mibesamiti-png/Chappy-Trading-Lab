"""GUI entry point with an immediate, supervisor-mediated update check."""
import sys
import os
import json
import stat
import re
import io
import zipfile
import struct
import sqlite3
import csv
from datetime import date, datetime, timezone, timedelta
import base64
import hashlib
import importlib.util
import subprocess
import threading
import queue
import time
import math
import urllib.request
import urllib.error
if __name__ == '__main__' and sys.argv[1:2] == ['--offline-lab-json']:
    # Only this allowlisted generation's adjacent files are loaded in -I mode.
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from app_version import VERSION
from tkinter import messagebox
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog
from desktop import Desktop, ledger_path
from vault import atomic


UPDATE_INTERVAL_MS=120000
UPDATE_MANIFEST_URL='https://raw.githubusercontent.com/mibesamiti-png/Chappy-Trading-Lab/refs/heads/chat/runner-source-releases-20261128/operations/runner_release.json'
UPDATE_MANIFEST_LIMIT=16384
UPDATE_FILE_NAMES=frozenset(('START_GUI.pyw','api_bridge.py','app_version.py','desktop.py','synthetic_mailbox.py','vault.py'))


def update_version_tuple(value):
    if type(value) is not str or not re.fullmatch(r'(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})',value):
        raise ValueError('UPDATE_VERSION_INVALID')
    return tuple(map(int,value.split('.')))


def update_manifest_version(raw):
    if len(raw)>UPDATE_MANIFEST_LIMIT:
        raise ValueError('UPDATE_MANIFEST_LIMIT')
    data=json.loads(raw)
    if (type(data) is not dict or data.get('schema')!=1 or data.get('scope')!='SYNTHETIC_ONLY' or
            type(data.get('min_launcher')) is not int or data['min_launcher']<1 or
            type(data.get('files')) is not dict or set(data['files'])!=UPDATE_FILE_NAMES or
            any(type(v) is not str or not re.fullmatch(r'[0-9a-f]{64}',v) for v in data['files'].values())):
        raise ValueError('UPDATE_MANIFEST_INVALID')
    update_version_tuple(data.get('version'))
    return data['version']


def update_probe(local_version,opener=None):
    start=time.monotonic()
    status=None
    remote=None
    code='FAILED_INTERNAL'
    try:
        local=update_version_tuple(local_version)
        url=UPDATE_MANIFEST_URL+'?ctl_check='+str(time.time_ns())
        request=urllib.request.Request(url,headers={'User-Agent':'Chappy-Trading-Lab-Update-Probe',
                                                     'Cache-Control':'no-cache, no-store',
                                                     'Pragma':'no-cache'})
        if opener is None:
            opener=urllib.request.urlopen
        with opener(request,timeout=8) as response:
            status=response.status
            if status!=200 or response.geturl()!=url:
                raise ValueError('UPDATE_RESPONSE_INVALID')
            remote=update_manifest_version(response.read(UPDATE_MANIFEST_LIMIT+1))
        actual=update_version_tuple(remote)
        code='NEWER' if actual>local else 'SAME' if actual==local else 'REMOTE_OLDER'
    except urllib.error.HTTPError as exc:
        status=exc.code
        code='FAILED_HTTP'
    except (urllib.error.URLError,TimeoutError,OSError):
        code='FAILED_CONNECTION'
    except (ValueError,TypeError,KeyError,RecursionError):
        code='FAILED_MANIFEST'
    except Exception:
        code='FAILED_INTERNAL'
    return {'code':code,'http':status,'local':local_version,'remote':remote,
            'ms':max(0,int((time.monotonic()-start)*1000))}


def update_probe_text(result):
    http='未取得' if result['http'] is None else str(result['http'])
    remote=result['remote'] or '未確認'
    labels={'NEWER':'新版の応答あり（署名検証・適用は起動側）',
            'SAME':'配信応答の版は同一（署名・配信先端は未検証）',
            'REMOTE_OLDER':'配信応答が古い・最新状態未確認',
            'FAILED_HTTP':'HTTPエラー・最新状態未確認',
            'FAILED_CONNECTION':'通信失敗・最新状態未確認',
            'FAILED_MANIFEST':'応答検証失敗・最新状態未確認',
            'FAILED_INTERNAL':'確認失敗・最新状態未確認'}
    return f"更新通信：HTTP {http} / 現在 {result['local']} / 応答 {remote} / {result['ms']/1000:.2f}秒 / {labels[result['code']]}"


class UpdateDesktop(Desktop):
    def __init__(self, *args, **kwargs):
        self.update_probe_busy=False
        self.update_probe_results=queue.Queue()
        self.last_update_probe=None
        super().__init__(*args, **kwargs)
        self.check_now_btn=ttk.Button(self.link_btn.master,text='今すぐ更新確認',command=self.check_now)
        self.check_now_btn.pack(side='right',padx=3)
        if self.session is None or not (self.session/'manual-check-supported').is_file():
            self.log('更新の適用要求には対応した起動プログラムが必要です。')
        self.root.after(1000,self.periodic_update_probe)

    def periodic_update_probe(self):
        if self.closing:
            return
        if self.auto_update.get():
            self.begin_update_probe(False)
        self.root.after(UPDATE_INTERVAL_MS,self.periodic_update_probe)

    def check_now(self):
        if self.closing:
            return
        if not self.auto_update.get():
            self.log('自動更新をONにしてから更新確認を押してください。')
            return
        self.begin_update_probe(True)

    def begin_update_probe(self,manual):
        if self.update_probe_busy:
            if manual:
                self.log('更新通信は既に実行中です。')
            return
        self.update_probe_busy=True
        self.check_now_btn.configure(state='disabled')
        self.log(('手動' if manual else '定期')+'更新確認：GitHubへ通信開始。')
        def run():
            self.update_probe_results.put(update_probe(VERSION))
        threading.Thread(target=run,daemon=True).start()
        self.root.after(100,self.poll_update_probe)

    def poll_update_probe(self):
        if self.closing:
            return
        try:
            result=self.update_probe_results.get_nowait()
        except queue.Empty:
            self.root.after(100,self.poll_update_probe)
            return
        self.update_probe_busy=False
        self.last_update_probe=result
        self.check_now_btn.configure(state='normal')
        self.log(update_probe_text(result))
        if result['code']!='NEWER':
            return
        if not self.auto_update.get():
            self.log('自動更新がOFFのため適用要求は送信しません。')
            return
        if self.session is None or not (self.session/'manual-check-supported').is_file():
            self.log('新版を検出しましたが、起動プログラムが適用要求に未対応です。')
            return
        try:
            pending=self.session/'check-now'
            if pending.exists():
                self.log('新版の更新要求は既に送信済みです。')
                return
            atomic(pending,b'1')
        except OSError:
            self.log('新版の更新要求を送信できません。')
            return
        self.log('新版の更新要求を送信しました。署名検証・取得・適用は起動プログラムが担当します。')


# Local metadata only. Never import a market reader or publish these settings.
ROLES = ('market', 'research')
FORMATS = ('.parquet', '.zip', '.csv', '.sqlite', '.sqlite3', '.db', '.json')
LIMIT = 512
ZIP_LIMIT = 32
SETTINGS_LIMIT = 32768


def drive_allowed(kind, allow_removable=False):
    return kind == 3 or (allow_removable and kind == 2)


def local_folder(value, allow_removable=False):
    p = Path(value)
    if not p.is_absolute() or '..' in p.parts or str(p).startswith(('\\\\', '//')):
        raise ValueError('LOCAL_FOLDER_REQUIRED')
    if os.name == 'nt':
        import ctypes
        get_drive_type = ctypes.windll.kernel32.GetDriveTypeW
        get_drive_type.argtypes = [ctypes.c_wchar_p]
        get_drive_type.restype = ctypes.c_uint
        if not drive_allowed(get_drive_type(str(p.anchor)), allow_removable):
            raise ValueError('LOCAL_DRIVE_REQUIRED' if allow_removable else 'FIXED_DRIVE_REQUIRED')
    for part in p.parts:
        if re.search(r'(^2026$|^2026[_-](?:holdout|test)|holdout|封印)', part, re.I):
            raise ValueError('HOLDOUT_FOLDER_REFUSED')
    for ancestor in reversed((p, *p.parents)):
        info = ancestor.lstat()
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('DIRECTORY_OR_REPARSE_REFUSED')
    return p


def local_zip(value):
    if type(value) is not str or not value or len(value) > 4096:
        raise ValueError('ZIP_PATH_REQUIRED')
    p = Path(value)
    if not p.is_absolute() or '..' in p.parts or p.suffix.lower() != '.zip':
        raise ValueError('LOCAL_ZIP_REQUIRED')
    if re.search(r'2026|holdout|封印', p.name, re.I):
        raise ValueError('HOLDOUT_ZIP_REFUSED')
    local_folder(str(p.parent), allow_removable=True)
    info = p.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ValueError('REGULAR_ZIP_REQUIRED')
    return p


def registration_error(exc):
    if isinstance(exc, FileNotFoundError):
        return 'ファイルまたは親フォルダが見つかりません。'
    if isinstance(exc, PermissionError):
        return 'ファイルまたは親フォルダの参照権限がありません。'
    if isinstance(exc, OSError):
        return 'ファイル属性を取得できません。ドライブの接続状態を確認してください。'
    messages = {
        'ZIP_PATH_REQUIRED': 'ZIPのパスが空か長すぎます。',
        'LOCAL_ZIP_REQUIRED': '絶対パスの.zipファイルを選択してください。',
        'LOCAL_FOLDER_REQUIRED': 'ネットワークパスや相対パスは登録できません。',
        'LOCAL_DRIVE_REQUIRED': 'ローカルの固定・リムーバブルドライブを選択してください。',
        'FIXED_DRIVE_REQUIRED': 'フォルダはローカルの固定ドライブを選択してください。',
        'HOLDOUT_ZIP_REFUSED': 'ZIP名が封印データの除外条件（2026、holdout、封印）に該当しました。',
        'HOLDOUT_FOLDER_REFUSED': '親フォルダ名が封印データの除外条件に該当しました。',
        'DIRECTORY_OR_REPARSE_REFUSED': '親フォルダにリンク、ジャンクション、クラウド等の再解析ポイントがあります。',
        'REGULAR_ZIP_REQUIRED': '通常のファイルではないか、リンク等の再解析ポイントです。',
        'ZIP_LIMIT': 'ZIPの登録上限は32件です。',
        'ZIP_LIMIT_OR_SCHEMA': 'ZIPの登録上限または設定形式が不正です。',
        'SETTINGS_LIMIT': '設定ファイルのサイズ上限を超えました。',
    }
    return messages.get(str(exc), '登録条件を満たしていません。')


def zip_paths(values):
    if type(values) is not list or len(values) > ZIP_LIMIT:
        raise ValueError('ZIP_LIMIT_OR_SCHEMA')
    result = []
    seen = set()
    for value in values:
        p = str(local_zip(value))
        key = os.path.normcase(p)
        if key not in seen:
            seen.add(key)
            result.append(p)
    return result


def inventory(value):
    p = local_folder(value)
    counts = {ext: 0 for ext in FORMATS}
    seen = 0
    truncated = False
    with os.scandir(p) as entries:
        for entry in entries:
            if seen >= LIMIT:
                truncated = True
                break
            seen += 1
            # Names only: no stat/open of entries, no recursion, no ZIP listing.
            if re.search(r'2026|holdout|封印', entry.name, re.I):
                continue
            suffix = Path(entry.name).suffix.lower()
            if suffix in counts:
                counts[suffix] += 1
    return counts, truncated


def read_folders(path):
    try:
        with path.open('rb') as f:
            raw = f.read(SETTINGS_LIMIT + 1)
        if len(raw) > SETTINGS_LIMIT:
            raise ValueError('SETTINGS_LIMIT')
        obj = json.loads(raw)
        if type(obj) is not dict or set(obj) - (set(ROLES) | {'market_zips'}):
            raise ValueError('SETTINGS_SCHEMA')
        if any(type(obj[k]) is not str or not obj[k] or len(obj[k]) > 4096 for k in ROLES if k in obj):
            raise ValueError('SETTINGS_SCHEMA')
        zips = obj.get('market_zips', [])
        if type(zips) is not list or len(zips) > ZIP_LIMIT or any(type(v) is not str or not v or len(v) > 4096 for v in zips):
            raise ValueError('SETTINGS_SCHEMA')
        return obj
    except FileNotFoundError:
        return {}


# Synthetic research pipeline only. No caller-supplied path or real archive is opened.
PROBE_MAX_ARCHIVE = 2 * 1024 * 1024
PROBE_MAX_MEMBER = 512 * 1024
PROBE_MAX_ENTRIES = 128
PROBE_MAX_RATIO = 200
PROBE_PROTOCOL = 'synthetic-zip-period-v1'


def probe_zip_catalog(archive):
    if type(archive) is not bytes or len(archive) > PROBE_MAX_ARCHIVE:
        raise ValueError('PROBE_ARCHIVE_LIMIT')
    with zipfile.ZipFile(io.BytesIO(archive), 'r') as z:
        infos = z.infolist()
        if len(infos) > PROBE_MAX_ENTRIES:
            raise ValueError('PROBE_ENTRY_LIMIT')
        catalog = {}
        total = 0
        for item in infos:
            name = item.filename
            parts = name.rstrip('/').split('/')
            if (not name or '\\' in name or any(not p or p in ('.', '..') or ':' in p for p in parts)
                    or any(ord(c) < 32 for c in name) or item.orig_filename != name):
                raise ValueError('PROBE_UNSAFE_NAME')
            key = name.rstrip('/').casefold()
            if key in catalog:
                raise ValueError('PROBE_DUPLICATE')
            mode = (item.external_attr >> 16) & 0xFFFF
            if (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or item.flag_bits & 1
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError('PROBE_UNSUPPORTED_ENTRY')
            if (item.file_size > PROBE_MAX_MEMBER
                    or item.file_size > PROBE_MAX_RATIO * max(item.compress_size, 1)):
                raise ValueError('PROBE_MEMBER_LIMIT')
            total += item.file_size
            if total > PROBE_MAX_ARCHIVE:
                raise ValueError('PROBE_TOTAL_LIMIT')
            catalog[key] = item
        return catalog


def probe_read_member(archive, name):
    catalog = probe_zip_catalog(archive)
    item = catalog.get(name.casefold())
    if item is None or item.is_dir() or item.filename != name:
        raise ValueError('PROBE_MEMBER_MISSING')
    with zipfile.ZipFile(io.BytesIO(archive), 'r') as z:
        with z.open(item.filename, 'r') as stream:
            result = stream.read(PROBE_MAX_MEMBER + 1)
        if len(result) != item.file_size or len(result) > PROBE_MAX_MEMBER:
            raise ValueError('PROBE_MEMBER_SIZE')
        return result


def probe_period_rows(raw):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8')))
    if reader.fieldnames != ['date', 'value']:
        raise ValueError('PROBE_SCHEMA')
    values = []
    for row in reader:
        if len(values) >= 4096 or None in row:
            raise ValueError('PROBE_ROW_LIMIT')
        day = date.fromisoformat(row['date'])
        if row['date'] != day.isoformat() or not (date(2000, 1, 1) <= day < date(2026, 1, 1)):
            raise ValueError('PROBE_PERIOD_LOCKED')
        if not re.fullmatch(r'-?[0-9]{1,6}', row['value'] or ''):
            raise ValueError('PROBE_VALUE')
        values.append(int(row['value']))
    if not values:
        raise ValueError('PROBE_EMPTY')
    return {'rows': len(values), 'sum': sum(values)}


def probe_fixture():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('synthetic/selected.csv', b'date,value\n2025-01-02,3\n2025-01-03,-1\n2025-01-06,8\n')
        z.writestr('synthetic/other.csv', b'date,value\n2025-01-02,999\n')
    return buffer.getvalue()


def synthetic_zip_probe():
    archive = probe_fixture()
    catalog = probe_zip_catalog(archive)
    selected = probe_read_member(archive, 'synthetic/selected.csv')
    result = probe_period_rows(selected)
    if len(catalog) != 2 or result != {'rows': 3, 'sum': 10}:
        raise ValueError('PROBE_WRONG_RESULT')
    try:
        probe_period_rows(b'date,value\n2026-01-02,1\n')
    except ValueError as exc:
        if str(exc) != 'PROBE_PERIOD_LOCKED':
            raise
    else:
        raise ValueError('PROBE_PERIOD_GATE_FAILED')
    return {'protocol': PROBE_PROTOCOL, 'scope': 'SYNTHETIC_ONLY',
            'entries': len(catalog), 'rows': result['rows'], 'sum': result['sum'],
            'selected_sha256': hashlib.sha256(selected).hexdigest(),
            'period_gate': 'PASS'}


def synthetic_probe_checkpoint(path):
    # Local synthetic receipt only; never use a registered market archive.
    expected = synthetic_zip_probe()
    payload = json.dumps(expected, sort_keys=True).encode('utf-8')
    atomic(path, payload)
    with path.open('rb') as f:
        actual = f.read(4097)
    if actual != payload:
        raise ValueError('PROBE_CHECKPOINT_MISMATCH')
    return expected


PARQUET_VERSION = '26.0.1'
PARQUET_WORKER = r'''
import io, zipfile, json
from datetime import date
import pyarrow as pa
import pyarrow.parquet as pq

assert pa.__version__ == '26.0.1'

def parquet_bytes(days, values):
    b = io.BytesIO()
    pq.write_table(pa.table({'date': pa.array(days, type=pa.date32()),
                            'value': pa.array(values, type=pa.int64())}), b)
    return b.getvalue()

def select(archive, name):
    with zipfile.ZipFile(io.BytesIO(archive), 'r') as z:
        entries = z.infolist()
        assert len(entries) == 2
        assert len({e.filename for e in entries}) == 2
        entry = z.getinfo(name)
        assert entry.file_size <= 512 * 1024
        assert entry.extract_version >= 45
        with z.open(entry) as stream:
            raw = stream.read(512 * 1024 + 1)
        assert len(raw) == entry.file_size
    # Avoid dataset scanner background threads in this bounded worker.
    with pq.ParquetFile(io.BytesIO(raw), pre_buffer=False) as parquet:
        table = parquet.read(use_threads=False)
    assert table.schema.names == ['date', 'value']
    assert table.schema.field('date').type == pa.date32()
    assert table.schema.field('value').type == pa.int64()
    assert 0 < table.num_rows <= 4096
    days = table['date'].to_pylist()
    if not all(d is not None and date(2000, 1, 1) <= d < date(2026, 1, 1) for d in days):
        raise ValueError('PERIOD_LOCKED')
    values = table['value'].to_pylist()
    assert all(v is not None for v in values)
    return (len(values), sum(values))

def archive(days, values):
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w', allowZip64=True, compression=zipfile.ZIP_STORED) as z:
        with z.open('synthetic/selected.parquet', 'w', force_zip64=True) as f:
            f.write(parquet_bytes(days, values))
        z.writestr('synthetic/unused.parquet', b'not parquet')
    return b.getvalue()

assert select(archive([date(2025, 1, 2), date(2025, 12, 31)], [3, 7]),
              'synthetic/selected.parquet') == (2, 10)
try:
    select(archive([date(2025, 12, 31), date(2026, 1, 1)], [3, 7]),
           'synthetic/selected.parquet')
except ValueError as e:
    assert str(e) == 'PERIOD_LOCKED'
else:
    raise RuntimeError('PERIOD_GATE_FAILED')
print(json.dumps({'scope': 'SYNTHETIC_ONLY', 'version': pa.__version__,
                  'rows': 2, 'sum': 10, 'zip64_member': True, 'period_gate': 'PASS'}))
'''


def parquet_env():
    # No inherited GitHub credentials, Python injection, or pip index overrides.
    allowed = {'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'TEMP', 'TMP',
               'TMPDIR', 'PATH', 'PATHEXT', 'HOME', 'USERPROFILE', 'LOCALAPPDATA',
               'APPDATA', 'LANG', 'LC_ALL', 'PROGRAMDATA'}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env['PIP_CONFIG_FILE'] = os.devnull
    return env


def parquet_command(executable, args, cwd, timeout, capture=False):
    completed = subprocess.run([str(executable), '-I', *args], cwd=str(cwd),
                               env=parquet_env(), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=timeout, check=True,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return completed.stdout if capture else None


def parquet_runtime(parent, install):
    parent = local_folder(str(parent))
    target = parent / 'ctl_pyarrow_26_0_1'
    marker = target / 'ctl-owned.txt'
    python = target / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not target.exists():
        if not install:
            raise ValueError('PARQUET_NOT_INSTALLED')
        target.mkdir()
        marker.write_bytes(b'CTL_PYARROW_26_0_1\n')
    local_folder(str(target))
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size != len(b'CTL_PYARROW_26_0_1\n'):
        raise ValueError('PARQUET_UNOWNED_ENV')
    if marker.read_bytes() != b'CTL_PYARROW_26_0_1\n':
        raise ValueError('PARQUET_UNOWNED_ENV')
    if install:
        base = Path(sys.executable)
        if base.name.lower() == 'pythonw.exe':
            base = base.with_name('python.exe')
        if not base.is_file():
            raise ValueError('PARQUET_PYTHON_MISSING')
        if not python.is_file():
            parquet_command(base, ['-m', 'venv', '--copies', str(target)], parent, 120)
        parquet_command(python, ['-m', 'pip', '--isolated', '--disable-pip-version-check',
                        'install', '--index-url', 'https://pypi.org/simple',
                        '--only-binary=:all:', '--no-input', '--no-cache-dir',
                        'pyarrow==' + PARQUET_VERSION], parent, 600)
    if not python.is_file():
        raise ValueError('PARQUET_NOT_INSTALLED')
    raw = parquet_command(python, ['-c', PARQUET_WORKER], parent, 120, capture=True)
    expected = {'scope': 'SYNTHETIC_ONLY', 'version': PARQUET_VERSION, 'rows': 2,
                'sum': 10, 'zip64_member': True, 'period_gate': 'PASS'}
    if len(raw) > 4096 or json.loads(raw) != expected:
        raise ValueError('PARQUET_BAD_RECEIPT')
    receipt = parent / 'synthetic_parquet_probe.local.json'
    payload = json.dumps(expected, sort_keys=True).encode('utf-8')
    atomic(receipt, payload)
    with receipt.open('rb') as f:
        if f.read(4097) != payload:
            raise ValueError('PARQUET_RECEIPT_MISMATCH')
    return expected


# Real ZIP catalog: metadata only, no member/local-header reads.
CATALOG_MAX_BYTES = 128 * 1024**3
CATALOG_MAX_DIRECTORY = 32 * 1024**2
CATALOG_MAX_ENTRIES = 50000
CATALOG_MAX_TOTAL_ENTRIES = 100000
CATALOG_MAX_RECEIPT = 16 * 1024**2


def catalog_bounds(f):
    f.seek(0, 2)
    size = f.tell()
    if not 22 <= size <= CATALOG_MAX_BYTES:
        raise ValueError('CATALOG_SIZE')
    f.seek(size - 22)
    end = f.read(22)
    sig, disk, cd_disk, n_disk, n, cd_size, cd_offset, comment = struct.unpack('<4s4H2IH', end)
    if sig != b'PK\x05\x06' or comment or disk or cd_disk:
        raise ValueError('CATALOG_END_UNSUPPORTED')
    end_offset = size - 22
    zip64 = n == 0xffff or n_disk == 0xffff or cd_size == 0xffffffff or cd_offset == 0xffffffff
    # In an ordinary ZIP, the declared directory must end exactly at EOCD.
    # In a ZIP64 archive the locator is at a fixed offset before EOCD.
    if zip64 or cd_offset + cd_size != end_offset:
        if size < 98:
            raise ValueError('CATALOG_ZIP64')
        f.seek(end_offset - 20)
        locator = f.read(20)
        sig, disk, record, disks = struct.unpack('<4sIQI', locator)
        if sig != b'PK\x06\x07' or disk or disks != 1 or record != end_offset - 76:
            raise ValueError('CATALOG_ZIP64')
        f.seek(record)
        sig, length, made, needed, disk, cd_disk, nd, count, length_cd, offset_cd = struct.unpack('<4sQ2H2I4Q', f.read(56))
        if sig != b'PK\x06\x06' or length != 44 or disk or cd_disk or nd != count:
            raise ValueError('CATALOG_ZIP64')
        for old, new, sentinel in ((n_disk, nd, 0xffff), (n, count, 0xffff),
                                    (cd_size, length_cd, 0xffffffff), (cd_offset, offset_cd, 0xffffffff)):
            if old != sentinel and old != new:
                raise ValueError('CATALOG_ZIP64')
        n, n_disk, cd_size, cd_offset = count, nd, length_cd, offset_cd
        end_offset = record
        zip64 = True
    if n != n_disk or not 1 <= n <= CATALOG_MAX_ENTRIES or not 46*n <= cd_size <= CATALOG_MAX_DIRECTORY:
        raise ValueError('CATALOG_DIRECTORY_LIMIT')
    if cd_offset + cd_size != end_offset:
        raise ValueError('CATALOG_DIRECTORY_OFFSET')
    return size, cd_offset, n, zip64


class CatalogView:
    """Seekable view of the original file: refuse any read outside the central directory/tail."""
    def __init__(self, file, lower, upper):
        self.file, self.lower, self.upper = file, lower, upper

    def seek(self, offset, whence=0):
        return self.file.seek(offset, whence)

    def tell(self):
        return self.file.tell()

    def read(self, count=-1):
        pos = self.tell()
        if count == -1:
            count = self.upper - pos
        if pos < self.lower or count < 0 or pos + count > self.upper:
            raise ValueError('CATALOG_PAYLOAD_READ_REFUSED')
        return self.file.read(count)

    def seekable(self):
        return True


def catalog_file(value):
    path = local_zip(value)
    before = path.stat()
    with path.open('rb') as f:
        opened = os.fstat(f.fileno())
        def identity(info):
            return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        if identity(before) != identity(opened):
            raise ValueError('CATALOG_CHANGED')
        size, start, count, is64 = catalog_bounds(f)
        if size != opened.st_size:
            raise ValueError('CATALOG_CHANGED')
        # ZipFile constructor only, never open/read/extract a member.
        with zipfile.ZipFile(CatalogView(f, start, size), 'r') as z:
            if z.start_dir != start or len(z.infolist()) != count:
                raise ValueError('CATALOG_COUNT')
            seen = set()
            candidates = []
            locked = 0
            other = 0
            for item in z.infolist():
                name = item.filename
                parts = name.rstrip('/').split('/')
                if (not name or len(name) > 1024 or '\\' in name or
                        any(not p or p in ('.', '..') or ':' in p for p in parts) or
                        any(ord(c) < 32 for c in name) or item.orig_filename != name):
                    raise ValueError('CATALOG_UNSAFE_NAME')
                key = name.rstrip('/').casefold()
                if key in seen:
                    raise ValueError('CATALOG_DUPLICATE')
                seen.add(key)
                mode = (item.external_attr >> 16) & 0xffff
                if (item.flag_bits & 1 or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)
                        or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                        or item.header_offset < 0 or item.header_offset >= start
                        or item.compress_size < 0 or item.compress_size > start - item.header_offset):
                    raise ValueError('CATALOG_UNSUPPORTED_ENTRY')
                if re.search(r'2026|holdout|封印', name, re.I):
                    locked += 1
                    continue
                if item.is_dir() or not name.lower().endswith('.parquet'):
                    other += 1
                    continue
                # A filename or size never authorizes research access.
                candidates.append({'member': name, 'size': item.file_size,
                                   'compressed': item.compress_size, 'crc32': item.CRC,
                                   'access': 'LOCKED_UNVERIFIED_PERIOD'})
        if identity(os.fstat(f.fileno())) != identity(opened) or identity(path.stat()) != identity(opened):
            raise ValueError('CATALOG_CHANGED')
    return {'archive': str(path), 'size': size, 'mtime_ns': opened.st_mtime_ns,
            'zip64_directory': is64, 'entries': count, 'locked_names': locked,
            'other': other, 'parquet_candidates': candidates}


def catalog_registered(parent):
    parent = local_folder(str(parent))
    config = read_folders(parent / 'research_folders.local.json')
    paths = zip_paths(config.get('market_zips', []))
    if not paths:
        raise ValueError('CATALOG_NO_ZIP')
    results = []
    total = 0
    for path in paths:
        result = catalog_file(path)
        total += result['entries']
        if total > CATALOG_MAX_TOTAL_ENTRIES:
            raise ValueError('CATALOG_TOTAL_LIMIT')
        results.append(result)
    receipt = {'schema': 1, 'scope': 'LOCAL_METADATA_ONLY', 'member_reads': 0,
               'research_access': 'LOCKED', 'archives': results}
    raw = json.dumps(receipt, ensure_ascii=False, sort_keys=True).encode('utf-8')
    if len(raw) > CATALOG_MAX_RECEIPT:
        raise ValueError('CATALOG_RECEIPT_LIMIT')
    dest = parent / 'market_zip_catalog.local.json'
    atomic(dest, raw)
    with dest.open('rb') as f:
        if f.read(CATALOG_MAX_RECEIPT + 1) != raw:
            raise ValueError('CATALOG_RECEIPT_MISMATCH')
    return len(results), total, sum(len(a['parquet_candidates']) for a in results)


SELECTION_MAX = 128


def load_market_candidates(parent):
    parent = local_folder(str(parent))
    paths = zip_paths(read_folders(parent / 'research_folders.local.json').get('market_zips', []))
    with (parent / 'market_zip_catalog.local.json').open('rb') as f:
        raw = f.read(CATALOG_MAX_RECEIPT + 1)
    if len(raw) > CATALOG_MAX_RECEIPT:
        raise ValueError('SELECTION_CATALOG_LIMIT')
    catalog = json.loads(raw)
    if (type(catalog) is not dict or catalog.get('schema') != 1 or
            catalog.get('scope') != 'LOCAL_METADATA_ONLY' or catalog.get('member_reads') != 0 or
            catalog.get('research_access') != 'LOCKED' or type(catalog.get('archives')) is not list):
        raise ValueError('SELECTION_CATALOG_INVALID')
    archives = catalog['archives']
    if not paths or [a['archive'] for a in archives] != paths:
        raise ValueError('SELECTION_CATALOG_STALE')
    rows = []
    seen = set()
    for idx, a in enumerate(archives):
        info = local_zip(a['archive']).stat()
        if info.st_size != a['size'] or info.st_mtime_ns != a['mtime_ns']:
            raise ValueError('SELECTION_CATALOG_STALE')
        candidates = a['parquet_candidates']
        if type(candidates) is not list or len(candidates) > CATALOG_MAX_ENTRIES:
            raise ValueError('SELECTION_CATALOG_INVALID')
        for entry in candidates:
            name = entry['member']
            if (type(name) is not str or not name.lower().endswith('.parquet') or len(name) > 1024 or
                    '\\' in name or any(p in ('', '.', '..') or ':' in p for p in name.split('/')) or
                    any(ord(c) < 32 for c in name) or re.search(r'2026|holdout|封印', name, re.I) or
                    entry['access'] != 'LOCKED_UNVERIFIED_PERIOD' or type(entry['size']) is not int or
                    entry['size'] < 0):
                raise ValueError('SELECTION_CATALOG_INVALID')
            key = (idx, name.casefold())
            if key in seen or len(rows) >= CATALOG_MAX_TOTAL_ENTRIES:
                raise ValueError('SELECTION_CATALOG_INVALID')
            seen.add(key)
            rows.append({'archive_index': idx, 'member': name, 'size': entry['size']})
    return hashlib.sha256(raw).hexdigest(), rows


def save_market_selection(parent, catalog_hash, selected):
    current_hash, rows = load_market_candidates(parent)
    if current_hash != catalog_hash:
        raise ValueError('SELECTION_CATALOG_STALE')
    if not 1 <= len(selected) <= SELECTION_MAX:
        raise ValueError('SELECTION_LIMIT')
    keys = [(r['archive_index'], r['member']) for r in selected]
    current = {(r['archive_index'], r['member']): r for r in rows}
    if len(set(keys)) != len(keys) or any(k not in current for k in keys):
        raise ValueError('SELECTION_INVALID')
    receipt = {'schema': 1, 'catalog_sha256': current_hash,
               'scope': 'LOCAL_SELECTION_ONLY', 'research_access': 'LOCKED',
               'member_reads': 0, 'selected': [current[k] for k in keys]}
    raw = json.dumps(receipt, ensure_ascii=False, sort_keys=True).encode('utf-8')
    dest = parent / 'market_selection.local.json'
    atomic(dest, raw)
    with dest.open('rb') as f:
        if f.read(len(raw) + 1) != raw:
            raise ValueError('SELECTION_RECEIPT_MISMATCH')
    return len(keys)


def auto_market_batch(rows, mode, count, seed, batch_index):
    """Metadata-only selection, reproducible across input order and Python versions."""
    if mode not in ('seeded', 'sequential') or type(count) is not int or not 1 <= count <= SELECTION_MAX:
        raise ValueError('AUTO_SELECTION_POLICY')
    if type(seed) is not int or not 0 <= seed < 2**64 or type(batch_index) is not int or batch_index < 0:
        raise ValueError('AUTO_SELECTION_RANGE')
    if not rows or len(rows) > CATALOG_MAX_TOTAL_ENTRIES:
        raise ValueError('AUTO_SELECTION_EMPTY')
    keys = [(r['archive_index'], r['member']) for r in rows]
    if len(set(keys)) != len(keys):
        raise ValueError('AUTO_SELECTION_DUPLICATE')
    def key(r):
        return (r['archive_index'], r['member'])
    def rank(r):
        encoded = json.dumps([seed, *key(r)], ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        return (hashlib.sha256(encoded).digest(), key(r))
    order = sorted(rows, key=rank if mode == 'seeded' else key)
    start = batch_index * count
    if start >= len(order):
        raise ValueError('AUTO_SELECTION_END')
    selected = order[start:start+count]
    plan = {'algorithm': 'sha256-rank-v1' if mode == 'seeded' else 'archive-member-order-v1',
            'mode': mode, 'seed': seed if mode == 'seeded' else 0,
            'batch_size': count, 'batch_index': batch_index,
            'universe_size': len(order), 'selected_count': len(selected),
            'next_batch': batch_index+1 if start+count < len(order) else None,
            'reason': 'PRECOMMITTED_METADATA_SAMPLE' if mode == 'seeded' else 'ORDERED_METADATA_COVERAGE'}
    return selected, plan


def save_auto_market_batch(parent, catalog_hash, mode, count, seed, batch_index):
    current_hash, rows = load_market_candidates(parent)
    if current_hash != catalog_hash:
        raise ValueError('SELECTION_CATALOG_STALE')
    selected, plan = auto_market_batch(rows, mode, count, seed, batch_index)
    receipt = {'schema': 1, 'catalog_sha256': current_hash,
               'scope': 'LOCAL_SELECTION_ONLY', 'research_access': 'LOCKED',
               'member_reads': 0, 'selected': selected, 'selection_plan': plan}
    raw = json.dumps(receipt, ensure_ascii=False, sort_keys=True).encode('utf-8')
    dest = parent / 'market_auto_selection.local.json'
    atomic(dest, raw)
    with dest.open('rb') as f:
        if f.read(len(raw)+1) != raw:
            raise ValueError('SELECTION_RECEIPT_MISMATCH')
    return plan


PLAN_FILE = 'market_research_plan.local.json'
PLAN_LIMIT = 8192


def plan_read(parent):
    digest, rows = load_market_candidates(parent)
    with (parent / PLAN_FILE).open('rb') as f:
        raw = f.read(PLAN_LIMIT+1)
    if len(raw) > PLAN_LIMIT:
        raise ValueError('PLAN_LIMIT')
    p = json.loads(raw)
    if type(p) is not dict or p.get('schema') != 1 or p.get('scope') != 'METADATA_PLANNING_ONLY' or p.get('research_access') != 'LOCKED' or p.get('member_reads') != 0:
        raise ValueError('PLAN_INVALID')
    if p.get('catalog_sha256') != digest or p.get('universe_size') != len(rows):
        raise ValueError('PLAN_STALE')
    mode, count, seed = p['mode'], p['batch_size'], p['seed']
    _, expected = auto_market_batch(rows, mode, count, seed, 0)
    total = (len(rows)+count-1)//count
    next_batch = p['next_batch']
    if type(next_batch) is not int or not 0 <= next_batch <= total or p['total_batches'] != total or p['algorithm'] != expected['algorithm'] or p['reason'] != expected['reason']:
        raise ValueError('PLAN_INVALID')
    if p['prepared_count'] != min(next_batch*count,len(rows)) or p['status'] != ('COMPLETE' if next_batch == total else 'READY'):
        raise ValueError('PLAN_INVALID')
    if p.get('executed_count') != 0:
        raise ValueError('PLAN_INVALID')
    return p


def plan_write(parent, p):
    raw=json.dumps(p, ensure_ascii=False, sort_keys=True).encode('utf-8')
    if len(raw) > PLAN_LIMIT:
        raise ValueError('PLAN_LIMIT')
    dest=parent / PLAN_FILE
    atomic(dest,raw)
    with dest.open('rb') as f:
        if f.read(PLAN_LIMIT+1) != raw:
            raise ValueError('PLAN_SAVE_FAILED')


def plan_create(parent, digest, mode, count, seed):
    current,rows=load_market_candidates(parent)
    if current != digest:
        raise ValueError('PLAN_STALE')
    if (parent / PLAN_FILE).exists():
        raise ValueError('PLAN_EXISTS')
    _,sel=auto_market_batch(rows,mode,count,seed,0)
    p={'schema':1,'scope':'METADATA_PLANNING_ONLY','research_access':'LOCKED',
       'member_reads':0,'catalog_sha256':current,'universe_size':len(rows),
       'mode':mode,'batch_size':count,'seed':sel['seed'],'algorithm':sel['algorithm'],
       'reason':sel['reason'],'total_batches':(len(rows)+count-1)//count,
       'next_batch':0,'prepared_count':0,'executed_count':0,'status':'READY'}
    plan_write(parent,p)
    return plan_read(parent)


def plan_step(parent):
    p=plan_read(parent)
    if p['status']=='COMPLETE':
        return p
    # Persist candidate receipt first. If interrupted before cursor commit, retrying
    # the same batch recreates identical receipt, not a second execution.
    result=save_auto_market_batch(parent,p['catalog_sha256'],p['mode'],
                                  p['batch_size'],p['seed'],p['next_batch'])
    p['next_batch']+=1
    p['prepared_count']+=result['selected_count']
    p['status']='COMPLETE' if p['next_batch']==p['total_batches'] else 'READY'
    plan_write(parent,p)
    return plan_read(parent)


OHLCV_WORKER = r'''
import io, json, zipfile, time
from datetime import datetime, timezone, timedelta
import pyarrow as pa
import pyarrow.parquet as pq
from collections import Counter

def audit(table):
    assert table.schema.names == ['timestamp', 'open', 'high', 'low', 'close', 'volume']
    assert table.schema.field('timestamp').type == pa.timestamp('us', tz='UTC')
    assert all(table.schema.field(n).type == pa.int64() for n in ('open','high','low','close','volume'))
    assert 0 < table.num_rows <= 4096
    # Convert UTC microseconds explicitly; avoid OS timezone database dependency.
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    ticks = table['timestamp'].cast(pa.int64()).to_pylist()
    rows = table.drop(['timestamp']).to_pylist()
    for row, tick in zip(rows, ticks):
        row['timestamp'] = None if tick is None else epoch + timedelta(microseconds=tick)
    # Artificial data only: never inspect a real mixed-period member.
    if any(r['timestamp'] is None or r['timestamp'].year >= 2026 or r['timestamp'].year < 2000 for r in rows):
        raise ValueError('PERIOD_LOCKED')
    counts = Counter()
    seen = set()
    prev = None
    for row in rows:
        t = row['timestamp']
        if t in seen:
            counts['duplicates'] += 1
        seen.add(t)
        if prev is not None and t < prev:
            counts['out_of_order'] += 1
        # Gaps within the same UTC day only; not a trading-session calendar.
        if prev is not None and t.date() == prev.date() and t > prev:
            delta = int((t-prev).total_seconds())
            if delta > 60:
                counts['gap_minutes'] += delta // 60 - 1
        prev = t
        if t.second or t.microsecond:
            counts['off_minute'] += 1
        o,h,l,c,v = (row[k] for k in ('open','high','low','close','volume'))
        if None in (o,h,l,c,v):
            counts['null_rows'] += 1
        elif min(o,h,l,c) <= 0 or h < max(o,l,c) or l > min(o,h,c) or v < 0:
            counts['invalid_ohlcv'] += 1
    return {k: counts[k] for k in ('duplicates','out_of_order','gap_minutes','off_minute','null_rows','invalid_ohlcv')}

def make(times, values):
    table = pa.table({'timestamp':pa.array(times, type=pa.timestamp('us', tz='UTC')),
                      **{k:pa.array([r[i] for r in values], type=pa.int64()) for i,k in enumerate(('open','high','low','close','volume'))}})
    b = io.BytesIO()
    pq.write_table(table,b)
    return b.getvalue()

def fixture(times, values):
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w',compression=zipfile.ZIP_STORED) as z:
        z.writestr('synthetic/one.parquet',make(times,values))
        z.writestr('synthetic/unused.parquet',b'not parquet')
    return b.getvalue()

def selected(archive):
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        item=z.getinfo('synthetic/one.parquet')
        assert item.file_size <= 512*1024
        with z.open(item) as f:
            raw=f.read(512*1024+1)
        assert len(raw)==item.file_size
    with pq.ParquetFile(io.BytesIO(raw),pre_buffer=False) as p:
        return audit(p.read(use_threads=False))

def t(m,sec=0):
    return datetime(2025,1,2,14,m,sec,tzinfo=timezone.utc)
valid=(10,12,9,11,3)
start=time.perf_counter_ns()
result=selected(fixture([t(0),t(1),t(1),t(4),t(3),t(5,1)],
                        [valid,valid,valid,(10,8,9,11,3),valid,(10,12,None,11,3)]))
assert result=={'duplicates':1,'out_of_order':1,'gap_minutes':3,'off_minute':1,'null_rows':1,'invalid_ohlcv':1},result
assert selected(fixture([t(0),t(1)],[valid,valid]))==dict.fromkeys(result,0)
try:
    selected(fixture([t(0),datetime(2026,1,1,tzinfo=timezone.utc)],[valid,valid]))
except ValueError as exc:
    assert str(exc)=='PERIOD_LOCKED'
else:
    raise RuntimeError('PERIOD_GATE_FAILED')
print(json.dumps({'scope':'SYNTHETIC_ONLY','audit':result,'period_gate':'PASS',
                  'elapsed_ms':(time.perf_counter_ns()-start)//1000000,
                  'arrow_allocated_bytes_at_end':pa.total_allocated_bytes()}))
'''


def synthetic_ohlcv_checkpoint(parent):
    parent = local_folder(str(parent))
    target = parent / 'ctl_pyarrow_26_0_1'
    local_folder(str(target))
    marker = target / 'ctl-owned.txt'
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size != len(b'CTL_PYARROW_26_0_1\n') or marker.read_bytes() != b'CTL_PYARROW_26_0_1\n':
        raise ValueError('PARQUET_UNOWNED_ENV')
    python = target / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not python.is_file():
        raise ValueError('PARQUET_NOT_INSTALLED')
    raw = parquet_command(python, ['-c', OHLCV_WORKER], parent, 120, capture=True)
    if len(raw) > 4096:
        raise ValueError('OHLCV_RECEIPT_LIMIT')
    receipt = json.loads(raw)
    expected = {'duplicates':1,'out_of_order':1,'gap_minutes':3,'off_minute':1,'null_rows':1,'invalid_ohlcv':1}
    if (receipt.get('scope') != 'SYNTHETIC_ONLY' or receipt.get('period_gate') != 'PASS' or receipt.get('audit') != expected):
        raise ValueError('OHLCV_RECEIPT_INVALID')
    dest = parent / 'synthetic_ohlcv_probe.local.json'
    atomic(dest, raw)
    with dest.open('rb') as f:
        if f.read(4097) != raw:
            raise ValueError('OHLCV_RECEIPT_MISMATCH')
    return receipt


SYNTH_RUN_FILE = 'synthetic_research_run.local.json'
SYNTH_RUN_TASKS = ('zip_access', 'ohlcv_audit', 'aggregation')
SYNTH_RUN_PROTOCOL = 'synthetic-research-execution-v1'
SYNTH_RUN_LIMIT = 16384


def synthetic_aggregation():
    # Fixed invented observations: two independent sessions, no imputation.
    sessions = ((1,2,3,4,5,6), (7,8,9,10))
    totals = []
    dropped = 0
    for session in sessions:
        for start in range(0,len(session),3):
            window = session[start:start+3]
            if len(window) != 3:
                dropped += len(window)
                continue
            totals.append(sum(window))
    if totals != [6,15,24] or dropped != 1:
        raise ValueError('SYNTH_AGGREGATION_FAILED')
    return {'window':3,'windows':len(totals),'sum':sum(totals),'discarded_incomplete':dropped}


def synthetic_run_expected():
    return {'zip_access':{'rows':3,'sum':10,'period_gate':'PASS'},
            'ohlcv_audit':{'duplicates':1,'out_of_order':1,'gap_minutes':3,'off_minute':1,'null_rows':1,'invalid_ohlcv':1,'period_gate':'PASS'},
            'aggregation':{'window':3,'windows':3,'sum':45,'discarded_incomplete':1}}


def synthetic_run_read(parent):
    parent=local_folder(str(parent))
    dest=parent / SYNTH_RUN_FILE
    if not dest.exists():
        return {'schema':1,'protocol':SYNTH_RUN_PROTOCOL,'scope':'SYNTHETIC_ONLY',
                'market_member_reads':0,'results':{},'status':'READY'}
    with dest.open('rb') as f:
        raw=f.read(SYNTH_RUN_LIMIT+1)
    if len(raw)>SYNTH_RUN_LIMIT:
        raise ValueError('SYNTH_RUN_LIMIT')
    state=json.loads(raw)
    if (type(state) is not dict or state.get('schema')!=1 or state.get('protocol')!=SYNTH_RUN_PROTOCOL or
            state.get('scope')!='SYNTHETIC_ONLY' or state.get('market_member_reads')!=0 or type(state.get('results')) is not dict):
        raise ValueError('SYNTH_RUN_INVALID')
    results=state['results']
    expected=synthetic_run_expected()
    if set(results)!=set(SYNTH_RUN_TASKS[:len(results)]) or any(results[k]!=expected[k] for k in results):
        raise ValueError('SYNTH_RUN_INVALID')
    if state.get('status')!=('COMPLETE' if len(results)==len(SYNTH_RUN_TASKS) else 'READY'):
        raise ValueError('SYNTH_RUN_INVALID')
    return state


def synthetic_run_write(parent,state):
    raw=json.dumps(state,sort_keys=True).encode('utf-8')
    if len(raw)>SYNTH_RUN_LIMIT:
        raise ValueError('SYNTH_RUN_LIMIT')
    dest=parent / SYNTH_RUN_FILE
    atomic(dest,raw)
    with dest.open('rb') as f:
        if f.read(SYNTH_RUN_LIMIT+1)!=raw:
            raise ValueError('SYNTH_RUN_SAVE_FAILED')


def synthetic_run_execute(parent, notify=lambda *_: None):
    parent=local_folder(str(parent))
    state=synthetic_run_read(parent)
    expected=synthetic_run_expected()
    for name in SYNTH_RUN_TASKS:
        if name in state['results']:
            continue
        if name=='zip_access':
            receipt=synthetic_probe_checkpoint(parent / 'synthetic_zip_probe.local.json')
            result={k:receipt[k] for k in ('rows','sum','period_gate')}
        elif name=='ohlcv_audit':
            receipt=synthetic_ohlcv_checkpoint(parent)
            result={**receipt['audit'],'period_gate':receipt['period_gate']}
        else:
            result=synthetic_aggregation()
        if result!=expected[name]:
            raise ValueError('SYNTH_RUN_RESULT_MISMATCH')
        state['results'][name]=result
        state['status']='COMPLETE' if len(state['results'])==len(SYNTH_RUN_TASKS) else 'READY'
        synthetic_run_write(parent,state)
        state=synthetic_run_read(parent)
        notify(len(state['results']),len(SYNTH_RUN_TASKS))
    return state


# Existing research index schema only. Never query application tables.
INDEX_NAME = 'hf_light_index.sqlite'
INDEX_MAX_BYTES = 64*1024**2
INDEX_MAX_OBJECTS = 64
INDEX_RECEIPT_LIMIT = 32768


def index_file_metadata(value):
    path=Path(value)
    if path.name.lower()!=INDEX_NAME:
        raise ValueError('INDEX_NAME_REQUIRED')
    local_folder(str(path.parent))
    info=path.lstat()
    if (not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode) or
            getattr(info,'st_file_attributes',0)&0x400 or not 100<=info.st_size<=INDEX_MAX_BYTES):
        raise ValueError('INDEX_FILE_REFUSED')
    # An immutable SQLite reader must not silently ignore a live journal/WAL.
    for suffix in ('-wal','-shm','-journal'):
        try:
            Path(str(path)+suffix).lstat()
        except FileNotFoundError:
            continue
        raise ValueError('INDEX_SIDECAR_REFUSED')
    return path,(info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)


def index_schema_authorizer(action, arg1, arg2, database, source):
    if action==sqlite3.SQLITE_SELECT and source is None:
        return sqlite3.SQLITE_OK
    if (action==sqlite3.SQLITE_READ and arg1 in ('sqlite_master','sqlite_schema')
            and arg2 in ('name','type') and database=='main' and source is None):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def existing_index_probe(parent,value):
    parent=local_folder(str(parent))
    path,before=index_file_metadata(value)
    connection=sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True,timeout=1)
    try:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('PRAGMA trusted_schema=OFF')
        connection.set_authorizer(index_schema_authorizer)
        rows=connection.execute(
            "SELECT name,type FROM main.sqlite_schema WHERE type IN ('table','view') ORDER BY name LIMIT 65"
        ).fetchall()
    finally:
        connection.close()
    if index_file_metadata(str(path))[1]!=before:
        raise ValueError('INDEX_CHANGED')
    if not 1<=len(rows)<=INDEX_MAX_OBJECTS:
        raise ValueError('INDEX_SCHEMA_LIMIT')
    objects=[]
    for name,kind in rows:
        if (type(name) is not str or not 1<=len(name)<=128 or
                any(ord(c)<32 for c in name) or kind not in ('table','view')):
            raise ValueError('INDEX_SCHEMA_REFUSED')
        # Do not disclose explicitly reserved object names.
        if not re.search(r'2026|holdout|封印',name,re.I):
            objects.append({'name':name,'kind':kind})
    receipt={'schema':1,'scope':'LOCAL_SCHEMA_ONLY','source':str(path),
             'size':before[2],'mtime_ns':before[3],
             'objects':objects,'reserved_objects_omitted':len(rows)-len(objects),
             'application_table_queries':0,'market_member_reads':0,
             'development_period':'UNVERIFIED','research_access':'LOCKED'}
    raw=json.dumps(receipt,ensure_ascii=False,sort_keys=True).encode('utf-8')
    if len(raw)>INDEX_RECEIPT_LIMIT:
        raise ValueError('INDEX_RECEIPT_LIMIT')
    dest=parent/'existing_research_index.local.json'
    atomic(dest,raw)
    with dest.open('rb') as f:
        if f.read(INDEX_RECEIPT_LIMIT+1)!=raw:
            raise ValueError('INDEX_RECEIPT_MISMATCH')
    return receipt


# Schema mapping is advisory, never an authority for data access.
INDEX_MAP_LIMIT=512*1024
INDEX_MAP_TABLES=('symbols','monthly_coverage','calendar','session_quality',
                  'largest_intraday_gaps','shared_gap_candidates','archive_status',
                  'evidence_sources','official_events','outside_session','run_metadata')


def index_column_authorizer(action,arg1,arg2,database,source):
    # Only exact schema operations; no application table reads, virtual table
    # queries, schema SQL text, views, functions, writes or ATTACH.
    if action==sqlite3.SQLITE_PRAGMA and arg1=='table_xinfo' and arg2 in INDEX_MAP_TABLES and database=='main' and source is None:
        return sqlite3.SQLITE_OK
    return index_schema_authorizer(action,arg1,arg2,database,source)


def candidate_filename_symbols(rows):
    # Naming convention observed in the local GUI, not a verified ticker join.
    by_symbol={}
    unrecognized=0
    for row in rows:
        name=row['member']
        match=re.fullmatch(r'([A-Za-z0-9][A-Za-z0-9._-]{0,19})_clean_1min\.parquet',name.rsplit('/',1)[-1])
        if not match:
            unrecognized+=1
            continue
        symbol=match.group(1).upper()
        by_symbol.setdefault(symbol,[]).append({'archive_index':row['archive_index'],'member':name})
    unique={symbol:items[0] for symbol,items in sorted(by_symbol.items()) if len(items)==1}
    ambiguous=sum(len(items) for items in by_symbol.values() if len(items)>1)
    return unique,ambiguous,unrecognized


def index_column_map(parent):
    parent=local_folder(str(parent))
    dest=parent/'existing_research_index.local.json'
    with dest.open('rb') as f:
        raw=f.read(INDEX_RECEIPT_LIMIT+1)
    if len(raw)>INDEX_RECEIPT_LIMIT:
        raise ValueError('INDEX_RECEIPT_LIMIT')
    receipt=json.loads(raw)
    if (type(receipt) is not dict or receipt.get('schema')!=1 or
            receipt.get('scope')!='LOCAL_SCHEMA_ONLY' or receipt.get('research_access')!='LOCKED' or
            receipt.get('application_table_queries')!=0 or receipt.get('market_member_reads')!=0):
        raise ValueError('INDEX_RECEIPT_INVALID')
    path,before=index_file_metadata(receipt['source'])
    if before[2]!=receipt['size'] or before[3]!=receipt['mtime_ns']:
        raise ValueError('INDEX_CHANGED')
    digest,rows=load_market_candidates(parent)
    candidates,ambiguous,unknown=candidate_filename_symbols(rows)
    connection=sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True,timeout=1)
    schemas={}
    try:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('PRAGMA trusted_schema=OFF')
        connection.set_authorizer(index_column_authorizer)
        actual=connection.execute("SELECT name,type FROM main.sqlite_schema WHERE type IN ('table','view') ORDER BY name LIMIT 65").fetchall()
        if len(actual)>INDEX_MAX_OBJECTS:
            raise ValueError('INDEX_SCHEMA_LIMIT')
        table_names={name for name,kind in actual if kind=='table'}
        for name in INDEX_MAP_TABLES:
            if name not in table_names:
                continue
            # Names are from the fixed allowlist, not user-controlled SQL.
            columns=connection.execute('PRAGMA main.table_xinfo("'+name+'")').fetchall()
            if not 1<=len(columns)<=128:
                raise ValueError('INDEX_COLUMN_LIMIT')
            safe=[]
            for cid,col,decl,notnull,default,pk,hidden in columns:
                if (type(col) is not str or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,127}',col)
                        or type(decl) is not str or len(decl)>80 or any(ord(c)<32 for c in decl)):
                    raise ValueError('INDEX_COLUMN_REFUSED')
                # Never save default expressions or reserved identifiers.
                if re.search(r'2026|holdout|封印',col,re.I):
                    continue
                safe.append({'name':col,'type':decl,'primary_key':int(pk),'hidden':int(hidden)})
            schemas[name]=safe
    finally:
        connection.close()
    if index_file_metadata(str(path))[1]!=before:
        raise ValueError('INDEX_CHANGED')
    current,_=load_market_candidates(parent)
    if current!=digest:
        raise ValueError('SELECTION_CATALOG_STALE')
    # Potential join keys are suggestions only; no SQLite data rows are joined.
    hints={}
    for table,columns in schemas.items():
        names={col['name'].lower():col['name'] for col in columns if col['hidden']==0}
        hints[table]={'symbol':[names[k] for k in ('symbol','ticker') if k in names],
                      'period':[names[k] for k in ('month','date','session','session_date','year','timestamp','ym') if k in names]}
    out={'schema':1,'scope':'LOCAL_COLUMN_MAP_ONLY','index_source':str(path),
         'index_size':before[2],'index_mtime_ns':before[3],'catalog_sha256':digest,
         'columns':schemas,'possible_keys':hints,'filename_candidates':candidates,
         'ambiguous_filename_count':ambiguous,'unrecognized_filename_count':unknown,
         'application_table_queries':0,'market_member_reads':0,
         'matched_index_rows':0,'development_period':'UNVERIFIED','research_access':'LOCKED'}
    payload=json.dumps(out,ensure_ascii=False,sort_keys=True).encode('utf-8')
    if len(payload)>INDEX_MAP_LIMIT:
        raise ValueError('INDEX_MAP_LIMIT')
    dest=parent/'existing_index_column_map.local.json'
    atomic(dest,payload)
    with dest.open('rb') as f:
        if f.read(INDEX_MAP_LIMIT+1)!=payload:
            raise ValueError('INDEX_MAP_SAVE_FAILED')
    return out


# Fixed, retrospective monthly index selection; never opens market members.
QUALITY_MONTHS=tuple(f'{y:04d}-{m:02d}' for y in range(2022,2026) for m in range(1,13) if y!=2022 or m>=3)
QUALITY_COLUMNS={'symbols':('ticker','member','member_bytes','member_crc32'),
                 'monthly_coverage':('ticker','month','observed_regular_minutes','scheduled_minutes_in_observed_span')}
QUALITY_ROW_LIMIT=100000
QUALITY_RECEIPT_LIMIT=1024*1024


def quality_authorizer(action,arg1,arg2,database,source):
    if action==sqlite3.SQLITE_SELECT and source is None:
        return sqlite3.SQLITE_OK
    if action==sqlite3.SQLITE_READ and database=='main' and source is None and arg2 in QUALITY_COLUMNS.get(arg1,()):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def quality_read_index(path):
    # Fixed SQL only; authorizer limits columns, not row predicates.
    # The literal allowlist of month parameters provides the logical boundary.
    db=sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True,timeout=1)
    try:
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        ordinary={r[1] for r in db.execute('PRAGMA main.table_list') if r[0]=='main' and r[2]=='table'}
        if not set(QUALITY_COLUMNS)<=ordinary:
            raise ValueError('QUALITY_SCHEMA')
        for table,needed in QUALITY_COLUMNS.items():
            cols={r[1] for r in db.execute('PRAGMA main.table_xinfo("'+table+'")') if r[6]==0}
            if not set(needed)<=cols:
                raise ValueError('QUALITY_SCHEMA')
        db.set_authorizer(quality_authorizer)
        identities=db.execute('SELECT ticker,member,member_bytes,member_crc32 FROM main.symbols LIMIT 100001').fetchall()
        sql=('SELECT ticker,month,observed_regular_minutes,scheduled_minutes_in_observed_span '
             'FROM main.monthly_coverage WHERE month COLLATE BINARY IN ('+
             ','.join('?' for _ in QUALITY_MONTHS)+') LIMIT 100001')
        monthly=db.execute(sql,QUALITY_MONTHS).fetchall()
        if len(identities)>QUALITY_ROW_LIMIT or len(monthly)>QUALITY_ROW_LIMIT:
            raise ValueError('QUALITY_ROW_LIMIT')
    finally:
        db.close()
    return identities,monthly


def quality_catalog_rows(parent):
    digest,rows=load_market_candidates(parent)
    with (parent/'market_zip_catalog.local.json').open('rb') as f:
        raw=f.read(CATALOG_MAX_RECEIPT+1)
    if len(raw)>CATALOG_MAX_RECEIPT or hashlib.sha256(raw).hexdigest()!=digest:
        raise ValueError('QUALITY_CATALOG_CHANGED')
    catalog=json.loads(raw)
    crcs={}
    for idx,a in enumerate(catalog['archives']):
        for entry in a['parquet_candidates']:
            crc=entry.get('crc32')
            if type(crc) is not int or not 0<=crc<=0xffffffff:
                raise ValueError('QUALITY_CRC')
            crcs[(idx,entry['member'])]=crc
    return digest,[{**row,'crc32':crcs[(row['archive_index'],row['member'])]} for row in rows]


def quality_select(rows,identities,monthly,count,seed,min_months,min_bps):
    if type(min_months) is not int or not 1<=min_months<=len(QUALITY_MONTHS) or type(min_bps) is not int or not 0<=min_bps<=10000:
        raise ValueError('QUALITY_POLICY')
    candidates,ambiguous,unknown=candidate_filename_symbols(rows)
    lookup={(r['archive_index'],r['member']):r for r in rows}
    identity_by={}
    for ticker,member,size,crc in identities:
        if type(ticker) is not str or ticker not in candidates:
            continue
        identity_by.setdefault(ticker,[]).append((member,size,crc))
    verified={}
    for ticker,candidate in candidates.items():
        matches=identity_by.get(ticker,[])
        if len(matches)!=1:
            continue
        member,size,crc=matches[0]
        row=lookup[(candidate['archive_index'],candidate['member'])]
        # CRC representation is explicitly hexadecimal, not guessed decimal.
        if (member==row['member'] and type(size) is int and size==row['size'] and
                type(crc) is str and re.fullmatch(r'(?:0[xX])?[0-9A-Fa-f]{8}',crc) and
                int(crc,16)==row['crc32']):
            verified[ticker]=row
    month_rows={}
    invalid=set()
    for ticker,month,observed,scheduled in monthly:
        if month not in QUALITY_MONTHS:
            raise ValueError('QUALITY_PERIOD_REFUSED')
        if ticker not in verified:
            continue
        key=(ticker,month)
        if (key in month_rows or type(observed) is not int or type(scheduled) is not int or
                not 0<=observed<=scheduled<=100000 or scheduled==0):
            invalid.add(ticker)
            continue
        month_rows[key]=(observed,scheduled)
    totals={}
    for (ticker,month),(observed,scheduled) in month_rows.items():
        x=totals.setdefault(ticker,[0,0,0])
        x[0]+=1
        x[1]+=observed
        x[2]+=scheduled
    eligible=[]
    for ticker,row in verified.items():
        months,observed,scheduled=totals.get(ticker,[0,0,0])
        if ticker not in invalid and months>=min_months and scheduled and observed*10000>=min_bps*scheduled:
            eligible.append({**row,'ticker':ticker,'months':months,'observed':observed,'scheduled':scheduled})
    selected=[]
    plan=None
    if eligible:
        selected,plan=auto_market_batch(eligible,'seeded',count,seed,0)
    elif type(count) is not int or not 1<=count<=SELECTION_MAX or type(seed) is not int or not 0<=seed<2**64:
        raise ValueError('QUALITY_POLICY')
    return {'candidate_count':len(candidates),'ambiguous_count':ambiguous,'unrecognized_count':unknown,
            'metadata_matched_count':len(verified),'invalid_monthly_count':len(invalid),
            'eligible_count':len(eligible),'selected':selected,'selection_plan':plan}


def quality_index_run(parent,count,seed,min_months,min_bps,persist=True):
    parent=local_folder(str(parent))
    with (parent/'existing_index_column_map.local.json').open('rb') as f:
        raw=f.read(INDEX_MAP_LIMIT+1)
    if len(raw)>INDEX_MAP_LIMIT:
        raise ValueError('QUALITY_MAP_LIMIT')
    mapping=json.loads(raw)
    if (mapping.get('schema')!=1 or mapping.get('scope')!='LOCAL_COLUMN_MAP_ONLY' or
            mapping.get('research_access')!='LOCKED' or mapping.get('application_table_queries')!=0):
        raise ValueError('QUALITY_MAP_INVALID')
    path,before=index_file_metadata(mapping['index_source'])
    digest,rows=quality_catalog_rows(parent)
    if before[2]!=mapping['index_size'] or before[3]!=mapping['index_mtime_ns'] or digest!=mapping['catalog_sha256']:
        raise ValueError('QUALITY_STALE')
    identities,monthly=quality_read_index(path)
    result=quality_select(rows,identities,monthly,count,seed,min_months,min_bps)
    if index_file_metadata(str(path))[1]!=before or load_market_candidates(parent)[0]!=digest:
        raise ValueError('QUALITY_STALE')
    receipt={'schema':1,'scope':'LOCAL_RETROSPECTIVE_MONTHLY_SELECTION',
             'catalog_sha256':digest,'index_map_sha256':hashlib.sha256(raw).hexdigest(),
             'month_start':QUALITY_MONTHS[0],'month_end':QUALITY_MONTHS[-1],
             'min_months':min_months,'min_coverage_bps':min_bps,'requested_count':count,'seed':seed,
             'market_member_reads':0,'holdout_evaluation':'NOT_PERFORMED',
             'physical_period_isolation':'UNVERIFIED','research_access':'LOCKED',**result}
    payload=json.dumps(receipt,ensure_ascii=False,sort_keys=True).encode('utf-8')
    if len(payload)>QUALITY_RECEIPT_LIMIT:
        raise ValueError('QUALITY_RECEIPT_LIMIT')
    if not persist:
        return receipt
    dest=parent/'market_monthly_quality_selection.local.json'
    atomic(dest,payload)
    with dest.open('rb') as f:
        if f.read(QUALITY_RECEIPT_LIMIT+1)!=payload:
            raise ValueError('QUALITY_RECEIPT_MISMATCH')
    return receipt


# Research-engine building block. Integer artificial OHLCV values, explicit
# session-relative offsets. No file readers, calendar inference or real inputs.
RESEARCH_HORIZONS=(1,5,15,30)
HORIZON_RECEIPT='synthetic_horizon_aggregation.local.json'


def aggregate_session_rows(rows,session_minutes,horizon,*,float_prices=False):
    if type(session_minutes) is not int or not 1<=session_minutes<=1440 or type(horizon) is not int or horizon not in RESEARCH_HORIZONS:
        raise ValueError('SESSION_POLICY')
    if type(rows) not in (list,tuple) or len(rows)>session_minutes:
        raise ValueError('SESSION_ROWS')
    by_minute={}
    previous=-1
    for row in rows:
        if (type(row) not in (list,tuple) or len(row)!=6 or type(row[0]) is not int or type(row[5]) is not int or
                (any(type(v) is not float or not math.isfinite(v) for v in row[1:5]) if float_prices else any(type(v) is not int for v in row[1:5]))):
            raise ValueError('SESSION_ROW_SCHEMA')
        minute,o,h,l,c,v=row
        if not previous<minute<session_minutes or min(o,h,l,c)<=0 or h<max(o,l,c) or l>min(o,h,c) or v<0:
            raise ValueError('SESSION_ROW_INVALID')
        previous=minute
        by_minute[minute]=(o,h,l,c,v)
    bars=[]
    missing=0
    tail=session_minutes%horizon
    for start in range(0,session_minutes-tail,horizon):
        window=[by_minute.get(i) for i in range(start,start+horizon)]
        if any(x is None for x in window):
            missing+=1
            continue
        bars.append((start,window[0][0],max(x[1] for x in window),
                     min(x[2] for x in window),window[-1][3],sum(x[4] for x in window)))
    return {'bars':bars,'missing_windows':missing,'tail_minutes':tail,
            'missing_minutes':session_minutes-len(rows)}


def synthetic_horizon_expected():
    return {'1':{'complete':104,'missing_windows':1,'tail_minutes':0},
            '5':{'complete':20,'missing_windows':1,'tail_minutes':0},
            '15':{'complete':6,'missing_windows':1,'tail_minutes':0},
            '30':{'complete':2,'missing_windows':1,'tail_minutes':15}}


def synthetic_horizon_checkpoint(parent):
    parent=local_folder(str(parent))
    # Two independent invented sessions, one missing minute and one short session.
    sessions=((60,[(i,100+i,102+i,99+i,101+i,3) for i in range(60) if i!=7]),
              (45,[(i,20,21,19,20,2) for i in range(45)]))
    summaries={}
    for horizon in RESEARCH_HORIZONS:
        results=[aggregate_session_rows(rows,length,horizon) for length,rows in sessions]
        summaries[str(horizon)]={'complete':sum(len(r['bars']) for r in results),
                                 'missing_windows':sum(r['missing_windows'] for r in results),
                                 'tail_minutes':sum(r['tail_minutes'] for r in results)}
        if horizon==30 and (results[0]['bars']!=[(30,130,161,129,160,90)] or results[1]['bars']!=[(0,20,21,19,20,60)]):
            raise ValueError('HORIZON_OHLCV_MISMATCH')
    if summaries!=synthetic_horizon_expected():
        raise ValueError('HORIZON_WINDOW_MISMATCH')
    for bad in ([(0,10,12,9,11,1),(0,10,12,9,11,1)],
                [(60,10,12,9,11,1)],[(0,10,8,9,11,1)],
                [(0,10,12,9,11,-1)]):
        try:
            aggregate_session_rows(bad,60,5)
        except ValueError:
            pass
        else:
            raise ValueError('HORIZON_REJECTION_FAILED')
    receipt={'schema':1,'scope':'SYNTHETIC_ONLY','protocol':'session-ohlcv-horizons-v1',
             'market_member_reads':0,'holdout_evaluation':'NOT_PERFORMED','results':summaries}
    raw=json.dumps(receipt,sort_keys=True).encode('utf-8')
    dest=parent/HORIZON_RECEIPT
    atomic(dest,raw)
    with dest.open('rb') as f:
        if f.read(16385)!=raw:
            raise ValueError('HORIZON_SAVE_FAILED')
    return receipt


# Explicit calendar adapter: only caller-provided session dates/UTC offset/
# closing minutes. No inference of holidays, DST rules or actual market data.
SESSION_MAP_RECEIPT='synthetic_session_mapping.local.json'
SESSION_EPOCH=date(1970,1,1)
SESSION_FIRST=(date(2000,1,1)-SESSION_EPOCH).days*1440
SESSION_LIMIT=(date(2026,1,1)-SESSION_EPOCH).days*1440


def session_day_base(day):
    if type(day) is not str:
        raise ValueError('SESSION_DATE')
    d=date.fromisoformat(day)
    if d.isoformat()!=day or not 2000<=d.year<=2025:
        raise ValueError('SESSION_PERIOD')
    return (d-SESSION_EPOCH).days*1440


def map_session_rows(schedule,rows,*,float_prices=False):
    # schedule: (ISO session date, explicit UTC offset in minutes, duration).
    # rows: (UTC epoch minute, integer open, high, low, close, volume).
    if type(schedule) not in (list,tuple) or not 1<=len(schedule)<=366:
        raise ValueError('SESSION_SCHEDULE')
    if type(rows) not in (list,tuple) or len(rows)>366*1440:
        raise ValueError('SESSION_INPUT_LIMIT')
    sessions={}
    previous_day=''
    for item in schedule:
        if type(item) not in (list,tuple) or len(item)!=3:
            raise ValueError('SESSION_SCHEDULE')
        day,offset,duration=item
        base=session_day_base(day)
        if day<=previous_day or type(offset) is not int or offset not in (-300,-240) or type(duration) is not int or not 1<=duration<=390:
            raise ValueError('SESSION_SCHEDULE')
        previous_day=day
        start=base+570-offset
        sessions[base//1440]={'date':day,'start':start,'length':duration,'rows':[]}
    previous=-1
    outside=0
    for row in rows:
        if (type(row) not in (tuple,list) or len(row)!=6 or type(row[0]) is not int or type(row[5]) is not int or
                (any(type(v) is not float or not math.isfinite(v) for v in row[1:5]) if float_prices else any(type(v) is not int for v in row[1:5]))):
            raise ValueError('SESSION_INPUT_SCHEMA')
        minute,o,h,l,c,v=row
        if not SESSION_FIRST<=minute<SESSION_LIMIT:
            raise ValueError('SESSION_PERIOD')
        if minute<=previous or min(o,h,l,c)<=0 or h<max(o,l,c) or l>min(o,h,c) or v<0:
            raise ValueError('SESSION_INPUT_INVALID')
        previous=minute
        session=sessions.get(minute//1440)
        if session is None or not session['start']<=minute<session['start']+session['length']:
            outside+=1
            continue
        session['rows'].append((minute-session['start'],o,h,l,c,v))
    return {'sessions':list(sessions.values()),'outside':outside}


def synthetic_session_mapping_checkpoint(parent):
    parent=local_folder(str(parent))
    schedule=[('2025-01-06',-300,390),('2025-07-07',-240,390),('2025-07-08',-240,210)]
    starts=[session_day_base(day)+570-offset for day,offset,_ in schedule]
    valid=(10,12,9,11,2)
    rows=[]
    for start,(_,_,duration) in zip(starts,schedule):
        rows.extend((start+i,*valid) for i in range(-1,duration+1))
    # An invented closed day: the schedule deliberately contains no session.
    rows.append((session_day_base('2025-07-09')+810,*valid))
    result=map_session_rows(schedule,rows)
    if result['outside']!=7 or [s['length'] for s in result['sessions']]!=[390,390,210]:
        raise ValueError('SESSION_MAPPING_COUNT')
    if [s['start']%1440 for s in result['sessions']]!=[870,810,810]:
        raise ValueError('SESSION_MAPPING_OFFSET')
    counts=[]
    for session in result['sessions']:
        n=session['length']
        if len(session['rows'])!=n or session['rows'][0][0]!=0 or session['rows'][-1][0]!=n-1:
            raise ValueError('SESSION_MAPPING_BOUNDARY')
        aggregated=aggregate_session_rows(session['rows'],n,30)
        if aggregated['missing_windows'] or aggregated['tail_minutes']:
            raise ValueError('SESSION_MAPPING_AGGREGATION')
        counts.append(len(aggregated['bars']))
    if counts!=[13,13,7]:
        raise ValueError('SESSION_MAPPING_AGGREGATION')
    try:
        map_session_rows(schedule,[(SESSION_LIMIT,*valid)])
    except ValueError as exc:
        if str(exc)!='SESSION_PERIOD':
            raise
    else:
        raise ValueError('SESSION_MAPPING_GATE')
    receipt={'schema':1,'scope':'SYNTHETIC_ONLY','protocol':'explicit-session-map-v1',
             'market_member_reads':0,'holdout_evaluation':'NOT_PERFORMED',
             'sessions':3,'outside':7,'bars_30m':counts}
    raw=json.dumps(receipt,sort_keys=True).encode('utf-8')
    dest=parent/SESSION_MAP_RECEIPT
    atomic(dest,raw)
    with dest.open('rb') as f:
        if f.read(16385)!=raw:
            raise ValueError('SESSION_MAPPING_SAVE_FAILED')
    return receipt


# Calendar metadata only. The fixed projection excludes market-derived columns.
CALENDAR_COLUMNS=('date','expected_minutes','open_utc','close_utc','utc_offset_hours')
CALENDAR_FIRST='2022-03-07'
CALENDAR_LAST='2025-12-31'
CALENDAR_MAX=1500
CALENDAR_RECEIPT='development_calendar.local.json'


def calendar_authorizer(action,arg1,arg2,database,source):
    if action==sqlite3.SQLITE_SELECT and source is None:
        return sqlite3.SQLITE_OK
    if action==sqlite3.SQLITE_READ and database=='main' and source is None and arg1=='calendar' and arg2 in CALENDAR_COLUMNS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def calendar_query(db):
    db.execute('PRAGMA query_only=ON')
    db.execute('PRAGMA trusted_schema=OFF')
    ordinary={r[1] for r in db.execute('PRAGMA main.table_list') if r[0]=='main' and r[2]=='table'}
    if 'calendar' not in ordinary:
        raise ValueError('CALENDAR_SCHEMA')
    cols={r[1] for r in db.execute('PRAGMA main.table_xinfo("calendar")') if r[6]==0}
    if not set(CALENDAR_COLUMNS)<=cols:
        raise ValueError('CALENDAR_SCHEMA')
    db.set_authorizer(calendar_authorizer)
    rows=db.execute('SELECT date,expected_minutes,open_utc,close_utc,utc_offset_hours '
                    'FROM main.calendar WHERE date COLLATE BINARY BETWEEN ? AND ? '
                    'ORDER BY date COLLATE BINARY LIMIT 1501',(CALENDAR_FIRST,CALENDAR_LAST)).fetchall()
    if not 1<=len(rows)<=CALENDAR_MAX:
        raise ValueError('CALENDAR_ROW_LIMIT')
    return rows


def calendar_clock(value,day):
    # Columns explicitly declare UTC. Accept exact same-day timestamps or
    # clock-only strings, with optional zero seconds and UTC suffix only.
    if type(value) is not str:
        raise ValueError('CALENDAR_CLOCK')
    match=re.fullmatch(r'(?:(\d{4}-\d{2}-\d{2})[ T])?(\d{2}):(\d{2})(?::00(?:\.0{1,6})?)?(?:Z|\+00:00)?',value)
    if not match or match[1] not in (None,day):
        raise ValueError('CALENDAR_CLOCK')
    h,m=int(match[2]),int(match[3])
    if h>23 or m>59:
        raise ValueError('CALENDAR_CLOCK')
    return h*60+m


def calendar_normalize(rows):
    sessions=[]
    previous=''
    if not 1<=len(rows)<=CALENDAR_MAX:
        raise ValueError('CALENDAR_ROW_LIMIT')
    for day,duration,opened,closed,offset in rows:
        session_day_base(day)
        if not CALENDAR_FIRST<=day<=CALENDAR_LAST or day<=previous:
            raise ValueError('CALENDAR_DATE')
        previous=day
        if type(duration) is not int or not 0<=duration<=390:
            raise ValueError('CALENDAR_DURATION')
        if duration==0:
            if opened not in (None,'') or closed not in (None,''):
                raise ValueError('CALENDAR_CLOSED_CLOCK')
            continue
        if type(offset) not in (int,float) or offset not in (-5,-4):
            raise ValueError('CALENDAR_OFFSET')
        start=calendar_clock(opened,day)
        end=calendar_clock(closed,day)
        minutes=int(offset*60)
        if start!=570-minutes or end-start!=duration:
            raise ValueError('CALENDAR_CLOCK_MISMATCH')
        sessions.append([day,minutes,duration])
    if not sessions:
        raise ValueError('CALENDAR_EMPTY')
    return sessions


def calendar_index_checkpoint(parent):
    parent=local_folder(str(parent))
    with (parent/'existing_index_column_map.local.json').open('rb') as f:
        raw=f.read(INDEX_MAP_LIMIT+1)
    if len(raw)>INDEX_MAP_LIMIT:
        raise ValueError('CALENDAR_MAP_LIMIT')
    mapping=json.loads(raw)
    if (type(mapping) is not dict or mapping.get('schema')!=1 or
            mapping.get('scope')!='LOCAL_COLUMN_MAP_ONLY' or mapping.get('research_access')!='LOCKED' or
            mapping.get('market_member_reads')!=0 or mapping.get('application_table_queries')!=0):
        raise ValueError('CALENDAR_MAP_INVALID')
    path,before=index_file_metadata(mapping['index_source'])
    if before[2]!=mapping['index_size'] or before[3]!=mapping['index_mtime_ns']:
        raise ValueError('CALENDAR_STALE')
    db=sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True,timeout=1)
    try:
        sessions=calendar_normalize(calendar_query(db))
    finally:
        db.close()
    if index_file_metadata(str(path))[1]!=before:
        raise ValueError('CALENDAR_STALE')
    receipt={'schema':1,'scope':'LOCAL_CALENDAR_METADATA','protocol':'indexed-session-calendar-v1',
             'index_map_sha256':hashlib.sha256(raw).hexdigest(),'date_start':CALENDAR_FIRST,
             'date_end':CALENDAR_LAST,'sessions':sessions,'market_member_reads':0,
             'calendar_completeness':'UNVERIFIED','physical_period_isolation':'UNVERIFIED',
             'holdout_evaluation':'NOT_PERFORMED','research_access':'LOCKED'}
    payload=json.dumps(receipt,sort_keys=True).encode('utf-8')
    dest=parent/CALENDAR_RECEIPT
    atomic(dest,payload)
    with dest.open('rb') as f:
        if f.read(131073)!=payload:
            raise ValueError('CALENDAR_SAVE_FAILED')
    return receipt


def synthetic_calendar_probe():
    # No external calendar or files. Reserved rows and other columns are
    # deliberately invalid and must not reach the result.
    db=sqlite3.connect(':memory:')
    try:
        db.execute('CREATE TABLE calendar(date TEXT,expected_minutes INTEGER,open_utc TEXT,close_utc TEXT,utc_offset_hours REAL,observed_tickers INTEGER)')
        db.executemany('INSERT INTO calendar VALUES(?,?,?,?,?,?)',[
            ('2025-01-06',390,'2025-01-06T14:30:00+00:00','21:00',-5,999),
            ('2025-07-07',0,None,None,None,999),
            ('2025-07-08',210,'13:30:00Z','2025-07-08 17:00:00',-4,999),
            ('2026-01-01',-999,'INVALID','INVALID',0,999)])
        sessions=calendar_normalize(calendar_query(db))
        if sessions!=[['2025-01-06',-300,390],['2025-07-08',-240,210]]:
            raise ValueError('CALENDAR_SYNTHETIC_MISMATCH')
        try:
            db.execute('SELECT observed_tickers FROM calendar').fetchall()
        except sqlite3.DatabaseError:
            pass
        else:
            raise ValueError('CALENDAR_AUTHORIZER_FAILED')
    finally:
        db.close()
    rows=[(session_day_base('2025-07-08')+810,10,12,9,11,2)]
    mapped=map_session_rows(sessions,rows)
    if mapped['outside']!=0 or mapped['sessions'][1]['rows']!=[(0,10,12,9,11,2)]:
        raise ValueError('CALENDAR_MAPPING_FAILED')


# Pure descriptive statistics, no market reader, prediction or trade signals.
STATS_RECEIPT='synthetic_descriptive_statistics.local.json'


def describe_session_horizon(sessions,horizon,*,float_prices=False):
    # Input sessions are independent (length, rows) pairs in normalized
    # integer price units. Weight complete bars/pairs equally, not dates.
    if type(sessions) not in (list,tuple) or not 1<=len(sessions)<=366:
        raise ValueError('STATS_SESSION_LIMIT')
    returns=[]
    bars_count=0
    volume_sum=0
    missing_windows=0
    tail_minutes=0
    possible_pairs=0
    positive=negative=zero=0
    for length,rows in sessions:
        result=aggregate_session_rows(rows,length,horizon,float_prices=float_prices)
        bars=result['bars']
        bars_count+=len(bars)
        missing_windows+=result['missing_windows']
        tail_minutes+=result['tail_minutes']
        possible_pairs+=max(0,length//horizon-1)
        previous=None
        for bar in bars:
            if any(v>10**18 for v in bar[1:]):
                raise ValueError('STATS_VALUE_LIMIT')
            volume_sum+=bar[5]
            if previous is not None and bar[0]-previous[0]==horizon:
                delta=bar[4]-previous[4]
                returns.append(delta/previous[4])
                positive+=delta>0
                negative+=delta<0
                zero+=delta==0
            previous=bar
    n=len(returns)
    mean=math.fsum(returns)/n if n else None
    return {'complete_bars':bars_count,'missing_windows':missing_windows,
            'tail_minutes':tail_minutes,'possible_pairs':possible_pairs,
            'observed_pairs':n,'unobserved_pairs':possible_pairs-n,
            'positive':positive,'negative':negative,'zero':zero,
            'mean_return':mean,
            'mean_absolute_return':math.fsum(abs(x) for x in returns)/n if n else None,
            'sample_return_sd':math.sqrt(math.fsum((x-mean)**2 for x in returns)/(n-1)) if n>1 else None,
            'volume_sum':volume_sum,'mean_volume':volume_sum/bars_count if bars_count else None}


def synthetic_statistics_checkpoint(parent):
    parent=local_folder(str(parent))
    def row(i,c):
        return (i,c,c,c,c,2)
    sessions=[(6,[row(i,c) for i,c in ((0,100),(1,110),(2,121),(4,80),(5,80))]),
              (2,[row(0,200),row(1,180)])]
    result=describe_session_horizon(sessions,1)
    expected={'complete_bars':7,'missing_windows':1,'tail_minutes':0,
              'possible_pairs':6,'observed_pairs':4,'unobserved_pairs':2,
              'positive':2,'negative':1,'zero':1,'volume_sum':14,'mean_volume':2.0}
    if any(result[k]!=v for k,v in expected.items()):
        raise ValueError('STATS_COUNT_MISMATCH')
    for key,value in [('mean_return',.025),('mean_absolute_return',.075),
                      ('sample_return_sd',math.sqrt(.0275/3))]:
        if not math.isclose(result[key],value,rel_tol=1e-12,abs_tol=1e-15):
            raise ValueError('STATS_VALUE_MISMATCH')
    full=[(60,[row(i,100) for i in range(60)])]
    counts={}
    for horizon in RESEARCH_HORIZONS:
        flat=describe_session_horizon(full,horizon)
        counts[str(horizon)]=flat['observed_pairs']
        if flat['mean_return']!=0 or flat['mean_absolute_return']!=0 or flat['zero']!=flat['observed_pairs']:
            raise ValueError('STATS_NULL_MISMATCH')
    if counts!={'1':59,'5':11,'15':3,'30':1}:
        raise ValueError('STATS_HORIZON_MISMATCH')
    empty=describe_session_horizon([(5,[])],5)
    if empty['observed_pairs'] or empty['mean_return'] is not None or empty['mean_volume'] is not None or empty['sample_return_sd'] is not None:
        raise ValueError('STATS_EMPTY_MISMATCH')
    receipt={'schema':1,'scope':'SYNTHETIC_ONLY','protocol':'descriptive-adjacent-close-v1',
             'market_member_reads':0,'holdout_evaluation':'NOT_PERFORMED',
             'known_fixture':result,'flat_pair_counts':counts}
    raw=json.dumps(receipt,sort_keys=True,allow_nan=False).encode('utf-8')
    dest=parent/STATS_RECEIPT
    atomic(dest,raw)
    with dest.open('rb') as f:
        if f.read(16385)!=raw:
            raise ValueError('STATS_SAVE_FAILED')
    return receipt


# Fixed end-to-end synthetic fixture. No path, member or date arguments.
PIPELINE_RECEIPT='synthetic_integrated_pipeline.local.json'
PIPELINE_WORKER=r'''
import io,json,zipfile
from datetime import datetime,timezone,timedelta
import pyarrow as pa
import pyarrow.parquet as pq
if pa.__version__!='26.0.1':
    raise ValueError('PIPELINE_ARROW_VERSION')
epoch=datetime(1970,1,1,tzinfo=timezone.utc)
def build(rows):
    table=pa.table({'timestamp':pa.array([r[0] for r in rows],type=pa.timestamp('us',tz='UTC')),
                    **{k:pa.array([r[i+1] for r in rows],type=pa.int64()) for i,k in enumerate(('open','high','low','close','volume'))}})
    buffer=io.BytesIO()
    pq.write_table(table,buffer)
    archive=io.BytesIO()
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('synthetic/selected.parquet',buffer.getvalue())
        z.writestr('synthetic/unused.parquet',b'not parquet')
    return archive.getvalue()
def read(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        item=z.getinfo('synthetic/selected.parquet')
        if item.file_size>512*1024:
            raise ValueError('PIPELINE_MEMBER_LIMIT')
        with z.open(item) as f:
            member=f.read(512*1024+1)
        if len(member)!=item.file_size:
            raise ValueError('PIPELINE_MEMBER_LENGTH')
    with pq.ParquetFile(io.BytesIO(member),pre_buffer=False) as p:
        if p.metadata.num_rows>512 or p.schema_arrow.names!=['timestamp','open','high','low','close','volume']:
            raise ValueError('PIPELINE_SCHEMA')
        table=p.read(use_threads=False)
    if table.schema.field('timestamp').type!=pa.timestamp('us',tz='UTC') or any(table.schema.field(k).type!=pa.int64() for k in ('open','high','low','close','volume')):
        raise ValueError('PIPELINE_SCHEMA')
    # Same integer UTC conversion as the previously validated OHLCV worker.
    # Avoid Arrow's platform-dependent timezone-object conversion.
    ticks=table['timestamp'].cast(pa.int64()).to_pylist()
    columns=[table[name].to_pylist() for name in ('open','high','low','close','volume')]
    first=(datetime(2000,1,1,tzinfo=timezone.utc)-epoch).days*86400000000
    limit=(datetime(2026,1,1,tzinfo=timezone.utc)-epoch).days*86400000000
    result=[]
    for tick,*prices in zip(ticks,*columns):
        if type(tick) is not int or not first<=tick<limit:
            raise ValueError('PIPELINE_PERIOD')
        if tick%60000000 or any(type(v) is not int for v in prices):
            raise ValueError('PIPELINE_ROW')
        result.append([tick//60000000,*prices])
    return result
rows=[]
for start,length,price in [(datetime(2025,1,6,14,30,tzinfo=timezone.utc),60,100),
                           (datetime(2025,7,7,13,30,tzinfo=timezone.utc),45,200)]:
    for i in range(-1,length+1):
        if price==100 and i==7:
            continue
        rows.append((start+timedelta(minutes=i),price,price,price,price,2))
out=read(build(rows))
try:
    read(build([(datetime(2026,1,1,tzinfo=timezone.utc),1,1,1,1,1)]))
except ValueError as exc:
    if str(exc)!='PIPELINE_PERIOD':
        raise
else:
    raise ValueError('PIPELINE_GATE_FAILED')
print(json.dumps({'scope':'SYNTHETIC_ONLY','period_gate':'PASS','rows':out},allow_nan=False))
'''


def integrated_pipeline_expected():
    # All prices are constant inside each session, but different across
    # sessions. Missing minute 7 and outside rows are never bridged.
    return {'1':(104,1,0,103,101,208),'5':(20,1,0,19,17,200),
            '15':(6,1,0,5,4,180),'30':(2,1,15,1,0,120)}


def integrated_pipeline_analyze(raw):
    if len(raw)>65536:
        raise ValueError('PIPELINE_OUTPUT_LIMIT')
    data=json.loads(raw)
    if type(data) is not dict or set(data)!={'scope','period_gate','rows'} or data['scope']!='SYNTHETIC_ONLY' or data['period_gate']!='PASS':
        raise ValueError('PIPELINE_WORKER_RECEIPT')
    rows=data['rows']
    if type(rows) is not list or len(rows)!=108:
        raise ValueError('PIPELINE_ROW_COUNT')
    mapped=map_session_rows([('2025-01-06',-300,60),('2025-07-07',-240,45)],rows)
    if mapped['outside']!=4 or [len(s['rows']) for s in mapped['sessions']]!=[59,45]:
        raise ValueError('PIPELINE_SESSION_COUNT')
    sessions=[(s['length'],s['rows']) for s in mapped['sessions']]
    results={}
    keys=('complete_bars','missing_windows','tail_minutes','possible_pairs','observed_pairs','volume_sum')
    for horizon in RESEARCH_HORIZONS:
        report=describe_session_horizon(sessions,horizon)
        if tuple(report[k] for k in keys)!=integrated_pipeline_expected()[str(horizon)]:
            raise ValueError('PIPELINE_RESULT_COUNT')
        n=report['observed_pairs']
        if (report['positive'] or report['negative'] or report['zero']!=n or
                report['mean_return']!=(0.0 if n else None) or
                report['mean_absolute_return']!=(0.0 if n else None) or
                report['sample_return_sd']!=(0.0 if n>1 else None)):
            raise ValueError('PIPELINE_RESULT_VALUE')
        results[str(horizon)]=report
    return {'schema':1,'scope':'SYNTHETIC_ONLY','protocol':'zip-parquet-session-statistics-v1',
            'market_member_reads':0,'holdout_evaluation':'NOT_PERFORMED',
            'rows':len(rows),'outside':mapped['outside'],'results':results}


def synthetic_integrated_checkpoint(parent):
    parent=local_folder(str(parent))
    target=parent/'ctl_pyarrow_26_0_1'
    local_folder(str(target))
    marker=target/'ctl-owned.txt'
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size!=len(b'CTL_PYARROW_26_0_1\n') or marker.read_bytes()!=b'CTL_PYARROW_26_0_1\n':
        raise ValueError('PARQUET_UNOWNED_ENV')
    python=target/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if not python.is_file():
        raise ValueError('PARQUET_NOT_INSTALLED')
    raw=parquet_command(python,['-c',PIPELINE_WORKER],parent,120,capture=True)
    result=integrated_pipeline_analyze(raw)
    payload=json.dumps(result,sort_keys=True,allow_nan=False).encode('utf-8')
    dest=parent/PIPELINE_RECEIPT
    atomic(dest,payload)
    with dest.open('rb') as f:
        if f.read(65537)!=payload:
            raise ValueError('PIPELINE_SAVE_FAILED')
    return result


# Admission evidence only. This version has no real market reader.
SOURCE_GATE_RECEIPT='market_source_admission.local.json'


def source_gate_receipt(parent):
    parent=local_folder(str(parent))
    def read_receipt(name,limit):
        with (parent/name).open('rb') as f:
            raw=f.read(limit+1)
        if len(raw)>limit:
            raise ValueError('SOURCE_GATE_LIMIT')
        obj=json.loads(raw)
        if type(obj) is not dict or obj.get('schema')!=1 or obj.get('research_access')!='LOCKED' or obj.get('market_member_reads')!=0:
            raise ValueError('SOURCE_GATE_SCHEMA')
        return obj,hashlib.sha256(raw).hexdigest()
    mapping,map_hash=read_receipt('existing_index_column_map.local.json',INDEX_MAP_LIMIT)
    selection,selection_hash=read_receipt('market_monthly_quality_selection.local.json',QUALITY_RECEIPT_LIMIT)
    calendar,calendar_hash=read_receipt(CALENDAR_RECEIPT,131072)
    digest,rows=quality_catalog_rows(parent)
    if (mapping.get('scope')!='LOCAL_COLUMN_MAP_ONLY' or mapping.get('application_table_queries')!=0 or
            mapping.get('catalog_sha256')!=digest or
            selection.get('scope')!='LOCAL_RETROSPECTIVE_MONTHLY_SELECTION' or selection.get('catalog_sha256')!=digest or
            selection.get('index_map_sha256')!=map_hash or selection.get('month_start')!=QUALITY_MONTHS[0] or
            selection.get('month_end')!=QUALITY_MONTHS[-1] or
            calendar.get('scope')!='LOCAL_CALENDAR_METADATA' or calendar.get('index_map_sha256')!=map_hash or
            calendar.get('date_start')!=CALENDAR_FIRST or calendar.get('date_end')!=CALENDAR_LAST):
        raise ValueError('SOURCE_GATE_STALE')
    for receipt in (selection,calendar):
        if receipt.get('holdout_evaluation')!='NOT_PERFORMED' or receipt.get('physical_period_isolation')!='UNVERIFIED':
            raise ValueError('SOURCE_GATE_SCOPE')
    path,before=index_file_metadata(mapping['index_source'])
    if before[2]!=mapping['index_size'] or before[3]!=mapping['index_mtime_ns']:
        raise ValueError('SOURCE_GATE_STALE')
    lookup={(row['archive_index'],row['member']):(row['size'],row['crc32']) for row in rows}
    selected=selection.get('selected')
    if type(selected) is not list or len(selected)>128:
        raise ValueError('SOURCE_GATE_SELECTION')
    seen=set()
    for row in selected:
        key=(row['archive_index'],row['member'])
        if (key in seen or type(row['archive_index']) is not int or type(row['size']) is not int or
                type(row['crc32']) is not int or lookup.get(key)!=(row['size'],row['crc32'])):
            raise ValueError('SOURCE_GATE_IDENTITY')
        seen.add(key)
    sessions=calendar.get('sessions')
    if type(sessions) is not list or not 1<=len(sessions)<=CALENDAR_MAX:
        raise ValueError('SOURCE_GATE_CALENDAR')
    previous=''
    for day,offset,duration in sessions:
        session_day_base(day)
        if (not CALENDAR_FIRST<=day<=CALENDAR_LAST or day<=previous or type(offset) is not int or
                offset not in (-300,-240) or type(duration) is not int or not 1<=duration<=390):
            raise ValueError('SOURCE_GATE_CALENDAR')
        previous=day
    if index_file_metadata(str(path))[1]!=before or load_market_candidates(parent)[0]!=digest:
        raise ValueError('SOURCE_GATE_STALE')
    # No filename, user-edited flag, checksum, quality threshold or prior
    # logical-prefix study is treated as proof of physical period isolation.
    # There is intentionally no allowed/execute branch.
    report={'schema':1,'scope':'LOCAL_ADMISSION_METADATA_ONLY','protocol':'source-admission-v1',
            'catalog_sha256':digest,'index_map_sha256':map_hash,'selection_sha256':selection_hash,
            'calendar_sha256':calendar_hash,'candidate_count':len(selected),
            'metadata_consistency':'PASS','physical_period_isolation':'UNVERIFIED',
            'reader_schema':'UNVERIFIED','calendar_completeness':'UNVERIFIED',
            'scientific_execution':'LOCKED','market_member_reads':0,'holdout_evaluation':'NOT_PERFORMED',
            'research_access':'LOCKED','reason':'NO_PERIOD_ISOLATED_SOURCE_OR_APPROVED_READER'}
    payload=json.dumps(report,sort_keys=True).encode('utf-8')
    dest=parent/SOURCE_GATE_RECEIPT
    atomic(dest,payload)
    with dest.open('rb') as f:
        if f.read(16385)!=payload:
            raise ValueError('SOURCE_GATE_SAVE_FAILED')
    return report


# Candidate logical group exclusion on generated Parquet only.
# No file path input or real reader. Footer metadata and compressed bytes
# are not physically isolated even if selected data groups are.
PREFIX_WORKER=r'''
import io,json
from datetime import datetime
import pyarrow as pa
import pyarrow.parquet as pq
if pa.__version__!='26.0.1':
    raise ValueError('PREFIX_ARROW_VERSION')
epoch=datetime(1970,1,1)
first=(datetime(2022,3,7)-epoch).days*86400000000
cutoff=(datetime(2026,1,1)-epoch).days*86400000000
schema=pa.schema([('datetime',pa.timestamp('us')),('Open',pa.float64()),
                  ('High',pa.float64()),('Low',pa.float64()),('Close',pa.float64()),
                  ('Volume',pa.int64()),('source',pa.string())])
def build(groups,stats=True):
    out=io.BytesIO()
    with pq.ParquetWriter(out,schema,write_statistics=stats) as writer:
        for dates,price in groups:
            values={'datetime':dates,'Open':[price]*len(dates),'High':[price]*len(dates),
                    'Low':[price]*len(dates),'Close':[price]*len(dates),'Volume':[1]*len(dates),
                    'source':['invented']*len(dates)}
            writer.write_table(pa.Table.from_pydict(values,schema=schema))
    return out.getvalue()
def check(raw):
    # Fixed invented fixture. All groups are classified before any projected
    # data read. Reject unknown metadata instead of guessing.
    with pq.ParquetFile(io.BytesIO(raw),pre_buffer=False) as p:
        if p.schema_arrow!=schema or not 1<=p.num_row_groups<=32:
            raise ValueError('PREFIX_SCHEMA')
        selected=[]
        excluded_boundary=0
        excluded_reserved=0
        prev=None
        for i in range(p.num_row_groups):
            group=p.metadata.row_group(i)
            stats=group.column(0).statistics
            if (not 1<=group.num_rows<=512 or stats is None or not stats.has_min_max or
                    not stats.has_null_count or stats.null_count!=0 or
                    type(stats.min_raw) is not int or type(stats.max_raw) is not int):
                raise ValueError('PREFIX_METADATA')
            lo,hi=stats.min_raw,stats.max_raw
            if lo<first or lo>hi or (prev is not None and lo<=prev):
                raise ValueError('PREFIX_ORDER')
            prev=hi
            if hi<cutoff:
                selected.append((i,lo,hi,group.num_rows))
            elif lo<cutoff:
                excluded_boundary+=1
            else:
                excluded_reserved+=1
        rows=[]
        for i,lo,hi,n in selected:
            # Validate date projection before reading any price column.
            ticks=p.read_row_group(i,columns=['datetime'],use_threads=False)['datetime'].cast(pa.int64()).to_pylist()
            if (len(ticks)!=n or any(type(t) is not int or not first<=t<cutoff or t%60000000 for t in ticks)
                    or any(a>=b for a,b in zip(ticks,ticks[1:])) or ticks[0]!=lo or ticks[-1]!=hi):
                raise ValueError('PREFIX_TIMESTAMP')
            prices=p.read_row_group(i,columns=['Open','High','Low','Close','Volume'],use_threads=False)
            if prices.num_rows!=n:
                raise ValueError('PREFIX_ROW_COUNT')
            rows.extend(zip(ticks,prices['Close'].to_pylist()))
        return {'groups_read':[i for i,*_ in selected],'boundary_groups_excluded':excluded_boundary,
                'reserved_groups_excluded':excluded_reserved,'retained_rows':len(rows),
                'retained_close_sum':sum(c for _,c in rows)}
groups=[([datetime(2025,12,30,9,30),datetime(2025,12,30,9,31)],100.0),
        ([datetime(2025,12,31,9,30),datetime(2026,1,1,9,30)],999.0),
        ([datetime(2026,1,2,9,30)],888.0)]
report=check(build(groups))
assert report=={'groups_read':[0],'boundary_groups_excluded':1,
                'reserved_groups_excluded':1,'retained_rows':2,'retained_close_sum':200.0}
for bad,stats,expected in [(groups,False,'PREFIX_METADATA'),
                           ([groups[1],groups[0]],True,'PREFIX_ORDER'),
                           ([([datetime(2025,12,30,9,30,1)],100.0)],True,'PREFIX_TIMESTAMP')]:
    try:
        check(build(bad,stats))
    except ValueError as exc:
        if str(exc)!=expected:
            raise
    else:
        raise ValueError('PREFIX_REJECTION_FAILED')
print(json.dumps({'scope':'SYNTHETIC_ONLY','report':report,'physical_isolation':'UNVERIFIED'},allow_nan=False))
'''


def synthetic_prefix_checkpoint(parent):
    parent=local_folder(str(parent))
    target=parent/'ctl_pyarrow_26_0_1'
    local_folder(str(target))
    marker=target/'ctl-owned.txt'
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size!=len(b'CTL_PYARROW_26_0_1\n') or marker.read_bytes()!=b'CTL_PYARROW_26_0_1\n':
        raise ValueError('PARQUET_UNOWNED_ENV')
    python=target/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if not python.is_file():
        raise ValueError('PARQUET_NOT_INSTALLED')
    raw=parquet_command(python,['-c',PREFIX_WORKER],parent,120,capture=True)
    if len(raw)>4096:
        raise ValueError('PREFIX_RECEIPT_LIMIT')
    out=json.loads(raw)
    expected={'scope':'SYNTHETIC_ONLY','report':{'groups_read':[0],
              'boundary_groups_excluded':1,'reserved_groups_excluded':1,
              'retained_rows':2,'retained_close_sum':200.0},'physical_isolation':'UNVERIFIED'}
    if out!=expected:
        raise ValueError('PREFIX_RECEIPT_INVALID')
    return out


# Owner-approved single-member metadata inspection, explicit manual action only.
# No row decoding, no scientific execution, no automatic scan.
FOOTER_LIMIT=32*1024*1024
FOOTER_REPORT='market_footer_probe.local.json'
FOOTER_ATTEMPT='market_footer_probe_attempt.local.json'
FOOTER_WORKER=r'''
import io,sys,json
from datetime import datetime
import pyarrow as pa
import pyarrow.parquet as pq
if pa.__version__!='26.0.1':
    raise ValueError('FOOTER_VERSION')
limit=32*1024*1024
def inspect(raw):
    if not 12<=len(raw)<=limit or raw[:4]!=b'PAR1' or raw[-4:]!=b'PAR1':
        raise ValueError('FOOTER_FORMAT')
    footer_size=int.from_bytes(raw[-8:-4],'little')
    if not 0<footer_size<=min(len(raw)-12,4*1024*1024):
        raise ValueError('FOOTER_LIMIT')
    with pq.ParquetFile(io.BytesIO(raw),pre_buffer=False,thrift_string_size_limit=1048576,
                        thrift_container_size_limit=100000) as p:
        schema=p.schema_arrow
        if not 1<=len(schema)<=32 or not 1<=p.num_row_groups<=4096:
            raise ValueError('FOOTER_SCHEMA_LIMIT')
        # Never return arbitrary file-supplied field names or metadata strings.
        known={'datetime','timestamp','open','high','low','close','volume','source','date','time'}
        fields=[]
        for f in schema:
            name=f.name if f.name.lower() in known and len(f.name)<=16 else 'OTHER'
            t=f.type
            if pa.types.is_timestamp(t):
                kind='timestamp['+t.unit+']'
                zone='NAIVE' if t.tz is None else 'UTC' if t.tz=='UTC' else 'EASTERN' if t.tz in ('America/New_York','US/Eastern') else 'OTHER'
            else:
                kind=str(t) if str(t) in ('double','float','int64','int32','uint64','uint32','string','large_string','date32[day]','date64[ms]','bool') else 'OTHER'
                zone='NA'
            fields.append({'name':name,'type':kind,'zone':zone})
        counts=dict(before=0,crossing=0,reserved=0,unverified=0)
        candidates=[i for i,f in enumerate(schema) if f.name.lower() in ('datetime','timestamp') and pa.types.is_timestamp(f.type)]
        col=None
        cutoff=None
        if len(candidates)==1 and p.metadata.num_columns==len(schema):
            j=candidates[0]
            t=schema[j].type
            if t.tz in (None,'UTC','America/New_York','US/Eastern'):
                # UTC cutoff deliberately conservative; naive Eastern basis
                # is provider documentation, not independently verified.
                cutoff=(datetime(2026,1,1)-datetime(1970,1,1)).days*86400*{'s':1,'ms':1000,'us':1000000,'ns':1000000000}[t.unit]
                col=j
        for i in range(p.num_row_groups):
            label='unverified'
            g=p.metadata.row_group(i)
            if col is not None:
                chunk=g.column(col)
                st=chunk.statistics
                if (chunk.path_in_schema==schema[col].name and g.num_rows>0 and st is not None and
                        st.has_min_max and st.has_null_count and st.null_count==0 and
                        type(st.min_raw) is int and type(st.max_raw) is int and st.min_raw<=st.max_raw):
                    label='before' if st.max_raw<cutoff else 'reserved' if st.min_raw>=cutoff else 'crossing'
            counts[label]+=1
        return {'fields':fields,'groups':counts,'row_decodes':0,'physical_isolation':'UNVERIFIED'}
if sys.argv[1:]==['--fixture']:
    out=io.BytesIO()
    schema=pa.schema([('datetime',pa.timestamp('us')),('Close',pa.float64()),('secret_fixture_field',pa.string())])
    with pq.ParquetWriter(out,schema) as w:
        for days in ([datetime(2025,12,30)],[datetime(2025,12,31),datetime(2026,1,1)],[datetime(2026,1,2)]):
            w.write_table(pa.Table.from_pydict({'datetime':days,'Close':[100.0]*len(days),'secret_fixture_field':['invented']*len(days)},schema=schema))
    print(json.dumps(inspect(out.getvalue())))
elif not sys.argv[1:]:
    raw=sys.stdin.buffer.read(limit+1)
    print(json.dumps(inspect(raw)))
else:
    raise ValueError('FOOTER_ARGS')
'''


def footer_result(raw):
    if len(raw)>8192:
        raise ValueError('FOOTER_RESULT_LIMIT')
    out=json.loads(raw)
    if (type(out) is not dict or set(out)!={'fields','groups','row_decodes','physical_isolation'} or
            out['row_decodes']!=0 or out['physical_isolation']!='UNVERIFIED'):
        raise ValueError('FOOTER_RESULT')
    fields=out['fields']
    if type(fields) is not list or not 1<=len(fields)<=32:
        raise ValueError('FOOTER_RESULT')
    for field in fields:
        if (type(field) is not dict or set(field)!={'name','type','zone'} or
                field['name'].lower() not in ('datetime','timestamp','open','high','low','close','volume','source','date','time','other') or
                field['type'] not in ('timestamp[s]','timestamp[ms]','timestamp[us]','timestamp[ns]','double','float','int64','int32','uint64','uint32','string','large_string','date32[day]','date64[ms]','bool','OTHER') or
                field['zone'] not in ('NAIVE','UTC','EASTERN','OTHER','NA')):
            raise ValueError('FOOTER_RESULT')
    groups=out['groups']
    if (type(groups) is not dict or set(groups)!={'before','crossing','reserved','unverified'} or
            any(type(v) is not int or v<0 for v in groups.values()) or not 1<=sum(groups.values())<=4096):
        raise ValueError('FOOTER_RESULT')
    return out


def footer_member_bytes(archive,member,size,crc):
    if type(size) is not int or not 12<=size<=FOOTER_LIMIT or type(crc) is not int or not 0<=crc<=0xffffffff:
        raise ValueError('FOOTER_MEMBER_LIMIT')
    # Exact one central-directory entry, no filesystem extraction.
    with archive.open('rb') as source:
        before=os.fstat(source.fileno())
        with zipfile.ZipFile(source) as z:
            matches=[i for i in z.infolist() if i.filename==member]
            if len(matches)!=1:
                raise ValueError('FOOTER_MEMBER_IDENTITY')
            item=matches[0]
            if (item.file_size!=size or item.CRC!=crc or item.flag_bits&1 or
                    item.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED) or
                    not 0<item.compress_size<=FOOTER_LIMIT):
                raise ValueError('FOOTER_MEMBER_IDENTITY')
            with z.open(item) as stream:
                raw=stream.read(size+1)
            if len(raw)!=size:
                raise ValueError('FOOTER_MEMBER_LENGTH')
        after=os.fstat(source.fileno())
    if (before.st_size,before.st_mtime_ns,before.st_ino)!=(after.st_size,after.st_mtime_ns,after.st_ino):
        raise ValueError('FOOTER_SOURCE_CHANGED')
    return raw


def market_footer_probe(parent):
    parent=local_folder(str(parent))
    receipt=parent/FOOTER_REPORT
    if receipt.is_file():
        with receipt.open('rb') as f:
            return footer_result(f.read(8193))
    # An interrupted attempt is not silently repeated on another member.
    if (parent/FOOTER_ATTEMPT).exists():
        raise ValueError('FOOTER_ATTEMPT_EXISTS')
    gate=source_gate_receipt(parent)
    with (parent/'market_monthly_quality_selection.local.json').open('rb') as f:
        selected_raw=f.read(QUALITY_RECEIPT_LIMIT+1)
    if hashlib.sha256(selected_raw).hexdigest()!=gate['selection_sha256']:
        raise ValueError('FOOTER_SELECTION_CHANGED')
    selected=json.loads(selected_raw)['selected']
    row=next((r for r in selected if 12<=r['size']<=FOOTER_LIMIT),None)
    if row is None:
        raise ValueError('FOOTER_NO_BOUNDED_CANDIDATE')
    paths=zip_paths(read_folders(parent/'research_folders.local.json').get('market_zips',[]))
    archive=local_zip(paths[row['archive_index']])
    target=local_folder(str(parent/'ctl_pyarrow_26_0_1'))
    marker=target/'ctl-owned.txt'
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size!=len(b'CTL_PYARROW_26_0_1\n') or marker.read_bytes()!=b'CTL_PYARROW_26_0_1\n':
        raise ValueError('PARQUET_UNOWNED_ENV')
    python=target/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if not python.is_file():
        raise ValueError('PARQUET_NOT_INSTALLED')
    # Exclusive create before any actual member access, once per installation.
    with (parent/FOOTER_ATTEMPT).open('xb') as f:
        f.write(b'ONE_MEMBER_METADATA_ONLY\n')
        f.flush()
        os.fsync(f.fileno())
    if load_market_candidates(parent)[0]!=gate['catalog_sha256']:
        raise ValueError('FOOTER_SOURCE_CHANGED')
    raw=footer_member_bytes(archive,row['member'],row['size'],row['crc32'])
    if load_market_candidates(parent)[0]!=gate['catalog_sha256']:
        raise ValueError('FOOTER_SOURCE_CHANGED')
    done=subprocess.run([str(python),'-I','-c',FOOTER_WORKER],input=raw,cwd=str(parent),
                        env=parquet_env(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                        timeout=120,check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    report=footer_result(done.stdout)
    payload=json.dumps(report,sort_keys=True).encode('utf-8')
    atomic(receipt,payload)
    with receipt.open('rb') as f:
        if f.read(8193)!=payload:
            raise ValueError('FOOTER_SAVE_FAILED')
    return report


def footer_report_text(report):
    lines=['実Parquet構造確認（1候補・メタデータのみ）','データ行復号 0 / 2026年評価なし / 研究実行ロック中',
           '物理的期間隔離：未検証','列構造：']
    lines.extend(f"  {f['name']}: {f['type']} / {f['zone']}" for f in report['fields'])
    g=report['groups']
    lines.append(f"行グループ分類（メタデータ上）：2025年以前 {g['before']} / 境界混在 {g['crossing']} / 封印期間 {g['reserved']} / 判定不能 {g['unverified']}")
    return '\n'.join(lines)


# Logical prefix adapter. Real mode validates only, no scientific metrics.
# Immutable memory buffer; full timestamp column is decoded for order checks.
# Arrow may internally decode pages containing reserved price rows.
BATCH_ADAPTER_REPORT='market_batch_adapter.local.json'
BATCH_ADAPTER_ATTEMPT='market_batch_adapter_attempt.local.json'
SESSION_CONNECTION_REPORT='market_session_connection.local.json'
SESSION_CONNECTION_ATTEMPT='market_session_connection_attempt.local.json'
BATCH_ADAPTER_WORKER=r'''
import io,sys,json,math,hashlib
from datetime import datetime
import pyarrow as pa
import pyarrow.parquet as pq
if pa.__version__!='26.0.1':
    raise ValueError('BATCH_VERSION')
LIMIT=32*1024*1024
STEP=60000000000
EPOCH=datetime(1970,1,1)
FIRST=(datetime(2022,3,7)-EPOCH).days*86400*1000000000
CUTOFF=(datetime(2026,1,1)-EPOCH).days*86400*1000000000
NAMES=['datetime','Open','High','Low','Close','Volume']
SCHEMA=pa.schema([('datetime',pa.timestamp('ns')),
                  *[(k,pa.float64()) for k in NAMES[1:5]],
                  ('Volume',pa.int64()),('source',pa.large_string())])
def prefix_rows(raw,batch_size=8192):
    if not 12<=len(raw)<=LIMIT or raw[:4]!=b'PAR1' or raw[-4:]!=b'PAR1':
        raise ValueError('BATCH_FORMAT')
    if not 0<int.from_bytes(raw[-8:-4],'little')<=min(len(raw)-12,4*1024*1024):
        raise ValueError('BATCH_FOOTER')
    with pq.ParquetFile(io.BytesIO(raw),pre_buffer=False,thrift_string_size_limit=1048576,
                        thrift_container_size_limit=100000) as p:
        if p.schema_arrow!=SCHEMA or not 1<=p.metadata.num_rows<=2000000 or not 1<=p.num_row_groups<=4096:
            raise ValueError('BATCH_SCHEMA')
        if type(batch_size) is not int or not 1<=batch_size<=8192:
            raise ValueError('BATCH_SIZE')
        # Do not assume chronology based on footer extrema. Inspect only
        # timestamps in this pass, including reserved dates for ordering.
        prior=-1
        count=0
        total=0
        before_hash=hashlib.sha256()
        for batch in p.iter_batches(batch_size=batch_size,columns=['datetime'],use_threads=False):
            ticks=batch.column(0).cast(pa.int64()).to_pylist()
            for t in ticks:
                if type(t) is not int or t<=prior:
                    raise ValueError('BATCH_ORDER')
                prior=t
                total+=1
                if t<CUTOFF:
                    if t<FIRST or t%STEP:
                        raise ValueError('BATCH_TIME')
                    count+=1
                    before_hash.update(t.to_bytes(8,'little',signed=True))
        if total!=p.metadata.num_rows or count==0:
            raise ValueError('BATCH_EMPTY_OR_COUNT')
        remaining=count
        after_hash=hashlib.sha256()
        for batch in p.iter_batches(batch_size=batch_size,columns=NAMES,use_threads=False):
            # Slice before converting any price values to Python. Never
            # inspect or emit reserved prices, even within a crossing batch.
            take=min(remaining,batch.num_rows)
            part=batch.slice(0,take)
            columns=[part.column(0).cast(pa.int64()).to_pylist()]
            columns.extend(part.column(i).to_pylist() for i in range(1,6))
            for tick,o,h,l,c,v in zip(*columns):
                if type(tick) is not int or not FIRST<=tick<CUTOFF or tick%STEP:
                    raise ValueError('BATCH_PERIOD')
                if (any(type(x) is not float or not math.isfinite(x) or not 0<x<=10**18 for x in (o,h,l,c)) or
                        h<max(o,l,c) or l>min(o,h,c) or type(v) is not int or v<0):
                    raise ValueError('BATCH_OHLCV')
                after_hash.update(tick.to_bytes(8,'little',signed=True))
                yield [tick//STEP,o,h,l,c,v]
            remaining-=take
            if remaining==0:
                break
        if remaining or before_hash.digest()!=after_hash.digest():
            raise ValueError('BATCH_PREFIX_MISMATCH')
def session_sample(raw,schedule):
    # Fixed engineering selection: first observed scheduled regular session.
    # No selection based on price, return, volume or aggregation outcome.
    if type(schedule) is not list or not 1<=len(schedule)<=1500:
        raise ValueError('SAMPLE_CALENDAR')
    days={}
    previous=''
    for day,offset,length in schedule:
        parsed=datetime.strptime(day,'%Y-%m-%d')
        base=(parsed-EPOCH).days*1440
        if parsed.strftime('%Y-%m-%d')!=day or day<=previous or not FIRST//STEP<=base<CUTOFF//STEP or type(offset) is not int or offset not in (-300,-240) or type(length) is not int or not 1<=length<=390:
            raise ValueError('SAMPLE_CALENDAR')
        previous=day
        days[base//1440]=(day,offset,length)
    chosen=None
    rows=[]
    for row in prefix_rows(raw):
        minute=row[0]
        item=days.get(minute//1440)
        if item is None or not 570<=minute%1440<570+item[2]:
            continue
        if chosen is None:
            chosen=item
        if item==chosen:
            rows.append(row)
    if chosen is None:
        return {'status':'NO_REGULAR_SAMPLE'}
    if not 1<=len(rows)<=390:
        raise ValueError('SAMPLE_LIMIT')
    return {'status':'PASS','session':chosen,'rows':rows}
def make(dates,values,volumes):
    out=io.BytesIO()
    data={'datetime':dates,**{k:values for k in NAMES[1:5]},'Volume':volumes,'source':['invented']*len(dates)}
    pq.write_table(pa.Table.from_pydict(data,schema=SCHEMA),out,row_group_size=len(dates))
    return out.getvalue()
if sys.argv[1:]==['--fixture']:
    dates=[datetime(2025,7,7,9,30+i) for i in range(3)]+[datetime(2026,1,1,9,30),datetime(2026,1,2,9,30)]
    prices=[100.125,100.375,100.625,float('nan'),-1.0]
    volumes=[1,2,3,-1,-1]
    raw=make(dates,prices,volumes)
    rows=list(prefix_rows(raw,2))
    if rows!=list(prefix_rows(raw,3)) or [r[4] for r in rows]!=prices[:3] or len(rows)!=3:
        raise ValueError('BATCH_FIXTURE')
    bad=[(make([dates[0],dates[3],dates[1]],[1.0]*3,[1]*3),'BATCH_ORDER'),
         (make([dates[0],dates[0]],[1.0]*2,[1]*2),'BATCH_ORDER'),
         (make([dates[3]],[1.0],[1]),'BATCH_EMPTY_OR_COUNT'),
         (make([dates[0]],[float('nan')],[1]),'BATCH_OHLCV'),
         (make([datetime(2025,7,7,9,30,1)],[1.0],[1]),'BATCH_TIME')]
    for data,expected in bad:
        try:
            list(prefix_rows(data,2))
        except ValueError as exc:
            if str(exc)!=expected:
                raise
        else:
            raise ValueError('BATCH_REJECTION')
    sample=session_sample(raw,[['2025-07-07',-240,3]])
    if sample!={'status':'PASS','session':('2025-07-07',-240,3),'rows':rows} or session_sample(raw,[['2025-07-08',-240,390]])!={'status':'NO_REGULAR_SAMPLE'}:
        raise ValueError('SAMPLE_FIXTURE')
    print(json.dumps({'scope':'SYNTHETIC_ONLY','rows':rows},allow_nan=False))
elif sys.argv[1:]==['--session-sample']:
    header=sys.stdin.buffer.read(4)
    size=int.from_bytes(header,'little')
    if len(header)!=4 or not 1<=size<=65536:
        raise ValueError('SAMPLE_HEADER')
    calendar=sys.stdin.buffer.read(size)
    if len(calendar)!=size:
        raise ValueError('SAMPLE_HEADER')
    raw=sys.stdin.buffer.read(LIMIT+1)
    print(json.dumps(session_sample(raw,json.loads(calendar)),allow_nan=False))
elif not sys.argv[1:]:
    raw=sys.stdin.buffer.read(LIMIT+1)
    result='PASS'
    try:
        for _ in prefix_rows(raw):
            pass
    except ValueError as exc:
        code=str(exc)
        result=code if code in ('BATCH_FORMAT','BATCH_FOOTER','BATCH_SCHEMA','BATCH_ORDER','BATCH_TIME','BATCH_EMPTY_OR_COUNT','BATCH_PERIOD','BATCH_OHLCV','BATCH_PREFIX_MISMATCH') else 'BATCH_VALIDATION'
    except Exception:
        result='BATCH_READER'
    print(json.dumps({'scope':'LOCAL_ADAPTER_VALIDATION_ONLY','status':result,
                      'scientific_execution':'LOCKED','holdout_evaluation':'NOT_PERFORMED',
                      'physical_isolation':'UNVERIFIED'}))
else:
    raise ValueError('BATCH_ARGS')
'''


def synthetic_batch_adapter_checkpoint(parent):
    parent=local_folder(str(parent))
    target=local_folder(str(parent/'ctl_pyarrow_26_0_1'))
    marker=target/'ctl-owned.txt'
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size!=len(b'CTL_PYARROW_26_0_1\n') or marker.read_bytes()!=b'CTL_PYARROW_26_0_1\n':
        raise ValueError('PARQUET_UNOWNED_ENV')
    python=target/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    raw=parquet_command(python,['-c',BATCH_ADAPTER_WORKER,'--fixture'],parent,120,capture=True)
    if len(raw)>4096:
        raise ValueError('BATCH_FIXTURE_LIMIT')
    out=json.loads(raw)
    start=session_day_base('2025-07-07')+570
    rows=[[start+i,*([price]*4),i+1] for i,price in enumerate((100.125,100.375,100.625))]
    if out!={'scope':'SYNTHETIC_ONLY','rows':rows}:
        raise ValueError('BATCH_FIXTURE_RESULT')
    # Naive Eastern wall clock mapped using explicit calendar offset.
    mapped=map_session_rows([('2025-07-07',-240,3)],[[r[0]+240,*r[1:]] for r in rows],float_prices=True)
    session=mapped['sessions'][0]
    bars=aggregate_session_rows(session['rows'],3,1,float_prices=True)['bars']
    stats=describe_session_horizon([(3,session['rows'])],1,float_prices=True)
    expected=(0.25/100.125+0.25/100.375)/2
    if mapped['outside']!=0 or [r[4] for r in bars]!=[100.125,100.375,100.625] or stats['observed_pairs']!=2 or not math.isclose(stats['mean_return'],expected,rel_tol=1e-12):
        raise ValueError('BATCH_FIXTURE_INTEGRATION')
    return {'scope':'SYNTHETIC_ONLY','status':'PASS'}


def batch_adapter_result(raw):
    if len(raw)>4096:
        raise ValueError('BATCH_RESULT_LIMIT')
    out=json.loads(raw)
    if (type(out) is not dict or set(out)!={'scope','status','scientific_execution','holdout_evaluation','physical_isolation'} or
            out['scope']!='LOCAL_ADAPTER_VALIDATION_ONLY' or out['scientific_execution']!='LOCKED' or
            out['holdout_evaluation']!='NOT_PERFORMED' or out['physical_isolation']!='UNVERIFIED' or
            out['status'] not in ('PASS','BATCH_FORMAT','BATCH_FOOTER','BATCH_SCHEMA','BATCH_ORDER','BATCH_TIME','BATCH_EMPTY_OR_COUNT','BATCH_PERIOD','BATCH_OHLCV','BATCH_PREFIX_MISMATCH','BATCH_VALIDATION','BATCH_READER')):
        raise ValueError('BATCH_RESULT')
    return out


def session_connection_result(raw):
    if len(raw)>4096:
        raise ValueError('SESSION_CONNECTION_RESULT')
    obj=json.loads(raw)
    if (type(obj) is not dict or set(obj)!={'scope','status','horizons','research_access','physical_isolation'} or
            obj['scope']!='LOCAL_SESSION_CONNECTION_ONLY' or obj['research_access']!='LOCKED' or obj['physical_isolation']!='UNVERIFIED' or
            obj['status'] not in ('PASS','NO_REGULAR_SAMPLE','INCOMPLETE_WINDOWS') or
            obj['horizons']!=([1,5,15,30] if obj['status']=='PASS' else [])):
        raise ValueError('SESSION_CONNECTION_RESULT')
    return obj


def session_connection_check(sample,schedule):
    report={'scope':'LOCAL_SESSION_CONNECTION_ONLY','status':'NO_REGULAR_SAMPLE','horizons':[],
            'research_access':'LOCKED','physical_isolation':'UNVERIFIED'}
    if sample=={'status':'NO_REGULAR_SAMPLE'}:
        return report
    if type(sample) is not dict or set(sample)!={'status','session','rows'} or sample['status']!='PASS' or sample['session'] not in schedule:
        raise ValueError('SESSION_SAMPLE_INVALID')
    day,offset,length=sample['session']
    start=session_day_base(day)+570
    rows=sample['rows']
    if type(rows) is not list or not 1<=len(rows)<=length or any(type(r) is not list or len(r)!=6 or type(r[0]) is not int or not start<=r[0]<start+length for r in rows):
        raise ValueError('SESSION_SAMPLE_INVALID')
    mapped=map_session_rows([sample['session']],[[r[0]-offset,*r[1:]] for r in rows],float_prices=True)
    if mapped['outside'] or len(mapped['sessions'])!=1 or len(mapped['sessions'][0]['rows'])!=len(rows):
        raise ValueError('SESSION_SAMPLE_MAPPING')
    relative=mapped['sessions'][0]['rows']
    by_minute={r[0]:r[1:] for r in relative}
    all_nonempty=True
    for h in RESEARCH_HORIZONS:
        result=aggregate_session_rows(relative,length,h,float_prices=True)
        expected=[]
        for begin in range(0,length-length%h,h):
            window=[by_minute.get(i) for i in range(begin,begin+h)]
            if None not in window:
                expected.append((begin,window[0][0],max(r[1] for r in window),min(r[2] for r in window),window[-1][3],sum(r[4] for r in window)))
        if (result['bars']!=expected or result['missing_windows']+len(expected)!=length//h or
                result['tail_minutes']!=length%h or result['missing_minutes']!=length-len(relative)):
            raise ValueError('SESSION_AGGREGATION_MISMATCH')
        all_nonempty=all_nonempty and bool(expected)
    report['status']='PASS' if all_nonempty else 'INCOMPLETE_WINDOWS'
    report['horizons']=[1,5,15,30] if all_nonempty else []
    return report


def market_batch_adapter_probe(parent,*,integration=False):
    parent=local_folder(str(parent))
    receipt=parent/(SESSION_CONNECTION_REPORT if integration else BATCH_ADAPTER_REPORT)
    attempt=parent/(SESSION_CONNECTION_ATTEMPT if integration else BATCH_ADAPTER_ATTEMPT)
    validate=session_connection_result if integration else batch_adapter_result
    if receipt.is_file():
        with receipt.open('rb') as f:
            return validate(f.read(4097))
    if attempt.exists():
        raise ValueError('BATCH_ATTEMPT_EXISTS')
    # Require completed structural probe; its legacy receipt does not bind
    # identity. Recheck current selection, do not assert it is the same member.
    with (parent/FOOTER_REPORT).open('rb') as f:
        footer_result(f.read(8193))
    if integration:
        with (parent/BATCH_ADAPTER_REPORT).open('rb') as f:
            if batch_adapter_result(f.read(4097))['status']!='PASS':
                raise ValueError('BATCH_PREREQUISITE')
    gate=source_gate_receipt(parent)
    schedule=None
    if integration:
        with (parent/CALENDAR_RECEIPT).open('rb') as f:
            calendar_raw=f.read(131073)
        if len(calendar_raw)>131072 or hashlib.sha256(calendar_raw).hexdigest()!=gate['calendar_sha256']:
            raise ValueError('SESSION_CALENDAR_CHANGED')
        schedule=json.loads(calendar_raw)['sessions']
    with (parent/'market_monthly_quality_selection.local.json').open('rb') as f:
        selected_raw=f.read(QUALITY_RECEIPT_LIMIT+1)
    if hashlib.sha256(selected_raw).hexdigest()!=gate['selection_sha256']:
        raise ValueError('BATCH_SELECTION_CHANGED')
    selected=json.loads(selected_raw)['selected']
    row=next((r for r in selected if 12<=r['size']<=FOOTER_LIMIT),None)
    if row is None:
        raise ValueError('BATCH_NO_CANDIDATE')
    paths=zip_paths(read_folders(parent/'research_folders.local.json').get('market_zips',[]))
    archive=local_zip(paths[row['archive_index']])
    target=local_folder(str(parent/'ctl_pyarrow_26_0_1'))
    marker=target/'ctl-owned.txt'
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size!=len(b'CTL_PYARROW_26_0_1\n') or marker.read_bytes()!=b'CTL_PYARROW_26_0_1\n':
        raise ValueError('PARQUET_UNOWNED_ENV')
    python=target/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if not python.is_file():
        raise ValueError('PARQUET_NOT_INSTALLED')
    with attempt.open('xb') as f:
        f.write(b'ONE_MEMBER_SESSION_CONNECTION\n' if integration else b'ONE_MEMBER_LOGICAL_PREFIX_VALIDATION\n')
        f.flush()
        os.fsync(f.fileno())
    if load_market_candidates(parent)[0]!=gate['catalog_sha256']:
        raise ValueError('BATCH_SOURCE_CHANGED')
    raw=footer_member_bytes(archive,row['member'],row['size'],row['crc32'])
    if load_market_candidates(parent)[0]!=gate['catalog_sha256']:
        raise ValueError('BATCH_SOURCE_CHANGED')
    args=[str(python),'-I','-c',BATCH_ADAPTER_WORKER]
    if integration:
        calendar=json.dumps(schedule,separators=(',',':')).encode('utf-8')
        if len(calendar)>65536:
            raise ValueError('SESSION_CALENDAR_LIMIT')
        raw=len(calendar).to_bytes(4,'little')+calendar+raw
        args.append('--session-sample')
    done=subprocess.run(args,input=raw,cwd=str(parent),
                        env=parquet_env(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                        timeout=120,check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if integration:
        if len(done.stdout)>131072:
            raise ValueError('SESSION_SAMPLE_LIMIT')
        report=session_connection_check(json.loads(done.stdout),schedule)
    else:
        report=batch_adapter_result(done.stdout)
    payload=json.dumps(report,sort_keys=True).encode('utf-8')
    atomic(receipt,payload)
    with receipt.open('rb') as f:
        if f.read(4097)!=payload:
            raise ValueError('BATCH_SAVE')
    return report


def batch_adapter_text(report):
    status=report['status']
    return ('実Parquet接続検査（1候補・論理期間制限）\n'
            '結果：'+status+'\n'
            '日時順序・2025年以前OHLCV形式の検査のみ / 研究実行ロック中\n'
            '2026年価格の研究・評価なし / 内部復号・物理隔離は未保証\n'
            '実データ値・銘柄・行数の出力なし')


# Operational control plane. This is not the shared scientific RunGuard.
# No market member read, no task execution, no remote lease mutation.
CONTROL_DB='runner_control_plane.local.sqlite'
CONTROL_LAUNCH=os.urandom(16).hex()
CONTROL_QUEUE_URL='https://raw.githubusercontent.com/mibesamiti-png/Chappy-Trading-Lab/refs/heads/main/TASK_QUEUE.json'
CONTROL_LEASE_URL='https://raw.githubusercontent.com/mibesamiti-png/Chappy-Trading-Lab/refs/heads/coordination/lease/coordination/lease.json'
CONTROL_IDS=tuple('CTL-%03d'%i for i in range(1,7))


def control_remote_read(url,opener=None):
    if url not in (CONTROL_QUEUE_URL,CONTROL_LEASE_URL):
        raise ValueError('CONTROL_ENDPOINT')
    if opener is None:
        opener=urllib.request.urlopen
    requested=url+'?ctl_check='+str(time.time_ns())
    req=urllib.request.Request(requested,headers={'User-Agent':'Chappy-Trading-Lab-Control-ReadOnly','Cache-Control':'no-cache, no-store'})
    with opener(req,timeout=8) as response:
        if response.status!=200 or response.geturl()!=requested:
            raise ValueError('CONTROL_RESPONSE')
        raw=response.read(65537)
    if len(raw)>65536:
        raise ValueError('CONTROL_LIMIT')
    return json.loads(raw)


def control_queue_summary(q,lease):
    if (type(q) is not dict or q.get('schema_version')!=1 or type(q.get('revision')) is not int or
            type(q.get('holdout')) is not dict or q['holdout'].get('year')!=2026 or q['holdout'].get('status')!='locked'):
        raise ValueError('CONTROL_QUEUE')
    tasks=q.get('tasks')
    if type(tasks) is not list or not 1<=len(tasks)<=64:
        raise ValueError('CONTROL_QUEUE')
    by={}
    for item in tasks:
        if (type(item) is not dict or item.get('id') not in CONTROL_IDS or item['id'] in by or
                type(item.get('priority')) is not int or item['priority']<=0 or
                item.get('status') not in ('blocked','completed','approval_required','ready','pending')):
            raise ValueError('CONTROL_QUEUE')
        deps=item.get('depends_on',[])
        if type(deps) is not list or len(deps)>6 or any(type(x) is not str or x not in CONTROL_IDS or x==item['id'] for x in deps) or len(set(deps))!=len(deps):
            raise ValueError('CONTROL_QUEUE')
        by[item['id']]=item
    if set(by)!=set(CONTROL_IDS) or by['CTL-006']['status']!='approval_required':
        raise ValueError('CONTROL_QUEUE')
    if any(by[x]['status']!='completed' for x in CONTROL_IDS[1:5]) or by['CTL-005'].get('decision')!='no_go_for_new_predictive_models_on_this_branch':
        raise ValueError('CONTROL_SCOPE_CHANGED')
    for item in tasks:
        if item['status']=='completed' and any(by[d]['status']!='completed' for d in item.get('depends_on',[])):
            raise ValueError('CONTROL_DEPENDENCY')
    ready=[item for item in tasks if item['status']=='ready' and all(by[d]['status']=='completed' for d in item.get('depends_on',[]))]
    ready.sort(key=lambda item:(item['priority'],item['id']))
    if type(lease) is not dict or lease.get('schema_version')!=1:
        raise ValueError('CONTROL_LEASE')
    if lease.get('status')=='idle' and lease.get('owner') is None and lease.get('task_ids')==[] and lease.get('expires_utc') is None:
        remote='OBSERVED_IDLE_NOT_ACQUIRED'
    elif lease.get('status')=='active' and type(lease.get('owner')) is str and bool(lease['owner']) and type(lease.get('task_ids')) is list and bool(lease['task_ids']) and type(lease.get('expires_utc')) is str:
        remote='OBSERVED_ACTIVE_STOP'
    else:
        raise ValueError('CONTROL_LEASE')
    return {'revision':q['revision'],'completed':4,'next_task':ready[0]['id'] if ready else ('CTL-001' if by['CTL-001']['status']=='blocked' else 'NONE'),
            'task_status':by['CTL-001']['status'],'remote':remote,'research_access':'LOCKED'}


def control_evidence(parent):
    # Existing receipt validation, not a reread of market members.
    gate=source_gate_receipt(parent)
    evidence={'catalog_sha256':gate['catalog_sha256'],'selection_sha256':gate['selection_sha256'],
              'calendar_sha256':gate['calendar_sha256'],'index_map_sha256':gate['index_map_sha256']}
    for name,validator in ((BATCH_ADAPTER_REPORT,batch_adapter_result),(SESSION_CONNECTION_REPORT,session_connection_result)):
        with (parent/name).open('rb') as f:
            raw=f.read(4097)
        if validator(raw)['status']!='PASS':
            raise ValueError('CONTROL_PREREQUISITE')
        evidence[name]=hashlib.sha256(raw).hexdigest()
    return hashlib.sha256(json.dumps(evidence,sort_keys=True).encode('utf-8')).hexdigest()


def control_checkpoint(parent,launch,evidence,queue_summary):
    # Local engineering ledger only. Transactions serialize this ledger,
    # not other research writers. No implicit recovery of a research lease.
    parent=local_folder(str(parent))
    if not re.fullmatch(r'[0-9a-f]{32}',launch) or not re.fullmatch(r'[0-9a-f]{64}',evidence):
        raise ValueError('CONTROL_ID')
    fingerprint=hashlib.sha256(json.dumps({'evidence':evidence,'revision':queue_summary['revision'],
                                           'task_status':queue_summary['task_status']},sort_keys=True).encode('utf-8')).hexdigest()
    path=parent/CONTROL_DB
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError('CONTROL_PATH')
    db=sqlite3.connect(path,timeout=1,isolation_level=None)
    try:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS continuity (id INTEGER PRIMARY KEY CHECK(id=1), fingerprint TEXT NOT NULL, first_launch TEXT NOT NULL, second_launch TEXT, CHECK(second_launch IS NULL OR second_launch<>first_launch))')
        row=db.execute('SELECT fingerprint,first_launch,second_launch FROM continuity WHERE id=1').fetchone()
        if row is None:
            db.execute('INSERT INTO continuity VALUES(1,?,?,NULL)',(fingerprint,launch))
            state='RESTART_REQUIRED'
        elif row[0]!=fingerprint:
            state='EVIDENCE_CHANGED_STOP'
        elif row[2] is not None:
            state='REOPENED'
        elif row[1]==launch:
            state='RESTART_REQUIRED'
        else:
            db.execute('UPDATE continuity SET second_launch=? WHERE id=1',(launch,))
            state='REOPENED'
        db.commit()
    finally:
        db.close()
    return state


def control_plane_run(parent,launch=CONTROL_LAUNCH):
    q=control_remote_read(CONTROL_QUEUE_URL)
    lease=control_remote_read(CONTROL_LEASE_URL)
    summary=control_queue_summary(q,lease)
    if summary['remote']!='OBSERVED_IDLE_NOT_ACQUIRED':
        return {**summary,'continuity':'REMOTE_ACTIVE_STOP'}
    evidence=control_evidence(parent)
    return {**summary,'continuity':control_checkpoint(parent,launch,evidence,summary)}


def control_plane_text(summary):
    states={'RESTART_REQUIRED':'保存完了・アプリ再起動後に再確認','REOPENED':'別起動IDで保存状態再読込成功',
            'EVIDENCE_CHANGED_STOP':'証拠または研究キュー変更・停止','REMOTE_ACTIVE_STOP':'共有実行権が使用中・停止'}
    return ('研究実行管理（準備・読取専用）\n'
            '完了済み研究：CTL-002〜005（GitHub記録） / 再実行なし\n'
            '次の候補：'+summary['next_task']+' / CTL-001状態：'+summary['task_status']+'\n'
            '共有実行権：'+('空き応答を確認・未取得' if summary['remote']=='OBSERVED_IDLE_NOT_ACQUIRED' else '使用中応答・停止')+'\n'
            'ローカル継続性：'+states[summary['continuity']]+'\n'
            '研究実行ロック中 / 新規研究・市場本体読取・2026年評価なし\n'
            '実際の別AIセッション・共通研究DB・共有実行権取得は未検証')


# CTL-001 operational pilot only, no scientific computation.
DUAL_PR=41
RESUME_PR=43
RESUME_HEAD='67dc316a9a58556f8a98a2e4a6bc99a2cac59acb'
RESUME_PROTOCOL='guarded-artificial-two-stage-v1'
DUAL_HEAD='649c92eb2cb89dc3c0396c714f6bfd46cc9f7a1f'
DUAL_BASE='/repos/mibesamiti-png/Chappy-Trading-Lab'
DUAL_LEASE=DUAL_BASE+'/contents/coordination/lease.json'
DUAL_LEASE_GET=DUAL_LEASE+'?ref=coordination%2Flease'
DUAL_QUEUE=DUAL_BASE+'/contents/TASK_QUEUE.json?ref=main'
DUAL_JOURNAL='dual_guard_pilot.local.json'
DUAL_STATUS_TEXT='CTL-001 operational pilot: local guard acquired; prior checkpoint preserved; no market reads or research. Release follows. This is not CTL-001 completion.'


class DualNoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def dual_api(endpoint,method='GET',body=None,token=None):
    allowed={('GET',x) for x in (DUAL_QUEUE,DUAL_LEASE_GET,DUAL_BASE+'/pulls/41',DUAL_BASE+'/pulls/43',DUAL_BASE+'/pulls?state=open&per_page=100')}
    allowed|={('PUT',DUAL_LEASE),('POST',DUAL_BASE+'/issues/41/comments'),('POST',DUAL_BASE+'/issues/43/comments'),('GET',MAIL_GET),('POST',MAIL_POST)}
    if (method,endpoint) not in allowed:
        raise ValueError('DUAL_ENDPOINT')
    data=json.dumps(body,separators=(',',':')).encode('utf-8') if body is not None else None
    if type(token) is not str or not re.fullmatch(r'[A-Za-z0-9_]{20,255}',token):
        raise ValueError('DUAL_AUTH')
    req=urllib.request.Request('https://api.github.com'+endpoint,data=data,method=method,
                               headers={'Authorization':'Bearer '+token,'Accept':'application/vnd.github+json',
                                        'X-GitHub-Api-Version':'2022-11-28','User-Agent':'Chappy-Trading-Lab',
                                        'Cache-Control':'no-cache, no-store','Content-Type':'application/json'})
    with urllib.request.build_opener(DualNoRedirect()).open(req,timeout=15) as response:
        if response.geturl()!=req.full_url:
            raise ValueError('DUAL_REDIRECT')
        raw=response.read(1048577)
    if len(raw)>1048576:
        raise ValueError('DUAL_RESPONSE_LIMIT')
    return json.loads(raw)


def dual_contents(obj):
    if type(obj) is not dict or obj.get('type')!='file' or obj.get('encoding')!='base64' or not re.fullmatch(r'[0-9a-f]{40}',obj.get('sha','')):
        raise ValueError('DUAL_CONTENTS')
    raw=base64.b64decode(''.join(obj['content'].split()),validate=True)
    if len(raw)>65536:
        raise ValueError('DUAL_CONTENTS')
    return obj['sha'],json.loads(raw)


def dual_local_guard(path,owner,deadline,action):
    path=Path(path)
    if path.name.lower()!='run_guard.sqlite' or path.is_symlink() or not path.is_file():
        raise ValueError('DUAL_DB_PATH')
    local_folder(str(path.parent))
    db=sqlite3.connect(path.resolve().as_uri()+'?mode=rw',uri=True,timeout=2,isolation_level=None)
    try:
        db.execute('PRAGMA trusted_schema=OFF')
        for table,columns in [('guard',['id','owner','status','deadline','checkpoint']),('completed',['task','revision','owner','finished'])]:
            if db.execute('SELECT type FROM sqlite_master WHERE name=?',(table,)).fetchone()!=('table',) or [r[1] for r in db.execute('PRAGMA table_info('+table+')')]!=columns:
                raise ValueError('DUAL_DB_SCHEMA')
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND tbl_name IN ('guard','completed')").fetchone():
            raise ValueError('DUAL_DB_TRIGGER')
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT owner,status,deadline FROM guard WHERE id=1').fetchone()
        if action in ('idle','acquire'):
            if row is not None and row[1]!='released':
                raise ValueError('DUAL_LOCAL_BUSY')
            if action=='acquire':
                if row is None:
                    db.execute("INSERT INTO guard VALUES(1,?,'active',?,?)",(owner,deadline,'{}'))
                else:
                    # Preserve prior scientific checkpoint and completed table.
                    db.execute("UPDATE guard SET owner=?,status='active',deadline=? WHERE id=1",(owner,deadline))
        elif action=='live':
            if row!=(owner,'active',deadline) or datetime.fromisoformat(deadline)<=datetime.now(timezone.utc):
                raise ValueError('DUAL_LOCAL_LOST')
        elif action=='release':
            if row!=(owner,'active',deadline):
                raise ValueError('DUAL_LOCAL_LOST')
            db.execute("UPDATE guard SET status='released' WHERE id=1")
        elif action=='not_owned':
            if row is not None and row[:2]==(owner,'active'):
                raise ValueError('DUAL_LOCAL_ACTIVE')
        else:
            raise ValueError('DUAL_ACTION')
        db.commit()
    finally:
        db.close()


def dual_auth_check(api):
    # Authenticated read only. Never rerun a completed job to test login.
    _,q=dual_contents(api(DUAL_QUEUE))
    _,lease=dual_remote_lease(api)
    control_queue_summary(q,lease)
    return 'PASS'


def dual_remote_lease(api):
    return dual_contents(api(DUAL_LEASE_GET))


def dual_remote_write(api,sha,obj):
    data=base64.b64encode(json.dumps(obj,sort_keys=True,indent=2).encode('utf-8')+b'\n').decode('ascii')
    result=api(DUAL_LEASE,'PUT',{'message':'CTL-001 bounded operational lease pilot','branch':'coordination/lease','sha':sha,'content':data})
    if type(result) is not dict or not re.fullmatch(r'[0-9a-f]{40}',result.get('content',{}).get('sha','')):
        raise ValueError('DUAL_WRITE_RESPONSE')


def dual_owned(obj,owner,deadline,claim_pr=DUAL_PR):
    return (obj.get('schema_version')==1 and obj.get('status')=='active' and obj.get('owner')==owner and
            obj.get('claim_pr')==claim_pr and obj.get('task_ids')==['CTL-001'] and obj.get('expires_utc')==deadline)


def resume_file(parent,stage,kind):
    if type(stage) is not int or stage not in (1,2) or kind not in ('checkpoint','journal'):
        raise ValueError('RESUME_STAGE')
    return parent/('guarded_resume_%d_%s.local.json'%(stage,kind))


def resume_read(path):
    if path.is_symlink() or getattr(path.lstat(),'st_file_attributes',0)&0x400 or not path.is_file():
        raise ValueError('RESUME_PATH')
    with path.open('rb') as f:
        raw=f.read(8193)
    if len(raw)>8192:
        raise ValueError('RESUME_LIMIT')
    value=json.loads(raw)
    if type(value) is not dict:
        raise ValueError('RESUME_SCHEMA')
    return value


def resume_db_identity(path):
    p=Path(path)
    local_folder(str(p.parent))
    st=p.lstat()
    if p.name.lower()!='run_guard.sqlite' or not stat.S_ISREG(st.st_mode) or p.is_symlink() or getattr(st,'st_file_attributes',0)&0x400:
        raise ValueError('RESUME_DB')
    return {'path':str(p.resolve()),'device':st.st_dev,'inode':st.st_ino}


def resume_expected_bars():
    # Independent formula for fixed invented one-minute rows. Minute 7
    # is absent, therefore the 5..9 window must not be fabricated.
    return [[i,100+i,106+i,99+i,105+i,15] for i in range(0,30,5) if i!=5]


def resume_checkpoint_read(parent,stage):
    obj=resume_read(resume_file(parent,stage,'checkpoint'))
    fields={'schema','protocol','scope','stage','db','bars'} if stage==1 else {'schema','protocol','scope','stage','db','previous_sha','pairs','sum'}
    if (set(obj)!=fields or obj['schema']!=1 or obj['protocol']!=RESUME_PROTOCOL or obj['scope']!='SYNTHETIC_ONLY' or
            obj['stage']!=stage or type(obj['db']) is not dict or set(obj['db'])!={'path','device','inode'}):
        raise ValueError('RESUME_CHECKPOINT')
    if stage==1 and obj['bars']!=resume_expected_bars():
        raise ValueError('RESUME_CHECKPOINT')
    if stage==2:
        previous=resume_checkpoint_read(parent,1)
        digest=hashlib.sha256(json.dumps(previous,sort_keys=True).encode('utf-8')).hexdigest()
        if obj['db']!=previous['db'] or obj['previous_sha']!=digest or obj['pairs']!=3 or obj['sum']!=15:
            raise ValueError('RESUME_CHECKPOINT')
    return obj


def resume_next(parent):
    prior=resume_read(parent/DUAL_JOURNAL)
    if prior.get('phase')!='RELEASED' or prior.get('status')!='PASS':
        raise ValueError('RESUME_PREREQUISITE')
    for stage in (1,2):
        journal=resume_file(parent,stage,'journal')
        checkpoint=resume_file(parent,stage,'checkpoint')
        if not journal.exists() and not checkpoint.exists():
            if stage==1 and (resume_file(parent,2,'journal').exists() or resume_file(parent,2,'checkpoint').exists()):
                raise ValueError('RESUME_ORDER')
            return stage
        if not journal.exists() or not checkpoint.exists():
            raise ValueError('RESUME_RECONCILE_REQUIRED')
        obj=resume_read(journal)
        if obj.get('phase')!='RELEASED' or obj.get('status')!='PASS' or obj.get('stage')!=stage:
            raise ValueError('RESUME_RECONCILE_REQUIRED')
        resume_checkpoint_read(parent,stage)
    return 0


def handoff_guard_read(identity,journal):
    # Read only the ownership metadata, not the private checkpoint or
    # completed research payloads. Never create a DB or acquire a lock.
    path=Path(identity['path'])
    if resume_db_identity(path)!=identity:
        raise ValueError('HANDOFF_DB_CHANGED')
    db=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2,isolation_level=None)
    try:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        if db.execute("SELECT type FROM sqlite_master WHERE name='guard'").fetchone()!=('table',):
            raise ValueError('HANDOFF_DB_SCHEMA')
        if [row[1] for row in db.execute('PRAGMA table_info(guard)')]!=['id','owner','status','deadline','checkpoint']:
            raise ValueError('HANDOFF_DB_SCHEMA')
        row=db.execute('SELECT owner,status,deadline FROM guard WHERE id=1').fetchone()
        if row!=(journal['owner'],'released',journal['deadline']):
            raise ValueError('HANDOFF_LOCAL_STATE')
    finally:
        db.close()


CTL001_STARTUP_FILE='ctl001_startup_readonly.local.json'


def ctl001_local_snapshot(parent):
    # Use only the previously selected DB, bound to both existing artificial
    # checkpoints. Never search drives, create a DB, read research values,
    # acquire ownership, or claim identity with the original Work registry.
    parent=local_folder(str(parent))
    report={'schema':1,'scope':'LOCAL_SELECTED_DB_ONLY','ctl001':'BLOCKED',
            'pilot_receipts':'UNVERIFIED','selected_db':'UNVERIFIED',
            'completed_task_ids':'UNVERIFIED','completed_count':0,
            'original_registry_identity':'UNVERIFIED','exact_protocol_revisions':'UNVERIFIED',
            'independent_agent':'UNVERIFIED','research_dependencies':'UNVERIFIED',
            'research_access':'LOCKED','holdout':'LOCKED','market_member_reads':0}
    if not (parent/DUAL_JOURNAL).exists():
        return report
    try:
        if resume_next(parent)!=0:
            return report
        checkpoint=resume_checkpoint_read(parent,2)
        journal=resume_read(resume_file(parent,2,'journal'))
        report['pilot_receipts']='PASS'
    except Exception:
        report['pilot_receipts']='FAIL'
        return report
    identity=checkpoint['db']
    try:
        path=Path(identity['path'])
        if resume_db_identity(path)!=identity:
            raise ValueError('CTL001_SELECTED_IDENTITY')
        # Single consistent read transaction, not a scientific lease.
        db=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2,isolation_level=None)
        try:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            for table,cols in (('guard',['id','owner','status','deadline','checkpoint']),
                               ('completed',['task','revision','owner','finished'])):
                if (db.execute('SELECT type FROM sqlite_master WHERE name=?',(table,)).fetchone()!=('table',)
                        or [r[1] for r in db.execute('PRAGMA table_info('+table+')')]!=cols):
                    raise ValueError('CTL001_DB_SCHEMA')
            if db.execute('SELECT owner,status,deadline FROM guard WHERE id=1').fetchone()!=(journal['owner'],'released',journal['deadline']):
                raise ValueError('CTL001_GUARD_CHANGED')
            expected=('CTL-002','CTL-003','CTL-004','CTL-005')
            tasks={r[0] for r in db.execute('SELECT DISTINCT task FROM completed WHERE task IN (?,?,?,?)',expected)}
            db.rollback()
        finally:
            db.close()
        if resume_db_identity(path)!=identity:
            raise ValueError('CTL001_SELECTED_IDENTITY')
        report['selected_db']='PASS'
        report['completed_count']=len(tasks)
        report['completed_task_ids']='PASS' if tasks==set(expected) else 'FAIL'
    except Exception:
        report['selected_db']='FAIL'
    return report


def ctl001_startup_text(report):
    return ('CTL-001 起動時読取検査：人工保存記録 '+report['pilot_receipts']+
            ' / 選択済みDB '+report['selected_db']+
            ' / 完了ID '+str(report['completed_count'])+'/4 '+report['completed_task_ids']+
            ' / 元Workとの同一性・研究ライブラリ・独立AI未確認 / 研究ロック中')


CTL001_DEP_FILE='ctl001_runtime_dependencies.local.json'
CTL001_DEP_KEYS=('sqlite','numpy','pandas','pyarrow','exchange_calendars')
CTL001_DEP_WORKER=r'''
import contextlib
import importlib
import json
import os
import sqlite3

def probe(name):
    try:
        if name=='sqlite':
            with contextlib.closing(sqlite3.connect(':memory:')) as db:
                ok=db.execute('SELECT 2+3').fetchone()==(5,)
        else:
            mod=importlib.import_module(name)
            if name=='numpy':
                ok=int(mod.array([2,3]).sum())==5
            elif name=='pandas':
                ok=int(mod.Series([2,3]).sum())==5
            elif name=='pyarrow':
                ok=mod.array([2,3]).to_pylist()==[2,3]
            elif name=='exchange_calendars':
                cal=mod.get_calendar('XNYS',start='2025-01-02',end='2025-01-10')
                ok=bool(cal.is_session('2025-01-06')) and not bool(cal.is_session('2025-01-05'))
            else:
                ok=False
        return 'PASS' if ok else 'FAIL_OPERATION'
    except ModuleNotFoundError as exc:
        return 'NOT_INSTALLED' if exc.name==name else 'FAIL_IMPORT'
    except PermissionError:
        return 'FAIL_PERMISSION'
    except (ImportError,OSError):
        return 'FAIL_IMPORT'
    except Exception:
        return 'FAIL_OPERATION'

# Suppress dependency output; never export exception strings, paths or versions.
with open(os.devnull,'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
    result={name:probe(name) for name in ('sqlite','numpy','pandas','pyarrow','exchange_calendars')}
print(json.dumps(result,sort_keys=True))
'''
CTL001_DEP_CODES=('PASS','NOT_INSTALLED','FAIL_IMPORT','FAIL_PERMISSION','FAIL_OPERATION',
                  'FAIL_TIMEOUT','FAIL_IO','FAIL_RECEIPT')


def ctl001_dependency_snapshot(parent):
    parent=local_folder(str(parent))
    checks=dict.fromkeys(CTL001_DEP_KEYS,'FAIL_IO')
    base=Path(sys.executable)
    if base.name.lower()=='pythonw.exe':
        base=base.with_name('python.exe')
    try:
        if not base.is_file():
            raise FileNotFoundError()
        raw=parquet_command(base,['-B','-c',CTL001_DEP_WORKER],parent,45,capture=True)
        try:
            if len(raw)>4096:
                raise ValueError('CTL001_DEP_SIZE')
            obj=json.loads(raw)
            if (type(obj) is not dict or set(obj)!=set(CTL001_DEP_KEYS) or
                    any(type(v) is not str or v not in CTL001_DEP_CODES[:5] for v in obj.values())):
                raise ValueError('CTL001_DEP_FORMAT')
            checks=obj
        except (ValueError,TypeError,UnicodeError,RecursionError):
            checks=dict.fromkeys(CTL001_DEP_KEYS,'FAIL_RECEIPT')
    except subprocess.TimeoutExpired:
        checks=dict.fromkeys(CTL001_DEP_KEYS,'FAIL_TIMEOUT')
    except (OSError,subprocess.CalledProcessError):
        pass
    report={'schema':1,'scope':'RUNNER_BASE_ISOLATED_INTERPRETER_ONLY',
            'checks':checks,'work_environment':'UNVERIFIED','research_access':'LOCKED',
            'holdout':'LOCKED','market_member_reads':0}
    dest=parent/CTL001_DEP_FILE
    atomic(dest,json.dumps(report,sort_keys=True).encode('utf-8'))
    if resume_read(dest)!=report:
        raise ValueError('CTL001_DEP_SAVE')
    return report


def ctl001_dependency_text(report):
    return ('CTL-001 起動Pythonの人工ライブラリ検査：'+
            ' / '.join(k+' '+report['checks'][k] for k in CTL001_DEP_KEYS)+
            ' / 元Work環境は未確認・研究ロック中')


CTL001_ROUTE_FILE='ctl001_existing_runtime_routes.local.json'


def ctl001_existing_routes(parent,version):
    """Reuse the validated same-version diagnostics, without rerunning them.

    A recorded PASS is evidence of a previous check, not a new execution
    or a claim of current scientific permissions. Base Python and the
    dedicated Parquet interpreter are deliberately separate.
    """
    parent=local_folder(str(parent))
    report={'schema':1,'scope':'EXISTING_LOCAL_RUNTIME_EVIDENCE_ONLY',
            'version':version,'parquet_route':'UNVERIFIED','calendar_index_route':'UNVERIFIED',
            'scientific_pipeline_route':'UNVERIFIED','original_work':'UNVERIFIED',
            'research_access':'LOCKED','holdout':'LOCKED','market_member_reads':0}
    try:
        diag=diagnostic_read(parent,version)
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        diag=None
    if diag is not None:
        checks={row['key']:row['status'] for row in diag['steps']}
        def state(keys):
            values=[checks.get(key) for key in keys]
            if all(v=='PASS' for v in values):
                return 'RECORDED_PASS'
            if any(v not in ('PASS','SKIP_NOT_CONFIGURED',None) for v in values):
                return 'RECORDED_FAILURE'
            return 'UNVERIFIED'
        report['parquet_route']=state(('parquet',))
        report['calendar_index_route']=state(('calendar_index',))
        report['scientific_pipeline_route']=state(('ohlcv','aggregation','horizons','session_map',
                                                'statistics','pipeline','prefix','batch_adapter'))
        # Evidence of a cached PASS does not substitute for the owned
        # environment still being present. Do not search outside this folder.
        if report['parquet_route']=='RECORDED_PASS':
            try:
                target=local_folder(str(parent/'ctl_pyarrow_26_0_1'))
                marker=target/'ctl-owned.txt'
                exe=target/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
                local_folder(str(exe.parent))
                for p in (marker,exe):
                    st=p.lstat()
                    if (not stat.S_ISREG(st.st_mode) or p.is_symlink() or
                            getattr(st,'st_file_attributes',0)&0x400):
                        raise ValueError('RUNTIME_ROUTE_PATH')
                if marker.stat().st_size!=len(b'CTL_PYARROW_26_0_1\n') or marker.read_bytes()!=b'CTL_PYARROW_26_0_1\n':
                    raise ValueError('RUNTIME_ROUTE_MARKER')
            except (OSError,ValueError):
                report['parquet_route']='UNVERIFIED'
        if report['parquet_route']!='RECORDED_PASS' and report['scientific_pipeline_route']=='RECORDED_PASS':
            report['scientific_pipeline_route']='UNVERIFIED'
    dest=parent/CTL001_ROUTE_FILE
    atomic(dest,json.dumps(report,sort_keys=True).encode())
    if resume_read(dest)!=report:
        raise ValueError('CTL001_ROUTE_SAVE')
    return report


def lab_execution_readiness(parent, store, dependencies, routes):
    """Local readiness only; does not authorize, acquire or execute research.
    Reuse current startup dependency results and existing diagnostics.
    Never resolve archived Work paths or open market archive contents.
    """
    parent=local_folder(str(parent))
    report={'schema':1,'scope':'LAB_OWNED_READINESS_ONLY','store':'UNVERIFIED',
            'artifacts':0,'completed_revisions':0,'registered_zips':0,
            'input_metadata':'UNVERIFIED','base_dependencies':'UNVERIFIED',
            'cutover_phase':'UNVERIFIED','store_blocker':'UNVERIFIED',
            'parquet_route':'UNVERIFIED','pipeline_route':'UNVERIFIED',
            'legacy_local_routes':'PAUSED','legacy_retirement':'UNVERIFIED','authority':'NONE',
            'execution':'LOCKED','holdout':'LOCKED','market_member_reads':0}
    try:
        result=store.inspect_store(parent/'research_store.sqlite',include_cutover_phase=True)
        if (result.get('cutover_phase') not in ('NONE','PREPARED','REQUESTED','FENCED_LOCKED')
                or any(result.get(k)!=v for k,v in (('authority','NONE'),('execution','LOCKED'),('holdout','LOCKED')))):
            raise ValueError('D3_READINESS_CUTOVER')
        report.update(cutover_phase=result['cutover_phase'],store='PASS',store_blocker='NONE',artifacts=result['artifact_count'],
                      completed_revisions=result['completion_total'])
    except Exception as exc:
        code=exc.args[0] if len(exc.args)==1 and type(exc.args[0]) is str else None
        blockers={'LAB_CUTOVER_BASELINE_CHANGED':'CUTOVER_BASELINE_MISMATCH',
                  'LAB_CUTOVER_RECORD':'CUTOVER_RECORD_INVALID',
                  'D3_READINESS_CUTOVER':'CUTOVER_RECORD_INVALID',
                  'ORIGIN_DATABASE_SIDECAR_PRESENT':'SQLITE_SIDECAR_PRESENT',
                  'STORE_UNAVAILABLE_OR_INCOMPLETE':'STORE_UNAVAILABLE_OR_INCOMPLETE'}
        report.update(store='FAIL',store_blocker=blockers.get(code,'STORE_CHECK_FAILED'))
    try:
        config=read_folders(parent/'research_folders.local.json')
        paths=zip_paths(config.get('market_zips',[]))
        report['registered_zips']=len(paths)
        report['input_metadata']='PRESENT' if paths else 'NOT_CONFIGURED'
    except Exception:
        report['input_metadata']='FAIL'
    checks=dependencies.get('checks',{})
    if set(checks)==set(CTL001_DEP_KEYS) and all(v in CTL001_DEP_CODES for v in checks.values()):
        report['base_dependencies']='PASS' if all(v=='PASS' for v in checks.values()) else 'INCOMPLETE'
    for source,target in (('parquet_route','parquet_route'),('scientific_pipeline_route','pipeline_route')):
        value=routes.get(source)
        if value in ('RECORDED_PASS','RECORDED_FAILURE','UNVERIFIED'):
            report[target]=value
    return report


def lab_readiness_text(report):
    return ('Lab研究実行準備：専用DB '+report['store']+
            '（軽量検査・成果内容のSHA256未照合）'+
            ' / 成果 '+str(report['artifacts'])+'件 / 完了履歴 '+str(report['completed_revisions'])+
            '件 / 登録ZIP '+str(report['registered_zips'])+'件（属性のみ） '+report['input_metadata']+
            ' / 基本依存 '+report['base_dependencies']+' / Parquet '+report['parquet_route']+
            ' / 既存処理 '+report['pipeline_route']+
            (' / 専用DBの確認項目 '+report['store_blocker'] if report['store']=='FAIL' else '')+
            ' / 権限移行（保存記録のみ） '+report['cutover_phase']+
            ' / このLabの旧経路停止・旧Work停止未確認・実行権なし・研究2026ロック中')


def ctl001_route_text(report):
    return ('CTL-001 既存環境の検査証拠（再計算なし）：専用PyArrow '+report['parquet_route']+
            ' / 保存済みカレンダー索引 '+report['calendar_index_route']+
            ' / 人工処理パイプライン '+report['scientific_pipeline_route']+
            ' / 元Work環境未確認・研究ロック中')


def ctl001_startup_save(parent):
    parent=local_folder(str(parent))
    report=ctl001_local_snapshot(parent)
    dest=parent/CTL001_STARTUP_FILE
    atomic(dest,json.dumps(report,sort_keys=True).encode('utf-8'))
    if resume_read(dest)!=report:
        raise ValueError('CTL001_REPORT_SAVE')
    return report


def handoff_summary(parent,api):
    parent=local_folder(str(parent))
    _,q=dual_contents(api(DUAL_QUEUE))
    sha,lease=dual_remote_lease(api)
    summary=control_queue_summary(q,lease)
    if summary['remote']!='OBSERVED_IDLE_NOT_ACQUIRED' or summary['task_status']!='blocked':
        raise ValueError('HANDOFF_REMOTE_OR_QUEUE')
    stage=resume_next(parent)
    if stage!=0:
        return {'status':'PENDING_SYNTHETIC','revision':summary['revision'],'finished_stages':stage-1}
    last=resume_read(resume_file(parent,2,'journal'))
    checkpoint=resume_checkpoint_read(parent,2)
    if (type(last.get('owner')) is not str or not re.fullmatch(r'ctl-runner-pilot-[0-9a-f]{32}',last['owner'])
            or type(last.get('deadline')) is not str):
        raise ValueError('HANDOFF_JOURNAL')
    # A newer release by another writer is not the same evidence.
    if (lease.get('last_owner')!=last['owner'] or lease.get('last_claim_pr')!=RESUME_PR or
            lease.get('last_result_commit')!=RESUME_HEAD):
        raise ValueError('HANDOFF_REMOTE_RELEASE')
    handoff_guard_read(checkpoint['db'],last)
    # Second observation bounds this report; not an atomic cross-store lock.
    _,now=dual_contents(api(DUAL_QUEUE))
    now_sha,now_lease=dual_remote_lease(api)
    if now!=q or now_sha!=sha or now_lease!=lease:
        raise ValueError('HANDOFF_STATE_CHANGED')
    handoff_guard_read(checkpoint['db'],last)
    return {'status':'READY_FOR_FRESH_AGENT_PROBE','revision':summary['revision'],'finished_stages':2}


def handoff_text(summary):
    if summary['status']=='PENDING_SYNTHETIC':
        return '引き継ぎ準備：人工工程 %d/2 / 未完了 / 研究実行ロック中'%summary['finished_stages']
    if summary['status']!='READY_FOR_FRESH_AGENT_PROBE':
        raise ValueError('HANDOFF_STATUS')
    return ('CTL-001 引き継ぎ報告（読取専用）\n'
            'リポジトリ：mibesamiti-png/Chappy-Trading-Lab / キュー revision '+str(summary['revision'])+'\n'
            '人工2/2工程：保存済み・再実行なし / PR #43\n'
            'メイン画面認証：読取成功 / 同一の選択済みDB・解放記録照合成功\n'
            '共有リース：空き応答・最終解放記録一致（未取得）\n'
            'CTL-002〜005：GitHub上で完了 / CTL-006：承認待ち / CTL-001：blocked\n'
            '次：別AIセッションから既存の状態・環境を確認する。完了済み工程を再実行しない。\n'
            '元Workの私有成果・共通DB同一性・別AI実行環境は未検証。\n'
            '研究実行ロック中 / 市場本体未読 / 2026年評価なし / スケジュールなし')


def resume_do_stage(parent,db_path,stage,live):
    live()
    identity=resume_db_identity(db_path)
    result={'schema':1,'protocol':RESUME_PROTOCOL,'scope':'SYNTHETIC_ONLY','stage':stage,'db':identity}
    if stage==1:
        rows=[(i,100+i,102+i,99+i,101+i,3) for i in range(30) if i!=7]
        aggregate=aggregate_session_rows(rows,30,5)
        result['bars']=[list(x) for x in aggregate['bars']]
        if result['bars']!=resume_expected_bars() or aggregate['missing_windows']!=1:
            raise ValueError('RESUME_AGGREGATION')
    elif stage==2:
        previous=resume_checkpoint_read(parent,1)
        if previous['db']!=identity:
            raise ValueError('RESUME_DB_CHANGED')
        bars=previous['bars']
        differences=[b[4]-a[4] for a,b in zip(bars,bars[1:]) if b[0]-a[0]==5]
        result.update(previous_sha=hashlib.sha256(json.dumps(previous,sort_keys=True).encode('utf-8')).hexdigest(),
                      pairs=len(differences),sum=sum(differences))
        if result['pairs']!=3 or result['sum']!=15:
            raise ValueError('RESUME_STATISTICS')
    else:
        raise ValueError('RESUME_STAGE')
    live()
    with resume_file(parent,stage,'checkpoint').open('xb') as f:
        f.write(json.dumps(result,sort_keys=True).encode('utf-8'))
        f.flush()
        os.fsync(f.fileno())
    if resume_checkpoint_read(parent,stage)!=result:
        raise ValueError('RESUME_SAVE')
    live()


def dual_run(parent,db_path,api,notify=lambda *_:None,*,resume_stage=None):
    parent=local_folder(str(parent))
    if os.path.lexists(parent/'research_store.sqlite'):
        raise ValueError('LAB_OWNED_LEGACY_ROUTE_PAUSED')
    if resume_stage is not None:
        if resume_next(parent)!=resume_stage:
            raise ValueError('RESUME_ORDER')
        if resume_stage==2 and resume_checkpoint_read(parent,1)['db']!=resume_db_identity(db_path):
            raise ValueError('RESUME_DB_CHANGED')
        claim_pr,claim_head=RESUME_PR,RESUME_HEAD
        dest=resume_file(parent,resume_stage,'journal')
    else:
        claim_pr,claim_head=DUAL_PR,DUAL_HEAD
        dest=parent/DUAL_JOURNAL
    if dest.exists():
        with dest.open('rb') as f:
            raw=f.read(4097)
        prior=json.loads(raw)
        if len(raw)>4096 or prior.get('status')!='PASS' or prior.get('phase')!='RELEASED':
            raise ValueError('DUAL_RECONCILE_REQUIRED')
        return 'PASS'
    _,q=dual_contents(api(DUAL_QUEUE))
    _,lease=dual_remote_lease(api)
    summary=control_queue_summary(q,lease)
    if summary['remote']!='OBSERVED_IDLE_NOT_ACQUIRED' or summary['task_status']!='blocked':
        raise ValueError('DUAL_QUEUE_OR_BUSY')
    pr=api(DUAL_BASE+'/pulls/'+str(claim_pr))
    if (pr.get('state')!='open' or pr.get('draft') is not True or pr.get('head',{}).get('sha')!=claim_head or
            pr.get('base',{}).get('ref')!='main' or pr.get('head',{}).get('repo',{}).get('full_name')!='mibesamiti-png/Chappy-Trading-Lab'):
        raise ValueError('DUAL_PR')
    claims=api(DUAL_BASE+'/pulls?state=open&per_page=100')
    if type(claims) is not list or len(claims)>=100 or any('CTL-001' in str(x.get('title','')).upper() and x.get('number') not in (4,5,6,7,41,43) for x in claims):
        raise ValueError('DUAL_OTHER_CLAIM')
    if control_checkpoint(parent,CONTROL_LAUNCH,control_evidence(parent),summary)!='REOPENED':
        raise ValueError('DUAL_RESTART_REQUIRED')
    owner='ctl-runner-pilot-'+os.urandom(16).hex()
    deadline=(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat()
    dual_local_guard(db_path,owner,deadline,'idle')
    record={'schema':1,'owner':owner,'deadline':deadline,'phase':'PREPARED','status':'INCOMPLETE'}
    if resume_stage is not None:
        record['stage']=resume_stage
    with dest.open('xb') as f:
        f.write(json.dumps(record,sort_keys=True).encode('utf-8'))
        f.flush()
        os.fsync(f.fileno())
    def save(phase,status='INCOMPLETE'):
        record.update(phase=phase,status=status)
        atomic(dest,json.dumps(record,sort_keys=True).encode('utf-8'))
        notify(phase)
    remote=False
    local=False
    reported=False
    try:
        sha,lease=dual_remote_lease(api)
        if control_queue_summary(q,lease)['remote']!='OBSERVED_IDLE_NOT_ACQUIRED':
            raise ValueError('DUAL_REMOTE_BUSY')
        claim=dict(lease)
        claim.update(status='active',owner=owner,claim_pr=claim_pr,task_ids=['CTL-001'],expires_utc=deadline)
        save('REMOTE_REQUEST')
        dual_remote_write(api,sha,claim)
        _,actual=dual_remote_lease(api)
        if not dual_owned(actual,owner,deadline,claim_pr):
            raise ValueError('DUAL_REMOTE_LOST')
        remote=True
        save('REMOTE_ACQUIRED')
        dual_local_guard(db_path,owner,deadline,'acquire')
        local=True
        save('LOCAL_ACQUIRED')
        def live():
            _,actual=dual_remote_lease(api)
            _,current_q=dual_contents(api(DUAL_QUEUE))
            if not dual_owned(actual,owner,deadline,claim_pr) or current_q!=q or datetime.fromisoformat(deadline)<=datetime.now(timezone.utc):
                raise ValueError('DUAL_REMOTE_LOST')
            dual_local_guard(db_path,owner,deadline,'live')
        live()
        if resume_stage is not None:
            resume_do_stage(parent,db_path,resume_stage,live)
        save('CHECKPOINT_SAVED')
        live()
        body=DUAL_STATUS_TEXT if resume_stage is None else ('CTL-001 synthetic guarded resume pilot: stage %d/2 checkpoint verified; release follows. No market research or holdout access.'%resume_stage)
        comment=api(DUAL_BASE+'/issues/'+str(claim_pr)+'/comments','POST',{'body':body})
        if type(comment) is not dict or type(comment.get('id')) is not int:
            raise ValueError('DUAL_REPORT')
        reported=True
    finally:
        # Ambiguous mutations stop; never release another owner's guard.
        if local:
            dual_local_guard(db_path,owner,deadline,'release')
            save('LOCAL_RELEASED')
        if remote:
            dual_local_guard(db_path,owner,deadline,'not_owned')
            sha,actual=dual_remote_lease(api)
            if not dual_owned(actual,owner,deadline,claim_pr):
                raise ValueError('DUAL_REMOTE_LOST')
            idle=dict(actual)
            idle.update(status='idle',owner=None,task_ids=[],expires_utc=None,last_owner=owner,
                        last_claim_pr=claim_pr,last_result_commit=claim_head,released_utc=datetime.now(timezone.utc).isoformat(),
                        last_run_status='Operational dual-guard pilot; no research or holdout access')
            idle.pop('claim_pr',None)
            dual_remote_write(api,sha,idle)
            _,verified=dual_remote_lease(api)
            if control_queue_summary(q,verified)['remote']!='OBSERVED_IDLE_NOT_ACQUIRED' or verified.get('last_owner')!=owner:
                raise ValueError('DUAL_RELEASE_UNVERIFIED')
            save('RELEASED','PASS' if local and reported else 'INCOMPLETE')
    if not (local and remote and reported):
        raise ValueError('DUAL_INCOMPLETE')
    return 'PASS'


# A fixed, local acceptance suite once per installed release.
DIAG_FILE='runner_diagnostics.local.json'
DIAG_LIMIT=16384
DIAG_STEPS=(('zip','人工ZIP・期間制限'),('parquet','既存Parquet環境'),
            ('ohlcv','人工OHLCV'),('aggregation','人工集計'),
            ('checkpoint','人工研究チェックポイント'),
            ('catalog','保存済みZIP目録・現行ファイル属性'),
            ('horizons','人工1・5・15・30分足集計'),
            ('session_map','人工取引セッション・UTC時刻対応'),
            ('calendar_fixture','人工カレンダー・限定SQL検査'),
            ('calendar_index','既存索引の2025年以前カレンダー'),
            ('statistics','人工記述統計・欠損境界検査'),
            ('pipeline','人工ZIP・Parquet・統計の統合検査'),
            ('source_gate','市場接続ロック・候補整合性検査'),
            ('prefix','人工Parquet行グループ・期間境界検査'),
            ('batch_adapter','人工Parquetバッチ・小数価格接続検査'),
            ('quality','保存済み月別選択の再現確認'))
DIAG_CODES=('PASS','SKIP_NOT_CONFIGURED','FAIL_TIMEOUT','FAIL_IO','FAIL_VALIDATION','FAIL_REPRODUCIBILITY','FAIL_INTERNAL')


def diagnostic_quality(parent):
    with (parent/'market_monthly_quality_selection.local.json').open('rb') as f:
        raw=f.read(QUALITY_RECEIPT_LIMIT+1)
    if len(raw)>QUALITY_RECEIPT_LIMIT:
        raise ValueError('DIAG_QUALITY_LIMIT')
    saved=json.loads(raw)
    if (type(saved) is not dict or saved.get('schema')!=1 or
            saved.get('scope')!='LOCAL_RETROSPECTIVE_MONTHLY_SELECTION' or
            saved.get('research_access')!='LOCKED' or saved.get('market_member_reads')!=0):
        raise ValueError('DIAG_QUALITY_RECEIPT')
    actual=quality_index_run(parent,saved['requested_count'],saved['seed'],saved['min_months'],saved['min_coverage_bps'],persist=False)
    if actual!=saved:
        raise ValueError('DIAG_REPRODUCIBILITY')


def diagnostic_read(parent,version):
    try:
        with (parent/DIAG_FILE).open('rb') as f:
            raw=f.read(DIAG_LIMIT+1)
    except FileNotFoundError:
        return None
    if len(raw)>DIAG_LIMIT:
        raise ValueError('DIAG_LIMIT')
    report=json.loads(raw)
    if (type(report) is not dict or report.get('schema')!=1 or
            report.get('scope')!='LOCAL_DEBUG_ONLY' or report.get('market_member_reads')!=0 or
            report.get('research_access')!='LOCKED'):
        raise ValueError('DIAG_SCHEMA')
    if report.get('version')!=version:
        return None
    rows=report.get('steps')
    if type(rows) is not list or len(rows)!=len(DIAG_STEPS):
        raise ValueError('DIAG_SCHEMA')
    for row,(key,_) in zip(rows,DIAG_STEPS):
        if (type(row) is not dict or set(row)!={'key','status','ms'} or row['key']!=key or
                row['status'] not in DIAG_CODES or type(row['ms']) is not int or not 0<=row['ms']<=86400000):
            raise ValueError('DIAG_SCHEMA')
    return report


def diagnostic_text(report):
    # Render only fixed labels, enumerated codes and numeric timings.
    lines=['Chappy Trading Lab '+report['version']+' 自動デバッグ報告',
           'この自動検査で市場ZIP本体未読 / 2026年評価なし / 研究実行ロック中']
    for row,(_,label) in zip(report['steps'],DIAG_STEPS):
        lines.append(f"{label}: {row['status']} ({row['ms']/1000:.2f}秒)")
    lines.append(f"成功 {sum(r['status']=='PASS' for r in report['steps'])}/{len(DIAG_STEPS)} / 未設定 {sum(r['status']=='SKIP_NOT_CONFIGURED' for r in report['steps'])}")
    return '\n'.join(lines)


def diagnostic_run(parent,version,notify=lambda *_:None):
    parent=local_folder(str(parent))
    def check_checkpoint():
        if not (parent/SYNTH_RUN_FILE).is_file():
            raise FileNotFoundError()
        if synthetic_run_read(parent)['status']!='COMPLETE':
            raise ValueError('DIAG_CHECKPOINT_INCOMPLETE')
    actions={
        'zip':lambda:synthetic_probe_checkpoint(parent/'synthetic_zip_probe.local.json'),
        'parquet':lambda:parquet_runtime(parent,False),
        'ohlcv':lambda:synthetic_ohlcv_checkpoint(parent),
        'aggregation':synthetic_aggregation,
        'checkpoint':check_checkpoint,
        'catalog':lambda:load_market_candidates(parent),
        'horizons':lambda:synthetic_horizon_checkpoint(parent),
        'session_map':lambda:synthetic_session_mapping_checkpoint(parent),
        'calendar_fixture':synthetic_calendar_probe,
        'calendar_index':lambda:calendar_index_checkpoint(parent),
        'statistics':lambda:synthetic_statistics_checkpoint(parent),
        'pipeline':lambda:synthetic_integrated_checkpoint(parent),
        'source_gate':lambda:source_gate_receipt(parent),
        'prefix':lambda:synthetic_prefix_checkpoint(parent),
        'batch_adapter':lambda:synthetic_batch_adapter_checkpoint(parent),
        'quality':lambda:diagnostic_quality(parent),
    }
    rows=[]
    for key,label in DIAG_STEPS:
        notify(label)
        start=time.monotonic()
        status='PASS'
        try:
            # Missing optional artifacts are not counted as success.
            if key in ('parquet','ohlcv','pipeline','prefix','batch_adapter') and not (parent/'ctl_pyarrow_26_0_1').is_dir():
                raise FileNotFoundError()
            if key=='catalog' and not (parent/'market_zip_catalog.local.json').is_file():
                raise FileNotFoundError()
            if key=='calendar_index' and not (parent/'existing_index_column_map.local.json').is_file():
                raise FileNotFoundError()
            if key=='source_gate' and not all((parent/name).is_file() for name in ('existing_index_column_map.local.json','market_monthly_quality_selection.local.json',CALENDAR_RECEIPT)):
                raise FileNotFoundError()
            if key=='quality' and not (parent/'market_monthly_quality_selection.local.json').is_file():
                raise FileNotFoundError()
            actions[key]()
        except FileNotFoundError:
            status='SKIP_NOT_CONFIGURED' if key in ('parquet','ohlcv','checkpoint','catalog','quality','calendar_index','pipeline','source_gate','prefix','batch_adapter') else 'FAIL_IO'
        except subprocess.TimeoutExpired:
            status='FAIL_TIMEOUT'
        except (OSError,subprocess.CalledProcessError):
            status='FAIL_IO'
        except (ValueError,sqlite3.Error,TypeError,KeyError,AttributeError,RecursionError) as exc:
            status='FAIL_REPRODUCIBILITY' if str(exc)=='DIAG_REPRODUCIBILITY' else 'FAIL_VALIDATION'
        except Exception:
            status='FAIL_INTERNAL'
        rows.append({'key':key,'status':status,'ms':max(0,int((time.monotonic()-start)*1000))})
    report={'schema':1,'scope':'LOCAL_DEBUG_ONLY','version':version,
            'market_member_reads':0,'research_access':'LOCKED','steps':rows}
    raw=json.dumps(report,sort_keys=True).encode('utf-8')
    atomic(parent/DIAG_FILE,raw)
    if diagnostic_read(parent,version)!=report:
        raise ValueError('DIAG_SAVE_FAILED')
    return report


# Job selection is separate from authority to execute. This release has
# no scientific dispatch contract: even a ready task is a proposal only.
JOB_MODES=('manual','assisted','autonomous')
JOB_LABELS={'CTL-001':'環境引き継ぎ','CTL-002':'既存研究監査','CTL-003':'研究計画固定',
            'CTL-004':'限定研究','CTL-005':'モデル研究判断','CTL-006':'最終評価承認'}

def job_snapshot(q,lease):
    summary=control_queue_summary(q,lease)
    # The current approved contract is revision 2 and has no new research
    # tasks. A changed queue requires a new reviewed dispatcher contract.
    if summary['revision']!=2:
        raise ValueError('JOB_REVISION_REVIEW_REQUIRED')
    rows=[]
    for item in sorted(q['tasks'],key=lambda x:(x['priority'],x['id'])):
        rows.append({'id':item['id'],'status':item['status'],'priority':item['priority'],
                     'dependencies':tuple(item.get('depends_on',[]))})
    return {'revision':summary['revision'],'remote':summary['remote'],'rows':rows,'access':'LOCKED'}


def job_decision(snapshot,mode,selected=None):
    if mode not in JOB_MODES:
        raise ValueError('JOB_MODE')
    rows={x['id']:x for x in snapshot['rows']}
    if selected is not None and selected not in rows:
        raise ValueError('JOB_ID')
    ready=[x['id'] for x in snapshot['rows'] if x['status']=='ready' and
           all(rows[d]['status']=='completed' for d in x['dependencies'])]
    target=selected if mode=='manual' else (ready[0] if ready else None)
    reason='NO_AUTHORIZED_JOB'
    if snapshot['remote']!='OBSERVED_IDLE_NOT_ACQUIRED':
        reason='REMOTE_BUSY'
    elif mode=='manual' and target is None:
        reason='SELECT_TASK'
    elif target is not None:
        state=rows[target]['status']
        reason={'completed':'ALREADY_COMPLETE','blocked':'BLOCKED','approval_required':'OWNER_APPROVAL_REQUIRED',
                'pending':'NOT_READY','ready':'DISPATCH_REVIEW_REQUIRED'}[state]
        if state=='ready' and target not in ready:
            reason='DEPENDENCY_BLOCKED'
    # Assisted mode may propose an environment diagnostic, never a new
    # hypothesis. Autonomous mode never treats a blocker as runnable.
    proposal='CTL-001' if mode=='assisted' and target is None and reason=='NO_AUTHORIZED_JOB' and rows['CTL-001']['status']=='blocked' else None
    return {'mode':mode,'task':target,'proposal':proposal,'reason':reason,
            'revision':snapshot['revision'],'dispatch':'LOCKED'}


def job_decision_text(result):
    reasons={'NO_AUTHORIZED_JOB':'許可済みの実行可能課題なし・停止',
             'REMOTE_BUSY':'共有実行権が使用中・停止','SELECT_TASK':'課題を選択してください',
             'ALREADY_COMPLETE':'完了済み・再実行なし','BLOCKED':'引き継ぎ等の未解決条件あり',
             'OWNER_APPROVAL_REQUIRED':'別途オーナー承認が必要','NOT_READY':'準備未完了',
             'DISPATCH_REVIEW_REQUIRED':'実行契約のレビューが必要','DEPENDENCY_BLOCKED':'依存課題が未完了'}
    return ('研究ジョブ管理（計画のみ） / revision '+str(result['revision'])+'\n'
            'モード：'+{'manual':'手動','assisted':'共同研究','autonomous':'自律研究'}[result['mode']]+'\n'
            '対象：'+(result['task'] or 'なし')+' / '+reasons[result['reason']]+'\n'
            +('次の提案：CTL-001 独立AI環境の未確認項目のみ確認（研究ではない）\n' if result['proposal'] else '')
            +'実行ロック中 / 2026年評価なし / 常駐・スケジュール未開始')


def job_fetch(api):
    # Use the live queue and lease, never cached credentials or old task
    # status. The decision is advisory; no acquire, post or dispatch.
    _,q=dual_contents(api(DUAL_QUEUE))
    _,lease=dual_remote_lease(api)
    return job_snapshot(q,lease)


# A bounded operational dispatcher, not a scientific executor.
# The sole supported contract emits a request for a genuinely fresh agent.
HANDOFF_JOB_FILE='fresh_agent_request.local.json'
HANDOFF_JOB_CONTRACT='ctl001-fresh-agent-readonly-v1'

def handoff_job_allowed(decision):
    return (decision['revision']==2 and decision['dispatch']=='LOCKED' and
            ((decision['mode']=='manual' and decision['task']=='CTL-001' and decision['reason']=='BLOCKED') or
             (decision['mode']=='assisted' and decision['proposal']=='CTL-001' and decision['reason']=='NO_AUTHORIZED_JOB')))


def handoff_job_record(snapshot):
    return {'schema':1,'contract':HANDOFF_JOB_CONTRACT,'task':'CTL-001',
            'revision':2,'state':'WAITING_EXTERNAL_AGENT','scope':'OPERATIONAL_READ_ONLY',
            'queue_sha256':hashlib.sha256(json.dumps(snapshot['rows'],sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest(),
            'research_access':'LOCKED','holdout':'LOCKED','schedule':'NOT_STARTED'}


def handoff_job_dispatch(parent,api,preview,mode,selected,approved=False):
    if approved is not True or not handoff_job_allowed(job_decision(preview,mode,selected)):
        raise ValueError('JOB_APPROVAL_REQUIRED')
    parent=local_folder(str(parent))
    # Revalidate the live decision after explicit approval.
    live=job_fetch(api)
    if live!=preview or not handoff_job_allowed(job_decision(live,mode,selected)):
        raise ValueError('JOB_PREVIEW_CHANGED')
    receipt=handoff_summary(parent,api)
    if receipt!={'status':'READY_FOR_FRESH_AGENT_PROBE','revision':2,'finished_stages':2}:
        raise ValueError('JOB_HANDOFF_NOT_READY')
    if job_fetch(api)!=live:
        raise ValueError('JOB_STATE_CHANGED')
    expected=handoff_job_record(live)
    dest=parent/HANDOFF_JOB_FILE
    # A single request per unchanged contract/queue. Do not replace,
    # recalculate or silently reopen a completed/interrupted request.
    try:
        with dest.open('xb') as f:
            f.write(json.dumps(expected,sort_keys=True).encode('utf-8'))
            f.flush()
            os.fsync(f.fileno())
    except FileExistsError:
        pass
    if resume_read(dest)!=expected:
        raise ValueError('JOB_SAVED_REQUEST_MISMATCH')
    return expected


def handoff_job_text(record):
    if (set(record)!={'schema','contract','task','revision','state','scope','queue_sha256','research_access','holdout','schedule'} or
            record['schema']!=1 or record['contract']!=HANDOFF_JOB_CONTRACT or record['task']!='CTL-001' or
            record['revision']!=2 or record['state']!='WAITING_EXTERNAL_AGENT' or
            record['scope']!='OPERATIONAL_READ_ONLY' or record['research_access']!='LOCKED' or
            record['holdout']!='LOCKED' or record['schedule']!='NOT_STARTED' or
            not re.fullmatch(r'[0-9a-f]{64}',record['queue_sha256'])):
        raise ValueError('JOB_RECORD')
    return ('CTL-001 独立AI引き継ぎ依頼 / 外部セッション結果待ち\n'
            '対象：mibesamiti-png/Chappy-Trading-Lab / queue revision 2\n'
            '契約：'+HANDOFF_JOB_CONTRACT+'\n'
            '新規AIセッションで最新main、PR #47 HANDOFF、PR #48の環境修復記録を確認してください。\n'
            '既存成果・チェックポイント・登録済み元ZIPの既存照合記録・元Workとランナーの共通DB同一性・通常権限での依存関係利用を確認してください。\n'
            '既存の検証結果を利用し、独立環境で未確認の項目だけを読取専用で確認してください。\n'
            '完了済み人工ジョブ・CTL-002〜005・全件検査は再実行しないこと。\n'
            'アクセス不能なら停止。新規研究・市場本体読取・2026年評価・定期実行・実行権取得は禁止。\n'
            'PASS / FAIL / UNVERIFIEDを項目別に報告し、私有パス・認証情報・数値結果を除外してください。\n'
            'この依頼は研究承認ではありません。CTL-001は未完了のままです。\n'
            '回答は次のJSONのみ。各値をPASS / FAIL / UNVERIFIEDに変更し、キーとrequest_idは変更しないでください。\n'
            +json.dumps(handoff_result_template(record),ensure_ascii=False,indent=2))


HANDOFF_RESULT_FILE='fresh_agent_result.local.json'
HANDOFF_CHECKS=('independent_session','private_artifacts','checkpoint','source_identity',
                'common_guard_identity','dependencies','completed_revisions')
HANDOFF_CHECK_LABELS={'independent_session':'独立AIセッション','private_artifacts':'既存の私有成果',
                      'checkpoint':'保存済みチェックポイント','source_identity':'元ZIP同一性の既存証拠',
                      'common_guard_identity':'元Workとランナーの共通DB同一性',
                      'dependencies':'通常権限の依存ライブラリ','completed_revisions':'完了済み研究の認識'}


def handoff_request_id(record):
    return hashlib.sha256(json.dumps(record,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()


def handoff_result_template(record):
    return {'schema':1,'contract':HANDOFF_JOB_CONTRACT,'request_id':handoff_request_id(record),
            'checks':{key:'UNVERIFIED' for key in HANDOFF_CHECKS}}


def handoff_result_validate(raw,record):
    if type(raw) is not str or not 1<=len(raw)<=4096:
        raise ValueError('RESULT_SIZE')
    def unique(pairs):
        obj={}
        for key,value in pairs:
            if key in obj:
                raise ValueError('RESULT_DUPLICATE_KEY')
            obj[key]=value
        return obj
    result=json.loads(raw,object_pairs_hook=unique)
    template=handoff_result_template(record)
    if (type(result) is not dict or set(result)!=set(template) or type(result['schema']) is not int or
            any(result[key]!=template[key] for key in ('schema','contract','request_id')) or
            type(result['checks']) is not dict or set(result['checks'])!=set(HANDOFF_CHECKS) or
            any(type(value) is not str or value not in ('PASS','FAIL','UNVERIFIED') for value in result['checks'].values())):
        raise ValueError('RESULT_CONTRACT')
    return result


def handoff_result_evaluate(result):
    checks=result['checks']
    return {'state':'REVIEW_REQUIRED' if all(v=='PASS' for v in checks.values()) else 'BLOCKED',
            'provenance':'OWNER_IMPORTED_AGENT_REPORT_UNVERIFIED','result':result,
            'research_access':'LOCKED','holdout':'LOCKED','schedule':'NOT_STARTED'}


def handoff_result_saved(parent,record,filename=HANDOFF_RESULT_FILE):
    dest=parent/filename
    if not dest.exists():
        return None
    saved=resume_read(dest)
    result=handoff_result_validate(json.dumps(saved.get('result')),record)
    if saved!=handoff_result_evaluate(result):
        raise ValueError('RESULT_SAVED_MISMATCH')
    return saved


def handoff_result_import(parent,api,raw,approved=False):
    if approved is not True:
        raise ValueError('RESULT_APPROVAL_REQUIRED')
    parent=local_folder(str(parent))
    record=resume_read(parent/HANDOFF_JOB_FILE)
    result=handoff_result_validate(raw,record)
    live=job_fetch(api)
    if (record!=handoff_job_record(live) or
            not handoff_job_allowed(job_decision(live,'manual','CTL-001'))):
        raise ValueError('RESULT_STALE_REQUEST')
    expected=handoff_result_evaluate(result)
    prior=handoff_result_saved(parent,record)
    if prior is not None:
        if prior!=expected:
            raise ValueError('RESULT_ALREADY_RECORDED')
        return prior
    dest=parent/HANDOFF_RESULT_FILE
    try:
        with dest.open('xb') as f:
            f.write(json.dumps(expected,sort_keys=True).encode('utf-8'))
            f.flush()
            os.fsync(f.fileno())
    except FileExistsError:
        pass
    if handoff_result_saved(parent,record)!=expected:
        raise ValueError('RESULT_SAVED_MISMATCH')
    return expected


def handoff_result_text(saved):
    checks=saved['result']['checks']
    lines=['CTL-001 外部AI報告（自己申告・未独立検証）']
    lines.extend(HANDOFF_CHECK_LABELS[key]+'：'+checks[key] for key in HANDOFF_CHECKS)
    lines.append('判定：'+('全項目PASS申告・証拠レビュー待ち' if saved['state']=='REVIEW_REQUIRED' else '未解決項目あり・停止'))
    lines.append('CTL-001未完了 / 研究実行ロック中 / 2026年評価なし / スケジュールなし')
    return '\n'.join(lines)


# Fixed, public GitHub mailbox. Never evaluate comments as code.
MAIL_POST=DUAL_BASE+'/issues/47/comments'
MAIL_GET=MAIL_POST+'?per_page=100&page=1'
MAIL_REQUEST='CTL_MAIL_REQUEST_V1\n'
MAIL_RESULT='CTL_MAIL_RESULT_V1\n'

def job_mail_body(record):
    return (MAIL_REQUEST+handoff_job_text(record)+
            '\nGitHub回答：PR #47 のコメントに CTL_MAIL_RESULT_V1 の1行と、その直後に回答JSONのみを投稿してください。'
            '\n公開コメントに私有パス・認証情報・研究数値・生データを含めないこと。')


def job_mail_scan(comments,record,request_tag=MAIL_REQUEST,result_tag=MAIL_RESULT,expected=None):
    if type(comments) is not list or len(comments)>=100:
        raise ValueError('MAIL_LIMIT')
    requests=[]
    results=[]
    if expected is None:
        expected=job_mail_body(record)
    for comment in comments:
        if type(comment) is not dict or type(comment.get('body')) is not str:
            raise ValueError('MAIL_FORMAT')
        body=comment['body']
        if not body.startswith((request_tag,result_tag)):
            continue
        if (comment.get('author_association') not in ('OWNER','MEMBER','COLLABORATOR') or
                type(comment.get('id')) is not int or comment['id']<=0 or len(body)>8192):
            raise ValueError('MAIL_AUTHOR_OR_FORMAT')
        if body.startswith(request_tag):
            if body!=expected:
                raise ValueError('MAIL_REQUEST_MISMATCH')
            requests.append(comment['id'])
        else:
            raw=body[len(result_tag):]
            handoff_result_validate(raw,record)
            results.append((comment['id'],raw))
    if len(requests)>1 or len(results)>1:
        raise ValueError('MAIL_AMBIGUOUS')
    if results and (not requests or results[0][0]<=requests[0]):
        raise ValueError('MAIL_ORDER')
    return (requests[0] if requests else None,results[0][1] if results else None)


def job_mail_exchange(parent,api,action,approved=False):
    if approved is not True or action not in ('send','receive'):
        raise ValueError('MAIL_APPROVAL')
    parent=local_folder(str(parent))
    record=resume_read(parent/HANDOFF_JOB_FILE)
    live=job_fetch(api)
    if record!=handoff_job_record(live) or not handoff_job_allowed(job_decision(live,'manual','CTL-001')):
        raise ValueError('MAIL_STALE_REQUEST')
    existing=handoff_result_saved(parent,record)
    if existing is not None:
        return ('SAVED',handoff_result_text(existing))
    request_id,raw=job_mail_scan(api(MAIL_GET),record)
    if action=='receive':
        if raw is None:
            return ('WAITING','GitHub回答なし・研究未実行')
        saved=handoff_result_import(parent,api,raw,approved=True)
        return ('SAVED',handoff_result_text(saved))
    if request_id is not None:
        return ('SENT','GitHub依頼は既に保存済み / PR #47 / 回答待ち')
    if job_fetch(api)!=live:
        raise ValueError('MAIL_STATE_CHANGED')
    response=api(MAIL_POST,'POST',{'body':job_mail_body(record)})
    if type(response) is not dict or type(response.get('id')) is not int:
        raise ValueError('MAIL_POST_UNCERTAIN')
    seen,_=job_mail_scan(api(MAIL_GET),record)
    if seen!=response['id']:
        raise ValueError('MAIL_POST_UNCERTAIN')
    return ('SENT','GitHub依頼送信・読取照合成功 / PR #47 / 回答待ち')


MAIL_POLL_SECONDS=30
MAIL_MAX_POLLS=20

def job_next_action(saved):
    if saved is None:
        return 'WAIT_FOR_RESPONSE'
    checks=saved['result']['checks']
    if saved['state']=='REVIEW_REQUIRED' and all(v=='PASS' for v in checks.values()):
        return 'OWNER_EVIDENCE_REVIEW'
    if checks['independent_session']!='PASS':
        return 'FRESH_SESSION_REQUIRED'
    if any(v!='PASS' for v in checks.values()):
        return 'RESOLVE_UNVERIFIED_CHECKS'
    raise ValueError('MAIL_NEXT_STATE')


def job_next_text(saved):
    return {'WAIT_FOR_RESPONSE':'次の行動：AI回答待ち',
            'OWNER_EVIDENCE_REVIEW':'次の行動：独立した証拠レビュー・承認待ち',
            'FRESH_SESSION_REQUIRED':'次の行動：独立AIセッションで未確認項目を検証（自動再実行なし）',
            'RESOLVE_UNVERIFIED_CHECKS':'次の行動：失敗・未確認項目だけを確認（自動再実行なし）'}[job_next_action(saved)]


def job_auto_receive(parent,api,cancel,notify=lambda *_:None,approved=False,wait_seconds=MAIL_POLL_SECONDS,max_polls=MAIL_MAX_POLLS):
    # One bounded, opt-in receive session. No posting, auto-start,
    # automatic retry after errors or scientific dispatch.
    if approved is not True or type(wait_seconds) is not int or not 1<=wait_seconds<=60 or type(max_polls) is not int or not 1<=max_polls<=MAIL_MAX_POLLS:
        raise ValueError('MAIL_POLL_APPROVAL')
    for attempt in range(max_polls):
        if cancel.is_set():
            return ('STOPPED','自動受信を停止しました。')
        state,report=job_mail_exchange(parent,api,'receive',approved=True)
        if state=='SAVED':
            record=resume_read(parent/HANDOFF_JOB_FILE)
            saved=handoff_result_saved(parent,record)
            if saved is None:
                raise ValueError('MAIL_RESULT_MISSING')
            return ('SAVED',report+'\n'+job_next_text(saved))
        if state!='WAITING':
            raise ValueError('MAIL_POLL_STATE')
        notify(attempt+1,max_polls)
        if attempt+1<max_polls and cancel.wait(wait_seconds):
            return ('STOPPED','自動受信を停止しました。')
    return ('TIMEOUT','自動受信：確認上限に到達。回答未着のため停止。再開は手動。')


# One follow-up attempt, separate immutable files and mailbox tags.
FOLLOWUP_JOB_FILE='fresh_agent_followup_request.local.json'
FOLLOWUP_RESULT_FILE='fresh_agent_followup_result.local.json'
FOLLOWUP_REQUEST='CTL_MAIL_FOLLOWUP_REQUEST_V1\n'
FOLLOWUP_RESULT='CTL_MAIL_FOLLOWUP_RESULT_V1\n'

def followup_record(first,saved):
    if saved['state']!='BLOCKED' or job_next_action(saved) not in ('FRESH_SESSION_REQUIRED','RESOLVE_UNVERIFIED_CHECKS'):
        raise ValueError('FOLLOWUP_NOT_REQUIRED')
    return {**first,'attempt':2,'previous_request_id':handoff_request_id(first),
            'previous_result_sha256':handoff_request_id(saved)}


def followup_context(parent,snapshot):
    first=resume_read(parent/HANDOFF_JOB_FILE)
    if first!=handoff_job_record(snapshot) or not handoff_job_allowed(job_decision(snapshot,'manual','CTL-001')):
        raise ValueError('FOLLOWUP_STALE')
    saved=handoff_result_saved(parent,first)
    if saved is None:
        raise ValueError('FOLLOWUP_NO_PRIOR_RESULT')
    expected=followup_record(first,saved)
    path=parent/FOLLOWUP_JOB_FILE
    if path.exists():
        if resume_read(path)!=expected:
            raise ValueError('FOLLOWUP_REQUEST_MISMATCH')
        result=handoff_result_saved(parent,expected,FOLLOWUP_RESULT_FILE)
        return expected,True,result
    if (parent/FOLLOWUP_RESULT_FILE).exists():
        raise ValueError('FOLLOWUP_ORPHAN')
    return expected,False,None


def followup_body(record):
    return (FOLLOWUP_REQUEST+'CTL-001 独立AI再検証依頼（第2回・別セッション必須）\n'
            '対象：mibesamiti-png/Chappy-Trading-Lab / queue revision 2\n'
            '契約：'+HANDOFF_JOB_CONTRACT+'\n'
            '前回の報告は未解決。新規AIセッションで最新main、PR #47 HANDOFF、PR #48の環境修復記録を確認してください。\n'
            '既存の私有成果、チェックポイント、元ZIP同一性の既存証拠、共通DB同一性、通常権限の依存関係、完了済み課題の認識を確認してください。前回の自己申告を独立確認済みと扱わないこと。\n'
            '既存研究・人工ジョブは再実行せず、アクセス不能なら停止。新規研究・市場本体読取・2026年評価・定期実行・実行権取得は禁止。\n'
            'PR #47のコメントに CTL_MAIL_FOLLOWUP_RESULT_V1 の1行と、その直後に以下のJSONのみ投稿してください。各値はPASS / FAIL / UNVERIFIED。キーとrequest_idは変更しないこと。\n'
            '公開コメントに私有パス・認証情報・研究数値・生データを含めないこと。\n'
            +json.dumps(handoff_result_template(record),ensure_ascii=False,indent=2))


def followup_write_once(path,expected):
    try:
        with path.open('xb') as f:
            f.write(json.dumps(expected,sort_keys=True).encode('utf-8'))
            f.flush()
            os.fsync(f.fileno())
    except FileExistsError:
        pass
    if resume_read(path)!=expected:
        raise ValueError('FOLLOWUP_SAVE_MISMATCH')


def followup_exchange(parent,api,action,approved=False):
    if approved is not True or action not in ('send','receive'):
        raise ValueError('FOLLOWUP_APPROVAL')
    parent=local_folder(str(parent))
    live=job_fetch(api)
    record,issued,saved=followup_context(parent,live)
    if saved is not None:
        return ('SAVED',handoff_result_text(saved)+'\n'+job_next_text(saved))
    if not issued and action!='send':
        raise ValueError('FOLLOWUP_NOT_ISSUED')
    body=followup_body(record)
    request_id,raw=job_mail_scan(api(MAIL_GET),record,FOLLOWUP_REQUEST,FOLLOWUP_RESULT,body)
    if not issued and request_id is not None:
        raise ValueError('FOLLOWUP_REMOTE_ORPHAN')
    if followup_context(parent,job_fetch(api))!=(record,issued,None):
        raise ValueError('FOLLOWUP_STATE_CHANGED')
    if action=='receive':
        if raw is None:
            return ('WAITING','第2回回答待ち')
        result=handoff_result_evaluate(handoff_result_validate(raw,record))
        followup_write_once(parent/FOLLOWUP_RESULT_FILE,result)
        if handoff_result_saved(parent,record,FOLLOWUP_RESULT_FILE)!=result:
            raise ValueError('FOLLOWUP_RESULT_MISMATCH')
        return ('SAVED',handoff_result_text(result)+'\n'+job_next_text(result))
    if request_id is not None:
        return ('SENT','第2回依頼は送信済み / PR #47 / 回答待ち')
    if not issued:
        followup_write_once(parent/FOLLOWUP_JOB_FILE,record)
    response=api(MAIL_POST,'POST',{'body':body})
    if type(response) is not dict or type(response.get('id')) is not int:
        raise ValueError('FOLLOWUP_POST_UNCERTAIN')
    seen,_=job_mail_scan(api(MAIL_GET),record,FOLLOWUP_REQUEST,FOLLOWUP_RESULT,body)
    if seen!=response['id']:
        raise ValueError('FOLLOWUP_POST_UNCERTAIN')
    return ('SENT','第2回依頼送信・読取照合成功 / PR #47 / 別AI回答待ち')


# Proposal intake is not a research execution contract.
PLAN_REQUEST_FILE='research_plan_request.local.json'
PLAN_RESULT_FILE='research_plan_proposal.local.json'
PLAN_REQUEST='CTL_PLAN_REQUEST_V1\n'
PLAN_RESULT='CTL_PLAN_PROPOSAL_V1\n'
PLAN_FIELDS=('question','novelty','method','expected_evidence','stop_condition')
PLAN_KINDS=('synthesis','synthetic_method','descriptive_research','no_proposal')

def plan_record(snapshot):
    if snapshot['revision']!=2 or snapshot['access']!='LOCKED' or snapshot['remote']!='OBSERVED_IDLE_NOT_ACQUIRED':
        raise ValueError('PLAN_QUEUE_STOP')
    return {'schema':1,'contract':'ctl-plan-proposal-v1','revision':2,
            'queue_sha256':handoff_job_record(snapshot)['queue_sha256'],
            'scope':'PROPOSAL_ONLY','research_access':'LOCKED','holdout':'LOCKED'}


def plan_template(record):
    return {'schema':1,'request_id':handoff_request_id(record),'kind':'no_proposal',
            'data_scope':'NONE','question':'','novelty':'','method':'','expected_evidence':'',
            'stop_condition':'','budget_minutes':0,'max_tests':0,'prior_tasks':[]}


def plan_body(record):
    return (PLAN_REQUEST+'CTL 研究計画の提案依頼（実行禁止）\n'
            '最新mainのRESEARCH_CHARTER、AUTONOMY_RULES、STATE、TASK_QUEUEとHANDOFF、PR #47/#48を確認。CTL-001未完了、CTL-002〜005完了済み、予測モデル分岐はno-go、2026封印、CTL-006承認待ち。\n'
            '既存研究と異なる問いを最大1件提案するか、提案なしと判断してください。既存資料の統合(synthesis)、人工データによる方法研究(synthetic_method)、将来の記述的学術研究(descriptive_research)のいずれか。実市場研究の実行、予測モデル、売買、封印データ、権限取得、スケジュールは禁止。\n'
            '予算は最大30分・3比較。descriptive_researchのみdata_scope=PRE2026_DESCRIPTIVE_ONLY、それ以外はNONE。prior_tasksは参照するCTL-002〜005のみ。各文章は1行、300文字以内。問い・新規性・方法・必要な証拠・停止条件を明示。no_proposalなら文章を空、予算0、参照空とする。\n'
            'PR #47のコメントに CTL_PLAN_PROPOSAL_V1 の1行とその直後に以下のJSONのみ。私有パス・認証情報・研究数値・生データ・実行コードを公開しないこと。提案は実行承認ではない。\n'
            +json.dumps(plan_template(record),ensure_ascii=False,indent=2))


def plan_validate(raw,record,*,capacity=None):
    if type(raw) is not str or not 1<=len(raw)<=(4096 if capacity is None else capacity.raw_limit):
        raise ValueError('PLAN_SIZE')
    def unique(pairs):
        obj={}
        for key,value in pairs:
            if key in obj:
                raise ValueError('PLAN_DUPLICATE_KEY')
            obj[key]=value
        return obj
    obj=json.loads(raw,object_pairs_hook=unique)
    if capacity is not None:capacity.check_payload(obj)
    template=plan_template(record)
    if (type(obj) is not dict or set(obj)!=set(template) or type(obj['schema']) is not int or
            obj['schema']!=1 or obj['request_id']!=template['request_id'] or obj['kind'] not in PLAN_KINDS):
        raise ValueError('PLAN_SCHEMA')
    if obj['data_scope']!=('PRE2026_DESCRIPTIVE_ONLY' if obj['kind']=='descriptive_research' else 'NONE'):
        raise ValueError('PLAN_SCOPE')
    refs=obj['prior_tasks']
    if type(refs) is not list or len(refs)>4 or any(type(x) is not str or x not in ('CTL-002','CTL-003','CTL-004','CTL-005') for x in refs) or len(set(refs))!=len(refs):
        raise ValueError('PLAN_REFERENCES')
    for field in PLAN_FIELDS:
        value=obj[field]
        if type(value) is not str or (capacity is None and len(value)>300) or any(not c.isprintable() for c in value) or value!=value.strip():
            raise ValueError('PLAN_TEXT')
    minutes,tests=obj['budget_minutes'],obj['max_tests']
    if type(minutes) is not int or type(tests) is not int:
        raise ValueError('PLAN_BUDGET')
    if obj['kind']=='no_proposal':
        if minutes or tests or refs or any(obj[field] for field in PLAN_FIELDS):
            raise ValueError('PLAN_NO_PROPOSAL')
    elif not (1<=minutes<=30 and 1<=tests<=3 and all(obj[field] for field in PLAN_FIELDS)):
        raise ValueError('PLAN_BUDGET_OR_CONTENT')
    return obj


def plan_evaluate(obj):
    return {'state':'NO_PROPOSAL_STOP' if obj['kind']=='no_proposal' else 'OWNER_SCOPE_AND_NOVELTY_REVIEW',
            'provenance':'UNVERIFIED_AI_PROPOSAL','proposal':obj,
            'research_access':'LOCKED','holdout':'LOCKED','dispatch':'NOT_AUTHORIZED'}


def plan_saved(parent,record):
    dest=parent/PLAN_RESULT_FILE
    if not dest.exists():
        return None
    saved=resume_read(dest)
    obj=plan_validate(json.dumps(saved.get('proposal'),ensure_ascii=False),record)
    if saved!=plan_evaluate(obj):
        raise ValueError('PLAN_SAVED_MISMATCH')
    return saved


def plan_scan(comments,record):
    if type(comments) is not list or len(comments)>=100:
        raise ValueError('PLAN_MAIL_LIMIT')
    requests=[]
    results=[]
    expected=plan_body(record)
    for comment in comments:
        if type(comment) is not dict or type(comment.get('body')) is not str:
            raise ValueError('PLAN_MAIL_FORMAT')
        body=comment['body']
        if not body.startswith((PLAN_REQUEST,PLAN_RESULT)):
            continue
        if (comment.get('author_association') not in ('OWNER','MEMBER','COLLABORATOR') or
                type(comment.get('id')) is not int or comment['id']<=0 or len(body)>8192):
            raise ValueError('PLAN_MAIL_AUTHOR')
        if body.startswith(PLAN_REQUEST):
            if body!=expected:
                raise ValueError('PLAN_REQUEST_MISMATCH')
            requests.append(comment['id'])
        else:
            raw=body[len(PLAN_RESULT):]
            results.append((comment['id'],plan_validate(raw,record)))
    if len(requests)>1 or len(results)>1 or (results and (not requests or results[0][0]<=requests[0])):
        raise ValueError('PLAN_MAIL_AMBIGUOUS')
    return requests[0] if requests else None,results[0][1] if results else None


def plan_exchange(parent,api,action,approved=False):
    if approved is not True or action not in ('send','receive'):
        raise ValueError('PLAN_APPROVAL')
    parent=local_folder(str(parent))
    record=plan_record(job_fetch(api))
    dest=parent/PLAN_REQUEST_FILE
    issued=dest.exists()
    if issued and resume_read(dest)!=record:
        raise ValueError('PLAN_STALE_REQUEST')
    if not issued and ((parent/PLAN_RESULT_FILE).exists() or action!='send'):
        raise ValueError('PLAN_NO_REQUEST')
    saved=plan_saved(parent,record)
    if saved is not None:
        return ('SAVED',plan_summary(saved))
    request_id,obj=plan_scan(api(MAIL_GET),record)
    if not issued and request_id is not None:
        raise ValueError('PLAN_REMOTE_ORPHAN')
    if plan_record(job_fetch(api))!=record:
        raise ValueError('PLAN_STATE_CHANGED')
    if action=='receive':
        if obj is None:
            return ('WAITING','研究計画の提案待ち')
        expected=plan_evaluate(obj)
        followup_write_once(parent/PLAN_RESULT_FILE,expected)
        if plan_saved(parent,record)!=expected:
            raise ValueError('PLAN_SAVED_MISMATCH')
        return ('SAVED',plan_summary(expected))
    if request_id is not None:
        return ('SENT','研究計画の依頼は送信済み / PR #47')
    if not issued:
        followup_write_once(dest,record)
    response=api(MAIL_POST,'POST',{'body':plan_body(record)})
    if type(response) is not dict or type(response.get('id')) is not int:
        raise ValueError('PLAN_POST_UNCERTAIN')
    seen,_=plan_scan(api(MAIL_GET),record)
    if seen!=response['id']:
        raise ValueError('PLAN_POST_UNCERTAIN')
    return ('SENT','研究計画の提案依頼を送信 / PR #47 / 研究未実行')



PLAN_REVIEW_FILE='ctl_plan_review_v1.json'
PLAN_REVIEW_AXES=('novelty','usefulness','feasibility','scientific_validity','efficiency','stop_conditions')


def plan_review(saved,assessments,*,capacity=None):
    if saved!=plan_evaluate(saved['proposal']) or saved['proposal']['kind']=='no_proposal':
        raise ValueError('PLAN_REVIEW_NOT_AVAILABLE')
    if type(assessments) is not dict or set(assessments)!=set(PLAN_REVIEW_AXES):
        raise ValueError('PLAN_REVIEW_AXES')
    for axis in PLAN_REVIEW_AXES:
        item=assessments[axis]
        if type(item) is not dict or set(item)!={'status','evidence'} or item['status'] not in ('supported','uncertain','failed'):
            raise ValueError('PLAN_REVIEW_STATUS')
        evidence=item['evidence']
        if type(evidence) is not str or (not len(evidence) or (capacity is None and len(evidence)>300)) or evidence!=evidence.strip() or any(not c.isprintable() for c in evidence):
            raise ValueError('PLAN_REVIEW_EVIDENCE')
    statuses={item['status'] for item in assessments.values()}
    state=('REVISION_REQUIRED' if 'failed' in statuses else 'EVIDENCE_REQUIRED' if 'uncertain' in statuses else 'READY_FOR_OWNER_CONSIDERATION')
    digest=hashlib.sha256(json.dumps(saved['proposal'],sort_keys=True,ensure_ascii=True,separators=(',',':')).encode('utf-8')).hexdigest()
    return {'schema':1,'proposal_sha256':digest,'assessments':assessments,'state':state,
            'provenance':'LOCAL_REVIEWER_DECLARATION_NOT_INDEPENDENTLY_VERIFIED',
            'research_access':'LOCKED','holdout':'LOCKED','dispatch':'NOT_AUTHORIZED'}


def plan_review_saved(parent,saved):
    path=parent/PLAN_REVIEW_FILE
    if not path.exists():
        return None
    obj=resume_read(path)
    if obj!=plan_review(saved,obj['assessments']):
        raise ValueError('PLAN_REVIEW_SAVED_MISMATCH')
    return obj


def plan_review_store(parent,saved,assessments):
    expected=plan_review(saved,assessments)
    followup_write_once(parent/PLAN_REVIEW_FILE,expected)
    if plan_review_saved(parent,saved)!=expected:
        raise ValueError('PLAN_REVIEW_SAVED_MISMATCH')
    return expected


def plan_review_dialog(parent,saved,win):
    labels=('新規性','有用性','実現可能性','科学的妥当性','効率','停止条件')
    prompts=('既存研究・既知結果との差を示す','どの判断や知識を改善するか','必要なデータ・権限・手法が揃うか','対照・バイアス・再現性・評価方法','予算内で十分な証拠を得られるか','中止・終了基準が明確か')
    old=plan_review_saved(parent,saved)
    if old is not None:
        messagebox.showinfo('保存済み評価（実行不可）',old['state']+'\n'+'\n'.join(label+'：'+old['assessments'][axis]['status']+' / '+old['assessments'][axis]['evidence'] for axis,label in zip(PLAN_REVIEW_AXES,labels)),parent=win)
        return
    dlg=tk.Toplevel(win)
    dlg.title('研究計画評価（実行承認ではありません）')
    dlg.transient(win)
    dlg.grab_set()
    ttk.Label(dlg,text='根拠が未確認なら uncertain。全項目支持でも実行はできません。').pack(anchor='w',padx=10,pady=8)
    fields={}
    for axis,label,prompt in zip(PLAN_REVIEW_AXES,labels,prompts):
        row=ttk.Frame(dlg)
        row.pack(fill='x',padx=10,pady=3)
        ttk.Label(row,text=label+'：'+prompt).pack(anchor='w')
        status=ttk.Combobox(row,values=('uncertain','supported','failed'),state='readonly',width=12)
        status.set('uncertain')
        status.pack(side='left')
        evidence=ttk.Entry(row,width=60)
        evidence.pack(side='left',fill='x',expand=True,padx=5)
        fields[axis]=(status,evidence)
    def submit():
        try:
            result=plan_review_store(parent,saved,{axis:{'status':status.get(),'evidence':entry.get().strip()} for axis,(status,entry) in fields.items()})
        except Exception:
            messagebox.showerror('保存停止','全6項目の根拠が必要です。既存評価との不整合がある場合も停止します。',parent=dlg)
            return
        messagebox.showinfo('評価保存',result['state']+' / 研究実行ロック中',parent=dlg)
        dlg.destroy()
    ttk.Button(dlg,text='評価を保存（実行しない）',command=submit).pack(pady=10)



CRITIQUE_REQUEST_FILE='ctl_plan_critique_request_v1.json'
CRITIQUE_RESULT_FILE='ctl_plan_critique_result_v1.json'
CRITIQUE_REQUEST='CTL_PLAN_CRITIQUE_REQUEST_V1\n'
CRITIQUE_RESULT='CTL_PLAN_CRITIQUE_RESULT_V1\n'


def critique_record(record,saved,*,capacity=None):
    obj=plan_validate(json.dumps(saved['proposal'],ensure_ascii=False),record,capacity=capacity)
    if saved!=plan_evaluate(obj) or obj['kind']=='no_proposal':
        raise ValueError('CRITIQUE_NO_PROPOSAL')
    digest=hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=True,separators=(',',':')).encode('utf-8')).hexdigest()
    return {'schema':1,'proposal_request_id':obj['request_id'],'proposal_sha256':digest,
            'queue_sha256':record['queue_sha256'],'scope':'REVIEW_ONLY'}


def critique_template(record):
    return {'schema':1,'request_id':handoff_request_id(record),
            'proposal_sha256':record['proposal_sha256'],
            'assessments':{axis:{'status':'uncertain','evidence':''} for axis in PLAN_REVIEW_AXES},
            'improvement':''}


def critique_body(record):
    return (CRITIQUE_REQUEST+'CTL 研究計画の批判的評価依頼（実行禁止）\n'
            '提案作成とは別の評価役として、同じPR #47のCTL_PLAN_PROPOSAL_V1と最新公開管理文書を確認してください。'
            '対象提案のrequest_id='+record['proposal_request_id']+' / SHA256='+record['proposal_sha256']+'\n'
            '6項目を独立に supported / uncertain / failed で評価。確認できない主張はuncertain。各根拠は1行300文字以内。'
            '既存研究の詳細が非公開なら新規性を断定しない。改善案は1行300文字以内、改善不要ならその根拠を記述。'
            '私有データ、研究数値、私有パス、認証情報、コードを公開しない。研究実行・キュー変更・権限取得・2026封印アクセス・売買・定期実行は禁止。'
            '次のマーカーとJSONだけをPR #47に返信。これは未検証の評価であり承認ではない。\n'
            +json.dumps(critique_template(record),ensure_ascii=False,indent=2))


def critique_evaluate(raw,record,saved,*,capacity=None):
    if type(raw) is not str or not 1<=len(raw)<=(8192 if capacity is None else capacity.raw_limit):
        raise ValueError('CRITIQUE_SIZE')
    def unique(pairs):
        out={}
        for key,value in pairs:
            if key in out:
                raise ValueError('CRITIQUE_DUPLICATE_KEY')
            out[key]=value
        return out
    obj=json.loads(raw,object_pairs_hook=unique)
    if capacity is not None:capacity.check_payload(obj)
    template=critique_template(record)
    if (type(obj) is not dict or set(obj)!=set(template) or type(obj['schema']) is not int or
            obj['schema']!=1 or obj['request_id']!=template['request_id'] or
            obj['proposal_sha256']!=record['proposal_sha256']):
        raise ValueError('CRITIQUE_IDENTITY')
    improvement=obj['improvement']
    if type(improvement) is not str or (not len(improvement) or (capacity is None and len(improvement)>300)) or improvement!=improvement.strip() or any(not c.isprintable() for c in improvement):
        raise ValueError('CRITIQUE_IMPROVEMENT')
    review=plan_review(saved,obj['assessments'],capacity=capacity)
    if review['proposal_sha256']!=record['proposal_sha256']:
        raise ValueError('CRITIQUE_PROPOSAL_MISMATCH')
    return {'schema':1,'response':obj,'state':review['state'],
            'provenance':'UNVERIFIED_AI_CRITIQUE_INDEPENDENCE_NOT_PROVEN',
            'research_access':'LOCKED','holdout':'LOCKED','dispatch':'NOT_AUTHORIZED'}


def critique_saved(parent,record,saved):
    path=parent/CRITIQUE_RESULT_FILE
    if not path.exists():
        return None
    result=resume_read(path)
    if result!=critique_evaluate(json.dumps(result['response'],ensure_ascii=False),record,saved):
        raise ValueError('CRITIQUE_SAVED_MISMATCH')
    return result


def critique_scan(comments,record,saved,proposal_record):
    req,proposal=plan_scan(comments,proposal_record)
    if req is None or proposal!=saved['proposal']:
        raise ValueError('CRITIQUE_REMOTE_PROPOSAL_MISMATCH')
    proposal_ids=[c['id'] for c in comments if c['body'].startswith(PLAN_RESULT)]
    if len(proposal_ids)!=1:
        raise ValueError('CRITIQUE_PROPOSAL_AMBIGUOUS')
    requests=[]
    results=[]
    for c in comments:
        body=c['body']
        if not body.startswith((CRITIQUE_REQUEST,CRITIQUE_RESULT)):
            continue
        if (c.get('author_association') not in ('OWNER','MEMBER','COLLABORATOR') or
                type(c.get('id')) is not int or c['id']<=0 or len(body)>9000):
            raise ValueError('CRITIQUE_MAIL_AUTHOR')
        if body.startswith(CRITIQUE_REQUEST):
            if body!=critique_body(record) or c['id']<=proposal_ids[0]:
                raise ValueError('CRITIQUE_REQUEST_MISMATCH')
            requests.append(c['id'])
        else:
            results.append((c['id'],critique_evaluate(body[len(CRITIQUE_RESULT):],record,saved)))
    if len(requests)>1 or len(results)>1 or (results and (not requests or results[0][0]<=requests[0])):
        raise ValueError('CRITIQUE_MAIL_AMBIGUOUS')
    return requests[0] if requests else None,results[0][1] if results else None


def critique_exchange(parent,api,action,approved=False):
    if approved is not True or action not in ('send','receive'):
        raise ValueError('CRITIQUE_APPROVAL')
    parent=local_folder(str(parent))
    proposal_record=plan_record(job_fetch(api))
    if resume_read(parent/PLAN_REQUEST_FILE)!=proposal_record:
        raise ValueError('CRITIQUE_STALE_PROPOSAL_REQUEST')
    saved=plan_saved(parent,proposal_record)
    if saved is None:
        raise ValueError('CRITIQUE_NO_PROPOSAL')
    record=critique_record(proposal_record,saved)
    path=parent/CRITIQUE_REQUEST_FILE
    issued=path.exists()
    if issued and resume_read(path)!=record:
        raise ValueError('CRITIQUE_STALE_REQUEST')
    if not issued and ((parent/CRITIQUE_RESULT_FILE).exists() or action!='send'):
        raise ValueError('CRITIQUE_NO_REQUEST')
    prior=critique_saved(parent,record,saved)
    if prior is not None:
        return ('SAVED','AI批判評価：'+prior['state']+' / 未検証・実行不可')
    request_id,result=critique_scan(api(MAIL_GET),record,saved,proposal_record)
    if not issued and request_id is not None:
        raise ValueError('CRITIQUE_REMOTE_ORPHAN')
    if plan_record(job_fetch(api))!=proposal_record or plan_saved(parent,proposal_record)!=saved:
        raise ValueError('CRITIQUE_STATE_CHANGED')
    if action=='receive':
        if result is None:
            return ('WAITING','AI批判評価の回答待ち')
        followup_write_once(parent/CRITIQUE_RESULT_FILE,result)
        if critique_saved(parent,record,saved)!=result:
            raise ValueError('CRITIQUE_SAVED_MISMATCH')
        return ('SAVED','AI批判評価：'+result['state']+' / 未検証・実行不可')
    if request_id is not None:
        return ('SENT','AI批判評価の依頼は送信済み')
    if not issued:
        followup_write_once(path,record)
    response=api(MAIL_POST,'POST',{'body':critique_body(record)})
    if type(response) is not dict or type(response.get('id')) is not int:
        raise ValueError('CRITIQUE_POST_UNCERTAIN')
    seen,_=critique_scan(api(MAIL_GET),record,saved,proposal_record)
    if seen!=response['id']:
        raise ValueError('CRITIQUE_POST_UNCERTAIN')
    return ('SENT','AI批判評価の依頼を送信 / PR #47 / 研究未実行')


def critique_display(result):
    obj=result['response']
    return ('AI批判評価：'+result['state']+' / 独立性・内容は未検証 / 実行不可\n'+
            '\n'.join(axis+'：'+obj['assessments'][axis]['status']+' / '+obj['assessments'][axis]['evidence'] for axis in PLAN_REVIEW_AXES)+
            '\n改善案：'+obj['improvement'])



REVISION_REQUEST_FILE='ctl_plan_revision_request_v1.json'
REVISION_RESULT_FILE='ctl_plan_revision_result_v1.json'
REVISION_REQUEST='CTL_PLAN_REVISION_REQUEST_V1\n'
REVISION_RESULT='CTL_PLAN_REVISION_RESULT_V1\n'


def revision_record(proposal_record,saved,crit,*,capacity=None):
    cr=critique_record(proposal_record,saved,capacity=capacity)
    if crit!=critique_evaluate(json.dumps(crit['response'],ensure_ascii=False),cr,saved,capacity=capacity):
        raise ValueError('REVISION_CRITIQUE_MISMATCH')
    if crit['state'] not in ('REVISION_REQUIRED','EVIDENCE_REQUIRED'):
        raise ValueError('REVISION_NOT_REQUIRED')
    digest=hashlib.sha256(json.dumps(crit['response'],sort_keys=True,ensure_ascii=True,separators=(',',':')).encode('utf-8')).hexdigest()
    return {'schema':1,'revision':1,'proposal_sha256':cr['proposal_sha256'],
            'critique_sha256':digest,'proposal_request_id':cr['proposal_request_id'],
            'critique_request_id':crit['response']['request_id'],'queue_sha256':cr['queue_sha256'],
            'scope':'ONE_REVISION_ONLY'}


def revision_template(record,proposal_record,crit):
    axes=crit['response']['assessments']
    return {'schema':1,'request_id':handoff_request_id(record),'revision':1,
            'proposal_sha256':record['proposal_sha256'],'critique_sha256':record['critique_sha256'],
            'proposal':plan_template(proposal_record),
            'responses':{axis:'' for axis in PLAN_REVIEW_AXES if axes[axis]['status']!='supported'}}


def revision_body(record,proposal_record,crit):
    return (REVISION_REQUEST+'CTL 研究計画の改訂依頼（1回限定・実行禁止）\n'
            'PR #47の元提案CTL_PLAN_PROPOSAL_V1と批判評価CTL_PLAN_CRITIQUE_RESULT_V1を照合。'
            '元提案ID='+record['proposal_request_id']+' / 批判評価ID='+record['critique_request_id']+'\n'
            '未確認・不合格の各項目に対応した改訂計画を最大1件提示。未解決なら未解決と記述し、解決できない場合はno_proposalで停止。'
            '改訂は元提案と同じkind・data_scope、予算と比較回数は増やさない。研究の問い、方法、必要な証拠などに実質的な変更を加えること。'
            'responsesの各値は対応策または未解決の理由を1行300文字以内で記載。独立した再評価を要する。'
            '私有データ、研究数値、認証情報、実行コードの公開禁止。実行・承認・キュー変更・定期実行・封印アクセスは禁止。\n'
            '次のマーカーとJSONのみ返信：\n'+REVISION_RESULT
            +json.dumps(revision_template(record,proposal_record,crit),ensure_ascii=False,indent=2))


def revision_evaluate(raw,record,proposal_record,saved,crit,*,capacity=None):
    if type(raw) is not str or not 1<=len(raw)<=(8192 if capacity is None else capacity.raw_limit):
        raise ValueError('REVISION_SIZE')
    def unique(pairs):
        out={}
        for key,value in pairs:
            if key in out:
                raise ValueError('REVISION_DUPLICATE_KEY')
            out[key]=value
        return out
    obj=json.loads(raw,object_pairs_hook=unique)
    if capacity is not None:capacity.check_payload(obj)
    template=revision_template(record,proposal_record,crit)
    if (type(obj) is not dict or set(obj)!=set(template) or
            any(type(obj[k]) is not type(template[k]) or obj[k]!=template[k] for k in ('schema','request_id','revision','proposal_sha256','critique_sha256'))):
        raise ValueError('REVISION_IDENTITY')
    responses=obj['responses']
    if type(responses) is not dict or set(responses)!=set(template['responses']):
        raise ValueError('REVISION_RESPONSES')
    if any(type(v) is not str or (not len(v) or (capacity is None and len(v)>300)) or v!=v.strip() or any(not c.isprintable() for c in v) for v in responses.values()):
        raise ValueError('REVISION_RESPONSE_TEXT')
    revised=plan_validate(json.dumps(obj['proposal'],ensure_ascii=False),proposal_record,capacity=capacity)
    original=saved['proposal']
    stopped=revised['kind']=='no_proposal'
    if not stopped:
        if (revised['kind']!=original['kind'] or revised['data_scope']!=original['data_scope'] or
                revised['budget_minutes']>original['budget_minutes'] or revised['max_tests']>original['max_tests']):
            raise ValueError('REVISION_SCOPE_OR_BUDGET')
        if all(revised[k]==original[k] for k in PLAN_FIELDS):
            raise ValueError('REVISION_UNCHANGED')
    return {'schema':1,'response':obj,'state':'REVISION_STOP' if stopped else 'REASSESSMENT_REQUIRED',
            'provenance':'UNVERIFIED_AI_REVISION_NOT_REASSESSED',
            'research_access':'LOCKED','holdout':'LOCKED','dispatch':'NOT_AUTHORIZED'}


def revision_saved(parent,record,proposal_record,saved,crit):
    path=parent/REVISION_RESULT_FILE
    if not path.exists():
        return None
    result=resume_read(path)
    if result!=revision_evaluate(json.dumps(result['response'],ensure_ascii=False),record,proposal_record,saved,crit):
        raise ValueError('REVISION_SAVED_MISMATCH')
    return result


def revision_scan(comments,record,proposal_record,saved,crit):
    cr=critique_record(proposal_record,saved)
    req,remote=critique_scan(comments,cr,saved,proposal_record)
    if req is None or remote!=crit:
        raise ValueError('REVISION_REMOTE_CRITIQUE_MISMATCH')
    ids=[c['id'] for c in comments if c['body'].startswith(CRITIQUE_RESULT)]
    requests=[]
    results=[]
    for c in comments:
        body=c['body']
        if not body.startswith((REVISION_REQUEST,REVISION_RESULT)):
            continue
        if (c.get('author_association') not in ('OWNER','MEMBER','COLLABORATOR') or
                type(c.get('id')) is not int or c['id']<=0 or len(body)>9000):
            raise ValueError('REVISION_MAIL_AUTHOR')
        if body.startswith(REVISION_REQUEST):
            if body!=revision_body(record,proposal_record,crit) or len(ids)!=1 or c['id']<=ids[0]:
                raise ValueError('REVISION_REQUEST_MISMATCH')
            requests.append(c['id'])
        else:
            results.append((c['id'],revision_evaluate(body[len(REVISION_RESULT):],record,proposal_record,saved,crit)))
    if len(requests)>1 or len(results)>1 or (results and (not requests or results[0][0]<=requests[0])):
        raise ValueError('REVISION_MAIL_AMBIGUOUS')
    return requests[0] if requests else None,results[0][1] if results else None


def revision_context(parent,proposal_record):
    if resume_read(parent/PLAN_REQUEST_FILE)!=proposal_record:
        raise ValueError('REVISION_STALE_PROPOSAL')
    saved=plan_saved(parent,proposal_record)
    if saved is None:
        raise ValueError('REVISION_NO_PROPOSAL')
    cr=critique_record(proposal_record,saved)
    if resume_read(parent/CRITIQUE_REQUEST_FILE)!=cr:
        raise ValueError('REVISION_STALE_CRITIQUE')
    crit=critique_saved(parent,cr,saved)
    if crit is None:
        raise ValueError('REVISION_NO_CRITIQUE')
    return saved,crit,revision_record(proposal_record,saved,crit)


def revision_exchange(parent,api,action,approved=False):
    if approved is not True or action not in ('send','receive'):
        raise ValueError('REVISION_APPROVAL')
    parent=local_folder(str(parent))
    proposal_record=plan_record(job_fetch(api))
    saved,crit,record=revision_context(parent,proposal_record)
    path=parent/REVISION_REQUEST_FILE
    issued=path.exists()
    if issued and resume_read(path)!=record:
        raise ValueError('REVISION_STALE_REQUEST')
    if not issued and ((parent/REVISION_RESULT_FILE).exists() or action!='send'):
        raise ValueError('REVISION_NO_REQUEST')
    prior=revision_saved(parent,record,proposal_record,saved,crit)
    if prior is not None:
        return ('SAVED','改訂計画：'+prior['state']+' / 実行不可')
    request_id,result=revision_scan(api(MAIL_GET),record,proposal_record,saved,crit)
    if not issued and request_id is not None:
        raise ValueError('REVISION_REMOTE_ORPHAN')
    if plan_record(job_fetch(api))!=proposal_record or revision_context(parent,proposal_record)!=(saved,crit,record):
        raise ValueError('REVISION_STATE_CHANGED')
    if action=='receive':
        if result is None:
            return ('WAITING','改訂計画の回答待ち')
        followup_write_once(parent/REVISION_RESULT_FILE,result)
        if revision_saved(parent,record,proposal_record,saved,crit)!=result:
            raise ValueError('REVISION_SAVED_MISMATCH')
        return ('SAVED','改訂計画：'+result['state']+' / 実行不可')
    if request_id is not None:
        return ('SENT','改訂依頼は送信済み / 1回限定')
    if not issued:
        followup_write_once(path,record)
    response=api(MAIL_POST,'POST',{'body':revision_body(record,proposal_record,crit)})
    if type(response) is not dict or type(response.get('id')) is not int:
        raise ValueError('REVISION_POST_UNCERTAIN')
    seen,_=revision_scan(api(MAIL_GET),record,proposal_record,saved,crit)
    if seen!=response['id']:
        raise ValueError('REVISION_POST_UNCERTAIN')
    return ('SENT','改訂依頼を送信 / 1回限定 / 研究未実行')


def revision_display(result):
    obj=result['response']
    return ('改訂計画：'+result['state']+' / 未検証・実行不可\n'+
            plan_display(plan_evaluate(obj['proposal']))+'\n'+
            '\n'.join(axis+'：'+value for axis,value in obj['responses'].items()))



REASSESS_REQUEST_FILE='ctl_plan_reassess_request_v1.json'
REASSESS_RESULT_FILE='ctl_plan_reassess_result_v1.json'
REASSESS_REQUEST='CTL_PLAN_REASSESS_REQUEST_V1\n'
REASSESS_RESULT='CTL_PLAN_REASSESS_RESULT_V1\n'


def reassess_record(pr,saved,crit,rv,rs,*,capacity=None):
    if rv!=revision_record(pr,saved,crit,capacity=capacity) or rs!=revision_evaluate(json.dumps(rs['response'],ensure_ascii=False),rv,pr,saved,crit,capacity=capacity):
        raise ValueError('REASSESS_REVISION_MISMATCH')
    if rs['state']!='REASSESSMENT_REQUIRED':
        raise ValueError('REASSESS_NOT_REQUIRED')
    digest=hashlib.sha256(json.dumps(rs['response'],sort_keys=True,ensure_ascii=True,separators=(',',':')).encode('utf-8')).hexdigest()
    return {'schema':1,'revision':1,'revision_request_id':rs['response']['request_id'],
            'revision_sha256':digest,'proposal_sha256':rv['proposal_sha256'],
            'critique_sha256':rv['critique_sha256'],'queue_sha256':rv['queue_sha256'],
            'scope':'FINAL_REVIEW_ONLY'}


def reassess_template(record):
    return {'schema':1,'request_id':handoff_request_id(record),'revision_sha256':record['revision_sha256'],
            'assessments':{axis:{'status':'uncertain','evidence':''} for axis in PLAN_REVIEW_AXES},
            'conclusion':''}


def reassess_body(record):
    return (REASSESS_REQUEST+'CTL 改訂計画の最終再評価依頼（実行禁止・追加改訂なし）\n'
            'PR #47の元計画・批判評価・改訂計画と最新公開管理文書を確認。改訂ID='+record['revision_request_id']+'\n'
            '改訂で未解決項目が本当に解決されたか、新たな問題がないかを全6軸で評価。'
            '根拠不明はuncertain、問題ありはfailed、確認根拠ありのみsupported。自己申告の変更を証拠にしない。'
            '各根拠と結論は1行300文字以内。問題が残れば今回は停止。全項目supportedでも所有者検討候補のみ。'
            '独立性や科学的妥当性はこの通信では証明されない。私有データ、研究数値、私有パス、認証情報、コードの公開禁止。'
            '実行・承認・キュー変更・売買・定期実行・封印アクセスは禁止。\n'
            '次のマーカーとJSONのみ返信：\n'+REASSESS_RESULT
            +json.dumps(reassess_template(record),ensure_ascii=False,indent=2))


def reassess_evaluate(raw,record,rs,*,capacity=None):
    if type(raw) is not str or not 1<=len(raw)<=(8192 if capacity is None else capacity.raw_limit):
        raise ValueError('REASSESS_SIZE')
    def unique(pairs):
        out={}
        for key,value in pairs:
            if key in out:
                raise ValueError('REASSESS_DUPLICATE_KEY')
            out[key]=value
        return out
    obj=json.loads(raw,object_pairs_hook=unique)
    if capacity is not None:capacity.check_payload(obj)
    template=reassess_template(record)
    if (type(obj) is not dict or set(obj)!=set(template) or type(obj['schema']) is not int or
            obj['schema']!=1 or obj['request_id']!=template['request_id'] or
            obj['revision_sha256']!=record['revision_sha256']):
        raise ValueError('REASSESS_IDENTITY')
    digest=hashlib.sha256(json.dumps(rs['response'],sort_keys=True,ensure_ascii=True,separators=(',',':')).encode('utf-8')).hexdigest()
    if rs['state']!='REASSESSMENT_REQUIRED' or digest!=record['revision_sha256']:
        raise ValueError('REASSESS_REVISION_MISMATCH')
    conclusion=obj['conclusion']
    if type(conclusion) is not str or (not len(conclusion) or (capacity is None and len(conclusion)>300)) or conclusion!=conclusion.strip() or any(not c.isprintable() for c in conclusion):
        raise ValueError('REASSESS_CONCLUSION')
    review=plan_review(plan_evaluate(rs['response']['proposal']),obj['assessments'],capacity=capacity)
    state={'REVISION_REQUIRED':'FINAL_STOP_FAILED','EVIDENCE_REQUIRED':'FINAL_STOP_UNCERTAIN',
           'READY_FOR_OWNER_CONSIDERATION':'READY_FOR_OWNER_CONSIDERATION'}[review['state']]
    return {'schema':1,'response':obj,'state':state,'further_revision':'NOT_AUTHORIZED',
            'provenance':'UNVERIFIED_AI_REASSESSMENT_INDEPENDENCE_NOT_PROVEN',
            'research_access':'LOCKED','holdout':'LOCKED','dispatch':'NOT_AUTHORIZED'}


def reassess_saved(parent,record,rs):
    path=parent/REASSESS_RESULT_FILE
    if not path.exists():
        return None
    result=resume_read(path)
    if result!=reassess_evaluate(json.dumps(result['response'],ensure_ascii=False),record,rs):
        raise ValueError('REASSESS_SAVED_MISMATCH')
    return result


def reassess_scan(comments,record,pr,saved,crit,rv,rs):
    req,remote=revision_scan(comments,rv,pr,saved,crit)
    if req is None or remote!=rs:
        raise ValueError('REASSESS_REMOTE_REVISION_MISMATCH')
    ids=[c['id'] for c in comments if c['body'].startswith(REVISION_RESULT)]
    requests=[]
    results=[]
    for c in comments:
        body=c['body']
        if not body.startswith((REASSESS_REQUEST,REASSESS_RESULT)):
            continue
        if (c.get('author_association') not in ('OWNER','MEMBER','COLLABORATOR') or
                type(c.get('id')) is not int or c['id']<=0 or len(body)>9000):
            raise ValueError('REASSESS_MAIL_AUTHOR')
        if body.startswith(REASSESS_REQUEST):
            if body!=reassess_body(record) or len(ids)!=1 or c['id']<=ids[0]:
                raise ValueError('REASSESS_REQUEST_MISMATCH')
            requests.append(c['id'])
        else:
            results.append((c['id'],reassess_evaluate(body[len(REASSESS_RESULT):],record,rs)))
    if len(requests)>1 or len(results)>1 or (results and (not requests or results[0][0]<=requests[0])):
        raise ValueError('REASSESS_MAIL_AMBIGUOUS')
    return requests[0] if requests else None,results[0][1] if results else None


def reassess_context(parent,pr):
    saved,crit,rv=revision_context(parent,pr)
    if resume_read(parent/REVISION_REQUEST_FILE)!=rv:
        raise ValueError('REASSESS_STALE_REVISION')
    rs=revision_saved(parent,rv,pr,saved,crit)
    if rs is None:
        raise ValueError('REASSESS_NO_REVISION')
    return saved,crit,rv,rs,reassess_record(pr,saved,crit,rv,rs)


def reassess_exchange(parent,api,action,approved=False):
    if approved is not True or action not in ('send','receive'):
        raise ValueError('REASSESS_APPROVAL')
    parent=local_folder(str(parent))
    pr=plan_record(job_fetch(api))
    saved,crit,rv,rs,record=reassess_context(parent,pr)
    path=parent/REASSESS_REQUEST_FILE
    issued=path.exists()
    if issued and resume_read(path)!=record:
        raise ValueError('REASSESS_STALE_REQUEST')
    if not issued and ((parent/REASSESS_RESULT_FILE).exists() or action!='send'):
        raise ValueError('REASSESS_NO_REQUEST')
    prior=reassess_saved(parent,record,rs)
    if prior is not None:
        return ('SAVED','最終再評価：'+prior['state']+' / 実行不可・追加改訂なし')
    request_id,result=reassess_scan(api(MAIL_GET),record,pr,saved,crit,rv,rs)
    if not issued and request_id is not None:
        raise ValueError('REASSESS_REMOTE_ORPHAN')
    if plan_record(job_fetch(api))!=pr or reassess_context(parent,pr)!=(saved,crit,rv,rs,record):
        raise ValueError('REASSESS_STATE_CHANGED')
    if action=='receive':
        if result is None:
            return ('WAITING','最終再評価の回答待ち')
        followup_write_once(parent/REASSESS_RESULT_FILE,result)
        if reassess_saved(parent,record,rs)!=result:
            raise ValueError('REASSESS_SAVED_MISMATCH')
        return ('SAVED','最終再評価：'+result['state']+' / 実行不可・追加改訂なし')
    if request_id is not None:
        return ('SENT','最終再評価の依頼は送信済み')
    if not issued:
        followup_write_once(path,record)
    response=api(MAIL_POST,'POST',{'body':reassess_body(record)})
    if type(response) is not dict or type(response.get('id')) is not int:
        raise ValueError('REASSESS_POST_UNCERTAIN')
    seen,_=reassess_scan(api(MAIL_GET),record,pr,saved,crit,rv,rs)
    if seen!=response['id']:
        raise ValueError('REASSESS_POST_UNCERTAIN')
    return ('SENT','最終再評価の依頼を送信 / 研究未実行')


def reassess_display(result):
    obj=result['response']
    return ('最終再評価：'+result['state']+' / 独立性・内容は未検証 / 実行不可・追加改訂なし\n'+
            '\n'.join(axis+'：'+obj['assessments'][axis]['status']+' / '+obj['assessments'][axis]['evidence'] for axis in PLAN_REVIEW_AXES)+
            '\n結論：'+obj['conclusion'])



PLAN_PILOT_START='ctl_plan_synthetic_pilot_start_v1.local.json'
PLAN_PILOT_RESULT='ctl_plan_synthetic_pilot_result_v1.local.json'
PLAN_PILOT_PROTOCOL='fixed-session-boundary-comparison-v1'


def pilot_digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=True,separators=(',',':')).encode('utf-8')).hexdigest()


def pilot_context(parent,pr):
    if resume_read(parent/PLAN_REQUEST_FILE)!=pr:
        raise ValueError('PILOT_STALE_PLAN')
    saved=plan_saved(parent,pr)
    if saved is None:
        raise ValueError('PILOT_NO_PLAN')
    cr=critique_record(pr,saved)
    if resume_read(parent/CRITIQUE_REQUEST_FILE)!=cr:
        raise ValueError('PILOT_STALE_CRITIQUE')
    crit=critique_saved(parent,cr,saved)
    if crit is None:
        raise ValueError('PILOT_NO_CRITIQUE')
    local=plan_review_saved(parent,saved)
    if local is not None and local['state']!='READY_FOR_OWNER_CONSIDERATION':
        raise ValueError('PILOT_LOCAL_REVIEW_STOP')
    rv=rs=rr=final=None
    plan=saved['proposal']
    if crit['state']!='READY_FOR_OWNER_CONSIDERATION':
        _,_,rv,rs,rr=reassess_context(parent,pr)
        if resume_read(parent/REASSESS_REQUEST_FILE)!=rr:
            raise ValueError('PILOT_STALE_REASSESSMENT')
        final=reassess_saved(parent,rr,rs)
        if final is None or final['state']!='READY_FOR_OWNER_CONSIDERATION':
            raise ValueError('PILOT_FINAL_STOP')
        plan=rs['response']['proposal']
    if plan['kind']!='synthetic_method' or plan['data_scope']!='NONE' or plan['max_tests']<1 or plan['budget_minutes']<1:
        raise ValueError('PILOT_SYNTHETIC_ONLY')
    record={'schema':1,'protocol':PLAN_PILOT_PROTOCOL,'scope':'SYNTHETIC_INTEGRATION_ONLY',
            'queue_sha256':pr['queue_sha256'],'proposal_sha256':pilot_digest(plan),
            'critique_sha256':pilot_digest(crit),'final_review_sha256':pilot_digest(final if final is not None else crit),
            'local_review_sha256':pilot_digest(local),'comparisons':1,
            'approval':'EXPLICIT_LOCAL_USER_FIXED_FIXTURE_ONLY','research_access':'LOCKED','holdout':'LOCKED',
            'scientific_execution':'NOT_AUTHORIZED'}
    return record,saved,cr,crit,rv,rs,rr,final


def pilot_remote(comments,pr,context):
    _,saved,cr,crit,rv,rs,rr,final=context
    if final is None:
        req,remote=critique_scan(comments,cr,saved,pr)
        if req is None or remote!=crit:
            raise ValueError('PILOT_REMOTE_CRITIQUE_MISMATCH')
    else:
        req,remote=reassess_scan(comments,rr,pr,saved,crit,rv,rs)
        if req is None or remote!=final:
            raise ValueError('PILOT_REMOTE_REVIEW_MISMATCH')


def pilot_expected():
    return {'separate_complete_bars':1,'separate_tail_minutes':5,'separate_volume':5,
            'joined_complete_bars':2,'joined_tail_minutes':0,'joined_volume':10,
            'joined_cross_boundary_bars':1}


def pilot_compare():
    # Two invented sessions, four and six minutes. Compare the correct
    # session-aware aggregation against an intentionally naive join.
    a=[(i,10,10,10,10,1) for i in range(4)]
    b=[(i,20,20,20,20,1) for i in range(6)]
    separate=[aggregate_session_rows(rows,len(rows),5) for rows in (a,b)]
    joined=aggregate_session_rows(a+[(i+4,*row[1:]) for i,row in enumerate(b)],10,5)
    result={'separate_complete_bars':sum(len(r['bars']) for r in separate),
            'separate_tail_minutes':sum(r['tail_minutes'] for r in separate),
            'separate_volume':sum(bar[5] for r in separate for bar in r['bars']),
            'joined_complete_bars':len(joined['bars']),
            'joined_tail_minutes':joined['tail_minutes'],
            'joined_volume':sum(bar[5] for bar in joined['bars']),
            'joined_cross_boundary_bars':sum(bar[0]<4<bar[0]+5 for bar in joined['bars'])}
    if result!=pilot_expected():
        raise ValueError('PILOT_COMPARISON_MISMATCH')
    return result


def pilot_receipt(record,result):
    if result!=pilot_expected():
        raise ValueError('PILOT_RESULT_MISMATCH')
    return {'schema':1,'record':record,'result':result,'state':'FIXED_FIXTURE_PASS',
            'market_member_reads':0,'holdout_evaluation':'NOT_PERFORMED',
            'proposal_scientific_evaluation':'NOT_PERFORMED','further_dispatch':'NOT_AUTHORIZED'}


def pilot_saved(parent,record):
    path=parent/PLAN_PILOT_RESULT
    if not path.exists():
        return None
    if resume_read(parent/PLAN_PILOT_START)!=record:
        raise ValueError('PILOT_START_MISMATCH')
    receipt=resume_read(path)
    if receipt!=pilot_receipt(record,receipt['result']):
        raise ValueError('PILOT_RECEIPT_MISMATCH')
    return receipt


def pilot_execute(parent,api,approved=False):
    if approved is not True:
        raise ValueError('PILOT_APPROVAL_REQUIRED')
    parent=local_folder(str(parent))
    pr=plan_record(job_fetch(api))
    context=pilot_context(parent,pr)
    record=context[0]
    pilot_remote(api(MAIL_GET),pr,context)
    if plan_record(job_fetch(api))!=pr or pilot_context(parent,pr)!=context:
        raise ValueError('PILOT_STATE_CHANGED')
    prior=pilot_saved(parent,record)
    if prior is not None:
        return prior
    # Exclusive local claim: a crash after claim is not silently retried.
    marker=parent/PLAN_PILOT_START
    try:
        with marker.open('xb') as f:
            f.write(json.dumps(record,sort_keys=True).encode('utf-8'))
            f.flush()
            os.fsync(f.fileno())
    except FileExistsError:
        raise ValueError('PILOT_ALREADY_STARTED_RECONCILE')
    if resume_read(marker)!=record:
        raise ValueError('PILOT_START_MISMATCH')
    receipt=pilot_receipt(record,pilot_compare())
    followup_write_once(parent/PLAN_PILOT_RESULT,receipt)
    if pilot_saved(parent,record)!=receipt:
        raise ValueError('PILOT_SAVE_MISMATCH')
    return receipt


def pilot_display(receipt):
    r=receipt['result']
    return ('人工接続テスト成功：固定1比較 / セッション分離%d本・単純連結%d本・境界混入%d本 / '
            '市場読取0・封印未評価・提案自体の科学的検証なし。結果保存済み。'%
            (r['separate_complete_bars'],r['joined_complete_bars'],r['joined_cross_boundary_bars']))



PILOT_ANALYSIS_REQUEST_FILE='ctl_pilot_analysis_request_v1.local.json'
PILOT_ANALYSIS_RESULT_FILE='ctl_pilot_analysis_result_v1.local.json'
PILOT_ANALYSIS_REQUEST='CTL_PILOT_ANALYSIS_REQUEST_V1\n'
PILOT_ANALYSIS_RESULT='CTL_PILOT_ANALYSIS_RESULT_V1\n'


def pilot_analysis_record(pr,context,receipt):
    record=context[0]
    if receipt!=pilot_receipt(record,receipt['result']) or record['protocol']!=PLAN_PILOT_PROTOCOL:
        raise ValueError('PILOT_ANALYSIS_RECEIPT')
    # Only fixed artificial measurements and existing public proposal IDs
    # enter the public request; the local receipt hash remains local.
    public={'schema':1,'protocol':PLAN_PILOT_PROTOCOL,'scope':'FIXED_SYNTHETIC_RESULT_ONLY',
            'proposal_sha256':record['proposal_sha256'],
            'result':pilot_expected(),'market_member_reads':0,
            'holdout_evaluation':'NOT_PERFORMED','proposal_scientific_evaluation':'NOT_PERFORMED'}
    return {'schema':1,'queue_sha256':pr['queue_sha256'],'local_receipt_sha256':pilot_digest(receipt),
            'public':public}


def pilot_analysis_template(record):
    return {'schema':1,'request_id':pilot_digest(record['public']),
            'result_sha256':pilot_digest(record['public']['result']),
            'observed':record['public']['result'],'interpretation':'','limitations':'',
            'decision':'stop','next_question':'','next_method':'','next_expected_evidence':'',
            'next_stop_condition':'','budget_minutes':0,'max_tests':0}


def pilot_analysis_body(record):
    return (PILOT_ANALYSIS_REQUEST+'CTL 固定人工接続試験の結果解釈（研究実行禁止）\n'
            '4分と6分の人工セッションを5分足で比較した固定試験。公開するのは人工試験の既知数値のみ。'
            'observedは変更しない。interpretationに観測結果の解釈、limitationsに一般化不能性と元のAI仮説未検証を明記。'
            '次の人工方法研究の問いを最大1件だけ提案するかstop。実市場や収益性を論じない。'
            'decision=proposeなら4つのnext項目は必須、最大30分・3比較、stopならnext項目は空・予算0。'
            '各文章は1行300文字以内。私有データ、認証情報、私有パス、実行コードを公開しない。'
            '承認・実行・キュー追加・スケジュール・封印アクセスは禁止。次のマーカーとJSONのみ返信：\n'
            +PILOT_ANALYSIS_RESULT+json.dumps(pilot_analysis_template(record),ensure_ascii=False,indent=2))


def pilot_analysis_evaluate(raw,record,*,capacity=None):
    if type(raw) is not str or not 1<=len(raw)<=(8192 if capacity is None else capacity.raw_limit):
        raise ValueError('PILOT_ANALYSIS_SIZE')
    def unique(pairs):
        out={}
        for key,value in pairs:
            if key in out:
                raise ValueError('PILOT_ANALYSIS_DUPLICATE_KEY')
            out[key]=value
        return out
    obj=json.loads(raw,object_pairs_hook=unique)
    if capacity is not None:capacity.check_payload(obj)
    template=pilot_analysis_template(record)
    if (type(obj) is not dict or set(obj)!=set(template) or
            any(type(obj[k]) is not type(template[k]) or obj[k]!=template[k] for k in ('schema','request_id','result_sha256','observed'))):
        raise ValueError('PILOT_ANALYSIS_IDENTITY')
    if any(type(v) is not int for v in obj['observed'].values()):
        raise ValueError('PILOT_ANALYSIS_OBSERVATION_TYPE')
    fields=('interpretation','limitations','next_question','next_method','next_expected_evidence','next_stop_condition')
    for field in fields:
        v=obj[field]
        if type(v) is not str or (capacity is None and len(v)>300) or v!=v.strip() or any(not c.isprintable() for c in v):
            raise ValueError('PILOT_ANALYSIS_TEXT')
    if not obj['interpretation'] or not obj['limitations']:
        raise ValueError('PILOT_ANALYSIS_REQUIRED')
    if type(obj['budget_minutes']) is not int or type(obj['max_tests']) is not int:
        raise ValueError('PILOT_ANALYSIS_BUDGET')
    if obj['decision']=='stop':
        if any(obj[k] for k in fields[2:]) or obj['budget_minutes'] or obj['max_tests']:
            raise ValueError('PILOT_ANALYSIS_STOP')
        state='CYCLE_STOPPED'
    elif obj['decision']=='propose':
        if not all(obj[k] for k in fields[2:]) or not 1<=obj['budget_minutes']<=30 or not 1<=obj['max_tests']<=3:
            raise ValueError('PILOT_ANALYSIS_NEXT')
        state='NEXT_HYPOTHESIS_DRAFT_ONLY'
    else:
        raise ValueError('PILOT_ANALYSIS_DECISION')
    return {'schema':1,'response':obj,'state':state,'local_receipt_sha256':record['local_receipt_sha256'],
            'provenance':'UNVERIFIED_AI_INTERPRETATION','scope':'FIXED_SYNTHETIC_RESULT_ONLY',
            'research_access':'LOCKED','holdout':'LOCKED','next_dispatch':'NOT_AUTHORIZED'}


def pilot_analysis_saved(parent,record):
    path=parent/PILOT_ANALYSIS_RESULT_FILE
    if not path.exists():
        return None
    result=resume_read(path)
    if result!=pilot_analysis_evaluate(json.dumps(result['response'],ensure_ascii=False),record):
        raise ValueError('PILOT_ANALYSIS_SAVED_MISMATCH')
    return result


def pilot_analysis_context(parent,pr):
    context=pilot_context(parent,pr)
    receipt=pilot_saved(parent,context[0])
    if receipt is None:
        raise ValueError('PILOT_ANALYSIS_NO_RESULT')
    return context,receipt,pilot_analysis_record(pr,context,receipt)


def pilot_analysis_scan(comments,record,pr,context):
    pilot_remote(comments,pr,context)
    marker=REASSESS_RESULT if context[-1] is not None else CRITIQUE_RESULT
    ids=[c['id'] for c in comments if c['body'].startswith(marker)]
    requests=[]
    results=[]
    for c in comments:
        body=c['body']
        if not body.startswith((PILOT_ANALYSIS_REQUEST,PILOT_ANALYSIS_RESULT)):
            continue
        if (c.get('author_association') not in ('OWNER','MEMBER','COLLABORATOR') or
                type(c.get('id')) is not int or c['id']<=0 or len(body)>9000):
            raise ValueError('PILOT_ANALYSIS_MAIL_AUTHOR')
        if body.startswith(PILOT_ANALYSIS_REQUEST):
            if body!=pilot_analysis_body(record) or len(ids)!=1 or c['id']<=ids[0]:
                raise ValueError('PILOT_ANALYSIS_REQUEST_MISMATCH')
            requests.append(c['id'])
        else:
            results.append((c['id'],pilot_analysis_evaluate(body[len(PILOT_ANALYSIS_RESULT):],record)))
    if len(requests)>1 or len(results)>1 or (results and (not requests or results[0][0]<=requests[0])):
        raise ValueError('PILOT_ANALYSIS_AMBIGUOUS')
    return requests[0] if requests else None,results[0][1] if results else None


def pilot_analysis_exchange(parent,api,action,approved=False):
    if approved is not True or action not in ('send','receive'):
        raise ValueError('PILOT_ANALYSIS_APPROVAL')
    parent=local_folder(str(parent))
    pr=plan_record(job_fetch(api))
    context,receipt,record=pilot_analysis_context(parent,pr)
    path=parent/PILOT_ANALYSIS_REQUEST_FILE
    issued=path.exists()
    if issued and resume_read(path)!=record:
        raise ValueError('PILOT_ANALYSIS_STALE_REQUEST')
    if not issued and ((parent/PILOT_ANALYSIS_RESULT_FILE).exists() or action!='send'):
        raise ValueError('PILOT_ANALYSIS_NO_REQUEST')
    req,result=pilot_analysis_scan(api(MAIL_GET),record,pr,context)
    if not issued and req is not None:
        raise ValueError('PILOT_ANALYSIS_REMOTE_ORPHAN')
    if plan_record(job_fetch(api))!=pr or pilot_analysis_context(parent,pr)!=(context,receipt,record):
        raise ValueError('PILOT_ANALYSIS_STATE_CHANGED')
    prior=pilot_analysis_saved(parent,record)
    if prior is not None:
        if prior!=result:
            raise ValueError('PILOT_ANALYSIS_REMOTE_RESULT_MISMATCH')
        return ('SAVED','人工結果分析：'+prior['state']+' / 次の研究未承認')
    if action=='receive':
        if result is None:
            return ('WAITING','人工結果分析の回答待ち')
        followup_write_once(parent/PILOT_ANALYSIS_RESULT_FILE,result)
        if pilot_analysis_saved(parent,record)!=result:
            raise ValueError('PILOT_ANALYSIS_SAVE_MISMATCH')
        return ('SAVED','人工結果分析：'+result['state']+' / 次の研究未承認')
    if req is not None:
        return ('SENT','人工結果分析依頼は送信済み')
    if not issued:
        followup_write_once(path,record)
    response=api(MAIL_POST,'POST',{'body':pilot_analysis_body(record)})
    if type(response) is not dict or type(response.get('id')) is not int:
        raise ValueError('PILOT_ANALYSIS_POST_UNCERTAIN')
    seen,_=pilot_analysis_scan(api(MAIL_GET),record,pr,context)
    if seen!=response['id']:
        raise ValueError('PILOT_ANALYSIS_POST_UNCERTAIN')
    return ('SENT','人工結果分析依頼を送信 / 次の研究は未承認')


def pilot_analysis_display(result):
    obj=result['response']
    lines=['人工結果分析：'+result['state']+' / AI解釈未検証・実行不可',
           '解釈：'+obj['interpretation'],'限界：'+obj['limitations']]
    if obj['decision']=='propose':
        lines.extend(['次の問い：'+obj['next_question'],'方法：'+obj['next_method'],
                      '必要な証拠：'+obj['next_expected_evidence'],'停止条件：'+obj['next_stop_condition'],
                      '予算：%d分・最大%d比較'%(obj['budget_minutes'],obj['max_tests'])])
    return '\n'.join(lines)



# Explicit opt-in remote calculation, separate from scientific task approval.
# One bounded command in this protocol; no executable text or file arguments.
REMOTE_READY='CTL_REMOTE_SYNTH_READY_V1\n'
REMOTE_COMMAND='CTL_REMOTE_SYNTH_COMMAND_V1\n'
REMOTE_RESULT='CTL_REMOTE_SYNTH_RESULT_V1\n'
REMOTE_READY_FILE='remote_synth_ready_v1.local.json'
REMOTE_CLAIM_FILE='remote_synth_claim_v1.local.json'
REMOTE_RESULT_FILE='remote_synth_result_v1.local.json'
REMOTE_POST_FILE='remote_synth_post_v1.local.json'
REMOTE_READY_POST_FILE='remote_synth_ready_post_v1.local.json'
REMOTE_OWNER_ID=290672948
REMOTE_OPERATION='adjacent-pair-missingness-v1'


def remote_ready_record(snapshot,nonce):
    plan=plan_record(snapshot)
    if type(nonce) is not str or not re.fullmatch('[0-9a-f]{32}',nonce):
        raise ValueError('REMOTE_NONCE')
    return {'schema':1,'session_id':nonce,'queue_sha256':plan['queue_sha256'],
            'operation':REMOTE_OPERATION,'scope':'SYNTHETIC_ONLY','max_commands':1,
            'market_access':'LOCKED','holdout':'LOCKED'}


def remote_command_template(record):
    return {'schema':1,'session_id':record['session_id'],'queue_sha256':record['queue_sha256'],
            'operation':REMOTE_OPERATION,'missing_a':[2,3],'missing_b':[2,5]}


def remote_ready_body(record):
    return (REMOTE_READY+json.dumps(record,sort_keys=True)+'\n'
            'PCは許可済み固定人工計算を待受中。1件のみ。8分間の人工価格列・1分足・完全観測対照と欠損2条件。'
            'missing_a/bは0始まりの異なる内部位置2個ずつ、昇順。Aは連続、Bは非連続。'
            '任意コード、ファイル、URL、実市場、封印、研究権限拡張は禁止。'
            'PR #47に次のマーカーとJSONのみ投稿してください。\n'
            +REMOTE_COMMAND+json.dumps(remote_command_template(record),sort_keys=True))


def remote_parse_command(raw,record):
    def unique(pairs):
        out={}
        for k,v in pairs:
            if k in out:
                raise ValueError('REMOTE_DUPLICATE_KEY')
            out[k]=v
        return out
    if type(raw) is not str or not 1<=len(raw)<=2048:
        raise ValueError('REMOTE_COMMAND_SIZE')
    obj=json.loads(raw,object_pairs_hook=unique)
    expected=remote_command_template(record)
    if type(obj) is not dict or set(obj)!=set(expected) or any(type(obj[k]) is not type(expected[k]) or obj[k]!=expected[k] for k in ('schema','session_id','queue_sha256','operation')):
        raise ValueError('REMOTE_COMMAND_IDENTITY')
    a,b=obj['missing_a'],obj['missing_b']
    for mask in (a,b):
        if type(mask) is not list or len(mask)!=2 or any(type(x) is not int or not 1<=x<=6 for x in mask) or not mask[0]<mask[1]:
            raise ValueError('REMOTE_MASK')
    if a[1]-a[0]!=1 or b[1]-b[0]<=1:
        raise ValueError('REMOTE_COMPARISON')
    return obj


def remote_expected(cmd):
    result={}
    for label,mask in (('complete',[]),('contiguous',cmd['missing_a']),('dispersed',cmd['missing_b'])):
        result[label]={'observed_minutes':8-len(mask),'adjacent_pairs':sum(i not in mask and i+1 not in mask for i in range(7))}
    return result


def remote_compute(cmd):
    result={}
    for label,mask in (('complete',[]),('contiguous',cmd['missing_a']),('dispersed',cmd['missing_b'])):
        rows=[(i,100+i,100+i,100+i,100+i,1) for i in range(8) if i not in mask]
        bars=aggregate_session_rows(rows,8,1)['bars']
        result[label]={'observed_minutes':len(bars),'adjacent_pairs':sum(b[0]-a[0]==1 for a,b in zip(bars,bars[1:]))}
    if result!=remote_expected(cmd):
        raise ValueError('REMOTE_COMPUTE_MISMATCH')
    return result


def remote_result(cmd,result):
    if result!=remote_expected(cmd):
        raise ValueError('REMOTE_RESULT_MISMATCH')
    return {'schema':1,'session_id':cmd['session_id'],'command_sha256':pilot_digest(cmd),
            'operation':REMOTE_OPERATION,'scope':'SYNTHETIC_ONLY','status':'PASS','comparisons':2,
            'observations':result,'market_member_reads':0,'holdout_evaluation':'NOT_PERFORMED',
            'scientific_research_authorized':False}


def remote_scan(comments,record):
    if type(comments) is not list or len(comments)>=100:
        raise ValueError('REMOTE_MAIL_LIMIT')
    ready=[]; commands=[]; replies=[]
    for c in comments:
        if type(c) is not dict or type(c.get('body')) is not str:
            raise ValueError('REMOTE_MAIL_FORMAT')
        body=c['body']
        if not body.startswith((REMOTE_READY,REMOTE_COMMAND,REMOTE_RESULT)):
            continue
        if (c.get('author_association')!='OWNER' or type(c.get('user')) is not dict or c['user'].get('id')!=REMOTE_OWNER_ID or
                type(c.get('id')) is not int or c['id']<=0 or len(body)>8192):
            raise ValueError('REMOTE_AUTHOR')
        if record is None:
            raise ValueError('REMOTE_ORPHAN')
        if body.startswith(REMOTE_READY):
            if body!=remote_ready_body(record):
                raise ValueError('REMOTE_READY_MISMATCH')
            ready.append(c['id'])
        elif body.startswith(REMOTE_COMMAND):
            commands.append((c['id'],remote_parse_command(body[len(REMOTE_COMMAND):],record)))
        else:
            replies.append((c['id'],body))
    if len(ready)>1 or len(commands)>1 or len(replies)>1:
        raise ValueError('REMOTE_DUPLICATE')
    if commands and (not ready or commands[0][0]<=ready[0]):
        raise ValueError('REMOTE_COMMAND_ORDER')
    if replies and (not commands or replies[0][0]<=commands[0][0]):
        raise ValueError('REMOTE_RESULT_ORDER')
    return ready[0] if ready else None,commands[0] if commands else None,replies[0] if replies else None


def remote_post_once(parent,path,api,body,record,position):
    # If the POST outcome is uncertain, reconcile existing comment, never resend.
    marker=parent/path
    if marker.exists():
        raise ValueError('REMOTE_POST_UNCERTAIN')
    with marker.open('xb') as f:
        f.write(json.dumps({'body_sha256':hashlib.sha256(body.encode()).hexdigest()}).encode())
        f.flush(); os.fsync(f.fileno())
    response=api(MAIL_POST,'POST',{'body':body})
    seen=remote_scan(api(MAIL_GET),record)[position]
    seen_id=seen if position==0 else seen[0] if seen else None
    if type(response) is not dict or type(response.get('id')) is not int or seen_id!=response['id']:
        raise ValueError('REMOTE_POST_UNCERTAIN')


def remote_tick(parent,api,cancel,approved=False):
    if approved is not True:
        raise ValueError('REMOTE_APPROVAL')
    if cancel.is_set():
        return ('STOPPED','遠隔実行：停止')
    parent=local_folder(str(parent))
    live=job_fetch(api)
    path=parent/REMOTE_READY_FILE
    if path.exists():
        record=resume_read(path)
        if record!=remote_ready_record(live,record['session_id']):
            raise ValueError('REMOTE_STATE_CHANGED')
    else:
        remote_scan(api(MAIL_GET),None)
        if any((parent/p).exists() for p in (REMOTE_CLAIM_FILE,REMOTE_RESULT_FILE,REMOTE_POST_FILE,REMOTE_READY_POST_FILE)):
            raise ValueError('REMOTE_LOCAL_ORPHAN')
        record=remote_ready_record(live,os.urandom(16).hex())
        if cancel.is_set():
            return ('STOPPED','遠隔実行：停止')
        followup_write_once(path,record)
    ready,command,reply=remote_scan(api(MAIL_GET),record)
    if job_fetch(api)!=live:
        raise ValueError('REMOTE_STATE_CHANGED')
    if cancel.is_set():
        return ('STOPPED','遠隔実行：停止')
    if ready is None:
        remote_post_once(parent,REMOTE_READY_POST_FILE,api,remote_ready_body(record),record,0)
        return ('WAITING','遠隔実行：待受通知を送信 / PR #47 / 指示待ち')
    if command is None:
        return ('WAITING','遠隔実行：AI指示待ち')
    cmd_id,cmd=command
    claim={'schema':1,'comment_id':cmd_id,'command_sha256':pilot_digest(cmd)}
    marker=parent/REMOTE_CLAIM_FILE
    result_path=parent/REMOTE_RESULT_FILE
    if result_path.exists():
        if resume_read(marker)!=claim:
            raise ValueError('REMOTE_CLAIM_MISMATCH')
        result=resume_read(result_path)
        if result!=remote_result(cmd,result['observations']):
            raise ValueError('REMOTE_SAVED_RESULT')
    else:
        if reply is not None:
            raise ValueError('REMOTE_RESULT_ORPHAN')
        if cancel.is_set():
            return ('STOPPED','遠隔実行：停止')
        try:
            with marker.open('xb') as f:
                f.write(json.dumps(claim,sort_keys=True).encode())
                f.flush(); os.fsync(f.fileno())
        except FileExistsError:
            raise ValueError('REMOTE_INTERRUPTED_RECONCILE')
        result=remote_result(cmd,remote_compute(cmd))
        followup_write_once(result_path,result)
    body=REMOTE_RESULT+json.dumps(result,sort_keys=True)
    if reply is not None:
        if reply[1]!=body:
            raise ValueError('REMOTE_REPLY_MISMATCH')
        return ('SAVED','遠隔実行：既存結果送信済み / 再計算なし / 市場未読')
    if job_fetch(api)!=live or remote_scan(api(MAIL_GET),record)!=(ready,command,None):
        raise ValueError('REMOTE_STATE_CHANGED')
    if cancel.is_set():
        return ('STOPPED','遠隔実行：結果保存済み・返信前停止')
    remote_post_once(parent,REMOTE_POST_FILE,api,body,record,2)
    return ('SAVED','遠隔実行：人工計算完了・GitHub返信済み / 市場未読')


def remote_listen(parent,api,cancel,notify=lambda *_:None,approved=False,wait_seconds=10,max_polls=60):
    if approved is not True or type(wait_seconds) is not int or not 1<=wait_seconds<=10 or type(max_polls) is not int or not 1<=max_polls<=60:
        raise ValueError('REMOTE_LISTEN_LIMIT')
    deadline=time.monotonic()+600
    for attempt in range(max_polls):
        if cancel.is_set() or time.monotonic()>=deadline:
            break
        state,report=remote_tick(parent,api,cancel,approved=True)
        if state!='WAITING':
            return state,report
        notify(attempt+1,max_polls)
        if attempt+1<max_polls and cancel.wait(wait_seconds):
            break
    return ('STOPPED' if cancel.is_set() else 'TIMEOUT','遠隔実行：停止または待受期限 / 新規計算なし')



# Hub-compatible sequential protocol. V1 receipts remain untouched.
SEQ_READY='CTL_REMOTE_SEQUENCE_READY_V2\n'
SEQ_COMMAND='CTL_REMOTE_SEQUENCE_COMMAND_V2\n'
SEQ_RESULT='CTL_REMOTE_SEQUENCE_RESULT_V2\n'
SEQ_FILE='remote_sequence_v2.local.json'
SEQ_LIMIT=4
SEQ_OPS_LEGACY=(REMOTE_OPERATION,'session-boundary-v1','horizon-completeness-v1')
SEQ_STATS='descriptive-pattern-v1'
SEQ_OPS=SEQ_OPS_LEGACY+(SEQ_STATS,)


def seq_record(live,nonce,operations=SEQ_OPS):
    if tuple(operations) not in (SEQ_OPS_LEGACY,SEQ_OPS):
        raise ValueError('SEQ_CAPABILITY_MISMATCH')
    return {**remote_ready_record(live,nonce),'schema':2,'max_commands':SEQ_LIMIT,
            'operation':'SEQUENTIAL_SYNTHETIC','operations':list(operations)}


def seq_template(record,number,previous):
    return {'schema':2,'session_id':record['session_id'],'queue_sha256':record['queue_sha256'],
            'sequence':number,'previous_result_sha256':previous,'operation':REMOTE_OPERATION,
            'parameters':{'missing_a':[2,3],'missing_b':[2,5]}}


def seq_ready_body(record):
    extension=('descriptive-pattern-v1: parametersにlength=2..60、horizon=1/5/15/30、pattern=flat/alternating/step、missing=昇順の異なる分位置（最大8件、0始まり）。' if SEQ_STATS in record['operations'] else '')
    return (SEQ_READY+json.dumps(record,sort_keys=True)+'\n'
            '最大4件、結果を確認してから次の指示を1件ずつ投稿。sequenceは1から連番、初回previous_result_sha256はnull、以後は直前の結果JSONのSHA256（ASCII・キー昇順・空白なし）。'
            'operationはadjacent-pair-missingness-v1（parametersに内部位置2個ずつ、A連続/B非連続）、session-boundary-v1（parameters={}）、horizon-completeness-v1（parametersにhorizon=1/5/15/30、missing=0..29の整数1個）。'
            +extension+'人工データのみ。任意コード・パス・URL・市場・封印は禁止。停止は次の指示を送らない。PR #47へマーカーとJSONのみ。\n'
            +SEQ_COMMAND+json.dumps(seq_template(record,1,None),sort_keys=True))


def seq_parse(raw,record,number,previous):
    def unique(pairs):
        obj={}
        for k,v in pairs:
            if k in obj:
                raise ValueError('SEQ_DUPLICATE_KEY')
            obj[k]=v
        return obj
    if type(raw) is not str or not 1<=len(raw)<=2048:
        raise ValueError('SEQ_SIZE')
    obj=json.loads(raw,object_pairs_hook=unique)
    t=seq_template(record,number,previous)
    if type(obj) is not dict or set(obj)!=set(t) or any(type(obj[k]) is not type(t[k]) or obj[k]!=t[k] for k in ('schema','session_id','queue_sha256','sequence','previous_result_sha256')):
        raise ValueError('SEQ_IDENTITY')
    p=obj['parameters']
    if type(p) is not dict or obj['operation'] not in record['operations']:
        raise ValueError('SEQ_OPERATION')
    if obj['operation']==REMOTE_OPERATION:
        if set(p)!={'missing_a','missing_b'}:
            raise ValueError('SEQ_PARAMETERS')
        remote_parse_command(json.dumps(dict(remote_command_template(record),**p)),record)
    elif obj['operation']=='session-boundary-v1':
        if p!={}:
            raise ValueError('SEQ_PARAMETERS')
    elif obj['operation']==SEQ_STATS:
        seq_stats_validate(p)
    elif set(p)!={'horizon','missing'} or type(p['horizon']) is not int or p['horizon'] not in (1,5,15,30) or type(p['missing']) is not int or not 0<=p['missing']<30:
        raise ValueError('SEQ_PARAMETERS')
    return obj


def seq_stats_validate(p):
    if (type(p) is not dict or set(p)!={'length','horizon','pattern','missing'} or
            type(p['length']) is not int or not 2<=p['length']<=60 or
            type(p['horizon']) is not int or p['horizon'] not in (1,5,15,30) or
            type(p['pattern']) is not str or p['pattern'] not in ('flat','alternating','step') or
            type(p['missing']) is not list or len(p['missing'])>8 or
            any(type(x) is not int or not 0<=x<p['length'] for x in p['missing']) or
            p['missing']!=sorted(set(p['missing']))):
        raise ValueError('SEQ_STATS_PARAMETERS')


def seq_stats_observations(p,compute=False):
    seq_stats_validate(p)
    length,h,pattern,missing=p['length'],p['horizon'],p['pattern'],set(p['missing'])
    prices=[100 if pattern=='flat' or (pattern=='alternating' and i%2==0) or
            (pattern=='step' and i<length//2) else 200 for i in range(length)]
    # Independent oracle: enumerate complete windows using sets and compute
    # returns exactly in units of 1/2 (prices are always 100 or 200).
    windows=[None if missing.intersection(range(i,i+h)) else prices[i+h-1]
             for i in range(0,length-length%h,h)]
    units=[2*(b-a)//a for a,b in zip(windows,windows[1:]) if a is not None and b is not None]
    n=len(units)
    total=sum(units)
    squares=sum(x*x for x in units)
    absolute=sum(abs(x) for x in units)
    complete=sum(x is not None for x in windows)
    possible=max(0,len(windows)-1)
    expected={'complete_bars':complete,'missing_windows':len(windows)-complete,
              'tail_minutes':length%h,'possible_pairs':possible,'observed_pairs':n,
              'unobserved_pairs':possible-n,'positive':sum(x>0 for x in units),
              'negative':sum(x<0 for x in units),'zero':sum(x==0 for x in units),
              'volume_sum':complete*h,
              'mean_return_ratio':[total,2*n] if n else None,
              'mean_absolute_return_ratio':[absolute,2*n] if n else None,
              'sample_return_variance_ratio':[n*squares-total*total,4*n*(n-1)] if n>1 else None}
    if compute:
        rows=[(i,c,c,c,c,1) for i,c in enumerate(prices) if i not in missing]
        result=describe_session_horizon([(length,rows)],h)
        if any(result[k]!=v for k,v in expected.items() if not k.endswith('_ratio')):
            raise ValueError('SEQ_STATS_COUNT_MISMATCH')
        for key,ratio_key in (('mean_return','mean_return_ratio'),
                              ('mean_absolute_return','mean_absolute_return_ratio'),
                              ('sample_return_sd','sample_return_variance_ratio')):
            ratio=expected[ratio_key]
            v=result[key]
            if ratio is None:
                if v is not None:
                    raise ValueError('SEQ_STATS_NULL_MISMATCH')
            elif v is None or not math.isclose(v*v if key=='sample_return_sd' else v,
                                                ratio[0]/ratio[1],rel_tol=1e-12,abs_tol=1e-15):
                raise ValueError('SEQ_STATS_VALUE_MISMATCH')
    return expected


def seq_observations(cmd,compute=False):
    p=cmd['parameters']
    if cmd['operation']==REMOTE_OPERATION:
        return remote_compute(p) if compute else remote_expected(p)
    if cmd['operation']=='session-boundary-v1':
        return pilot_compare() if compute else pilot_expected()
    if cmd['operation']==SEQ_STATS:
        return seq_stats_observations(p,compute)
    h,missing=p['horizon'],p['missing']
    expected={'complete_windows':30//h-1,'missing_windows':1,'tail_minutes':0,'observed_volume':30-h}
    if not compute:
        return expected
    rows=[(i,100+i,100+i,100+i,100+i,1) for i in range(30) if i!=missing]
    a=aggregate_session_rows(rows,30,h)
    actual={'complete_windows':len(a['bars']),'missing_windows':a['missing_windows'],
            'tail_minutes':a['tail_minutes'],'observed_volume':sum(b[5] for b in a['bars'])}
    if actual!=expected:
        raise ValueError('SEQ_COMPUTE_MISMATCH')
    return actual


def seq_receipt(cmd,compute=False):
    return {'schema':2,'session_id':cmd['session_id'],'sequence':cmd['sequence'],
            'command_sha256':pilot_digest(cmd),'operation':cmd['operation'],'scope':'SYNTHETIC_ONLY',
            'status':'PASS','observations':seq_observations(cmd,compute),'market_member_reads':0,
            'holdout_evaluation':'NOT_PERFORMED','scientific_research_authorized':False}


def seq_body(receipt):
    return SEQ_RESULT+json.dumps(receipt,sort_keys=True)


def seq_scan(comments,record):
    if type(comments) is not list or len(comments)>=100:
        raise ValueError('SEQ_MAIL_LIMIT')
    ready=None; commands=[]; replies=[]
    for c in comments:
        if type(c) is not dict or type(c.get('body')) is not str:
            raise ValueError('SEQ_MAIL_FORMAT')
        body=c['body']
        if not body.startswith((SEQ_READY,SEQ_COMMAND,SEQ_RESULT)):
            continue
        if (c.get('author_association')!='OWNER' or type(c.get('user')) is not dict or c['user'].get('id')!=REMOTE_OWNER_ID or
                type(c.get('id')) is not int or c['id']<=0 or len(body)>8192):
            raise ValueError('SEQ_AUTHOR')
        if record is None:
            raise ValueError('SEQ_ORPHAN')
        if body.startswith(SEQ_READY):
            if ready is not None or commands or body!=seq_ready_body(record):
                raise ValueError('SEQ_READY_MISMATCH')
            ready=c['id']
        elif body.startswith(SEQ_COMMAND):
            if ready is None or len(commands)!=len(replies) or len(commands)>=SEQ_LIMIT:
                raise ValueError('SEQ_COMMAND_ORDER')
            if c['id']<=(replies[-1][0] if replies else ready):
                raise ValueError('SEQ_COMMAND_ORDER')
            previous=pilot_digest(replies[-1][1]) if replies else None
            commands.append((c['id'],seq_parse(body[len(SEQ_COMMAND):],record,len(commands)+1,previous)))
        else:
            if len(commands)!=len(replies)+1 or c['id']<=commands[-1][0]:
                raise ValueError('SEQ_REPLY_ORDER')
            expected=seq_receipt(commands[-1][1])
            if body!=seq_body(expected):
                raise ValueError('SEQ_REPLY_MISMATCH')
            replies.append((c['id'],expected))
    return ready,commands,replies


def seq_post(parent,name,api,body,record,index):
    marker=parent/name
    try:
        with marker.open('xb') as f:
            f.write(json.dumps({'body_sha256':hashlib.sha256(body.encode()).hexdigest()}).encode())
            f.flush(); os.fsync(f.fileno())
    except FileExistsError:
        raise ValueError('SEQ_POST_UNCERTAIN')
    response=api(MAIL_POST,'POST',{'body':body})
    seen=seq_scan(api(MAIL_GET),record)
    actual=seen[0] if index==0 else seen[2][index-1][0] if len(seen[2])>=index else None
    if type(response) is not dict or type(response.get('id')) is not int or response['id']!=actual:
        raise ValueError('SEQ_POST_UNCERTAIN')


def seq_tick(parent,api,cancel,approved=False):
    if approved is not True:
        raise ValueError('SEQ_APPROVAL')
    if cancel.is_set():
        return ('STOPPED',0,'遠隔実行：停止')
    parent=local_folder(str(parent))
    live=job_fetch(api)
    path=parent/SEQ_FILE
    if path.exists():
        record=resume_read(path)
        if record!=seq_record(live,record['session_id'],record['operations']):
            raise ValueError('SEQ_STATE_CHANGED')
    else:
        seq_scan(api(MAIL_GET),None)
        if any(parent.glob('remote_sequence_v2_*.local.json')):
            raise ValueError('SEQ_LOCAL_ORPHAN')
        record=seq_record(live,os.urandom(16).hex())
        if cancel.is_set():
            return ('STOPPED',0,'遠隔実行：停止')
        followup_write_once(path,record)
    ready,commands,replies=seq_scan(api(MAIL_GET),record)
    if job_fetch(api)!=live:
        raise ValueError('SEQ_STATE_CHANGED')
    if cancel.is_set():
        return ('STOPPED',len(replies),'遠隔実行：停止')
    if ready is None:
        if any(parent.glob('remote_sequence_v2_*.local.json')):
            raise ValueError('SEQ_READY_ORPHAN')
        seq_post(parent,'remote_sequence_v2_ready_post.local.json',api,seq_ready_body(record),record,0)
        return ('WAITING',0,'遠隔実行：待受通知送信 / PR #47')
    n=len(replies)
    # Reconcile all previous replies against immutable local claim/result.
    for idx,(comment_id,cmd) in enumerate(commands,1):
        prefix='remote_sequence_v2_%d_'%idx
        claim_path=parent/(prefix+'claim.local.json')
        result_path=parent/(prefix+'result.local.json')
        post_name=prefix+'post.local.json'
        claim={'schema':2,'comment_id':comment_id,'command_sha256':pilot_digest(cmd)}
        expected=seq_receipt(cmd)
        if idx<=n:
            if resume_read(claim_path)!=claim or resume_read(result_path)!=expected:
                raise ValueError('SEQ_HISTORY_MISMATCH')
            continue
        if result_path.exists():
            if resume_read(claim_path)!=claim or resume_read(result_path)!=expected:
                raise ValueError('SEQ_SAVED_MISMATCH')
            result=expected
        else:
            if cancel.is_set():
                return ('STOPPED',n,'遠隔実行：停止')
            try:
                with claim_path.open('xb') as f:
                    f.write(json.dumps(claim,sort_keys=True).encode())
                    f.flush(); os.fsync(f.fileno())
            except FileExistsError:
                raise ValueError('SEQ_INTERRUPTED_RECONCILE')
            result=seq_receipt(cmd,True)
            if result!=expected:
                raise ValueError('SEQ_RESULT_MISMATCH')
            followup_write_once(result_path,result)
        if cancel.is_set():
            return ('STOPPED',n,'遠隔実行：保存済み・返信前停止')
        if job_fetch(api)!=live or seq_scan(api(MAIL_GET),record)!=(ready,commands,replies):
            raise ValueError('SEQ_STATE_CHANGED')
        if cancel.is_set():
            return ('STOPPED',n,'遠隔実行：保存済み・返信前停止')
        seq_post(parent,post_name,api,seq_body(result),record,idx)
        n+=1
    return ('SAVED' if n==SEQ_LIMIT else 'WAITING',n,'遠隔人工実行 %d/%d / 市場未読'%(n,SEQ_LIMIT))


def seq_listen(parent,api,cancel,notify=lambda *_:None,approved=False,wait_seconds=10,max_polls=60):
    if approved is not True or type(wait_seconds) is not int or not 1<=wait_seconds<=10 or type(max_polls) is not int or not 1<=max_polls<=60:
        raise ValueError('SEQ_LISTEN_LIMIT')
    deadline=time.monotonic()+600
    count=0
    for attempt in range(max_polls):
        if cancel.is_set() or time.monotonic()>=deadline:
            break
        state,count,report=seq_tick(parent,api,cancel,approved=True)
        notify(count,SEQ_LIMIT)
        if state!='WAITING':
            return state,report
        if attempt+1<max_polls and cancel.wait(wait_seconds):
            break
    return ('STOPPED' if cancel.is_set() else 'TIMEOUT','遠隔人工実行 %d/%d / 待受停止・保存済み結果は維持'%(count,SEQ_LIMIT))



# Bounded reusable batches; the wire protocol and existing V2 receipts are unchanged.
SEQ_SERVICE_BATCHES=3
SEQ_CLOSED='remote_sequence_v2_closed.local.json'


def seq_batch_path(parent,batch):
    if type(batch) is not int or not 1<=batch<=SEQ_SERVICE_BATCHES:
        raise ValueError('SEQ_BATCH_NUMBER')
    return parent if batch==1 else parent/('remote_sequence_batch_%02d'%batch)


def seq_message_fingerprint(c):
    if (type(c) is not dict or type(c.get('id')) is not int or c['id']<=0 or
            type(c.get('body')) is not str or not c['body'].startswith((SEQ_READY,SEQ_COMMAND,SEQ_RESULT)) or
            c.get('author_association')!='OWNER' or type(c.get('user')) is not dict or
            c['user'].get('id')!=REMOTE_OWNER_ID or len(c['body'])>8192):
        raise ValueError('SEQ_BATCH_MESSAGE')
    return {'id':c['id'],'body_sha256':hashlib.sha256(c['body'].encode('utf-8')).hexdigest()}


def seq_batch_partition(comments,history):
    # Every archived message must still be present, exact and trusted.
    # All other messages remain visible to the existing strict V2 parser.
    if type(comments) is not list or len(comments)>=100:
        raise ValueError('SEQ_MAIL_LIMIT')
    seen=set(); prior=[]; current=[]
    for c in comments:
        if type(c) is not dict or type(c.get('id')) is not int or c['id']<=0 or c['id'] in seen or type(c.get('body')) is not str:
            raise ValueError('SEQ_BATCH_MAIL')
        seen.add(c['id'])
        if c['id'] in history:
            if seq_message_fingerprint(c)!=history[c['id']]:
                raise ValueError('SEQ_BATCH_HISTORY_CHANGED')
            prior.append(c)
        else:
            current.append(c)
    if set(history)-seen:
        raise ValueError('SEQ_BATCH_HISTORY_MISSING')
    return prior,current


def seq_batch_closed(path,comments):
    rec=resume_read(path/SEQ_FILE)
    ready,commands,replies=seq_scan(comments,rec)
    if ready is None or len(commands)!=SEQ_LIMIT or len(replies)!=SEQ_LIMIT:
        raise ValueError('SEQ_BATCH_INCOMPLETE')
    messages=[seq_message_fingerprint(c) for c in comments if c['body'].startswith((SEQ_READY,SEQ_COMMAND,SEQ_RESULT))]
    if len(messages)!=1+2*SEQ_LIMIT:
        raise ValueError('SEQ_BATCH_COUNT')
    # Reuse local claims/results; do not run any computation again.
    for idx,(comment_id,cmd) in enumerate(commands,1):
        prefix='remote_sequence_v2_%d_'%idx
        claim={'schema':2,'comment_id':comment_id,'command_sha256':pilot_digest(cmd)}
        if resume_read(path/(prefix+'claim.local.json'))!=claim or resume_read(path/(prefix+'result.local.json'))!=replies[idx-1][1]:
            raise ValueError('SEQ_BATCH_RECEIPT')
    return {'schema':1,'session_id':rec['session_id'],'messages':messages}


def seq_service_tick(parent,api,cancel,approved=False):
    if approved is not True:
        raise ValueError('SEQ_APPROVAL')
    if cancel.is_set():
        return ('STOPPED',0,'遠隔実行：停止')
    parent=local_folder(str(parent))
    history={}
    raw=api(MAIL_GET)
    _,remaining=seq_batch_partition(raw,history)
    for batch in range(1,SEQ_SERVICE_BATCHES+1):
        path=seq_batch_path(parent,batch)
        if path.exists():
            local_folder(str(path))
        closed=path/SEQ_CLOSED
        if closed.exists():
            saved=resume_read(closed)
            if (set(saved)!={'schema','session_id','messages'} or type(saved['schema']) is not int or saved['schema']!=1 or
                    type(saved['messages']) is not list or len(saved['messages'])!=1+2*SEQ_LIMIT):
                raise ValueError('SEQ_BATCH_CLOSE_SCHEMA')
            fingerprints={}
            for f in saved['messages']:
                if (type(f) is not dict or set(f)!={'id','body_sha256'} or type(f['id']) is not int or f['id']<=0 or
                        type(f['body_sha256']) is not str or not re.fullmatch('[0-9a-f]{64}',f['body_sha256']) or
                        f['id'] in fingerprints or f['id'] in history):
                    raise ValueError('SEQ_BATCH_CLOSE_SCHEMA')
                fingerprints[f['id']]=f
            old,remaining=seq_batch_partition(remaining,fingerprints)
            if seq_batch_closed(path,old)!=saved:
                raise ValueError('SEQ_BATCH_CLOSE_MISMATCH')
            history.update(fingerprints)
            continue
        if any(seq_batch_path(parent,i).exists() for i in range(batch+1,SEQ_SERVICE_BATCHES+1)):
            raise ValueError('SEQ_BATCH_LOCAL_GAP')
        if cancel.is_set():
            return ('STOPPED',(batch-1)*SEQ_LIMIT,'遠隔実行：停止')
        if not path.exists():
            path.mkdir()
            local_folder(str(path))
        # Do not start another batch if its nine comments cannot fit in
        # the existing fixed PR mailbox. No pagination/issue creation yet.
        if not (path/SEQ_FILE).exists() and len(raw)+1+2*SEQ_LIMIT>=100:
            raise ValueError('SEQ_BATCH_MAIL_CAPACITY')
        def scoped(endpoint,method='GET',body=None):
            result=api(endpoint,method,body)
            if endpoint==MAIL_GET and method=='GET':
                return seq_batch_partition(result,history)[1]
            return result
        state,n,report=seq_tick(path,scoped,cancel,approved=True)
        total=(batch-1)*SEQ_LIMIT+n
        if state!='SAVED':
            return state,total,report
        # Seal only a fully observed completed batch; retain all files.
        now=scoped(MAIL_GET)
        record=seq_batch_closed(path,now)
        followup_write_once(closed,record)
        if resume_read(closed)!=record:
            raise ValueError('SEQ_BATCH_CLOSE_MISMATCH')
        return ('SAVED' if batch==SEQ_SERVICE_BATCHES else 'WAITING',total,
                '遠隔人工実行 %d/%d / バッチ保存完了'%(total,SEQ_LIMIT*SEQ_SERVICE_BATCHES))
    return ('SAVED',SEQ_LIMIT*SEQ_SERVICE_BATCHES,'遠隔人工実行：全バッチ完了 / 再計算なし')


def seq_service_listen(parent,api,cancel,notify=lambda *_:None,approved=False,wait_seconds=10,max_polls=180):
    if approved is not True or type(wait_seconds) is not int or not 1<=wait_seconds<=10 or type(max_polls) is not int or not 1<=max_polls<=180:
        raise ValueError('SEQ_SERVICE_LIMIT')
    deadline=time.monotonic()+1800
    count=0
    for attempt in range(max_polls):
        if cancel.is_set() or time.monotonic()>=deadline:
            break
        state,count,report=seq_service_tick(parent,api,cancel,approved=True)
        notify(count,SEQ_LIMIT*SEQ_SERVICE_BATCHES)
        if state!='WAITING':
            return state,report
        if attempt+1<max_polls and cancel.wait(wait_seconds):
            break
    return ('STOPPED' if cancel.is_set() else 'TIMEOUT','遠隔人工実行 %d/%d / 待受停止・保存済み結果は維持'%(count,SEQ_LIMIT*SEQ_SERVICE_BATCHES))


def plan_summary(saved):
    return ('AI研究計画：'+saved['state']+' / 種別：'+saved['proposal']['kind']+
            ' / 研究実行ロック中。提案の内容・新規性・実現可能性は未検証。')


def plan_display(saved):
    obj=saved['proposal']
    if obj['kind']=='no_proposal':
        return plan_summary(saved)+'\n提案なし・停止'
    labels=('研究の問い','既存研究との差','方法','必要な証拠','停止条件')
    return (plan_summary(saved)+'\n'+
            '\n'.join(label+'：'+obj[field] for field,label in zip(PLAN_FIELDS,labels))+
            '\n予算：%d分・最大%d比較\nデータ範囲：%s\n参照：%s'%(obj['budget_minutes'],obj['max_tests'],obj['data_scope'],', '.join(obj['prior_tasks']) or 'なし'))


AUTO_REMOTE_FILE='remote_auto_permission.local.json'
AUTO_REMOTE_SECONDS=86400
AUTO_REMOTE_OPS=('adjacent-pair-missingness-v1','session-boundary-v1','horizon-completeness-v1','descriptive-pattern-v1')


def auto_remote_record(now,nonce):
    if type(now) is not int or now<1 or type(nonce) is not str or not re.fullmatch('[0-9a-f]{32}',nonce):
        raise ValueError('AUTO_REMOTE_GRANT')
    return {'schema':1,'scope':'SYNTHETIC_ONLY','grant_id':nonce,
            'issued_utc':now,'expires_utc':now+AUTO_REMOTE_SECONDS,
            'max_total_commands':12,'operations':list(AUTO_REMOTE_OPS),
            'market_access':'LOCKED','holdout':'LOCKED'}


def auto_remote_read(parent,now):
    path=parent/AUTO_REMOTE_FILE
    try:
        grant=resume_read(path)
    except FileNotFoundError:
        return None
    if grant=={'schema':1,'disabled':True}:
        return None
    if grant!=auto_remote_record(grant.get('issued_utc'),grant.get('grant_id')):
        raise ValueError('AUTO_REMOTE_GRANT')
    if tuple(SEQ_OPS)!=AUTO_REMOTE_OPS or SEQ_LIMIT*SEQ_SERVICE_BATCHES!=12:
        raise ValueError('AUTO_REMOTE_SCOPE_CHANGED')
    if type(now) is not int or not grant['issued_utc']<=now<grant['expires_utc']:
        return None
    return grant


def auto_remote_save(parent,grant):
    parent=local_folder(str(parent))
    atomic(parent/AUTO_REMOTE_FILE,json.dumps(grant,sort_keys=True).encode('utf-8'))
    if resume_read(parent/AUTO_REMOTE_FILE)!=grant:
        raise ValueError('AUTO_REMOTE_SAVE')


def auto_remote_enable(parent,now,approved=False):
    if approved is not True:
        raise ValueError('AUTO_REMOTE_APPROVAL')
    if tuple(SEQ_OPS)!=AUTO_REMOTE_OPS or SEQ_LIMIT*SEQ_SERVICE_BATCHES!=12:
        raise ValueError('AUTO_REMOTE_SCOPE_CHANGED')
    grant=auto_remote_record(now,os.urandom(16).hex())
    auto_remote_save(parent,grant)
    return grant


def auto_remote_disable(parent):
    auto_remote_save(parent,{'schema':1,'disabled':True})


CTL001_STATUS_PERMISSION='ctl001_status_permission.local.json'
CTL001_STATUS_MARKER='CTL001_STARTUP_STATUS_V1\n'


def ctl001_status_allow(parent,grant,approved=False):
    if approved is not True:
        raise ValueError('CTL001_STATUS_APPROVAL')
    parent=local_folder(str(parent))
    if auto_remote_read(parent,int(time.time()))!=grant:
        raise ValueError('CTL001_STATUS_GRANT')
    obj={'schema':1,'scope':'PUBLIC_FIXED_STARTUP_STATUS_ONCE',
         'grant_id':grant['grant_id']}
    atomic(parent/CTL001_STATUS_PERMISSION,json.dumps(obj,sort_keys=True).encode())
    if resume_read(parent/CTL001_STATUS_PERMISSION)!=obj:
        raise ValueError('CTL001_STATUS_SAVE')


def ctl001_status_body(local,deps,grant,version):
    if (local.get('schema')!=1 or local.get('scope')!='LOCAL_SELECTED_DB_ONLY' or
            local.get('ctl001')!='BLOCKED' or deps.get('schema')!=1 or
            deps.get('scope')!='RUNNER_BASE_ISOLATED_INTERPRETER_ONLY' or
            deps.get('work_environment')!='UNVERIFIED' or
            any(x.get('research_access')!='LOCKED' or x.get('holdout')!='LOCKED' or
                type(x.get('market_member_reads')) is not int or x['market_member_reads']!=0 for x in (local,deps))):
        raise ValueError('CTL001_STATUS_SCOPE')
    keys=('pilot_receipts','selected_db','completed_task_ids')
    checks={k:local[k] for k in keys}
    if any(type(v) is not str or v not in ('PASS','FAIL','UNVERIFIED') for v in checks.values()):
        raise ValueError('CTL001_STATUS_LOCAL')
    dep=deps['checks']
    if (type(dep) is not dict or set(dep)!=set(CTL001_DEP_KEYS) or
            any(type(v) is not str or v not in CTL001_DEP_CODES for v in dep.values())):
        raise ValueError('CTL001_STATUS_DEPS')
    if type(version) is not str or not re.fullmatch(r'[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}',version):
        raise ValueError('CTL001_STATUS_VERSION')
    obj={'schema':1,'scope':'PUBLIC_FIXED_STARTUP_STATUS_ONCE',
         'report_id':hashlib.sha256(grant['grant_id'].encode('ascii')).hexdigest(),
         'version':version,'local_checks':checks,'dependency_checks':dep,
         'ctl001':'BLOCKED','original_work':'UNVERIFIED','research_access':'LOCKED',
         'holdout':'LOCKED','market_member_reads':0}
    return CTL001_STATUS_MARKER+json.dumps(obj,sort_keys=True,ensure_ascii=True)


def ctl001_status_publish(parent,api,cancel,grant,version,now=lambda:int(time.time())):
    parent=local_folder(str(parent))
    if os.path.lexists(parent/'research_store.sqlite'):
        return 'NOT_AUTHORIZED'
    def valid():
        if cancel.is_set() or auto_remote_read(parent,now())!=grant:
            return False
        try:
            return resume_read(parent/CTL001_STATUS_PERMISSION)=={
                'schema':1,'scope':'PUBLIC_FIXED_STARTUP_STATUS_ONCE','grant_id':grant['grant_id']}
        except FileNotFoundError:
            return False
    if grant is None or not valid():
        return 'NOT_AUTHORIZED'
    body=ctl001_status_body(resume_read(parent/CTL001_STARTUP_FILE),
                             resume_read(parent/CTL001_DEP_FILE),grant,version)
    obj=json.loads(body[len(CTL001_STATUS_MARKER):])
    def observe():
        comments=api(MAIL_GET)
        if type(comments) is not list or len(comments)>=100:
            raise ValueError('CTL001_STATUS_MAIL_LIMIT')
        found=[]
        for c in comments:
            raw=c.get('body') if type(c) is dict else None
            if type(raw) is not str:
                raise ValueError('CTL001_STATUS_MAIL_FORMAT')
            if not raw.startswith(CTL001_STATUS_MARKER):
                continue
            other=json.loads(raw[len(CTL001_STATUS_MARKER):])
            if type(other) is not dict:
                raise ValueError('CTL001_STATUS_MAIL_FORMAT')
            if other.get('report_id')==obj['report_id']:
                if (raw!=body or c.get('author_association')!='OWNER' or
                        type(c.get('user')) is not dict or c['user'].get('id')!=REMOTE_OWNER_ID or
                        type(c.get('id')) is not int or c['id']<=0):
                    raise ValueError('CTL001_STATUS_MISMATCH')
                found.append(c['id'])
        if len(found)>1:
            raise ValueError('CTL001_STATUS_DUPLICATE')
        return found[0] if found else None
    marker=parent/('ctl001_status_'+grant['grant_id']+'.local.json')
    intent={'schema':1,'body_sha256':hashlib.sha256(body.encode()).hexdigest()}
    if marker.exists():
        if resume_read(marker)!=intent:
            # Later startups may have different local statuses; never send again.
            return 'ALREADY_ATTEMPTED'
        return 'POSTED' if observe() is not None else 'POST_UNCERTAIN'
    if observe() is not None:
        raise ValueError('CTL001_STATUS_ORPHAN')
    if not valid():
        return 'NOT_AUTHORIZED'
    try:
        followup_write_once(marker,intent)
    except FileExistsError:
        return 'ALREADY_ATTEMPTED'
    if resume_read(marker)!=intent or not valid():
        return 'POST_UNCERTAIN'
    try:
        response=api(MAIL_POST,'POST',{'body':body})
        seen=observe()
    except Exception:
        return 'POST_UNCERTAIN'
    return 'POSTED' if type(response) is dict and type(response.get('id')) is int and response['id']==seen else 'POST_UNCERTAIN'


def auto_remote_tick(parent,api,cancel,grant,now=lambda:int(time.time())):
    parent=local_folder(str(parent))
    class Gate:
        def is_set(self):
            return (cancel.is_set() or os.path.lexists(parent/'research_store.sqlite')
                    or auto_remote_read(parent,now())!=grant)
    gate=Gate()
    if grant is None or gate.is_set():
        return ('STOPPED',0,'自動待受：許可なし・期限切れ・停止')
    def guarded(endpoint,method='GET',body=None):
        if gate.is_set():
            raise ValueError('AUTO_REMOTE_STOP')
        return api(endpoint,method,body)
    return seq_service_tick(parent,guarded,gate,approved=True)


def continuation_modules(*,include_v2=False):
    """Load only the reviewed sources embedded in this signed release.

    Imports between bundled modules stay local, without sys.path installation
    or sys.modules replacement. No code is received from the mailbox.
    """
    import builtins
    import types
    modules={}
    def bundled_import(name,globals=None,locals=None,fromlist=(),level=0):
        if level==0 and name in modules:
            return modules[name]
        return builtins.__import__(name,globals,locals,fromlist,level)
    if type(include_v2) is not bool:
        raise ValueError('HLT_VERSION_SELECTION')
    for name,source in CONTINUATION_SOURCES.items():
        if name in ('runner_synthetic_offline_cycles','runner_offline_review_engine','runner_offline_installed') and sys.argv[1:2] != ['--offline-lab-json']:
            continue
        if name.startswith('runner_hlt_v2_') and not include_v2:
            continue
        module=types.ModuleType(name)
        module.__dict__['__builtins__']=dict(vars(builtins),__import__=bundled_import)
        exec(compile(source,'<signed-runner/'+name+'>','exec'),module.__dict__)
        modules[name]=module
    return modules


def continuation_read(parent,now):
    modules=continuation_modules()
    windows=modules['runner_job_windows']
    files=modules['runner_job_controller']
    parent=files._directory(parent)
    if not os.path.lexists(parent/windows.GRANT) or os.path.lexists(parent/windows.REVOKED):
        return None
    grant=files._read(parent/windows.GRANT)
    if type(grant) is not dict or type(grant.get('issued')) is not int or type(grant.get('expires')) is not int:
        raise ValueError('CONTINUATION_GRANT')
    expected=windows._record(grant.get('grant_id'),grant['issued'],grant['expires']-grant['issued'],
                             grant.get('windows'),grant.get('previous_sha256'))
    if grant!=expected or type(now) is not int:
        raise ValueError('CONTINUATION_GRANT')
    return grant if grant['issued']<=now<grant['expires'] else None


def continuation_stop(parent):
    modules=continuation_modules()
    windows=modules['runner_job_windows']
    files=modules['runner_job_controller']
    parent=files._directory(parent)
    if os.path.lexists(parent/windows.GRANT):
        windows.revoke(parent,files._read(parent/windows.GRANT))


def continuation_enable(parent,api,now,approved=False):
    # A single explicit new-scope consent, never an implicit legacy reset.
    if os.path.lexists(Path(parent)/'research_store.sqlite'):
        raise ValueError('LAB_OWNED_LEGACY_ROUTE_PAUSED')
    if approved is not True:
        raise ValueError('CONTINUATION_APPROVAL')
    modules=continuation_modules()
    windows=modules['runner_job_windows']
    # Reuse the real queue/lease policy validation before saving a grant.
    seq_record(job_fetch(api),'a'*32,list(SEQ_OPS))
    return windows.create_grant(parent,api(MAIL_GET),os.urandom(16).hex(),now,86400,2,
        approved=True,closed=seq_batch_closed,partition=seq_batch_partition,batch_path=seq_batch_path)


def continuation_host_tick(parent,api,cancel,lock,authorized,now=lambda:int(time.time())):
    if os.path.lexists(Path(parent)/'research_store.sqlite'):
        return 'STOPPED',0,'旧自動待受：Lab専用DB優先・停止'
    modules=continuation_modules()
    state,count=modules['runner_continuation_runtime'].runner_tick(parent,globals(),
        api=api,cancel=cancel,now=now,
        authorized=lambda grant:not os.path.lexists(Path(parent)/'research_store.sqlite') and authorized(grant),execution_lock=lock)
    return state,count,'追加人工許可枠：'+state+' / 完了 '+str(count if count is not None else 0)+' / 研究ロック中'


# BEGIN REVIEWED CONTINUATION BUNDLE
CONTINUATION_SOURCES = {'runner_job_plan': '"""Finite, controller-neutral planning over an existing validated V2 session.\nNo network, execution, credentials, private data or authority grants.\n"""\nimport json\nimport re\n\n\nOPS = (\'adjacent-pair-missingness-v1\', \'session-boundary-v1\',\n       \'horizon-completeness-v1\', \'descriptive-pattern-v1\')\n\n\ndef _int(value, low, high):\n    return type(value) is int and low <= value <= high\n\n\ndef build_plan(record, steps, issued, seconds, *, parse, digest):\n    if (type(record) is not dict or not _int(record.get(\'schema\'), 2, 2) or\n            record.get(\'operation\') != \'SEQUENTIAL_SYNTHETIC\' or\n            record.get(\'scope\') != \'SYNTHETIC_ONLY\' or\n            record.get(\'market_access\') != \'LOCKED\' or record.get(\'holdout\') != \'LOCKED\' or\n            type(record.get(\'session_id\')) is not str or not re.fullmatch(r\'[0-9a-f]{32}\', record[\'session_id\']) or\n            type(record.get(\'queue_sha256\')) is not str or not re.fullmatch(r\'[0-9a-f]{64}\', record[\'queue_sha256\']) or\n            type(record.get(\'operations\')) is not list or tuple(record[\'operations\']) not in (OPS[:3], OPS) or\n            not _int(record.get(\'max_commands\'), 4, 4)):\n        raise ValueError(\'PLAN_SESSION\')\n    if not _int(issued, 1, 2**53-1) or not _int(seconds, 1, 600):\n        raise ValueError(\'PLAN_BUDGET\')\n    if type(steps) is not list or not 1 <= len(steps) <= 4:\n        raise ValueError(\'PLAN_LENGTH\')\n    clean = []\n    for n, step in enumerate(steps, 1):\n        if type(step) is not dict or set(step) != {\'operation\', \'parameters\'}:\n            raise ValueError(\'PLAN_STEP\')\n        cmd = dict(schema=2, session_id=record[\'session_id\'], queue_sha256=record[\'queue_sha256\'],\n                   sequence=n, previous_result_sha256=None if n == 1 else \'0\'*64, **step)\n        parsed = parse(json.dumps(cmd, allow_nan=False), record, n, cmd[\'previous_result_sha256\'])\n        clean.append({k: parsed[k] for k in (\'operation\', \'parameters\')})\n    if len({digest(step) for step in clean}) != len(clean):\n        raise ValueError(\'PLAN_DUPLICATE_STEP\')\n    plan = dict(schema=1, scope=\'SYNTHETIC_ONLY\', session_id=record[\'session_id\'],\n                queue_sha256=record[\'queue_sha256\'], issued=issued, expires=issued+seconds,\n                steps=clean, ready_sha256=digest(record))\n    return dict(plan, plan_sha256=digest(plan))\n\n\ndef next_action(plan, record, comments, now, *, parse, scan, digest):\n    if type(plan) is not dict or not _int(plan.get(\'issued\'), 1, 2**53-1) or not _int(plan.get(\'expires\'), 2, 2**53+600):\n        raise ValueError(\'PLAN_FORMAT\')\n    expected = build_plan(record, plan.get(\'steps\'), plan[\'issued\'], plan[\'expires\']-plan[\'issued\'], parse=parse, digest=digest)\n    if digest(plan) != digest(expected):\n        raise ValueError(\'PLAN_CHANGED\')\n    if not _int(now, plan[\'issued\'], plan[\'expires\']-1):\n        return {\'state\': \'STOPPED\', \'reason\': \'PLAN_EXPIRED_OR_CLOCK\', \'command\': None}\n    ready, commands, replies = scan(comments, record)\n    if ready is None:\n        return {\'state\': \'WAIT_READY\', \'command\': None}\n    if len(commands) > len(plan[\'steps\']) or len(replies) > len(commands) or len(commands)-len(replies) > 1:\n        raise ValueError(\'PLAN_HISTORY\')\n    for index, (_, command) in enumerate(commands):\n        if {k: command[k] for k in (\'operation\', \'parameters\')} != plan[\'steps\'][index]:\n            raise ValueError(\'PLAN_HISTORY_CHANGED\')\n    if len(commands) != len(replies):\n        return {\'state\': \'WAIT_RESULT\', \'command\': None}\n    if len(replies) == len(plan[\'steps\']):\n        return {\'state\': \'COMPLETE\', \'command\': None}\n    previous = digest(replies[-1][1]) if replies else None\n    cmd = dict(schema=2, session_id=record[\'session_id\'], queue_sha256=record[\'queue_sha256\'],\n               sequence=len(replies)+1, previous_result_sha256=previous, **plan[\'steps\'][len(replies)])\n    cmd = parse(json.dumps(cmd, allow_nan=False), record, len(replies)+1, previous)\n    return {\'state\': \'PROPOSE_COMMAND\', \'command\': cmd}\n', 'runner_job_controller': '"""One bounded controller tick over V2. Transport/approval are injected.\nNever import an AI SDK, open market files, or acquire research rights.\n"""\nimport json\nimport os\nfrom pathlib import Path\nimport stat\n\nfrom runner_job_plan import next_action\n\nREADY=\'CTL_REMOTE_SEQUENCE_READY_V2\\n\'\nCOMMAND=\'CTL_REMOTE_SEQUENCE_COMMAND_V2\\n\'\nRESULT=\'CTL_REMOTE_SEQUENCE_RESULT_V2\\n\'\n\n\ndef session_comments(comments, record, *, scan, max_sessions=3):\n    """Validate every visible earlier complete session; never skip unknown history."""\n    if type(max_sessions) is not int or max_sessions not in (3,6,9):\n        raise ValueError(\'CONTROLLER_SESSION_LIMIT\')\n    if type(comments) is not list or len(comments)>=100:\n        raise ValueError(\'CONTROLLER_MAIL_LIMIT\')\n    batches=[]\n    last=0\n    seen=set()\n    for item in comments:\n        if (type(item) is not dict or type(item.get(\'id\')) is not int or\n                item[\'id\']<=last or type(item.get(\'body\')) is not str):\n            raise ValueError(\'CONTROLLER_MAIL_ORDER\')\n        last=item[\'id\']\n        body=item[\'body\']\n        if body.startswith(READY):\n            try:\n                rec=json.loads(body.split(\'\\n\',2)[1])\n                nonce=rec[\'session_id\']\n            except (ValueError,KeyError,TypeError,IndexError):\n                raise ValueError(\'CONTROLLER_READY\')\n            if type(nonce) is not str or nonce in seen or len(batches)>=max_sessions:\n                raise ValueError(\'CONTROLLER_SESSIONS\')\n            seen.add(nonce)\n            batches.append((rec,[item]))\n        elif body.startswith((COMMAND,RESULT)):\n            if not batches:\n                raise ValueError(\'CONTROLLER_ORPHAN\')\n            batches[-1][1].append(item)\n    if not batches:\n        return []\n    for rec,items in batches[:-1]:\n        ready,cmds,replies=scan(items,rec)\n        if ready is None or len(cmds)!=4 or len(replies)!=4:\n            raise ValueError(\'CONTROLLER_PRIOR_INCOMPLETE\')\n    rec,items=batches[-1]\n    if rec!=record:\n        raise ValueError(\'CONTROLLER_STALE_SESSION\')\n    scan(items,record)\n    return items\n\n\ndef _read(path):\n    info=path.lstat()\n    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or getattr(info,\'st_file_attributes\',0)&0x400:\n        raise ValueError(\'CONTROLLER_FILE\')\n    with path.open(\'rb\') as f:\n        raw=f.read(8193)\n    if len(raw)>8192:\n        raise ValueError(\'CONTROLLER_SIZE\')\n    return json.loads(raw)\n\n\ndef _once(path,value):\n    raw=json.dumps(value,sort_keys=True,ensure_ascii=True,allow_nan=False).encode()\n    if len(raw)>8192:\n        raise ValueError(\'CONTROLLER_SIZE\')\n    with path.open(\'xb\') as f:\n        f.write(raw)\n        f.flush()\n        os.fsync(f.fileno())\n\n\ndef _directory(path):\n    path=Path(path)\n    if not path.is_absolute() or \'..\' in path.parts:\n        raise ValueError(\'CONTROLLER_LOCAL_ROOT\')\n    for p in reversed((path,*path.parents)):\n        info=p.lstat()\n        if not stat.S_ISDIR(info.st_mode) or p.is_symlink() or getattr(info,\'st_file_attributes\',0)&0x400:\n            raise ValueError(\'CONTROLLER_LOCAL_ROOT\')\n    return path\n\n\ndef controller_tick(root,plan,record,*,read,post,live_record,allowed,now,parse,scan,digest,max_sessions=3):\n    """Return one state; at most one POST. The caller owns trusted auth and transport.\n\n    root must be a persistent private shared directory for cooperating controllers.\n    allowed(plan,record) must check the actual owner\'s current grant.\n    live_record(record) must independently re-fetch and validate queue and lease.\n    read/post are bound to the fixed authorized PR #47, never model-provided URLs.\n    max_sessions is a trusted caller-supplied bound (3 legacy; 6 or 9 only\n    for an explicitly authorized continuation). It is not permission.\n    """\n    def guard():\n        if allowed(plan,record) is not True:\n            raise ValueError(\'CONTROLLER_APPROVAL\')\n        if digest(live_record(record))!=digest(record):\n            raise ValueError(\'CONTROLLER_LIVE_CHANGED\')\n    guard()\n    items=session_comments(read(),record,scan=scan,max_sessions=max_sessions)\n    action=next_action(plan,record,items,now(),parse=parse,scan=scan,digest=digest)\n    if action[\'state\'] in (\'STOPPED\',\'WAIT_READY\'):\n        return action\n    root=_directory(root)\n    folder=root/record[\'session_id\']\n    folder.mkdir(exist_ok=True)\n    folder=_directory(folder)\n    binding=folder/\'plan.json\'\n    try:\n        _once(binding,plan)\n    except FileExistsError:\n        pass\n    if digest(_read(binding))!=digest(plan):\n        raise ValueError(\'CONTROLLER_PLAN_BOUND\')\n    _,commands,replies=scan(items,record)\n    # A local intent precedes each post. Existing remote commands without\n    # a matching local intent cannot be adopted by an active controller.\n    for i,(_,cmd) in enumerate(commands,1):\n        marker=folder/(\'send_%d.json\'%i)\n        if _read(marker)!={\'plan_sha256\':plan[\'plan_sha256\'],\'command_sha256\':digest(cmd)}:\n            raise ValueError(\'CONTROLLER_INTENT_MISMATCH\')\n    if action[\'state\']!=\'PROPOSE_COMMAND\':\n        return action\n    command=action[\'command\']\n    marker=folder/(\'send_%d.json\'%command[\'sequence\'])\n    intent={\'plan_sha256\':plan[\'plan_sha256\'],\'command_sha256\':digest(command)}\n    # Revalidate immediately before claiming; if an earlier attempt has\n    # an uncertain post, never send another command automatically.\n    guard()\n    current=session_comments(read(),record,scan=scan,max_sessions=max_sessions)\n    fresh=next_action(plan,record,current,now(),parse=parse,scan=scan,digest=digest)\n    if current!=items or fresh!=action:\n        raise ValueError(\'CONTROLLER_TRANSCRIPT_CHANGED\')\n    try:\n        _once(marker,intent)\n    except FileExistsError:\n        if _read(marker)!=intent:\n            raise ValueError(\'CONTROLLER_INTENT_MISMATCH\')\n        return {\'state\':\'POST_UNCERTAIN\',\'command\':None}\n    # If interruption or revoke occurs after claim, the claim stays.\n    guard()\n    if session_comments(read(),record,scan=scan,max_sessions=max_sessions)!=items:\n        raise ValueError(\'CONTROLLER_TRANSCRIPT_CHANGED\')\n    if next_action(plan,record,items,now(),parse=parse,scan=scan,digest=digest)!=action:\n        return {\'state\':\'STOPPED\',\'command\':None}\n    body=COMMAND+json.dumps(command,sort_keys=True,ensure_ascii=True,separators=(\',\',\':\'))\n    try:\n        response=post(body)\n    except Exception:\n        return {\'state\':\'POST_UNCERTAIN\',\'command\':None}\n    after=session_comments(read(),record,scan=scan,max_sessions=max_sessions)\n    _,seen,results=scan(after,record)\n    n=command[\'sequence\']\n    if (type(response) is not dict or type(response.get(\'id\')) is not int or\n            len(seen)!=n or seen[-1]!=(response[\'id\'],command)):\n        return {\'state\':\'POST_UNCERTAIN\',\'command\':None}\n    return {\'state\':\'POSTED\',\'command\':None,\'comment_id\':response[\'id\']}\n', 'runner_job_windows': '"""D4 bounded continuation candidate. No new authority, network or GUI.\n\nUses the existing V2 service in distinct private folders. The original twelve\njobs must be fully sealed and reconciled. A separately approved finite grant\ncan authorize one or two additional twelve-job windows on the same mailbox.\nNo automatic grant creation, quota reset or new mailbox discovery.\n"""\nimport hashlib\nimport json\nimport os\nimport re\nfrom pathlib import Path\n\nfrom runner_job_controller import _directory, _read, _once\n\nGRANT=\'continuation_grant.json\'\nREVOKED=\'continuation_revoked.json\'\nWINDOWS=2\nJOBS=12\nMARKERS=(\'CTL_REMOTE_SEQUENCE_READY_V2\\n\',\'CTL_REMOTE_SEQUENCE_COMMAND_V2\\n\',\'CTL_REMOTE_SEQUENCE_RESULT_V2\\n\')\n\n\ndef _digest(value):\n    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=True,\n                           separators=(\',\',\':\')).encode()).hexdigest()\n\n\ndef _history(root,comments,prior,*,closed,partition,batch_path):\n    """Recheck all three local seals against the current remote transcript."""\n    history=dict(prior)\n    _,rest=partition(comments,history)\n    sessions=set()\n    # Detect cross-window session reuse as well as within-window duplicates.\n    for c in comments:\n        if c[\'id\'] in history and c[\'body\'].startswith(MARKERS[0]):\n            nonce=json.loads(c[\'body\'].split(\'\\n\',2)[1])[\'session_id\']\n            if nonce in sessions:\n                raise ValueError(\'WINDOW_SESSION_REUSED\')\n            sessions.add(nonce)\n    for n in range(1,4):\n        path=_directory(batch_path(root,n))\n        saved=_read(path/\'remote_sequence_v2_closed.local.json\')\n        items=saved.get(\'messages\')\n        if (type(items) is not list or len(items)!=9 or\n                type(saved.get(\'session_id\')) is not str or saved[\'session_id\'] in sessions):\n            raise ValueError(\'WINDOW_SEAL\')\n        fingerprints={}\n        for f in items:\n            if (type(f) is not dict or set(f)!={\'id\',\'body_sha256\'} or\n                    type(f[\'id\']) is not int or f[\'id\']<=0 or\n                    type(f[\'body_sha256\']) is not str or not re.fullmatch(\'[0-9a-f]{64}\',f[\'body_sha256\']) or\n                    f[\'id\'] in history or f[\'id\'] in fingerprints):\n                raise ValueError(\'WINDOW_SEAL\')\n            fingerprints[f[\'id\']]=f\n        current,rest=partition(rest,fingerprints)\n        if closed(path,current)!=saved:\n            raise ValueError(\'WINDOW_SEAL_CHANGED\')\n        sessions.add(saved[\'session_id\'])\n        history.update(fingerprints)\n    return history\n\n\ndef _record(grant_id,issued,seconds,windows,previous):\n    if (type(grant_id) is not str or not re.fullmatch(\'[0-9a-f]{32}\',grant_id) or\n            type(issued) is not int or not 1<=issued<=2**53-1 or\n            type(seconds) is not int or not 1<=seconds<=86400 or\n            type(windows) is not int or not 1<=windows<=WINDOWS or\n            type(previous) is not str or not re.fullmatch(\'[0-9a-f]{64}\',previous)):\n        raise ValueError(\'WINDOW_GRANT\')\n    return dict(schema=1,scope=\'SYNTHETIC_ONLY\',mailbox=47,\n                grant_id=grant_id,issued=issued,expires=issued+seconds,\n                windows=windows,max_commands=windows*JOBS,previous_sha256=previous,\n                research_access=\'LOCKED\',holdout=\'LOCKED\')\n\n\ndef create_grant(root,comments,grant_id,issued,seconds,windows,*,approved,closed,partition,batch_path):\n    """Must be called by a trusted local consent surface, not a remote command."""\n    if approved is not True:\n        raise ValueError(\'WINDOW_APPROVAL\')\n    root=_directory(root)\n    # Refuse a second grant before inspecting a later or partial transcript.\n    if os.path.lexists(root/GRANT) or os.path.lexists(root/REVOKED):\n        raise FileExistsError(\'WINDOW_GRANT_ALREADY_BOUND\')\n    history=_history(root,comments,{},closed=closed,partition=partition,batch_path=batch_path)\n    _,rest=partition(comments,history)\n    if any(c[\'body\'].startswith(MARKERS) for c in rest):\n        raise ValueError(\'WINDOW_UNBOUND_HISTORY\')\n    grant=_record(grant_id,issued,seconds,windows,_digest(history))\n    if len(comments)+27*windows>=100:\n        raise ValueError(\'WINDOW_MAIL_CAPACITY\')\n    # One continuation grant for this legacy mailbox. Never overwrite to\n    # refresh the budget. Any later mailbox requires separate reviewed design.\n    _once(root/GRANT,grant)\n    return grant\n\n\ndef revoke(root,grant):\n    root=_directory(root)\n    if _read(root/GRANT)!=grant:\n        raise ValueError(\'WINDOW_GRANT_CHANGED\')\n    try:\n        _once(root/REVOKED,{\'grant_sha256\':_digest(grant)})\n    except FileExistsError:\n        if _read(root/REVOKED)!={\'grant_sha256\':_digest(grant)}:\n            raise ValueError(\'WINDOW_REVOKE_CHANGED\')\n\n\ndef tick(root,grant,*,read,api,cancel,now,allowed,service,closed,partition,batch_path,mail_get):\n    """One existing V2 tick, in one bounded window; never posts by itself.\n\n    Trusted caller must bind API to PR47, check current owner authorization\n    and hold the cooperating runner\'s single execution lock.\n    """\n    root=_directory(root)\n    if type(grant) is not dict:\n        raise ValueError(\'WINDOW_GRANT\')\n    expected=_record(grant.get(\'grant_id\'),grant.get(\'issued\'),\n                     grant[\'expires\']-grant[\'issued\'],grant.get(\'windows\'),grant.get(\'previous_sha256\'))\n    if grant!=expected or _read(root/GRANT)!=grant:\n        raise ValueError(\'WINDOW_GRANT_CHANGED\')\n    def live():\n        t=now()\n        return (not cancel.is_set() and not (root/REVOKED).exists() and\n                type(t) is int and grant[\'issued\']<=t<grant[\'expires\'] and\n                _read(root/GRANT)==grant and allowed(grant) is True)\n    if not live():\n        return \'STOPPED\',None\n    raw=read()\n    history=_history(root,raw,{},closed=closed,partition=partition,batch_path=batch_path)\n    if _digest(history)!=grant[\'previous_sha256\']:\n        raise ValueError(\'WINDOW_PREVIOUS_CHANGED\')\n    class Gate:\n        def is_set(self):\n            return not live()\n    gate=Gate()\n    for index in range(1,grant[\'windows\']+1):\n        folder=root/(\'continuation_window_%02d\'%index)\n        seal=folder/\'window_seal.json\'\n        if seal.exists():\n            before=_digest(history)\n            history=_history(folder,raw,history,closed=closed,partition=partition,batch_path=batch_path)\n            if _read(seal)!=dict(schema=1,grant_sha256=_digest(grant),index=index,\n                                 previous_sha256=before,history_sha256=_digest(history)):\n                raise ValueError(\'WINDOW_SEAL_CHANGED\')\n            continue\n        if any((root/(\'continuation_window_%02d\'%n)).exists() for n in range(index+1,WINDOWS+1)):\n            raise ValueError(\'WINDOW_GAP\')\n        if not live():\n            return \'STOPPED\',None\n        _,remaining=partition(raw,history)\n        if not folder.exists():\n            if any(c[\'body\'].startswith(MARKERS) for c in remaining):\n                raise ValueError(\'WINDOW_ORPHAN\')\n            if len(raw)+27*(grant[\'windows\']-index+1)>=100:\n                raise ValueError(\'WINDOW_MAIL_CAPACITY\')\n            folder.mkdir()\n        folder=_directory(folder)\n        def scoped(endpoint,method=\'GET\',body=None):\n            if not live():\n                raise ValueError(\'WINDOW_STOP\')\n            response=api(endpoint,method,body)\n            if endpoint==mail_get and method==\'GET\':\n                return partition(response,history)[1]\n            return response\n        state,n,_=service(folder,scoped,gate,approved=True)\n        if type(n) is not int or not 0<=n<=JOBS:\n            raise ValueError(\'WINDOW_COUNT\')\n        if state==\'SAVED\':\n            if n!=JOBS:\n                raise ValueError(\'WINDOW_COUNT\')\n            if not live():\n                return \'STOPPED\',None\n            after=_history(folder,read(),history,closed=closed,partition=partition,batch_path=batch_path)\n            _once(seal,dict(schema=1,grant_sha256=_digest(grant),index=index,\n                            previous_sha256=_digest(history),history_sha256=_digest(after)))\n            state=\'COMPLETE\' if index==grant[\'windows\'] else \'WAITING\'\n        return state,(index-1)*JOBS+n\n    _,rest=partition(raw,history)\n    if any(c[\'body\'].startswith(MARKERS) for c in rest):\n        raise ValueError(\'WINDOW_TRAILING\')\n    return \'COMPLETE\',grant[\'max_commands\']\n', 'runner_private_results': '"""Immutable local result bindings. No network, public payload or path input.\n\nThe trusted host chooses its existing private project directory. External AI\naccess and scientific execution still require their own permissions.\n"""\nimport hashlib\nimport json\nimport os\nimport re\n\nfrom runner_job_controller import _directory, _read, _once\n\n\ndef _digest(value):\n    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=True,\n                                    allow_nan=False,separators=(\',\',\':\')).encode()).hexdigest()\n\n\ndef _folder(root,name):\n    path=_directory(root)/name\n    path.mkdir(exist_ok=True)\n    return _directory(path)\n\n\ndef _id(value,pattern):\n    if type(value) is not str or re.fullmatch(pattern,value) is None:\n        raise ValueError(\'PRIVATE_RESULT_ID\')\n    return value\n\n\ndef _binding(run_id,job_id,input_sha256,digest):\n    return dict(schema=1,scope=\'PRIVATE_LOCAL_ONLY\',run_id=run_id,job_id=job_id,\n                input_sha256=input_sha256,result_sha256=digest,\n                external_ai_access=\'NOT_AUTHORIZED\')\n\n\ndef _check_object(path,digest):\n    value=_read(path)\n    if type(value) is not dict or _digest(value)!=digest:\n        raise ValueError(\'PRIVATE_RESULT_HASH\')\n    return value\n\n\ndef save_result(root,run_id,job_id,input_sha256,result):\n    """Bind one existing input/plan digest to its private JSON result.\n\n    Never rebind a completed job. An interrupted object write fails closed;\n    an object saved before the binding can be adopted only by exact equality.\n    """\n    _id(run_id,r\'[0-9a-f]{32}\')\n    _id(job_id,r\'[0-9a-f]{32}-[1-4]\')\n    _id(input_sha256,r\'[0-9a-f]{64}\')\n    if type(result) is not dict:\n        raise ValueError(\'PRIVATE_RESULT_SCHEMA\')\n    digest=_digest(result)\n    folder=_folder(root,\'private_runner_results.local\')\n    objects=_folder(folder,\'objects\')\n    bindings=_folder(folder,\'bindings\')\n    object_path=objects/(digest+\'.local.json\')\n    binding_path=bindings/(run_id+\'_\'+job_id+\'.local.json\')\n    binding=_binding(run_id,job_id,input_sha256,digest)\n    # Once bound, a missing or changed object is a review condition, not a\n    # reason to recreate a supposedly completed result.\n    if os.path.lexists(binding_path):\n        if _digest(_read(binding_path))!=_digest(binding):\n            raise ValueError(\'PRIVATE_RESULT_REBIND\')\n        _check_object(object_path,digest)\n        return binding\n    try:\n        _once(object_path,result)\n    except FileExistsError:\n        pass\n    _check_object(object_path,digest)\n    try:\n        _once(binding_path,binding)\n    except FileExistsError:\n        pass\n    if _digest(_read(binding_path))!=_digest(binding):\n        raise ValueError(\'PRIVATE_RESULT_REBIND\')\n    _check_object(object_path,digest)\n    return binding\n\n\ndef read_result(root,run_id,job_id,input_sha256):\n    """Local host read only, requiring exact input binding and object hash."""\n    _id(run_id,r\'[0-9a-f]{32}\')\n    _id(job_id,r\'[0-9a-f]{32}-[1-4]\')\n    _id(input_sha256,r\'[0-9a-f]{64}\')\n    folder=_directory(root)/\'private_runner_results.local\'\n    bindings=_directory(folder/\'bindings\')\n    binding=_read(bindings/(run_id+\'_\'+job_id+\'.local.json\'))\n    if type(binding) is not dict:\n        raise ValueError(\'PRIVATE_RESULT_BINDING\')\n    digest=_id(binding.get(\'result_sha256\'),r\'[0-9a-f]{64}\')\n    if _digest(binding)!=_digest(_binding(run_id,job_id,input_sha256,digest)):\n        raise ValueError(\'PRIVATE_RESULT_BINDING\')\n    return _check_object(_directory(folder/\'objects\')/(digest+\'.local.json\'),digest)\n\n\ndef save_continuation_results(root,grant,runtime):\n    """Register only fixed existing continuation receipts; never scan data paths."""\n    root=_directory(root)\n    count=0\n    for window in range(1,grant[\'windows\']+1):\n        folder=root/(\'continuation_window_%02d\'%window)\n        if not folder.exists():\n            continue\n        _directory(folder)\n        for batch in range(1,4):\n            path=runtime[\'seq_batch_path\'](folder,batch)\n            if not path.exists():\n                continue\n            _directory(path)\n            for number in range(1,5):\n                result_file=path/(\'remote_sequence_v2_%d_result.local.json\'%number)\n                if not result_file.exists():\n                    continue\n                result=_read(result_file)\n                if (type(result) is not dict or result.get(\'sequence\')!=number or\n                        result.get(\'scope\')!=\'SYNTHETIC_ONLY\' or\n                        result.get(\'scientific_research_authorized\') is not False or\n                        result.get(\'market_member_reads\')!=0 or\n                        result.get(\'holdout_evaluation\')!=\'NOT_PERFORMED\'):\n                    raise ValueError(\'PRIVATE_RESULT_SCOPE\')\n                session=_id(result.get(\'session_id\'),r\'[0-9a-f]{32}\')\n                save_result(root,grant[\'grant_id\'],session+\'-\'+str(number),\n                            result.get(\'command_sha256\'),result)\n                count+=1\n    return count\n', 'runner_synthetic_cycles': '"""Two local artificial research cycles using the existing plan/review engine.\n\nNo network, AI SDK, market input, new calculator or scientific authority.\nA trusted controller supplies typed decisions only when requested. Fixed\nfixture measurements are shared across cycles, never recomputed on resume.\n"""\nimport json\nimport os\nimport re\n\nfrom runner_job_controller import _directory, _read, _once\nfrom runner_private_results import _digest\n\nSESSION=\'synthetic_cycle_session.local.json\'\nREVOKED=\'synthetic_cycle_revoked.local.json\'\n\n\ndef create_session(root,session_id,issued,seconds,queue_record,*,approved=False):\n    if approved is not True:\n        raise ValueError(\'CYCLE_APPROVAL\')\n    if (type(session_id) is not str or re.fullmatch(\'[0-9a-f]{32}\',session_id) is None or\n            type(issued) is not int or issued<1 or type(seconds) is not int or not 1<=seconds<=1800 or\n            type(queue_record) is not dict or queue_record.get(\'scope\')!=\'PROPOSAL_ONLY\' or\n            queue_record.get(\'research_access\')!=\'LOCKED\' or queue_record.get(\'holdout\')!=\'LOCKED\'):\n        raise ValueError(\'CYCLE_SESSION\')\n    root=_directory(root)\n    if os.path.lexists(root/SESSION) or os.path.lexists(root/REVOKED):\n        raise FileExistsError(\'CYCLE_ALREADY_BOUND\')\n    session=dict(schema=1,scope=\'LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY\',session_id=session_id,\n                 issued=issued,expires=issued+seconds,max_cycles=2,max_revisions=1,\n                 queue_record=queue_record,independent_review=\'UNVERIFIED\',\n                 research_access=\'LOCKED\',holdout=\'LOCKED\')\n    _once(root/SESSION,session)\n    return session\n\n\ndef revoke(root):\n    root=_directory(root)\n    value={\'session_sha256\':_digest(_read(root/SESSION))}\n    try:_once(root/REVOKED,value)\n    except FileExistsError:\n        if _read(root/REVOKED)!=value:raise ValueError(\'CYCLE_REVOKE_CHANGED\')\n\n\ndef tick(root,session,runtime,*,now,authorized,execution_lock,response=None,record_io=None):\n    """One bounded transition; return NEED_DECISION, SAVED, STOPPED or COMPLETE.\n\n    No-decision ticks do not invoke an AI. Decisions are bound to exact cycle,\n    stage and request hash. Saved responses are immutable; an old response is\n    never silently reinterpreted as the next stage. The host must hold valid\n    local scope and project access; scientific/remote scope is never inferred.\n    """\n    # Trusted host-only adapter; default v1 behavior remains identical.\n    # Resolve defaults at call time for existing regression harnesses.\n    if record_io is None:\n        directory,read,once,exists=_directory,_read,_once,os.path.lexists\n        mkdir=lambda path:path.mkdir(exist_ok=True)\n        fixture_exists=lambda path:path.exists()\n        encode_decision=json.dumps\n    else:\n        directory,read,once,exists=(record_io.directory,record_io.read,\n                                    record_io.once,record_io.exists)\n        mkdir,encode_decision=record_io.mkdir,record_io.encode_decision\n        fixture_exists=record_io.exists\n    with execution_lock:\n        root=directory(root)\n        if read(root/SESSION)!=session:\n            raise ValueError(\'CYCLE_SESSION_CHANGED\')\n        def live():\n            moment=now()\n            return (not exists(root/REVOKED) and type(moment) is int and\n                    session[\'issued\']<=moment<session[\'expires\'] and\n                    read(root/SESSION)==session and authorized(session) is True)\n        if not live():\n            # Expiry stops execution; it must not erase recorded progress.\n            terminal=root/\'synthetic_cycle_terminal.local.json\'\n            completed=None\n            if exists(terminal):\n                saved=read(terminal)\n                completed=saved.get(\'completed_cycles\')\n                if (type(completed) is not int or not 0<=completed<=2 or\n                        saved.get(\'scope\')!=session.get(\'scope\')):\n                    raise ValueError(\'CYCLE_TERMINAL_CHANGED\')\n            return dict(state=\'STOPPED\',reason=\'AUTHORITY_INACTIVE\',completed_cycles=completed,\n                        saved_results=\'PRESERVED\')\n        if (session.get(\'scope\')!=\'LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY\' or\n                session.get(\'max_cycles\')!=2 or session.get(\'max_revisions\')!=1 or\n                session.get(\'research_access\')!=\'LOCKED\' or session.get(\'holdout\')!=\'LOCKED\'):\n            raise ValueError(\'CYCLE_SCOPE\')\n        pr=session[\'queue_record\']\n        previous=None\n        seen_questions=set()\n\n        def finish(state,completed,reason):\n            result=dict(state=state,completed_cycles=completed,reason=reason,\n                        scope=session[\'scope\'],computation=\'SHARED_FIXED_FIXTURE_ONLY\',\n                        scientific_evaluation=\'NOT_PERFORMED\',independent_review=\'UNVERIFIED\',\n                        research_access=\'LOCKED\',holdout=\'LOCKED\')\n            path=root/\'synthetic_cycle_terminal.local.json\'\n            try:once(path,result)\n            except FileExistsError:\n                if read(path)!=result:raise ValueError(\'CYCLE_TERMINAL_CHANGED\')\n            return result\n\n        def decision(folder,cycle,stage,context,validate):\n            path=folder/(stage.lower()+\'.local.json\')\n            if exists(path):\n                saved=read(path)\n                if (set(saved)!={\'request_sha256\',\'value\'} or saved[\'request_sha256\']!=_digest(context) or\n                        validate(saved[\'value\'])!=saved[\'value\']):\n                    raise ValueError(\'CYCLE_SAVED_CHANGED\')\n                return saved[\'value\'],None\n            request=dict(cycle=cycle,stage=stage,context=context,request_sha256=_digest(context))\n            if response is None:return None,dict(state=\'NEED_DECISION\',request=request,completed_cycles=cycle-1)\n            if (type(response) is not dict or set(response)!={\'cycle\',\'stage\',\'request_sha256\',\'payload\'} or\n                    response[\'cycle\']!=cycle or response[\'stage\']!=stage or\n                    response[\'request_sha256\']!=request[\'request_sha256\']):\n                raise ValueError(\'CYCLE_RESPONSE_IDENTITY\')\n            value=validate(response[\'payload\'])\n            if not live():return None,dict(state=\'STOPPED\',completed_cycles=cycle-1)\n            once(path,dict(request_sha256=request[\'request_sha256\'],value=value))\n            return None,dict(state=\'SAVED\',cycle=cycle,stage=stage,completed_cycles=cycle-1)\n\n        for cycle in (1,2):\n            folder=root/(\'synthetic_cycle_%02d\'%cycle)\n            mkdir(folder);directory(folder)\n            def validate_plan(value):\n                obj=runtime[\'plan_validate\'](encode_decision(value),pr)\n                if obj[\'kind\'] not in (\'synthetic_method\',\'no_proposal\') or obj[\'data_scope\']!=\'NONE\':\n                    raise ValueError(\'CYCLE_SYNTHETIC_ONLY\')\n                if previous is not None and obj[\'kind\']!=\'no_proposal\':\n                    prior=previous[\'response\']\n                    if (obj[\'question\']!=prior[\'next_question\'] or obj[\'method\']!=prior[\'next_method\'] or\n                            obj[\'expected_evidence\']!=prior[\'next_expected_evidence\'] or\n                            obj[\'stop_condition\']!=prior[\'next_stop_condition\'] or\n                            obj[\'max_tests\']>prior[\'max_tests\'] or obj[\'budget_minutes\']>prior[\'budget_minutes\']):\n                        raise ValueError(\'CYCLE_NEXT_PLAN_CHANGED\')\n                return obj\n            plan,out=decision(folder,cycle,\'PLAN\',dict(record=pr,previous=previous),validate_plan)\n            if out is not None:return out\n            saved=runtime[\'plan_evaluate\'](plan)\n            if plan[\'kind\']==\'no_proposal\':return finish(\'STOPPED\',cycle-1,\'NO_PROPOSAL\')\n            if plan[\'question\'] in seen_questions:\n                return finish(\'STOPPED\',cycle-1,\'DUPLICATE_QUESTION\')\n            seen_questions.add(plan[\'question\'])\n            effective_plan=plan\n            cr=runtime[\'critique_record\'](pr,saved)\n            def critique(value):\n                return runtime[\'critique_evaluate\'](encode_decision(value[\'response\']),cr,saved)\n            def critique_response(payload):\n                return runtime[\'critique_evaluate\'](encode_decision(payload),cr,saved)\n            # Saved evaluated values are revalidated with their raw response.\n            def critique_value(value):\n                return critique(value) if type(value) is dict and \'response\' in value else critique_response(value)\n            crit,out=decision(folder,cycle,\'CRITIQUE\',dict(record=cr,proposal=plan),critique_value)\n            if out is not None:return out\n            final=crit\n            if crit[\'state\']!=\'READY_FOR_OWNER_CONSIDERATION\':\n                rv=runtime[\'revision_record\'](pr,saved,crit)\n                def revision_value(value):\n                    raw=value[\'response\'] if type(value) is dict and \'response\' in value else value\n                    return runtime[\'revision_evaluate\'](encode_decision(raw),rv,pr,saved,crit)\n                revised,out=decision(folder,cycle,\'REVISION\',dict(record=rv,proposal=plan,critique=crit),revision_value)\n                if out is not None:return out\n                if revised[\'state\']!=\'REASSESSMENT_REQUIRED\':\n                    return finish(\'STOPPED\',cycle-1,\'REVISION_STOP\')\n                rr=runtime[\'reassess_record\'](pr,saved,crit,rv,revised)\n                def reassess_value(value):\n                    raw=value[\'response\'] if type(value) is dict and \'response\' in value else value\n                    return runtime[\'reassess_evaluate\'](encode_decision(raw),rr,revised)\n                final,out=decision(folder,cycle,\'REASSESS\',dict(record=rr,revision=revised),reassess_value)\n                if out is not None:return out\n                if final[\'state\']!=\'READY_FOR_OWNER_CONSIDERATION\':\n                    return finish(\'STOPPED\',cycle-1,final[\'state\'])\n                effective_plan=revised[\'response\'][\'proposal\']\n            fixture=root/\'synthetic_cycle_fixture.local.json\'\n            claim=root/\'synthetic_cycle_fixture_claim.local.json\'\n            expected=runtime[\'pilot_expected\']()\n            if fixture_exists(fixture):\n                measurements=read(fixture)\n                if measurements!=expected or read(claim)!={\'protocol\':runtime[\'PLAN_PILOT_PROTOCOL\']}:\n                    raise ValueError(\'CYCLE_FIXTURE_CHANGED\')\n            else:\n                if response is not None:\n                    raise ValueError(\'CYCLE_RESPONSE_ALREADY_USED\')\n                if not live():return dict(state=\'STOPPED\',completed_cycles=cycle-1)\n                try:once(claim,{\'protocol\':runtime[\'PLAN_PILOT_PROTOCOL\']})\n                except FileExistsError:raise ValueError(\'CYCLE_COMPUTE_UNCERTAIN\')\n                measurements=runtime[\'pilot_compare\']()\n                if measurements!=expected:raise ValueError(\'CYCLE_FIXTURE_MISMATCH\')\n                once(fixture,measurements)\n                return dict(state=\'SAVED\',cycle=cycle,stage=\'FIXED_COMPUTATION\',completed_cycles=cycle-1)\n            record=dict(protocol=runtime[\'PLAN_PILOT_PROTOCOL\'],proposal_sha256=_digest(effective_plan))\n            receipt=runtime[\'pilot_receipt\'](record,measurements)\n            ar=runtime[\'pilot_analysis_record\'](pr,(record,),receipt)\n            def analysis_value(value):\n                raw=value[\'response\'] if type(value) is dict and \'response\' in value else value\n                return runtime[\'pilot_analysis_evaluate\'](encode_decision(raw),ar)\n            analysis,out=decision(folder,cycle,\'ANALYSIS\',dict(record=ar,receipt=receipt,review=final),analysis_value)\n            if out is not None:return out\n            if analysis[\'state\']==\'CYCLE_STOPPED\':\n                return finish(\'STOPPED\',cycle,\'EVALUATOR_STOP\')\n            previous=analysis\n        return finish(\'COMPLETE\',2,\'FINITE_CYCLE_BUDGET\')\n', 'runner_continuation_runtime': '"""Trusted Runner adapter for the existing finite continuation service.\n\nThis module never grants permission, opens a dialog, stores credentials,\nstarts a timer or creates a replacement state DB. The desktop host supplies\nits existing runtime, saved authentication and exclusive execution lock.\nThe reviewed sources are bundled into the existing signed six-file release.\n"""\nimport os\n\nfrom runner_job_controller import _directory, _read\nfrom runner_job_windows import GRANT, REVOKED, _record, tick\nfrom runner_private_results import save_continuation_results\n\nBASE = \'/repos/mibesamiti-png/Chappy-Trading-Lab\'\nMAIL_POST = BASE + \'/issues/47/comments\'\nMAIL_GET = MAIL_POST + \'?per_page=100&page=1\'\nQUEUE_GET = BASE + \'/contents/TASK_QUEUE.json?ref=main\'\nLEASE_GET = BASE + \'/contents/coordination/lease.json?ref=coordination%2Flease\'\n\n\ndef runner_tick(root, runtime, *, api, cancel, now, authorized, execution_lock):\n    """Restore one saved finite grant and execute at most one service tick.\n\n    authorized(grant) must check the host\'s current scoped consent and saved\n    authentication; True is required before each network operation. The host\'s\n    common execution_lock must exclude its other computation/update paths.\n    Neither callback may be supplied by a remote command. Exceptions propagate\n    to the host\'s existing latched error/stop handler, with no retry here.\n    """\n    with execution_lock:\n        root = _directory(root)\n        if (cancel.is_set() or not os.path.lexists(root / GRANT) or\n                os.path.lexists(root / REVOKED)):\n            return \'STOPPED\', None\n        grant = _read(root / GRANT)\n        if type(grant) is not dict:\n            raise ValueError(\'RUNTIME_GRANT\')\n        issued, expires = grant.get(\'issued\'), grant.get(\'expires\')\n        if type(issued) is not int or type(expires) is not int:\n            raise ValueError(\'RUNTIME_GRANT\')\n        expected = _record(grant.get(\'grant_id\'), issued, expires - issued,\n                           grant.get(\'windows\'), grant.get(\'previous_sha256\'))\n        if grant != expected:\n            raise ValueError(\'RUNTIME_GRANT\')\n\n        def live():\n            moment = now()\n            return (not cancel.is_set() and not os.path.lexists(root / REVOKED) and\n                    type(moment) is int and issued <= moment < expires and\n                    _read(root / GRANT) == grant and authorized(grant) is True)\n\n        if not live():\n            return \'STOPPED\', None\n        # Reject incompatible host wiring before any transport access.\n        if runtime[\'MAIL_GET\'] != MAIL_GET or runtime[\'MAIL_POST\'] != MAIL_POST:\n            raise ValueError(\'RUNTIME_MAILBOX\')\n\n        def transport(endpoint, method=\'GET\', body=None):\n            if not live():\n                raise ValueError(\'RUNTIME_STOP\')\n            if method == \'GET\' and endpoint in (MAIL_GET, QUEUE_GET, LEASE_GET) and body is None:\n                return api(endpoint, method, body)\n            if (method == \'POST\' and endpoint == MAIL_POST and type(body) is dict and\n                    set(body) == {\'body\'} and type(body[\'body\']) is str and\n                    body[\'body\'].startswith((\'CTL_REMOTE_SEQUENCE_READY_V2\\n\',\n                                              \'CTL_REMOTE_SEQUENCE_RESULT_V2\\n\'))):\n                return api(endpoint, method, body)\n            raise ValueError(\'RUNTIME_ENDPOINT\')\n\n        state,count = tick(root, grant, read=lambda: transport(MAIL_GET), api=transport,\n                    cancel=cancel, now=now, allowed=lambda _: live(),\n                    service=runtime[\'seq_service_tick\'],\n                    closed=runtime[\'seq_batch_closed\'],\n                    partition=runtime[\'seq_batch_partition\'],\n                    batch_path=runtime[\'seq_batch_path\'], mail_get=MAIL_GET)\n        if live():\n            save_continuation_results(root,grant,runtime)\n        return state,count\n', 'runner_local_cycle_adapter': '"""Transport-neutral D5 host adapter; no grant creation, transport or AI SDK.\n\nOnly trusted desktop host code may bind root/runtime/clock/cancel/authority/lock.\nThe eventual IPC layer must authenticate its peer and validate data/AI permissions\nbefore exposing any context. This candidate does not implement that IPC layer.\n"""\nimport os\n\nfrom runner_job_controller import _directory, _read\nimport runner_synthetic_cycles as cycles\n\n\ndef controller_tick(root, runtime, *, now, authorized, execution_lock, cancel,\n                    response=None):\n    """Restore the existing session; delegate one bounded transition.\n\n    An absent session never creates a grant. The kernel owns the supplied\n    common execution lock and validates the exact saved session again inside\n    that lock. Exceptions must latch the desktop\'s existing stop handler.\n    No callback or path is supplied by a controller message.\n    """\n    root = _directory(root)\n    path = root / cycles.SESSION\n    if not os.path.lexists(path):\n        return dict(state=\'STOPPED\', reason=\'SESSION_NOT_AUTHORIZED\',\n                    completed_cycles=None)\n    session = _read(path)\n\n    def allowed(value):\n        return not cancel.is_set() and authorized(value) is True\n\n    out = cycles.tick(root, session, runtime, now=now, authorized=allowed,\n                      execution_lock=execution_lock, response=response)\n    if out[\'state\'] == \'NEED_DECISION\':\n        # Do not expose a pending context after authority was lost during tick.\n        moment = now()\n        if (cancel.is_set() or os.path.lexists(root / cycles.REVOKED) or\n                type(moment) is not int or\n                not session[\'issued\'] <= moment < session[\'expires\'] or\n                _read(path) != session or not allowed(session)):\n            return dict(state=\'STOPPED\', reason=\'AUTHORITY_INACTIVE\',\n                        completed_cycles=out[\'completed_cycles\'],\n                        saved_results=\'PRESERVED\')\n    return out\n', 'runner_hlt_wire': '"""Lab-side HLT v1 candidate codec, aligned with Hub contract 017185de.\n\nNo listener, key provisioning, grant creation, journal, dispatch or AI access.\nThe trusted host must enforce replay/sequence, permission and persistence before\ndispatch and independently check permission before sending any result context.\n"""\nimport hashlib\nimport hmac\nimport json\nimport re\n\nLIMIT = 65536\nOPS = frozenset((\'status\', \'tick\', \'receipt\', \'stop\'))\nSTAGES = frozenset((\'PLAN\', \'CRITIQUE\', \'REVISION\', \'REASSESS\', \'ANALYSIS\'))\nFIELDS = frozenset((\'v\', \'kind\', \'pairing_id\', \'session_id\', \'request_id\',\n                    \'issued\', \'op\', \'seq\', \'body\', \'mac\'))\n\n\ndef canonical(value):\n    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,\n                      separators=(\',\', \':\')).encode(\'utf-8\')\n\n\ndef digest(value):\n    return hashlib.sha256(canonical(value)).hexdigest()\n\n\ndef _hex(value, length):\n    return type(value) is str and re.fullmatch(\'[0-9a-f]{%d}\' % length, value) is not None\n\n\ndef _positive(value):\n    return type(value) is int and value > 0\n\n\ndef _object(pairs):\n    obj = {}\n    for key, value in pairs:\n        if key in obj:\n            raise ValueError(\'HLT_DUPLICATE_KEY\')\n        obj[key] = value\n    return obj\n\n\ndef _invalid_constant(_):\n    raise ValueError(\'HLT_NONFINITE\')\n\n\ndef decode(raw):\n    if type(raw) is not bytes or not 0 < len(raw) <= LIMIT:\n        raise ValueError(\'HLT_SIZE\')\n    obj = json.loads(raw.decode(\'utf-8\'), object_pairs_hook=_object,\n                     parse_constant=_invalid_constant)\n    if type(obj) is not dict:\n        raise ValueError(\'HLT_OBJECT\')\n    # Reject finite-looking numeric spellings that overflow to infinity.\n    if len(canonical(obj)) > LIMIT:\n        raise ValueError(\'HLT_SIZE\')\n    return obj\n\n\ndef _mac(key, obj):\n    if type(key) is not bytes or len(key) != 32:\n        raise ValueError(\'HLT_KEY\')\n    return hmac.new(key, canonical(obj), hashlib.sha256).hexdigest()\n\n\ndef _body(op, seq, body):\n    if type(body) is not dict:\n        raise ValueError(\'HLT_BODY\')\n    if op == \'tick\':\n        if not _positive(seq) or seq > 40 or set(body) != {\'response\'}:\n            raise ValueError(\'HLT_TICK\')\n        value = body[\'response\']\n        if value is not None and (type(value) is not dict or\n                set(value) != {\'cycle\', \'stage\', \'request_sha256\', \'payload\'} or\n                type(value[\'cycle\']) is not int or value[\'cycle\'] not in (1, 2) or\n                type(value[\'stage\']) is not str or value[\'stage\'] not in STAGES or\n                not _hex(value[\'request_sha256\'], 64) or type(value[\'payload\']) is not dict):\n            raise ValueError(\'HLT_DECISION\')\n    elif seq is not None:\n        raise ValueError(\'HLT_READ_SEQ\')\n    elif op == \'receipt\':\n        if (set(body) != {\'seq\', \'request_sha256\'} or\n                not _positive(body[\'seq\']) or body[\'seq\'] > 40 or\n                not _hex(body[\'request_sha256\'], 64)):\n            raise ValueError(\'HLT_RECEIPT\')\n    elif body:\n        raise ValueError(\'HLT_BODY\')\n\n\ndef verify_request(raw, *, key, pairing_id, session_id, now):\n    """Return the verified unsigned request. Does not establish execution consent."""\n    obj = decode(raw)\n    if set(obj) != FIELDS or not _hex(obj.get(\'mac\'), 64):\n        raise ValueError(\'HLT_ENVELOPE\')\n    unsigned = dict(obj)\n    mac = unsigned.pop(\'mac\')\n    if not hmac.compare_digest(mac, _mac(key, unsigned)):\n        raise ValueError(\'HLT_AUTH\')\n    if (type(unsigned[\'v\']) is not int or unsigned[\'v\'] != 1 or\n            unsigned[\'kind\'] != \'request\' or\n            not _hex(pairing_id, 32) or not _hex(session_id, 32) or\n            unsigned[\'pairing_id\'] != pairing_id or unsigned[\'session_id\'] != session_id or\n            not _hex(unsigned[\'request_id\'], 32) or\n            type(now) is not int or not _positive(unsigned[\'issued\']) or unsigned[\'issued\'] > 2**63-1 or\n            abs(now - unsigned[\'issued\']) > 60 or\n            type(unsigned[\'op\']) is not str or unsigned[\'op\'] not in OPS):\n        raise ValueError(\'HLT_BINDING\')\n    _body(unsigned[\'op\'], unsigned[\'seq\'], unsigned[\'body\'])\n    return unsigned\n\n\ndef sign_response(request, body, *, key):\n    """Trusted host only: bind an already authorized response to verified request."""\n    if type(body) is not dict:\n        raise ValueError(\'HLT_BODY\')\n    obj = dict(v=1, kind=\'response\', pairing_id=request[\'pairing_id\'],\n               session_id=request[\'session_id\'], request_id=request[\'request_id\'],\n               request_sha256=digest(request), op=request[\'op\'], seq=request[\'seq\'],\n               body=body)\n    obj[\'mac\'] = _mac(key, obj)\n    raw = canonical(obj)\n    if len(raw) > LIMIT:\n        raise ValueError(\'HLT_SIZE\')\n    return raw\n', 'runner_hlt_journal': '"""HLT v1 local engineering journal; not the scientific shared DB or a grant.\n\nTrusted host supplies an already verified request and current consent.\nExplicit provisioning only; ordinary opens never recreate a missing journal.\nNo transport, kernel execution, key material or external data access here.\n"""\nimport os\nimport re\nimport sqlite3\nimport stat\nfrom contextlib import contextmanager\n\nfrom runner_job_controller import _directory\nfrom runner_hlt_wire import canonical, decode, digest, LIMIT\n\nNAME = \'hlt_mutations.local.sqlite3\'\n\n\ndef _hex(value, length):\n    return type(value) is str and re.fullmatch(\'[0-9a-f]{%d}\' % length, value) is not None\n\n\ndef _count(value):\n    return type(value) is int and 1 <= value <= 40\n\n\ndef _path(root):\n    return _directory(root) / NAME\n\n\ndef provision(root, pairing_id, session_id, max_ticks):\n    """Trusted initial setup only, separately authorized; never overwrite."""\n    if not _hex(pairing_id, 32) or not _hex(session_id, 32) or not _count(max_ticks):\n        raise ValueError(\'HLT_JOURNAL_BINDING\')\n    path = _path(root)\n    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)\n    os.close(fd)\n    with _connection(root, write=True) as db:\n        db.execute(\'CREATE TABLE identity (pairing TEXT, session TEXT, ceiling INTEGER, last_clock INTEGER)\')\n        db.execute(\'INSERT INTO identity VALUES (?,?,?,0)\', (pairing_id, session_id, max_ticks))\n        db.execute(\'CREATE TABLE mutation (seq INTEGER PRIMARY KEY, request_id TEXT UNIQUE NOT NULL, \'\n                   \'request_sha TEXT NOT NULL, receipt BLOB, receipt_sha TEXT)\')\n        db.execute(\'CREATE TABLE seen_request (request_id TEXT PRIMARY KEY, issued INTEGER NOT NULL)\')\n        db.execute(\'CREATE TABLE replay_clock (last_clock INTEGER NOT NULL)\')\n        db.execute(\'INSERT INTO replay_clock VALUES (0)\')\n\n\n@contextmanager\ndef _connection(root, *, write=False):\n    with _connection_path(_path(root),write=write) as db:\n        yield db\n\n\n@contextmanager\ndef _connection_path(path, *, write=False):\n    info = path.lstat()\n    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or getattr(info, \'st_file_attributes\', 0) & 0x400:\n        raise ValueError(\'HLT_JOURNAL_FILE\')\n    db = sqlite3.connect(path.as_uri() + (\'?mode=rw\' if write else \'?mode=ro\'), uri=True,\n                         timeout=2, isolation_level=None)\n    try:\n        if write:\n            db.execute(\'PRAGMA synchronous=FULL\')\n            db.execute(\'BEGIN IMMEDIATE\')\n        else:\n            db.execute(\'BEGIN\')\n        yield db\n        db.commit()\n    except BaseException:\n        db.rollback()\n        raise\n    finally:\n        db.close()\n\n\ndef _inspect(db, pairing_id, session_id):\n    rows = db.execute(\'SELECT pairing,session,ceiling,last_clock FROM identity\').fetchall()\n    if len(rows) != 1 or rows[0][:2] != (pairing_id, session_id):\n        raise ValueError(\'HLT_JOURNAL_BINDING\')\n    ceiling, clock = rows[0][2:]\n    if not _count(ceiling) or type(clock) is not int or clock < 0:\n        raise ValueError(\'HLT_JOURNAL_CHANGED\')\n    ledger = db.execute(\'SELECT seq,request_id,request_sha,receipt,receipt_sha \'\n                        \'FROM mutation ORDER BY seq\').fetchall()\n    if len(ledger) > ceiling:\n        raise ValueError(\'HLT_JOURNAL_CHANGED\')\n    for i, (seq, rid, sha, raw, saved_sha) in enumerate(ledger, 1):\n        if seq != i or not _hex(rid, 32) or not _hex(sha, 64):\n            raise ValueError(\'HLT_JOURNAL_CHANGED\')\n        if raw is None:\n            if saved_sha is not None or i != len(ledger):\n                raise ValueError(\'HLT_JOURNAL_CHANGED\')\n        elif type(raw) is not bytes or digest(decode(raw)) != saved_sha:\n            raise ValueError(\'HLT_JOURNAL_CHANGED\')\n    return ceiling, clock, ledger\n\n\ndef claim(root, request, *, now, authorized):\n    """Commit one mutation claim before invoking the existing kernel.\n\n    No duplicate may dispatch. Pending claims require review, not replay.\n    Callers must also recheck consent immediately before dispatch and reply.\n    """\n    if request[\'op\'] != \'tick\' or not _count(request[\'seq\']) or not _hex(request[\'request_id\'], 32):\n        raise ValueError(\'HLT_JOURNAL_REQUEST\')\n    if type(now) is not int or now < 1 or authorized() is not True:\n        raise ValueError(\'HLT_JOURNAL_AUTHORITY\')\n    sha = digest(request)\n    with _connection(root, write=True) as db:\n        ceiling, clock, ledger = _inspect(db, request[\'pairing_id\'], request[\'session_id\'])\n        if now < clock:\n            raise ValueError(\'HLT_CLOCK_ROLLBACK\')\n        if ledger and ledger[-1][3] is None:\n            raise ValueError(\'HLT_NEEDS_REVIEW\')\n        seq = request[\'seq\']\n        if seq <= len(ledger):\n            if ledger[seq-1][2] == sha:\n                raise ValueError(\'HLT_RECEIPT_ONLY\')\n            raise ValueError(\'HLT_SEQUENCE_CONFLICT\')\n        if seq != len(ledger)+1 or seq > ceiling:\n            raise ValueError(\'HLT_SEQUENCE_LIMIT\')\n        if any(row[1] == request[\'request_id\'] for row in ledger):\n            raise ValueError(\'HLT_REQUEST_REPLAY\')\n        if authorized() is not True:\n            raise ValueError(\'HLT_JOURNAL_AUTHORITY\')\n        db.execute(\'INSERT INTO mutation(seq,request_id,request_sha) VALUES (?,?,?)\',\n                   (seq, request[\'request_id\'], sha))\n        db.execute(\'UPDATE identity SET last_clock=?\', (now,))\n    return sha\n\n\ndef save_receipt(root, request, result):\n    """Persist exact kernel result after a claimed transition; never overwrite.\n\n    Host must check full signed response size before saving. If saving fails,\n    the pending claim remains and may not be executed again.\n    """\n    if type(result) is not dict:\n        raise ValueError(\'HLT_RECEIPT_BODY\')\n    raw = canonical(result)\n    if len(raw) > LIMIT:\n        raise ValueError(\'HLT_RECEIPT_SIZE\')\n    sha = digest(request)\n    with _connection(root, write=True) as db:\n        _, _, ledger = _inspect(db, request[\'pairing_id\'], request[\'session_id\'])\n        seq = request[\'seq\']\n        if not _count(seq) or seq != len(ledger) or ledger[-1][2] != sha:\n            raise ValueError(\'HLT_RECEIPT_BINDING\')\n        if ledger[-1][3] is not None:\n            raise ValueError(\'HLT_RECEIPT_ALREADY_SAVED\')\n        db.execute(\'UPDATE mutation SET receipt=?,receipt_sha=? WHERE seq=?\',\n                   (raw, digest(result), seq))\n\n\ndef status(root, pairing_id, session_id):\n    """Read-only engineering counters; no context, no kernel invocation."""\n    with _connection(root) as db:\n        ceiling, _, ledger = _inspect(db, pairing_id, session_id)\n        pending = bool(ledger and ledger[-1][3] is None)\n        saved = ledger[:-1] if pending else ledger\n        return dict(max_ticks=ceiling, next_seq=len(ledger)+(0 if pending else 1),\n                    pending_claim=pending,\n                    last_receipt=None if not saved else\n                    dict(seq=saved[-1][0], request_sha256=saved[-1][2]))\n\n\ndef local_evidence_counts(root, pairing_id, session_id, terminal_digest=None):\n    """One bounded read-only journal observation, no receipt bodies returned."""\n    path=_path(root)\n    def clean():\n        return not any(os.path.lexists(str(path)+suffix) for suffix in ("-wal","-shm","-journal"))\n    if not clean():\n        raise ValueError("HLT_EVIDENCE_JOURNAL_BUSY")\n    with _connection(root) as db:\n        ceiling,_,ledger=_inspect(db,pairing_id,session_id)\n        pending=bool(ledger and ledger[-1][3] is None)\n        result=dict(max_ticks=ceiling,mutations=len(ledger),\n                    committed=len(ledger)-int(pending),pending=pending,\n                    terminal_match=bool(ledger and not pending and terminal_digest is not None\n                        and ledger[-1][4]==terminal_digest))\n        if not clean():\n            raise ValueError("HLT_EVIDENCE_JOURNAL_BUSY")\n        return result\n\n\ndef local_terminal_matches(root, pairing_id, session_id, terminal_digest):\n    """Local display verification only; no receipt disclosure or mutation."""\n    path=_path(root)\n    def no_sidecars():\n        return not any(os.path.lexists(str(path)+suffix) for suffix in ("-wal","-shm","-journal"))\n    if not _hex(terminal_digest,64) or not no_sidecars():\n        return False\n    with _connection(root) as db:\n        _,_,ledger=_inspect(db,pairing_id,session_id)\n        return bool(ledger and ledger[-1][3] is not None\n                    and ledger[-1][4]==terminal_digest and no_sidecars())\n\n\ndef receipt(root, pairing_id, session_id, seq, request_sha256, *, can_read):\n    """Read-only; exact binding, no result disclosure without current consent."""\n    if not _count(seq) or not _hex(request_sha256, 64):\n        raise ValueError(\'HLT_RECEIPT_BINDING\')\n    with _connection(root) as db:\n        _, _, ledger = _inspect(db, pairing_id, session_id)\n        if seq > len(ledger):\n            return dict(state=\'NOT_FOUND\', seq=seq, request_sha256=request_sha256)\n        row = ledger[seq-1]\n        if row[2] != request_sha256:\n            raise ValueError(\'HLT_SEQUENCE_CONFLICT\')\n        if row[3] is None:\n            return dict(state=\'NEEDS_REVIEW\', seq=seq, request_sha256=request_sha256)\n        out = dict(state=\'METADATA_ONLY\', seq=seq, request_sha256=request_sha256)\n        if can_read() is True:\n            out[\'state\'] = \'FOUND\'\n            out[\'result\'] = decode(row[3])\n        return out\n\n\ndef accept_fresh(root, request, *, now):\n    """Durably reserve an authenticated request ID, before any operation.\n\n    Only a trusted host may call after wire verification. Read-only RPCs do\n    not change research or mutation counters; this security metadata is\n    persisted independently. Retain IDs for the entire paired session.\n    Missing/corrupt journal fails closed, never silently creates a new one.\n    Clock rollback blocks normal requests; authenticated stop remains safe\n    to attempt because it only reduces authority.\n    """\n    rid = request[\'request_id\']\n    issued = request[\'issued\']\n    if (not _hex(rid, 32) or type(now) is not int or now < 1 or\n            type(issued) is not int or not 1 <= issued <= 2**63-1 or\n            abs(now-issued) > 60):\n        return False\n    return _reserve_fresh(root,request,now=now,connection=_connection,inspect=_inspect)\n\n\ndef _reserve_fresh(root,request,*,now,connection,inspect):\n    # Trusted callers validate the signed envelope before reserving an ID.\n    # Keep validation here too so both versions use exactly the same rules.\n    rid,issued=request[\'request_id\'],request[\'issued\']\n    if (not _hex(rid,32) or type(now) is not int or now<1 or\n            type(issued) is not int or not 1<=issued<=2**63-1 or abs(now-issued)>60):\n        return False\n    with connection(root, write=True) as db:\n        inspect(db, request[\'pairing_id\'], request[\'session_id\'])\n        rows = db.execute(\'SELECT last_clock FROM replay_clock\').fetchall()\n        if len(rows) != 1 or type(rows[0][0]) is not int or rows[0][0] < 0:\n            raise ValueError(\'HLT_REPLAY_CLOCK\')\n        clock = rows[0][0]\n        if now < clock and request[\'op\'] != \'stop\':\n            return False\n        if db.execute(\'SELECT 1 FROM seen_request WHERE request_id=?\', (rid,)).fetchone():\n            return False\n        db.execute(\'INSERT INTO seen_request VALUES (?,?)\', (rid, issued))\n        db.execute(\'UPDATE replay_clock SET last_clock=?\', (max(clock, now),))\n    return True\n', 'runner_hlt_rpc': '"""HLT v1 trusted dispatcher candidate; no HTTP listener or pairing creation.\n\nAll callbacks and local paths come from the trusted host, not wire messages.\nHost must provide durable freshness/replay guard and independent read/execute\nconsent, cancellation, and existing D5 adapter binding. Never acquire the\nkernel execution lock here; the kernel owns it.\n"""\nfrom runner_hlt_wire import verify_request, sign_response, digest\nimport runner_hlt_journal as journal\n\nSCOPE = \'LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY\'\n\n\ndef dispatch(raw, *, root, key, pairing_id, session_id, now, accept_fresh,\n             authorized, can_read, snapshot, transition, cancel, revoke,\n             mutation_lock, app_version, after_receipt=None):\n    req = verify_request(raw, key=key, pairing_id=pairing_id,\n                         session_id=session_id, now=now())\n    if accept_fresh(req) is not True:\n        raise ValueError(\'HLT_REPLAY\')\n    op = req[\'op\']\n\n    def signed(body):\n        return sign_response(req, body, key=key)\n\n    def live():\n        return not cancel.is_set() and authorized() is True\n\n    def readable():\n        return live() and can_read() is True\n\n    if op == \'stop\':\n        # Never wait for the calculation lock before latching cancellation.\n        cancel.set()\n        try:\n            done = revoke() is True\n            return signed(dict(state=\'STOPPED\' if done else \'STOP_PENDING\',\n                               reason=\'REVOKED\' if done else \'REVOCATION_PENDING\'))\n        except Exception:\n            return signed(dict(state=\'NEEDS_REVIEW\', reason=\'REVOCATION_UNCERTAIN\'))\n\n    if op == \'status\':\n        # Host snapshot must be read-only and contain no private data.\n        current = snapshot()\n        counters = journal.status(root, pairing_id, session_id)\n        pending = counters[\'pending_claim\']\n        active = live()\n        state = \'NEEDS_REVIEW\' if pending else current[\'state\']\n        reason = \'PENDING_CLAIM\' if pending else current[\'reason\']\n        if not active and not pending:\n            state, reason = \'STOPPED\', \'AUTHORITY_INACTIVE\'\n        return signed(dict(state=state, app=\'Chappy-Trading-Lab\', app_version=app_version,\n                           capabilities=[\'status\',\'tick\',\'receipt\',\'stop\'], scope=SCOPE,\n                           authorized=active, expires=current[\'expires\'],\n                           max_ticks=counters[\'max_ticks\'], next_seq=counters[\'next_seq\'],\n                           completed_cycles=current[\'completed_cycles\'],\n                           last_receipt=counters[\'last_receipt\'], reason=reason,\n                           research_access=\'LOCKED\', holdout=\'LOCKED\'))\n\n    if op == \'receipt\':\n        seq, sha = req[\'body\'][\'seq\'], req[\'body\'][\'request_sha256\']\n        try:\n            body = journal.receipt(root, pairing_id, session_id, seq, sha,\n                                   can_read=readable)\n        except Exception:\n            body = dict(state=\'NEEDS_REVIEW\', seq=seq, request_sha256=sha,\n                        reason=\'RECEIPT_UNCERTAIN\')\n        if body[\'state\'] == \'FOUND\' and not readable():\n            body = dict(state=\'METADATA_ONLY\', seq=seq, request_sha256=sha)\n        return signed(body)\n\n    def blocked(state, reason, count=None):\n        return signed(dict(state=state, reason=reason, completed_cycles=count))\n\n    if not mutation_lock.acquire(blocking=False):\n        return blocked(\'BLOCKED\', \'MUTATION_BUSY\')\n    try:\n        if not readable():\n            return blocked(\'STOPPED\', \'AUTHORITY_INACTIVE\')\n        try:\n            journal.claim(root, req, now=now(), authorized=readable)\n        except Exception:\n            return blocked(\'NEEDS_REVIEW\', \'CLAIM_REFUSED\')\n        try:\n            if not readable():\n                return blocked(\'NEEDS_REVIEW\', \'AUTHORITY_LOST_AFTER_CLAIM\')\n            result = transition(req[\'body\'][\'response\'])\n            if type(result) is not dict:\n                raise ValueError(\'HLT_RESULT\')\n            if result.get(\'state\') == \'STOPPED\' and \'reason\' not in result:\n                result = dict(result, reason=\'STOP_REASON_UNAVAILABLE\')\n            if not readable():\n                result = dict(state=\'STOPPED\', reason=\'AUTHORITY_INACTIVE\',\n                              completed_cycles=result.get(\'completed_cycles\'),\n                              saved_results=\'PRESERVED\')\n            # Both the direct response and later receipt wrapper must fit\n            # before persistence. No truncation of signed results.\n            signed(result)\n            receipt_req = dict(req, op=\'receipt\', seq=None)\n            sign_response(receipt_req, dict(state=\'FOUND\', seq=req[\'seq\'],\n                          request_sha256=digest(req), result=result), key=key)\n            journal.save_receipt(root, req, result)\n            if after_receipt is not None:\n                after_receipt(result)\n            if not readable():\n                return blocked(\'STOPPED\', \'AUTHORITY_INACTIVE\',\n                               result.get(\'completed_cycles\'))\n            return signed(result)\n        except Exception:\n            return blocked(\'NEEDS_REVIEW\', \'TRANSITION_UNCERTAIN\')\n    finally:\n        mutation_lock.release()\n', 'runner_hlt_http': '"""Fixed loopback HTTP boundary for HLT v1. No automatic startup or pairing.\n\nTrusted host supplies an authenticated dispatcher with durable replay checks.\nThe caller owns server lifecycle, permission, stop and update coordination.\nNo endpoint discovery, credentials in logs, public bind or arbitrary routing.\n"""\nfrom http.server import BaseHTTPRequestHandler, ThreadingHTTPServer\nimport os\nimport re\nimport socket\nimport threading\n\nfrom runner_hlt_wire import LIMIT\n\n\nclass _Handler(BaseHTTPRequestHandler):\n    protocol_version = \'HTTP/1.0\'\n\n    def setup(self):\n        self.request.settimeout(10)\n        super().setup()\n\n    def log_message(self, *_args):\n        pass\n\n    def _reply(self, code, body, content_type):\n        self.close_connection = True\n        self.send_response_only(code)\n        self.send_header(\'Content-Type\', content_type)\n        self.send_header(\'Content-Length\', str(len(body)))\n        self.send_header(\'Connection\', \'close\')\n        self.end_headers()\n        self.wfile.write(body)\n\n    def send_error(self, code, message=None, explain=None):\n        # BaseHTTPRequestHandler otherwise reflects portions of request text.\n        self._reply(code, b\'REFUSED\', \'text/plain\')\n\n    def do_POST(self):\n        self.close_connection = True\n        expected_host = \'127.0.0.1:%d\' % self.server.server_port\n        headers = self.headers\n        lengths = headers.get_all(\'Content-Length\', [])\n        if (self.requestline.split()[1:2] != [\'/hlt/v1/rpc\'] or\n                self.path != \'/hlt/v1/rpc\' or\n                headers.get_all(\'Host\', []) != [expected_host] or\n                headers.get_all(\'Content-Type\', []) != [\'application/json\'] or\n                any(headers.get_all(name, []) for name in\n                    (\'Origin\', \'Transfer-Encoding\', \'Expect\', \'Content-Encoding\')) or\n                len(lengths) != 1 or re.fullmatch(\'[0-9]{1,6}\', lengths[0]) is None or\n                not 0 < int(lengths[0]) <= LIMIT):\n            self.send_error(400)\n            return\n        try:\n            raw = self.rfile.read(int(lengths[0]))\n            if len(raw) != int(lengths[0]):\n                raise ValueError(\'HLT_HTTP_LENGTH\')\n            response = self.server.dispatch(raw)\n            if type(response) is not bytes or not 0 < len(response) <= LIMIT:\n                raise ValueError(\'HLT_HTTP_RESPONSE\')\n        except (ValueError, OSError, RecursionError):\n            self.send_error(400)\n            return\n        except Exception:\n            self.send_error(500)\n            return\n        self._reply(200, response, \'application/json\')\n\n\nclass LoopbackServer(ThreadingHTTPServer):\n    """Fixed IPv4 localhost. Bounded workers leave room for independent stop.\n\n    Caller must stop accepting connections and drain workers before updating.\n    The listener itself never calls serve_forever or creates a session.\n    """\n    address_family = socket.AF_INET\n    # POSIX TIME_WAIT can outlive a fully drained previous process. Permit\n    # rebinding the same localhost address, not simultaneous listening.\n    # Windows SO_REUSEADDR has different semantics; leave it disabled there.\n    allow_reuse_address = os.name == \'posix\'\n    allow_reuse_port = False\n    daemon_threads = False\n    block_on_close = True\n    request_queue_size = 8\n\n    def __init__(self, port, dispatch):\n        if type(port) is not int or not 1 <= port <= 65535 or not callable(dispatch):\n            raise ValueError(\'HLT_LISTENER_CONFIG\')\n        self.dispatch = dispatch\n        self._slots = threading.BoundedSemaphore(4)\n        super().__init__((\'127.0.0.1\', port), _Handler)\n\n    def process_request(self, request, address):\n        if not self._slots.acquire(blocking=False):\n            self.shutdown_request(request)\n            return\n        try:\n            super().process_request(request, address)\n        except BaseException:\n            self._slots.release()\n            raise\n\n    def process_request_thread(self, request, address):\n        try:\n            super().process_request_thread(request, address)\n        finally:\n            self._slots.release()\n\n    def handle_error(self, request, client_address):\n        # Do not print request content, local paths or exception tracebacks.\n        pass\n', 'runner_hlt_host': '"""Trusted local HLT host binding candidate, synthetic scope only.\n\nNo pairing provisioning, GUI startup, new grant, external AI or science access.\nDesktop owns lifecycle and supplies approved pairing, callbacks and common lock.\n"""\nimport os\nimport threading\n\nfrom runner_job_controller import _directory, _read\nimport runner_synthetic_cycles as cycles\nfrom runner_local_cycle_adapter import controller_tick\nimport runner_hlt_journal as journal\nfrom runner_hlt_rpc import dispatch, SCOPE\nfrom runner_hlt_wire import digest\nfrom runner_hlt_http import LoopbackServer\n\n\nclass LocalCycleHost:\n    def __init__(self, root, runtime, *, key, pairing_id, session_id, now,\n                 pairing_valid, execution_allowed, context_allowed,\n                 execution_lock, cancel, app_version):\n        self.root = _directory(root)\n        self.runtime = runtime\n        self.key = key\n        self.pairing_id = pairing_id\n        self.session_id = session_id\n        self.now = now\n        self.pairing_valid = pairing_valid\n        self.execution_allowed = execution_allowed\n        self.context_allowed = context_allowed\n        self.execution_lock = execution_lock\n        self.cancel = cancel\n        self.app_version = app_version\n        self.mutation_lock = threading.Lock()\n        self.lab_storage = None\n        self.lab_storage_state = \'NOT_BOUND\'\n        if type(key) is not bytes or len(key) != 32 or pairing_valid() is not True:\n            raise ValueError(\'HLT_PAIRING\')\n        self.session = _read(self.root / cycles.SESSION)\n        if (self.session.get(\'session_id\') != session_id or\n                self.session.get(\'scope\') != SCOPE or\n                self.session.get(\'research_access\') != \'LOCKED\' or\n                self.session.get(\'holdout\') != \'LOCKED\'):\n            raise ValueError(\'HLT_SESSION_BINDING\')\n        journal.status(self.root, pairing_id, session_id)\n\n    def _same_session(self):\n        return _read(self.root / cycles.SESSION) == self.session\n\n    def _authorized(self):\n        now = self.now()\n        return (self.pairing_valid() is True and self._same_session() and\n                not self.cancel.is_set() and\n                not os.path.lexists(self.root / cycles.REVOKED) and\n                type(now) is int and self.session[\'issued\'] <= now < self.session[\'expires\'] and\n                self.execution_allowed(self.session) is True)\n\n    def _readable(self):\n        return self._authorized() and self.context_allowed(self.session) is True\n\n    def _snapshot(self):\n        # Only fixed saved metadata; no kernel tick or private result traversal.\n        if not self._same_session():\n            raise ValueError(\'HLT_SESSION_CHANGED\')\n        terminal = self.root / \'synthetic_cycle_terminal.local.json\'\n        state, reason, completed = \'WAITING\', None, None\n        if os.path.lexists(terminal):\n            saved = _read(terminal)\n            completed = saved.get(\'completed_cycles\')\n            if (type(completed) is not int or not 0 <= completed <= 2 or\n                    saved.get(\'scope\') != SCOPE or\n                    saved.get(\'state\') not in (\'COMPLETE\', \'STOPPED\')):\n                raise ValueError(\'HLT_TERMINAL_CHANGED\')\n            state, reason = saved[\'state\'], saved[\'reason\']\n        return dict(state=state, reason=reason, completed_cycles=completed,\n                    expires=self.session[\'expires\'])\n\n    def _transition(self, response):\n        return controller_tick(self.root, self.runtime, now=self.now,\n            authorized=lambda s: s == self.session and self._readable(),\n            execution_lock=self.execution_lock, cancel=self.cancel, response=response)\n\n    def _persist_lab_terminal_locked(self, store_path, *, storage_allowed, expected_binding=None):\n        import runner_research_store as store\n        def allowed():\n            return storage_allowed() is True and self._readable()\n        with self.execution_lock:\n            if not allowed():\n                raise ValueError(\'LAB_TERMINAL_AUTHORITY_OR_BUSY\')\n            counters=journal.status(self.root,self.pairing_id,self.session_id)\n            last=counters[\'last_receipt\']\n            if counters[\'pending_claim\'] or last is None:\n                raise ValueError(\'LAB_TERMINAL_RECEIPT\')\n            found=journal.receipt(self.root,self.pairing_id,self.session_id,\n                last[\'seq\'],last[\'request_sha256\'],can_read=allowed)\n            terminal=_read(self.root/\'synthetic_cycle_terminal.local.json\')\n            if found[\'state\']!=\'FOUND\' or digest(found[\'result\'])!=digest(terminal):\n                raise ValueError(\'LAB_TERMINAL_RECEIPT\')\n            return store.save_terminal(store_path,self.session_id,terminal,\n                authorized=allowed,expected_binding=expected_binding)\n\n    def persist_lab_terminal(self, store_path, *, storage_allowed):\n        if storage_allowed() is not True or not self._readable() or not self.mutation_lock.acquire(blocking=False):\n            raise ValueError(\'LAB_TERMINAL_AUTHORITY_OR_BUSY\')\n        try:\n            return self._persist_lab_terminal_locked(store_path,storage_allowed=storage_allowed)\n        finally:\n            self.mutation_lock.release()\n\n    def bind_lab_storage(self, path, *, storage_allowed, expected_binding):\n        # Trusted desktop only; no path, callback or permission on the wire.\n        self.lab_storage=(path,storage_allowed,expected_binding)\n        self.lab_storage_state=\'PENDING\'\n\n    def inspect_saved_lab_terminal(self):\n        """Local display only, even after expiry/revoke. No live authority grant."""\n        if self.lab_storage is None:\n            return "NOT_BOUND"\n        self.lab_storage_state="UNKNOWN"\n        try:\n            import runner_research_store as store\n            path,_,binding=self.lab_storage\n            if self.pairing_valid() is not True or not self._same_session():\n                return self.lab_storage_state\n            terminal=_read(self.root/\'synthetic_cycle_terminal.local.json\')\n            if not journal.local_terminal_matches(self.root,self.pairing_id,self.session_id,digest(terminal)):\n                return self.lab_storage_state\n            self.lab_storage_state=store.saved_terminal_status(path,self.session_id,terminal,expected_binding=binding)\n        except Exception:\n            pass\n        return self.lab_storage_state\n\n    def recover_lab_terminal(self):\n        """Restore only a committed receipt under the same still-live consent.\n\n        No kernel tick, new claim, computation, or new session. An incomplete\n        HLT claim or SQLite sidecar remains review-only. Exact DB replay is safe.\n        """\n        if self.lab_storage is None:\n            return \'NOT_BOUND\'\n        path,allowed,binding=self.lab_storage\n        if not self._readable() or allowed() is not True:\n            self.lab_storage_state=\'NEEDS_REVIEW\'\n            return self.lab_storage_state\n        if not self.mutation_lock.acquire(blocking=False):\n            return \'BUSY\'\n        try:\n            self._persist_lab_terminal_locked(path,storage_allowed=allowed,expected_binding=binding)\n            self.lab_storage_state=\'SAVED\'\n        except Exception:\n            self.lab_storage_state=\'NEEDS_REVIEW\'\n        finally:\n            self.mutation_lock.release()\n        return self.lab_storage_state\n\n    def _after_receipt(self, result):\n        if self.lab_storage is None or result.get(\'scope\')!=SCOPE or result.get(\'state\') not in (\'COMPLETE\',\'STOPPED\'):\n            return\n        path,allowed,binding=self.lab_storage\n        try:\n            self._persist_lab_terminal_locked(path,storage_allowed=allowed,expected_binding=binding)\n            self.lab_storage_state=\'SAVED\'\n        except Exception:\n            # Existing receipt is already durable; do not repeat computation.\n            self.lab_storage_state=\'NEEDS_REVIEW\'\n\n    def _revoke(self):\n        # Dispatcher latches cancel first. Do not claim a running worker has drained.\n        if not self._same_session():\n            raise ValueError(\'HLT_SESSION_CHANGED\')\n        cycles.revoke(self.root)\n        saved = _read(self.root / cycles.REVOKED)\n        if saved != {\'session_sha256\': digest(self.session)}:\n            raise ValueError(\'HLT_REVOCATION_CHANGED\')\n        return not self.mutation_lock.locked()\n\n    def rpc(self, raw):\n        if self.pairing_valid() is not True:\n            raise ValueError(\'HLT_PAIRING\')\n        return dispatch(raw, root=self.root, key=self.key, pairing_id=self.pairing_id,\n            session_id=self.session_id, now=self.now,\n            accept_fresh=lambda req: self.pairing_valid() is True and\n                journal.accept_fresh(self.root, req, now=self.now()),\n            authorized=self._authorized, can_read=self._readable,\n            snapshot=self._snapshot, transition=self._transition, cancel=self.cancel,\n            revoke=self._revoke, mutation_lock=self.mutation_lock,\n            app_version=self.app_version, after_receipt=self._after_receipt)\n\n    def listener(self, port):\n        # Trusted caller starts/drains this server; no autonomous startup.\n        if self.pairing_valid() is not True:\n            raise ValueError(\'HLT_PAIRING\')\n        return LoopbackServer(port, self.rpc)\n', 'runner_hlt_lifecycle': '"""Trusted desktop lifecycle for an already authorized LocalCycleHost.\n\nNo automatic pairing/grant creation, GUI calls, scheduler or network discovery.\nDesktop must reserve its existing busy/update gates before start and hold\nthem until drain succeeds. Closing a listener is not revocation of consent.\n"""\nimport threading\n\n\nclass ListenerLifecycle:\n    def __init__(self, host, port):\n        self.host = host\n        self.port = port\n        self._lock = threading.Lock()\n        self._server = None\n        self._thread = None\n        self._drain = None\n        self._failed = False\n\n    def start(self):\n        with self._lock:\n            if self._server is not None or self._drain is not None or self._failed:\n                raise ValueError(\'HLT_LIFECYCLE_BOUND\')\n            server = self.host.listener(self.port)\n            thread = threading.Thread(target=server.serve_forever,\n                                      kwargs={\'poll_interval\':0.1}, daemon=False)\n            self._server, self._thread = server, thread\n            try:\n                thread.start()\n            except BaseException:\n                server.server_close()\n                self._failed = True\n                raise\n\n    def blocks_update(self):\n        # Even an unexpected listener exit needs explicit worker drain.\n        with self._lock:\n            return self._server is not None or self._failed\n\n    def begin_drain(self):\n        """Asynchronous local shutdown; do not block Tk or cancel a saved grant."""\n        with self._lock:\n            if self._server is None or self._drain is not None or self._failed:\n                return\n            server, thread = self._server, self._thread\n\n            def drain():\n                try:\n                    server.shutdown()\n                    server.server_close()\n                    thread.join()\n                except BaseException:\n                    with self._lock:\n                        self._failed = True\n                    return\n                with self._lock:\n                    self._server = None\n                    self._thread = None\n\n            self._drain = threading.Thread(target=drain, daemon=False)\n            try:\n                self._drain.start()\n            except BaseException:\n                self._failed = True\n                raise\n\n    def drained(self):\n        """True only after shutdown and all request workers have returned."""\n        with self._lock:\n            return self._server is None and not self._failed\n', 'runner_hlt_pairing': '"""Pairing persistence candidate using the existing desktop Vault interface.\n\nThe host supplies Vault at a distinct fixed local filename. Real DPAPI\ncompatibility and same-user provisioning must be tested on installed Windows.\nNo plaintext key file, automatic pairing, remote grant, or key export.\n"""\nimport os\nimport re\nfrom runner_job_controller import _directory\nfrom runner_hlt_wire import canonical, decode\n\nNAME = \'hlt_pairing.dpapi\'\nSCOPE = \'LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY\'\n\n\ndef _hex(value, n):\n    return type(value) is str and re.fullmatch(\'[0-9a-f]{%d}\' % n, value) is not None\n\n\ndef _record(value):\n    if (type(value) is not dict or set(value) != {\n            \'schema\',\'app\',\'scope\',\'port\',\'pairing_id\',\'session_id\',\'key_hex\'} or\n            type(value[\'schema\']) is not int or value[\'schema\'] != 1 or\n            value[\'app\'] != \'Chappy-Trading-Lab\' or value[\'scope\'] != SCOPE or\n            type(value[\'port\']) is not int or not 1 <= value[\'port\'] <= 65535 or\n            not _hex(value[\'pairing_id\'],32) or not _hex(value[\'session_id\'],32) or\n            not _hex(value[\'key_hex\'],64)):\n        raise ValueError(\'HLT_PAIRING_RECORD\')\n    return value\n\n\ndef _path(root):\n    path = _directory(root) / NAME\n    if os.path.lexists(path):\n        import stat\n        info = path.lstat()\n        if not stat.S_ISREG(info.st_mode) or path.is_symlink() or getattr(info,\'st_file_attributes\',0)&0x400:\n            raise ValueError(\'HLT_PAIRING_FILE\')\n    return path\n\n\ndef load(root, vault_factory):\n    path = _path(root)\n    if not os.path.lexists(path):\n        return None\n    raw = vault_factory(path).load()\n    if type(raw) is not str or not raw or len(raw) > 2048:\n        raise ValueError(\'HLT_PAIRING_UNREADABLE\')\n    return _record(decode(raw.encode(\'utf-8\')))\n\n\ndef provision(root, vault_factory, record, *, approved=False):\n    """Explicit owner setup only; caller controls single trusted setup lock.\n\n    The record arrives through separately reviewed local provisioning, never\n    a network request/model. This does not create a compute session or journal.\n    """\n    if approved is not True:\n        raise ValueError(\'HLT_PAIRING_APPROVAL\')\n    record = _record(record)\n    path = _path(root)\n    if os.path.lexists(path):\n        raise FileExistsError(\'HLT_PAIRING_ALREADY_BOUND\')\n    vault_factory(path).save(canonical(record).decode(\'utf-8\'))\n    if load(root,vault_factory) != record:\n        raise ValueError(\'HLT_PAIRING_SAVE\')\n    return True\n\n\ndef valid(root, vault_factory, expected):\n    """Recheck exact saved identity; no silent reset on loss or corruption."""\n    try:\n        return load(root,vault_factory) == _record(expected)\n    except Exception:\n        return False\n\n\ndef restore_host(root, vault_factory, runtime, *, now, execution_allowed,\n                 context_allowed, execution_lock, cancel, app_version):\n    """Restore only an existing pairing + existing authorized host state.\n\n    No implicit session or journal provisioning. Caller owns desktop gates\n    and must verify actual OS-protected Vault compatibility before enabling.\n    """\n    from runner_hlt_host import LocalCycleHost\n    record = load(root, vault_factory)\n    if record is None:\n        return None\n    host = LocalCycleHost(root, runtime, key=bytes.fromhex(record[\'key_hex\']),\n        pairing_id=record[\'pairing_id\'], session_id=record[\'session_id\'], now=now,\n        pairing_valid=lambda: valid(root, vault_factory, record),\n        execution_allowed=execution_allowed, context_allowed=context_allowed,\n        execution_lock=execution_lock, cancel=cancel, app_version=app_version)\n    return host, record[\'port\']\n', 'runner_hlt_desktop': '"""Thin DataDesktop binding for the existing HLT host and finite synthetic kernel."""\nimport hashlib\nimport os\nimport threading\nfrom pathlib import Path\nfrom runner_job_controller import _directory, _read, _once\nimport runner_synthetic_cycles as cycles\nimport runner_hlt_journal as journal\nimport runner_hlt_pairing as pairing\nfrom runner_hlt_wire import digest\nfrom runner_hlt_lifecycle import ListenerLifecycle\n\nCONSENT = \'hlt_desktop_consent.local.json\'\nSETUP = \'hlt_setup_claim.local.json\'\nLAB_STORAGE = \'hlt_lab_storage.local.json\'\nPORT = 47831\n\nclass PairingVault:\n    """Reuse installed vault.dpapi/atomic; its token-only Vault rejects JSON."""\n    def __init__(self, path):\n        self.path = Path(path)\n    def save(self, raw):\n        from vault import dpapi, atomic\n        pairing._record(__import__(\'json\').loads(raw))\n        atomic(self.path, dpapi(raw.encode(\'utf-8\'), True))\n    def load(self):\n        from vault import dpapi\n        with self.path.open(\'rb\') as f:\n            data = f.read(16385)\n        if not 1 <= len(data) <= 16384:\n            raise ValueError(\'HLT_PAIRING_SIZE\')\n        raw = dpapi(data, False).decode(\'utf-8\')\n        pairing._record(__import__(\'json\').loads(raw))\n        return raw\n\ndef auth_digest(token):\n    if type(token) is not str or not token:\n        raise ValueError(\'HLT_SAVED_AUTH\')\n    return hashlib.sha256((\'hlt-desktop-auth-v1\\0\' + token).encode()).hexdigest()\n\ndef provision(root, runtime, queue_record, token, *, now, approved=False, port=PORT,\n              vault_factory=PairingVault, storage_binding=None):\n    if approved is not True:\n        raise ValueError(\'HLT_SETUP_APPROVAL\')\n    root = _directory(root)\n    if type(port) is not int or not 1 <= port <= 65535:\n        raise ValueError(\'HLT_PORT\')\n    auth = auth_digest(token)\n    names = (SETUP, CONSENT, cycles.SESSION, cycles.REVOKED, journal.NAME, pairing.NAME, LAB_STORAGE)\n    if any(os.path.lexists(root / n) for n in names):\n        raise FileExistsError(\'HLT_SETUP_ALREADY_BOUND\')\n    # A partial setup is review-only; startup never fills or resets it.\n    _once(root / SETUP, {\'schema\':1, \'scope\':pairing.SCOPE})\n    sid, pid = os.urandom(16).hex(), os.urandom(16).hex()\n    session = cycles.create_session(root, sid, now, 1800, queue_record, approved=True)\n    journal.provision(root, pid, sid, 40)\n    record = dict(schema=1, app=\'Chappy-Trading-Lab\', scope=pairing.SCOPE,\n                  port=port, pairing_id=pid, session_id=sid, key_hex=os.urandom(32).hex())\n    pairing.provision(root, vault_factory, record, approved=True)\n    _once(root / CONSENT, dict(schema=1, scope=pairing.SCOPE,\n          session_sha256=digest(session), auth_sha256=auth))\n    if storage_binding is not None:\n        _once(root / LAB_STORAGE, dict(schema=1,session_sha256=digest(session),baseline=storage_binding))\n    return root / pairing.NAME\n\n\nTRIALS = \'hlt_trials\'\nMAX_TRIALS = 15\n\ndef current_root(base):\n    """Append-only trial directories. A missing/partial latest trial never falls back."""\n    base = _directory(base)\n    parent = base / TRIALS\n    if not os.path.lexists(parent):\n        return base\n    parent = _directory(parent)\n    entries = sorted(p.name for p in parent.iterdir())\n    if not entries or len(entries)>MAX_TRIALS or entries != [\'trial-%02d\'%i for i in range(1,len(entries)+1)]:\n        raise ValueError(\'HLT_TRIAL_INDEX\')\n    for name in entries:\n        _directory(parent/name)\n    return parent/entries[-1]\n\ndef previous_closed(root, vault_factory):\n    """Require genuine immutable prior revocation, never reset an expired/unknown grant.\n    A completed session may be explicitly permanently revoked using the existing stop action\n    before starting another trial. No implicit grant recovery or receipt editing.\n    """\n    root = _directory(root)\n    record = pairing.load(root,vault_factory)\n    session = _read(root/cycles.SESSION)\n    if (record is None or record[\'session_id\']!=session.get(\'session_id\') or\n            session.get(\'scope\')!=pairing.SCOPE or session.get(\'research_access\')!=\'LOCKED\' or\n            session.get(\'holdout\')!=\'LOCKED\' or not os.path.lexists(root/CONSENT) or\n            _read(root/CONSENT).get(\'session_sha256\')!=digest(session)):\n        raise ValueError(\'HLT_PREVIOUS_BINDING\')\n    journal.status(root,record[\'pairing_id\'],record[\'session_id\'])\n    if not os.path.lexists(root/cycles.REVOKED):\n        raise ValueError(\'HLT_PREVIOUS_NOT_REVOKED\')\n    if _read(root/cycles.REVOKED)!={\'session_sha256\':digest(session)}:\n        raise ValueError(\'HLT_PREVIOUS_REVOCATION_CHANGED\')\n    return True\n\ndef provision_next(base, runtime, queue_record, token, *, now, approved=False, port=PORT,\n                   vault_factory=PairingVault, storage_approved=False):\n    """New independent finite approval. Prior folders, claims, receipts and keys remain untouched.\n    Caller owns the existing desktop common execution lock and must have drained all workers.\n    """\n    if approved is not True:\n        raise ValueError(\'HLT_SETUP_APPROVAL\')\n    base = _directory(base)\n    if type(storage_approved) is not bool:\n        raise ValueError(\'HLT_STORAGE_APPROVAL\')\n    binding=None\n    if storage_approved:\n        import runner_research_store as store\n        binding=store.store_binding(base/\'research_store.sqlite\',require_capacity=True)\n    active = current_root(base)\n    if active==base and not os.path.lexists(base/SETUP):\n        return provision(base,runtime,queue_record,token,now=now,approved=True,port=port,vault_factory=vault_factory,storage_binding=binding)\n    previous_closed(active,vault_factory)\n    parent = base/TRIALS\n    if active==base:\n        parent.mkdir(exist_ok=False)\n        index=1\n    else:\n        index=int(active.name[-2:])+1\n    if index>MAX_TRIALS:\n        raise ValueError(\'HLT_TRIAL_LIMIT\')\n    _directory(parent)\n    target=parent/(\'trial-%02d\'%index)\n    target.mkdir(exist_ok=False)\n    return provision(target,runtime,queue_record,token,now=now,approved=True,port=port,vault_factory=vault_factory,storage_binding=binding)\n\n\nEVIDENCE = \'hlt_final_evidence.local.json\'\n\ndef evidence_roots(base):\n    """Select only the fixed original and numbered local trials."""\n    base=_directory(base)\n    current=current_root(base)\n    if current==base:\n        return [base] if os.path.lexists(base/SETUP) else []\n    return [base]+[_directory(base/TRIALS/(\'trial-%02d\'%i))\n                   for i in range(1,int(current.name[-2:])+1)]\n\ndef evidence_summary(report):\n    """Explicit fixed projection, safe aggregate only; never a publish action."""\n    import re\n    enums={\n        \'scope\':{pairing.SCOPE},\n        \'kind\':{\'TERMINAL\',\'PARTIAL_STOP\'},\n        \'runtime\':{\'COMPLETE\',\'STOPPED\',\'UNKNOWN\'},\n        \'authority\':{\'ACTIVE_AT_CAPTURE\',\'REVOKED\',\'EXPIRED\'},\n        \'receipt\':{\'COMMITTED\',\'PENDING\',\'NONE\'},\n        \'db_save\':{\'SAVED\',\'NOT_BOUND\',\'NOT_SAVED\',\'UNKNOWN\'},\n        \'research_access\':{\'LOCKED\'},\'holdout\':{\'LOCKED\'}}\n    if type(report) is not dict or set(report)!=set(enums)|{\n            \'schema\',\'capture_version\',\'mutations\',\'max_ticks\',\'committed\',\'completed_cycles\'}:\n        raise ValueError(\'HLT_EVIDENCE_SCHEMA\')\n    if type(report[\'schema\']) is not int or report[\'schema\']!=1:\n        raise ValueError(\'HLT_EVIDENCE_SCHEMA\')\n    version=report[\'capture_version\']\n    if type(version) is not str or re.fullmatch(r\'[0-9]{1,3}\\.[0-9]{1,3}\\.[0-9]{1,3}\',version) is None:\n        raise ValueError(\'HLT_EVIDENCE_SCHEMA\')\n    for name,values in enums.items():\n        if type(report[name]) is not str or report[name] not in values:\n            raise ValueError(\'HLT_EVIDENCE_SCHEMA\')\n    n,limit,c=report[\'mutations\'],report[\'max_ticks\'],report[\'committed\']\n    if any(type(x) is not int for x in (n,limit,c)) or not 0<=c<=n<=limit<=40 or limit<1 or n-c>1:\n        raise ValueError(\'HLT_EVIDENCE_SCHEMA\')\n    expected_receipt=\'PENDING\' if n>c else (\'COMMITTED\' if c else \'NONE\')\n    if report[\'receipt\']!=expected_receipt:\n        raise ValueError(\'HLT_EVIDENCE_SCHEMA\')\n    cycles_done=report[\'completed_cycles\']\n    if report[\'kind\']==\'TERMINAL\':\n        if report[\'runtime\'] not in (\'COMPLETE\',\'STOPPED\') or report[\'receipt\']!=\'COMMITTED\' or type(cycles_done) is not int or not 0<=cycles_done<=2:\n            raise ValueError(\'HLT_EVIDENCE_SCHEMA\')\n    elif cycles_done is not None or report[\'runtime\'] not in (\'STOPPED\',\'UNKNOWN\') or report[\'authority\']==\'ACTIVE_AT_CAPTURE\' or report[\'db_save\'] not in (\'NOT_BOUND\',\'UNKNOWN\'):\n        raise ValueError(\'HLT_EVIDENCE_SCHEMA\')\n    return {key:report[key] for key in sorted(report)}\n\ndef capture_final_evidence(base,root,vault_factory,*,version,now,read_only=False):\n    """Immutable local point-in-time report; source journal/DB stay read-only.\n    The caller must have drained the listener and hold the desktop execution lock.\n    No new execution authority and no cross-store atomic snapshot claim.\n    """\n    import re\n    base=_directory(base);root=_directory(root)\n    if root not in evidence_roots(base):\n        raise ValueError(\'HLT_EVIDENCE_SELECTION\')\n    record=pairing.load(root,vault_factory)\n    session=_read(root/cycles.SESSION)\n    if (record is None or session.get(\'session_id\')!=record[\'session_id\']\n            or session.get(\'scope\')!=pairing.SCOPE or session.get(\'research_access\')!=\'LOCKED\'\n            or session.get(\'holdout\')!=\'LOCKED\'):\n        raise ValueError(\'HLT_EVIDENCE_BINDING\')\n    sid=record[\'session_id\'];session_hash=digest(session)\n    consent=_read(root/CONSENT)\n    if (type(consent) is not dict or set(consent)!={\'schema\',\'scope\',\'session_sha256\',\'auth_sha256\'}\n            or consent[\'schema\']!=1 or consent[\'scope\']!=pairing.SCOPE\n            or consent[\'session_sha256\']!=session_hash\n            or type(consent[\'auth_sha256\']) is not str or re.fullmatch(\'[0-9a-f]{64}\',consent[\'auth_sha256\']) is None):\n        raise ValueError(\'HLT_EVIDENCE_BINDING\')\n    path=root/EVIDENCE\n    def readback():\n        saved=_read(path)\n        if (type(saved) is not dict or set(saved)!={\'session_id\',\'session_sha256\',\'report\',\'report_sha256\'}\n                or saved[\'session_id\']!=sid or saved[\'session_sha256\']!=session_hash\n                or digest(saved[\'report\'])!=saved[\'report_sha256\']):\n            raise ValueError(\'HLT_EVIDENCE_CHANGED\')\n        return evidence_summary(saved[\'report\'])\n    if os.path.lexists(path):\n        return \'REPLAY\',readback()\n    if read_only:\n        return \'MISSING\',None\n    def observe():\n        revoked=root/cycles.REVOKED\n        if os.path.lexists(revoked):\n            if _read(revoked)!={\'session_sha256\':session_hash}:\n                raise ValueError(\'HLT_EVIDENCE_REVOCATION\')\n            authority=\'REVOKED\'\n        elif type(now) is int and type(session.get(\'expires\')) is int and now>=session[\'expires\']:\n            authority=\'EXPIRED\'\n        elif type(now) is int and type(session.get(\'issued\')) is int and session[\'issued\']<=now<session[\'expires\']:\n            authority=\'ACTIVE_AT_CAPTURE\'\n        else:\n            raise ValueError(\'HLT_EVIDENCE_CLOCK\')\n        terminal_path=root/\'synthetic_cycle_terminal.local.json\'\n        terminal=_read(terminal_path) if os.path.lexists(terminal_path) else None\n        marker=root/LAB_STORAGE\n        binding=None\n        if os.path.lexists(marker):\n            raw=_read(marker)\n            if (type(raw) is not dict or set(raw)!={\'schema\',\'session_sha256\',\'baseline\'} or raw[\'schema\']!=1\n                    or raw[\'session_sha256\']!=session_hash or type(raw[\'baseline\']) is not str\n                    or re.fullmatch(\'[0-9a-f]{64}\',raw[\'baseline\']) is None):\n                raise ValueError(\'HLT_EVIDENCE_STORAGE\')\n            binding=raw[\'baseline\']\n        counts=journal.local_evidence_counts(root,record[\'pairing_id\'],sid,\n                    digest(terminal) if terminal is not None else None)\n        matched=counts[\'terminal_match\']\n        if matched:\n            import runner_research_store as store\n            store._terminal(terminal)  # exact existing terminal contract\n            runtime=terminal[\'state\'];done=terminal[\'completed_cycles\'];kind=\'TERMINAL\'\n            db=\'NOT_BOUND\' if binding is None else store.saved_terminal_status(\n                base/\'research_store.sqlite\',sid,terminal,expected_binding=binding)\n        else:\n            if authority==\'ACTIVE_AT_CAPTURE\':\n                return None\n            kind=\'PARTIAL_STOP\';runtime=\'STOPPED\' if terminal is None and not counts[\'pending\'] else \'UNKNOWN\'\n            done=None;db=\'NOT_BOUND\' if binding is None else \'UNKNOWN\'\n        report=dict(schema=1,capture_version=version,scope=pairing.SCOPE,kind=kind,\n            runtime=runtime,authority=authority,receipt=\'PENDING\' if counts[\'pending\'] else\n                (\'COMMITTED\' if counts[\'committed\'] else \'NONE\'),db_save=db,\n            mutations=counts[\'mutations\'],max_ticks=counts[\'max_ticks\'],committed=counts[\'committed\'],\n            completed_cycles=done,research_access=\'LOCKED\',holdout=\'LOCKED\')\n        if _read(root/cycles.SESSION)!=session or _read(root/CONSENT)!=consent or not pairing.valid(root,vault_factory,record):\n            raise ValueError(\'HLT_EVIDENCE_CHANGED\')\n        return evidence_summary(report)\n    report=observe()\n    if report is None:\n        return \'NOT_FINAL\',None\n    if observe()!=report:\n        raise ValueError(\'HLT_EVIDENCE_CHANGED\')\n    envelope=dict(session_id=sid,session_sha256=session_hash,report=report,report_sha256=digest(report))\n    try:\n        _once(path,envelope)\n    except FileExistsError:\n        if readback()!=report:\n            raise ValueError(\'HLT_EVIDENCE_CHANGED\')\n        return \'REPLAY\',report\n    if readback()!=report:\n        raise ValueError(\'HLT_EVIDENCE_CHANGED\')\n    return \'SAVED\',report\n\ndef consent_valid(root, session, token):\n    expected = dict(schema=1, scope=pairing.SCOPE,\n                    session_sha256=digest(session), auth_sha256=auth_digest(token))\n    return _read(Path(root) / CONSENT) == expected\n\nclass DesktopLink:\n    """GUI thread owns flags; HTTP workers use immutable consent and live booleans."""\n    def __init__(self, owner, runtime, *, vault_factory=PairingVault, now=None):\n        import time\n        self.owner, self.runtime = owner, runtime\n        self.base = _directory(Path(owner.path).parent)\n        root_error=False\n        try:self.root=current_root(self.base)\n        except (ValueError,OSError):self.root=self.base;root_error=True\n        self.vault_factory = vault_factory\n        self.now = now or (lambda:int(time.time()))\n        self.lifecycle = None\n        self.attempted = False\n        self.blocked = root_error\n        self.auth_valid = False\n        self.expected_token = None\n        self.status = \'試験記録要確認 / 自動再作成なし\' if root_error else \'未設定 / 研究ロック中\'\n        self.reserved = False\n        self.evidence_state = \'NOT_FINAL\'\n        self.cancel = threading.Event()\n\n    def idle(self):\n        o = self.owner\n        return not (o.busy or o.resident or o.parquet_busy or o.catalog_busy or\n                    o.folder_dialog is not None or o.closing)\n\n    def live(self, session):\n        o = self.owner\n        return (self.auth_valid and not self.blocked and not o.closing and\n                o.saved_token == self.expected_token and\n                consent_valid(self.root, session, o.saved_token))\n\n    def progress_text(self, host, snapshot, *, inactive=False):\n        """Display durable mutation slots, never HTTP count or inferred results."""\n        counters = journal.status(self.root, host.pairing_id, host.session_id)\n        pending = counters[\'pending_claim\']\n        consumed = counters[\'next_seq\'] - (0 if pending else 1)\n        if pending:\n            state = (\'処理中\' if host.mutation_lock.locked() else\n                     \'記録要確認 / 自動再実行なし\')\n            if inactive:\n                state += \' / 権限終了\'\n        elif snapshot[\'state\'] in (\'COMPLETE\', \'STOPPED\'):\n            state = \'終了済み / 保存済み結果保持\'\n            if inactive:\n                state += \' / 権限終了\'\n        elif inactive:\n            state = \'取消・期限外 / 結果と上限保持\'\n        else:\n            state = \'接続待受\'\n        return \'%s / 状態変更枠 %d/%d / 人工サイクル %s/2\' % (\n            state, consumed, counters[\'max_ticks\'],\n            snapshot[\'completed_cycles\'] if snapshot[\'completed_cycles\'] is not None else \'—\')\n\n    @staticmethod\n    def storage_text(state):\n        return {\'SAVED\':\'研究DB保存済み\',\'NOT_SAVED\':\'研究DB保存要確認 / 未保存\',\n                \'UNKNOWN\':\'研究DB保存要確認 / 不明\',\'NEEDS_REVIEW\':\'研究DB保存要確認\',\n                \'PENDING\':\'研究DB保存待ち\',\'NOT_BOUND\':\'研究DB保存未設定\'}.get(state,\'研究DB保存要確認 / 不明\')\n\n    def capture_evidence(self):\n        if not self.owner.runner_execution_lock.acquire(blocking=False):\n            self.evidence_state=\'NEEDS_REVIEW\'\n            return\n        try:\n            self.evidence_state,_=capture_final_evidence(self.base,self.root,self.vault_factory,\n                version=self.runtime[\'VERSION\'],now=self.now())\n        except Exception:\n            self.evidence_state=\'NEEDS_REVIEW\'\n        finally:\n            self.owner.runner_execution_lock.release()\n        if self.evidence_state in (\'SAVED\',\'REPLAY\'):\n            self.status += \' / ローカル証拠保存済み\'\n        elif self.evidence_state==\'NEEDS_REVIEW\':\n            self.status += \' / ローカル証拠保存要確認\'\n\n    def poll(self):\n        o = self.owner\n        # Read Tk state on its owning thread, never in an HTTP callback.\n        self.auth_valid = bool(o.saved_token) and o.token.get().strip() == o.saved_token\n        if self.lifecycle is not None:\n            if self.lifecycle.drained():\n                self.lifecycle = None\n                self.capture_evidence()\n                if self.reserved:\n                    o.busy = o.parquet_busy = False\n                    self.reserved = False\n                    o.buttons()\n                return\n            try:\n                host = self.lifecycle.host\n                snapshot = host._snapshot()\n                inactive = not host._authorized()\n                self.status = self.progress_text(host, snapshot, inactive=inactive)\n                if inactive or snapshot[\'state\'] in (\'COMPLETE\',\'STOPPED\'):\n                    # The terminal file precedes its receipt and optional DB commit.\n                    # Do not cancel an authorized worker merely because Tk observed it.\n                    if not inactive and host.mutation_lock.locked():\n                        return\n                    if host.lab_storage_state!=\'NOT_BOUND\':\n                        if inactive and not host.mutation_lock.locked():\n                            host.inspect_saved_lab_terminal()\n                        self.status += \' / \'+self.storage_text(host.lab_storage_state)\n                    self.shutdown()\n            except Exception:\n                self.blocked = True\n                self.status = \'記録要確認 / 自動再実行なし\'\n                self.shutdown()\n            return\n        if self.attempted or self.blocked or not self.idle():\n            return\n        self.attempted = True\n        stage=\'PAIRING\'\n        try:\n            record = pairing.load(self.root, self.vault_factory)\n            if record is None:\n                if self.root!=self.base or os.path.lexists(self.root / SETUP):\n                    raise ValueError(\'HLT_SETUP_INCOMPLETE\')\n                return\n            stage=\'AUTH_OR_RECORD\'\n            session = _read(self.root / cycles.SESSION)\n            self.expected_token = o.saved_token\n            if not self.live(session):\n                raise ValueError(\'HLT_DESKTOP_AUTHORITY\')\n            restored = pairing.restore_host(self.root, self.vault_factory, self.runtime,\n                now=self.now, execution_allowed=self.live, context_allowed=self.live,\n                execution_lock=o.runner_execution_lock, cancel=self.cancel,\n                app_version=self.runtime[\'VERSION\'])\n            host, port = restored\n            stage=\'STORAGE_OR_RECORD\'\n            marker=self.root/LAB_STORAGE\n            if os.path.lexists(marker):\n                record=_read(marker)\n                import re\n                if (type(record) is not dict or set(record)!={\'schema\',\'session_sha256\',\'baseline\'}\n                    or type(record[\'schema\']) is not int or record[\'schema\']!=1\n                    or record[\'session_sha256\']!=digest(session)\n                    or type(record[\'baseline\']) is not str or re.fullmatch(\'[0-9a-f]{64}\',record[\'baseline\']) is None):\n                    raise ValueError(\'HLT_STORAGE_CONSENT\')\n                host.bind_lab_storage(self.base/\'research_store.sqlite\',\n                    storage_allowed=lambda: self.live(session) and _read(marker)==record,\n                    expected_binding=record[\'baseline\'])\n            snapshot = host._snapshot()\n            inactive = not host._authorized()\n            self.status = self.progress_text(host, snapshot, inactive=inactive)\n            if inactive or snapshot[\'state\'] in (\'COMPLETE\',\'STOPPED\'):\n                if host.lab_storage_state!=\'NOT_BOUND\':\n                    # One bounded recovery attempt at startup, only for a\n                    # committed terminal under the original live authority.\n                    # No listener restart or automatic new grant.\n                    if not inactive and snapshot[\'state\'] in (\'COMPLETE\',\'STOPPED\'):\n                        host.recover_lab_terminal()\n                    elif inactive:\n                        host.inspect_saved_lab_terminal()\n                    self.status += \' / \'+self.storage_text(host.lab_storage_state)\n                self.capture_evidence()\n                return\n            lifecycle = ListenerLifecycle(host, port)\n            # Exclude the existing desktop jobs and updater for the entire listener lifetime.\n            o.busy = o.parquet_busy = True\n            self.reserved = True\n            o.buttons()\n            self.lifecycle = lifecycle\n            stage=\'LISTENER\'\n            lifecycle.start()\n            stage=\'RECORD\'\n            self.status = self.progress_text(host, snapshot)\n        except Exception as exc:\n            import errno\n            self.blocked = True\n            if stage==\'LISTENER\' and isinstance(exc,OSError) and (\n                    exc.errno==errno.EADDRINUSE or getattr(exc,\'winerror\',None)==10048):\n                self.status=\'[PORT_BUSY] 接続ポート使用中 / 他の連携を停止して確認 / 自動再作成なし\'\n            elif stage==\'LISTENER\':\n                self.status=\'[LISTENER] 待受開始失敗 / 接続設定を確認 / 自動再作成なし\'\n            elif str(exc)==\'HLT_SETUP_INCOMPLETE\':\n                self.status=\'[PARTIAL] 接続設定が不完全 / 記録を確認 / 自動再作成なし\'\n            elif str(exc)==\'HLT_DESKTOP_AUTHORITY\':\n                self.status=\'[AUTH] 保存済み認証・同意を確認 / 自動再作成なし\'\n            else:\n                self.status=\'[RECORD] 接続設定・認証・保存記録を要確認\'\n            if self.lifecycle is not None:\n                self.shutdown()\n            elif self.reserved:\n                o.busy = o.parquet_busy = False\n                self.reserved = False\n                o.buttons()\n\n    def blocks_update(self):\n        return self.reserved or (self.lifecycle is not None and self.lifecycle.blocks_update())\n\n    def shutdown(self):\n        # Exit/update preserves the grant. The next process must restore exact records.\n        self.cancel.set()\n        if self.lifecycle is not None:\n            self.lifecycle.begin_drain()\n\n    def revoke_inactive(self, *, approved=False):\n        """Explicit local stop of a verified saved trial with no live listener.\n        Never provisions a replacement; a later new grant needs separate approval.\n        """\n        if approved is not True:\n            raise ValueError(\'HLT_STOP_APPROVAL\')\n        if not self.idle() or self.blocks_update() or self.root!=current_root(self.base):\n            raise ValueError(\'HLT_STOP_BUSY_OR_CHANGED\')\n        with self.owner.runner_execution_lock:\n            if not self.idle() or self.blocks_update() or self.root!=current_root(self.base):\n                raise ValueError(\'HLT_STOP_BUSY_OR_CHANGED\')\n            try:\n                previous_closed(self.root,self.vault_factory)\n                return\n            except ValueError as exc:\n                if str(exc)!=\'HLT_PREVIOUS_NOT_REVOKED\':\n                    raise\n            self.stop()\n            previous_closed(self.root,self.vault_factory)\n        self.capture_evidence()\n\n    def stop(self):\n        # Owner stop is persistent and distinct from a normal application close.\n        self.blocked = True\n        self.cancel.set()\n        if os.path.lexists(self.root / cycles.SESSION):\n            cycles.revoke(self.root)\n        self.status = \'取消済み / 保存済み結果保持\'\n        self.shutdown()\n', 'runner_migration_preflight': '"""Read-only inspection of a user-selected legacy research backup.\nNo extraction, path resolution from private metadata, migration, lease or execution.\nThe report is deliberately status-only; a backup is not the authoritative DB.\n"""\nimport datetime as dt\nimport hashlib\nimport io\nimport json\nimport os\nfrom pathlib import Path, PureWindowsPath\nimport re\nimport sqlite3\nimport stat\nimport zipfile\n\nREGISTRY = "work/ctl_checkout/.local/registry.json"\nCATALOG = "work/ctl_private/catalog.json"\nGUARD = "work/ctl_private/run_guard.sqlite"\nTASKS = {"CTL-002", "CTL-003", "CTL-004", "CTL-005"}\nMAX_MEMBER = 1024 * 1024\nMAX_DB = 16 * 1024 * 1024\n\n\nclass PreflightBlocked(ValueError):\n    pass\n\n\ndef _require(condition, reason):\n    if not condition:\n        raise PreflightBlocked(reason)\n\n\ndef _unique_pairs(pairs):\n    result = {}\n    for k, v in pairs:\n        _require(k not in result, "DUPLICATE_JSON_KEY")\n        result[k] = v\n    return result\n\n\ndef _json(raw):\n    return json.loads(raw, object_pairs_hook=_unique_pairs,\n                      parse_constant=lambda _: _require(False, "INVALID_JSON_NUMBER"))\n\n\ndef _read_member(archive, name, limit):\n    matches = [item for item in archive.infolist() if item.filename == name]\n    _require(len(matches) == 1, "MISSING_OR_DUPLICATE_MEMBER")\n    entry = matches[0]\n    mode = stat.S_IFMT(entry.external_attr >> 16)\n    _require(not entry.is_dir() and mode in (0, stat.S_IFREG)\n             and not (entry.flag_bits & 1) and 0 < entry.file_size <= limit,\n             "UNSUPPORTED_MEMBER")\n    with archive.open(entry) as stream:\n        raw = stream.read(limit + 1)\n    _require(len(raw) == entry.file_size <= limit, "MEMBER_SIZE_MISMATCH")\n    return raw\n\n\ndef _datetime(value):\n    _require(type(value) is str, "INVALID_TIMESTAMP")\n    parsed = dt.datetime.fromisoformat(value)\n    _require(parsed.tzinfo is not None, "INVALID_TIMESTAMP")\n\n\ndef _canonical_digest(value):\n    # Type-sensitive canonical representation; no private hashes in public reports.\n    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,\n                                     allow_nan=False, separators=(\',\', \':\')).encode(\'ascii\')).hexdigest()\n\n\nRETIREMENT_DEADLINE = "2000-01-01T00:00:00+00:00"\n\n\ndef _inspect_database(raw, retirement_owner=None):\n    _require(raw.startswith(b"SQLite format 3\\x00"), "INVALID_DATABASE")\n    conn = sqlite3.connect(":memory:")\n    try:\n        # No temporary file and no connection to the archived path.\n        conn.deserialize(raw)\n        conn.execute("PRAGMA trusted_schema=OFF")\n        conn.execute("PRAGMA query_only=ON")\n        objects = conn.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE \'sqlite_%\'").fetchall()\n        expected_schema = {\n            ("table", "guard", "CREATE TABLE guard (id INTEGER PRIMARY KEY CHECK(id=1),owner TEXT,status TEXT,deadline TEXT,checkpoint TEXT)"),\n            ("table", "completed", "CREATE TABLE completed (task TEXT,revision TEXT,owner TEXT,finished TEXT,PRIMARY KEY(task,revision))"),\n        }\n        _require(set(objects) == expected_schema, "UNEXPECTED_DATABASE_OBJECTS")\n        for table, expected in (("guard", ["id","owner","status","deadline","checkpoint"]),\n                                ("completed", ["task","revision","owner","finished"])):\n            columns = conn.execute("PRAGMA table_info(" + table + ")").fetchall()\n            _require([c[1] for c in columns] == expected, "UNEXPECTED_DATABASE_SCHEMA")\n        _require(conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)],\n                 "DATABASE_INTEGRITY")\n        rows = conn.execute("SELECT id,owner,status,deadline,checkpoint FROM guard").fetchall()\n        _require(len(rows) == 1 and rows[0][0] == 1, "INVALID_GUARD")\n        if retirement_owner is None:\n            _require(rows[0][2] == "released", "GUARD_NOT_RELEASED")\n        else:\n            _require(rows[0][1:4] == (retirement_owner, "active", RETIREMENT_DEADLINE),\n                     "RETIREMENT_FENCE_MISMATCH")\n        _, owner, _, deadline, checkpoint = rows[0]\n        _require(type(owner) is str and bool(owner) and type(checkpoint) is str,\n                 "INVALID_GUARD")\n        _datetime(deadline)\n        _require(type(_json(checkpoint)) is dict, "INVALID_CHECKPOINT")\n        counts = dict.fromkeys(sorted(TASKS), 0)\n        seen = set()\n        completions = conn.execute(\n            "SELECT task,revision,owner,finished FROM completed ORDER BY task,revision").fetchall()\n        for task, revision, owner, finished in completions:\n            _require(task in TASKS and type(revision) is str and bool(revision)\n                     and type(owner) is str and bool(owner)\n                     and (task, revision) not in seen, "INVALID_COMPLETION")\n            _datetime(finished)\n            seen.add((task, revision))\n            counts[task] += 1\n        _require(all(counts.values()), "MISSING_COMPLETED_TASK")\n        return counts, {"guard":_canonical_digest(rows[0]),\n                        "checkpoint":_canonical_digest(checkpoint),\n                        "completions":_canonical_digest(completions)}\n    finally:\n        conn.close()\n\n\ndef _inspect_metadata(registry, catalog, raw):\n    _require(type(registry) is dict and set(registry) == {"private_catalog","shared_guard","readme"}\n             and all(type(v) is str and v for v in registry.values()), "INVALID_REGISTRY")\n    _require(type(catalog) is dict and catalog.get("active_automation") is False\n             and type(catalog.get("holdout")) is str\n             and catalog["holdout"].startswith("sealed;"), "RESEARCH_SCOPE_UNVERIFIED")\n    artifacts = catalog.get("artifacts")\n    _require(type(artifacts) is dict and 0 < len(artifacts) <= 10000, "INVALID_CATALOG")\n    for entry in artifacts.values():\n        _require(type(entry) is dict and set(entry) == {"path","sha256","size"}\n                 and type(entry["path"]) is str and bool(entry["path"])\n                 and type(entry["size"]) is int and entry["size"] >= 0\n                 and type(entry["sha256"]) is str\n                 and re.fullmatch(r"[a-f0-9]{64}", entry["sha256"]) is not None,\n                 "INVALID_ARTIFACT_METADATA")\n    counts, private = _inspect_database(raw)\n    private.update(registry=_canonical_digest(registry), catalog=_canonical_digest(catalog))\n    report = {"status":"BACKUP_METADATA_VERIFIED", "artifact_references":len(artifacts),\n        "completion_counts":counts, "completion_total":sum(counts.values()),\n        "checkpoint":"PRESENT", "archived_guard":"RELEASED",\n        "live_identity":"UNVERIFIED", "artifact_contents":"UNVERIFIED",\n        "migration":"NOT_PERFORMED", "execution":"LOCKED", "holdout":"LOCKED"}\n    return report, private\n\n\ndef _snapshot(path):\n    """Read and compare only the exact metadata members from this archive opening."""\n    try:\n        with zipfile.ZipFile(path, "r") as archive:\n            names = archive.namelist()\n            _require(not any(GUARD + suffix in names for suffix in ("-wal", "-shm", "-journal")),\n                     "DATABASE_SIDECAR_PRESENT")\n            registry = _json(_read_member(archive, REGISTRY, MAX_MEMBER))\n            catalog = _json(_read_member(archive, CATALOG, MAX_MEMBER))\n            return _inspect_metadata(registry, catalog, _read_member(archive, GUARD, MAX_DB))\n    except PreflightBlocked:\n        raise\n    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,\n            sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError):\n        # Never expose private paths, SQLite contents or exception payloads.\n        raise PreflightBlocked("BACKUP_UNREADABLE_OR_INVALID") from None\n\n\ndef inspect_backup(path):\n    """Safe status-only report; saved paths are not access grants."""\n    return _snapshot(path)[0]\n\n\ndef compare_backups(backup_path, candidate_path):\n    """Compare two explicitly selected snapshots, NOT live filesystem identity.\n\n    A matching pair can be two copies of the same stale backup. This function\n    has no ability to attest freshness, stop writers or authorize a cutover.\n    """\n    left, first = _snapshot(backup_path)\n    right, second = _snapshot(candidate_path)\n    return _compare(left, first, right, second)\n\n\ndef _compare(left, first, right, second):\n    checks = {key: "MATCH" if first[key] == second[key] else "DIFFERENT"\n              for key in ("registry", "catalog", "guard", "completions")}\n    return {"status":"SNAPSHOT_METADATA_MATCH" if all(v == "MATCH" for v in checks.values())\n            else "SNAPSHOT_DIVERGENCE",\n            "checks":checks, "backup_completion_total":left["completion_total"],\n            "candidate_completion_total":right["completion_total"],\n            "freshness":"UNVERIFIED", "live_identity":"UNVERIFIED",\n            "artifact_contents":"UNVERIFIED", "old_writer_retirement":"UNVERIFIED",\n            "migration":"NOT_PERFORMED", "execution":"LOCKED", "holdout":"LOCKED"}\n\n\ndef _regular_identity(st):\n    _require(stat.S_ISREG(st.st_mode)\n             and not getattr(st, "st_file_attributes", 0) & 0x400,\n             "ORIGIN_UNSUPPORTED_FILE")\n    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)\n\n\ndef _windows_open_identity(fd):\n    # Windows CRT fstat and path lstat can expose different inode/device\n    # metadata. Use the native 128-bit identity on the actual open handles.\n    import ctypes\n    import msvcrt\n    from ctypes import wintypes\n\n    class FileIdInfo(ctypes.Structure):\n        _fields_ = [("volume", ctypes.c_ulonglong),\n                    ("identifier", ctypes.c_ubyte * 16)]\n\n    class AttributeTagInfo(ctypes.Structure):\n        _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]\n\n    query = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx\n    query.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]\n    query.restype = wintypes.BOOL\n    handle = msvcrt.get_osfhandle(fd)\n    identity = FileIdInfo()\n    attributes = AttributeTagInfo()\n    for kind, value in ((18, identity), (9, attributes)):\n        if not query(handle, kind, ctypes.byref(value), ctypes.sizeof(value)):\n            raise OSError(ctypes.get_last_error(), "Windows file identity unavailable")\n    _require(not attributes.attributes & 0x400 and any(identity.identifier),\n             "ORIGIN_UNSUPPORTED_FILE")\n    return identity.volume, bytes(identity.identifier)\n\n\ndef _read_origin_file(path, limit):\n    # Only caller-selected, already-authorized local paths. Never follow a\n    # registry reference, create a directory, or open an SQLite connection.\n    path = Path(path)\n    before = _regular_identity(path.lstat())\n    _require(0 < before[2] <= limit, "ORIGIN_FILE_SIZE")\n    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)\n    fd = os.open(path, flags)\n    with os.fdopen(fd, "rb") as stream:\n        opened = _regular_identity(os.fstat(stream.fileno()))\n        if os.name == "nt":\n            # Compare same-API observations, not incompatible path/CRT IDs.\n            _require(opened[2] == before[2], "ORIGIN_CHANGED")\n            identity = _windows_open_identity(stream.fileno())\n        else:\n            _require(opened == before, "ORIGIN_CHANGED")\n            identity = None\n        raw = stream.read(limit + 1)\n        _require(len(raw) == before[2] and\n                 _regular_identity(os.fstat(stream.fileno())) == opened and\n                 _regular_identity(path.lstat()) == before, "ORIGIN_CHANGED")\n        if os.name == "nt":\n            # Reopen the path while the original handle is still live.\n            # Never accept a different object merely because sizes match.\n            other = os.open(path, flags)\n            try:\n                _require(_windows_open_identity(other) == identity and\n                         _windows_open_identity(stream.fileno()) == identity and\n                         _regular_identity(os.fstat(other)) == opened and\n                         _regular_identity(path.lstat()) == before, "ORIGIN_CHANGED")\n            finally:\n                os.close(other)\n    return before + (identity,), raw\n\n\ndef _no_sidecars(path):\n    for suffix in ("-wal", "-shm", "-journal"):\n        try:\n            Path(str(path) + suffix).lstat()\n        except FileNotFoundError:\n            continue\n        raise PreflightBlocked("ORIGIN_DATABASE_SIDECAR_PRESENT")\n\n\ndef compare_origin_files(backup_path, *, registry_path, catalog_path, guard_path):\n    """Read exact caller-selected origin metadata, with no source DB writes.\n\n    Two bounded reads detect observed changes. Not an atomic cross-file snapshot,\n    proof of writer retirement, or permission grant; refuse WAL/journal state.\n    The intended executor must supply authorized paths, never guess or resolve\n    them from untrusted metadata. Output is status-only.\n    """\n    try:\n        return _compare_origin(backup_path, registry_path, catalog_path, guard_path)[0]\n    except PreflightBlocked:\n        raise\n    except (OSError, ValueError, TypeError, KeyError, OverflowError,\n            RecursionError, sqlite3.Error, RuntimeError, NotImplementedError):\n        raise PreflightBlocked("ORIGIN_UNREADABLE_OR_INVALID") from None\n\n\ndef _compare_origin(backup_path, registry_path, catalog_path, guard_path):\n    left, first = _snapshot(backup_path)\n    paths = ((registry_path, MAX_MEMBER), (catalog_path, MAX_MEMBER),\n             (guard_path, MAX_DB))\n    _no_sidecars(guard_path)\n    initial = [_read_origin_file(path, limit) for path, limit in paths]\n    _no_sidecars(guard_path)\n    final = [_read_origin_file(path, limit) for path, limit in paths]\n    _no_sidecars(guard_path)\n    _require(initial == final, "ORIGIN_CHANGED")\n    raw = tuple(item[1] for item in final)\n    right, second = _inspect_metadata(_json(raw[0]), _json(raw[1]), raw[2])\n    report = _compare(left, first, right, second)\n    report["status"] = ("ORIGIN_METADATA_MATCH" if report["status"] ==\n                        "SNAPSHOT_METADATA_MATCH" else "ORIGIN_METADATA_DIVERGENCE")\n    report["origin_observation"] = "TWO_READS_MATCH"\n    report["atomic_snapshot"] = "UNVERIFIED"\n    return report, raw, second\n\n\nSTAGE_MARKER = "migration-stage.json"\nSTAGE_STATE = {"schema":1, "kind":"INERT_METADATA_STAGE",\n               "execution":"LOCKED", "authority":"NONE",\n               "artifact_contents":"UNVERIFIED", "migration":"NOT_PERFORMED"}\n\n\ndef stage_metadata(backup_path, destination, *, registry_path, catalog_path,\n                   guard_path, approved=False):\n    """Create a non-executable metadata package, never a second live database.\n\n    Explicit local staging permission is required independently of cutover.\n    Caller supplies the already-authorized source and private destination.\n    No dependency execution, artifact copies, live database writes, or lease.\n    Even success does not establish retirement, freshness or execution authority.\n    """\n    _require(approved is True, "STAGING_APPROVAL_REQUIRED")\n    try:\n        destination = Path(destination)\n        _require(destination.is_absolute() and destination.suffix == ".ctl-stage",\n                 "INVALID_STAGE_DESTINATION")\n        # Use an existing local directory, reject symlink/reparse ancestors.\n        for parent in destination.parents:\n            st = parent.lstat()\n            _require(stat.S_ISDIR(st.st_mode)\n                     and not getattr(st, "st_file_attributes", 0) & 0x400,\n                     "INVALID_STAGE_DESTINATION")\n        _require(not os.path.lexists(destination), "STAGE_ALREADY_EXISTS")\n        report, raw, private = _compare_origin(backup_path, registry_path,\n                                                catalog_path, guard_path)\n        _require(report["status"] == "ORIGIN_METADATA_MATCH", "ORIGIN_DIVERGENCE")\n        # A single inert archive rather than any RunGuard-openable SQLite path.\n        # Keep exact source bytes, including the original checkpoint text.\n        buffer = io.BytesIO()\n        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as z:\n            for name, data in zip((REGISTRY, CATALOG, GUARD), raw):\n                z.writestr(name, data)\n            z.writestr(STAGE_MARKER, json.dumps(STAGE_STATE, sort_keys=True))\n        payload = buffer.getvalue()\n        _, staged = _snapshot(io.BytesIO(payload))\n        _require(staged == private, "STAGE_CONTENT_CHANGED")\n        # Never replace an existing file; an interrupted write remains inert.\n        # Failed readback is not success and never triggers automatic overwrite.\n        with destination.open("xb") as stream:\n            _require(stream.write(payload) == len(payload), "STAGE_WRITE_INCOMPLETE")\n            stream.flush()\n            os.fsync(stream.fileno())\n        _, reread = _read_origin_file(destination, MAX_DB + 2 * MAX_MEMBER + 65536)\n        _require(reread == payload, "STAGE_READBACK_CHANGED")\n        with zipfile.ZipFile(io.BytesIO(reread), "r") as z:\n            _require(_json(_read_member(z, STAGE_MARKER, MAX_MEMBER)) == STAGE_STATE,\n                     "STAGE_MARKER_INVALID")\n        _, checked = _snapshot(io.BytesIO(reread))\n        _require(checked == private, "STAGE_CONTENT_CHANGED")\n        return {**report, "status":"INERT_METADATA_STAGED",\n                "stage_readback":"MATCH", "authority":"NONE",\n                "execution":"LOCKED", "migration":"NOT_PERFORMED"}\n    except PreflightBlocked:\n        raise\n    except FileExistsError:\n        raise PreflightBlocked("STAGE_ALREADY_EXISTS") from None\n    except (OSError, ValueError, TypeError, KeyError, OverflowError,\n            RecursionError, sqlite3.Error, zipfile.BadZipFile, RuntimeError,\n            NotImplementedError):\n        raise PreflightBlocked("STAGING_UNAVAILABLE_OR_INCOMPLETE") from None\n\n\ndef inspect_retirement_candidate(stage_path, *, guard_path, retirement_owner):\n    """Check a proposed expired-active legacy fence, without installing it.\n\n    This is an observation, not proof of retirement or authority. An older\n    client can still release a guard if it knows its owner or ignores protocol;\n    genuine retirement and reviewed remote CAS are separate prerequisites.\n    No writer, remote call, automatic reconciliation or activation is exposed.\n    """\n    _require(type(retirement_owner) is str and\n             re.fullmatch(r"ctl-retired-[a-f0-9]{32}", retirement_owner) is not None,\n             "INVALID_RETIREMENT_OWNER")\n    try:\n        stage_path = Path(stage_path)\n        _require(stage_path.suffix == ".ctl-stage", "INVALID_STAGE_DESTINATION")\n        _, raw_stage = _read_origin_file(stage_path, MAX_DB + 2 * MAX_MEMBER + 65536)\n        with zipfile.ZipFile(io.BytesIO(raw_stage)) as z:\n            _require(_canonical_digest(_json(_read_member(z, STAGE_MARKER, MAX_MEMBER))) ==\n                     _canonical_digest(STAGE_STATE), "STAGE_MARKER_INVALID")\n        staged_report, staged = _snapshot(io.BytesIO(raw_stage))\n        _no_sidecars(guard_path)\n        before = _read_origin_file(guard_path, MAX_DB)\n        _no_sidecars(guard_path)\n        after = _read_origin_file(guard_path, MAX_DB)\n        _no_sidecars(guard_path)\n        _require(before == after, "ORIGIN_CHANGED")\n        counts, observed = _inspect_database(after[1], retirement_owner)\n        _require(staged["checkpoint"] == observed["checkpoint"] and\n                 staged["completions"] == observed["completions"], "RETIRED_HISTORY_CHANGED")\n        return {"status":"RETIREMENT_FENCE_OBSERVED", "checkpoint":"MATCH",\n                "completions":"MATCH", "completion_total":sum(counts.values()),\n                "staged_completion_total":staged_report["completion_total"],\n                "old_writer_retirement":"UNVERIFIED", "remote_lease":"UNVERIFIED",\n                "artifact_contents":"UNVERIFIED", "authority":"NONE",\n                "execution":"LOCKED", "migration":"NOT_PERFORMED", "holdout":"LOCKED"}\n    except PreflightBlocked:\n        raise\n    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,\n            sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError):\n        raise PreflightBlocked("RETIREMENT_OBSERVATION_UNAVAILABLE") from None\n\n\n# Local archive-pair import preparation. No archive paths are used as OS paths.\nOUTPUT_ROOT = "outputs/"\nBUNDLE_MARKER = "migration-bundle.json"\nBUNDLE_STATE = {"schema":1,"kind":"INERT_REGISTERED_OUTPUTS_BUNDLE",\n                "execution":"LOCKED","authority":"NONE","migration":"NOT_PERFORMED"}\nMAX_OUTPUT_TOTAL = 512 * 1024 * 1024\nMAX_OUTPUT_MEMBERS = 10000\n\n\ndef _pair_metadata(z):\n    _require(not any(GUARD + suffix in z.namelist() for suffix in\n                     ("-wal","-shm","-journal")), "DATABASE_SIDECAR_PRESENT")\n    raw = tuple(_read_member(z, name, limit) for name, limit in\n                ((REGISTRY,MAX_MEMBER),(CATALOG,MAX_MEMBER),(GUARD,MAX_DB)))\n    catalog = _json(raw[1])\n    report, private = _inspect_metadata(_json(raw[0]), catalog, raw[2])\n    artifacts = catalog["artifacts"]\n    names = set()\n    for name, entry in artifacts.items():\n        path = PureWindowsPath(entry["path"])\n        _require(type(name) is str and\n                 re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}", name) is not None\n                 and not name.endswith(".") and path.is_absolute()\n                 and path.parent.name == "outputs" and path.name == name\n                 and name.casefold() not in names, "UNSUPPORTED_ARTIFACT_REFERENCE")\n        names.add(name.casefold())\n    _require(sum(entry["size"] for entry in artifacts.values()) <= MAX_OUTPUT_TOTAL,\n             "OUTPUT_SIZE_LIMIT")\n    return report, private, raw, artifacts\n\n\ndef _output_members(z, artifacts):\n    _require(len(z.infolist()) <= MAX_OUTPUT_MEMBERS, "OUTPUT_MEMBER_LIMIT")\n    lookup = {}\n    for item in z.infolist():\n        lookup.setdefault(item.filename.casefold(), []).append(item)\n    selected = {}\n    for name, entry in artifacts.items():\n        expected = OUTPUT_ROOT + name\n        matches = lookup.get(expected.casefold(), [])\n        _require(len(matches) == 1 and matches[0].filename == expected,\n                 "OUTPUT_MISSING_OR_AMBIGUOUS")\n        item = matches[0]\n        mode = stat.S_IFMT(item.external_attr >> 16)\n        _require(not item.is_dir() and mode in (0, stat.S_IFREG)\n                 and not item.flag_bits & 1 and item.file_size == entry["size"],\n                 "OUTPUT_MEMBER_INVALID")\n        selected[name] = item\n    return selected\n\n\ndef _stream_output(z, item, expected, sink=None):\n    digest = hashlib.sha256()\n    count = 0\n    with z.open(item) as stream:\n        while True:\n            chunk = stream.read(1024 * 1024)\n            if not chunk:\n                break\n            count += len(chunk)\n            _require(count <= expected["size"], "OUTPUT_SIZE_CHANGED")\n            digest.update(chunk)\n            if sink is not None:\n                _require(sink.write(chunk) == len(chunk), "OUTPUT_WRITE_INCOMPLETE")\n    _require(count == expected["size"] and digest.hexdigest() == expected["sha256"],\n             "OUTPUT_DIGEST_MISMATCH")\n\n\ndef _selected_scope(approved_artifacts, artifacts):\n    # Caller must supply the reviewed explicit scope; suffix alone is not consent.\n    _require(type(approved_artifacts) in (list, tuple, set, frozenset)\n             and all(type(x) is str for x in approved_artifacts),\n             "INVALID_ARTIFACT_SCOPE")\n    scope = set(approved_artifacts)\n    _require(len(scope) == len(approved_artifacts) and scope <= set(artifacts),\n             "INVALID_ARTIFACT_SCOPE")\n    return scope\n\n\ndef inspect_output_backup(work_path, outputs_path, *, approved_artifacts=()):\n    """Check catalog entries and hash only explicitly approved artifact contents.\n\n    Opaque byte hashing, no parsing or market/holdout evaluation. The caller\n    must review rights and scope before choosing names; extras are never read.\n    No extraction, local path resolution, or authority effect.\n    """\n    try:\n        with zipfile.ZipFile(work_path) as work, zipfile.ZipFile(outputs_path) as outputs:\n            report, _, _, artifacts = _pair_metadata(work)\n            selected = _output_members(outputs, artifacts)\n            scope = _selected_scope(approved_artifacts, artifacts)\n            for name in sorted(scope):\n                _stream_output(outputs, selected[name], artifacts[name])\n            return {**report, "status":"REGISTERED_OUTPUTS_CHECKED",\n                    "size_matches":len(selected),"hash_matches":len(scope),\n                    "hash_pending":len(selected)-len(scope),\n                    "extra_members":sum(not i.is_dir() for i in outputs.infolist())-len(selected),\n                    "artifact_contents":"ALL_HASH_MATCH" if scope == set(artifacts)\n                    else "PARTIAL_OR_UNVERIFIED", "authority":"NONE"}\n    except PreflightBlocked:\n        raise\n    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,\n            sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError):\n        raise PreflightBlocked("OUTPUT_BACKUP_UNREADABLE_OR_INVALID") from None\n\n\ndef _verify_staged_bundle(staged, private, raw, scope):\n    _, current, staged_raw, catalog = _pair_metadata(staged)\n    _require(current == private and staged_raw == raw, "STAGE_CONTENT_CHANGED")\n    _require(_canonical_digest(_json(_read_member(staged, BUNDLE_MARKER, MAX_MEMBER))) ==\n             _canonical_digest(BUNDLE_STATE), "STAGE_MARKER_INVALID")\n    _require(set(staged.namelist()) == {REGISTRY, CATALOG, GUARD, BUNDLE_MARKER} |\n             {OUTPUT_ROOT + name for name in scope}\n             and len(staged.infolist()) == 4 + len(scope), "STAGE_CONTENT_CHANGED")\n    verified = _output_members(staged, catalog)\n    for name in sorted(scope):\n        _stream_output(staged, verified[name], catalog[name])\n\n\ndef inspect_staged_bundle(work_path, bundle_path, *, approved_artifacts=()):\n    """Reopen an inert bundle against its separately retained original backup.\n\n    Byte identity at the reviewed scope is not live freshness, retirement,\n    authorization, or a scientific execution qualification. No writes.\n    """\n    try:\n        with zipfile.ZipFile(work_path, "r") as work:\n            report, private, raw, artifacts = _pair_metadata(work)\n        scope = _selected_scope(approved_artifacts, artifacts)\n        _require(scope == set(artifacts), "FULL_ARTIFACT_SCOPE_REQUIRED")\n        _require(Path(bundle_path).suffix == ".ctl-bundle", "INVALID_STAGE_DESTINATION")\n        with zipfile.ZipFile(bundle_path, "r") as staged:\n            _verify_staged_bundle(staged, private, raw, scope)\n        return {**report, "status":"INERT_BACKUP_BUNDLE_REOPENED",\n                "size_matches":len(scope), "hash_matches":len(scope), "hash_pending":0,\n                "artifact_contents":"ALL_HASH_MATCH", "stage_readback":"MATCH",\n                "freshness":"UNVERIFIED", "old_writer_retirement":"UNVERIFIED",\n                "authority":"NONE", "execution":"LOCKED", "migration":"NOT_PERFORMED"}\n    except PreflightBlocked:\n        raise\n    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,\n            sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError):\n        raise PreflightBlocked("BUNDLE_UNAVAILABLE_OR_INCOMPLETE") from None\n\n\ndef stage_backup_pair(work_path, outputs_path, destination, *,\n                      approved_artifacts=(), approved=False):\n    """Prepare one inert local bundle, only with separately approved full scope.\n\n    No loose DB, original DB write, executable, dependency installation or\n    runtime registration. The source archives are opened read-only. A failed\n    creation remains inert and must be reconciled, never auto-overwritten.\n    """\n    _require(approved is True, "STAGING_APPROVAL_REQUIRED")\n    try:\n        destination = Path(destination)\n        _require(destination.is_absolute() and destination.suffix == ".ctl-bundle",\n                 "INVALID_STAGE_DESTINATION")\n        for parent in destination.parents:\n            st = parent.lstat()\n            _require(stat.S_ISDIR(st.st_mode)\n                     and not getattr(st, "st_file_attributes", 0) & 0x400,\n                     "INVALID_STAGE_DESTINATION")\n        _require(not os.path.lexists(destination), "STAGE_ALREADY_EXISTS")\n        with zipfile.ZipFile(work_path) as work, zipfile.ZipFile(outputs_path) as outputs:\n            report, private, raw, artifacts = _pair_metadata(work)\n            selected = _output_members(outputs, artifacts)\n            scope = _selected_scope(approved_artifacts, artifacts)\n            _require(scope == set(artifacts), "FULL_ARTIFACT_SCOPE_REQUIRED")\n            # No registration; metadata bytes and outputs are kept unchanged.\n            # No compression to avoid repeated expensive recompression.\n            with destination.open("xb") as stream:\n                with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_STORED) as out:\n                    for name, data in zip((REGISTRY,CATALOG,GUARD),raw):\n                        out.writestr(name,data)\n                    for name in sorted(scope):\n                        with out.open(OUTPUT_ROOT+name,"w") as sink:\n                            _stream_output(outputs,selected[name],artifacts[name],sink)\n                    out.writestr(BUNDLE_MARKER,json.dumps(BUNDLE_STATE,sort_keys=True))\n                stream.flush()\n                os.fsync(stream.fileno())\n        with zipfile.ZipFile(destination) as staged:\n            _verify_staged_bundle(staged, private, raw, scope)\n        return {**report,"status":"INERT_BACKUP_BUNDLE_STAGED",\n                "size_matches":len(scope),"hash_matches":len(scope),"hash_pending":0,\n                "artifact_contents":"ALL_HASH_MATCH","stage_readback":"MATCH",\n                "freshness":"UNVERIFIED","old_writer_retirement":"UNVERIFIED",\n                "authority":"NONE","execution":"LOCKED","migration":"NOT_PERFORMED"}\n    except PreflightBlocked:\n        raise\n    except FileExistsError:\n        raise PreflightBlocked("STAGE_ALREADY_EXISTS") from None\n    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,\n            sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError):\n        raise PreflightBlocked("BUNDLE_UNAVAILABLE_OR_INCOMPLETE") from None\n\n\ndef local_import_main(argv=None):\n    """Local qualification entry point; never register or activate research.\n\n    A whole registered-output scope is an explicit operator choice, not\n    implied by selecting the archives. No network or arbitrary commands.\n    """\n    import argparse\n\n    class Parser(argparse.ArgumentParser):\n        def error(self, message):\n            # Avoid echoing caller-supplied private file paths.\n            self.exit(2, "INVALID_LOCAL_IMPORT_ARGUMENTS\\n")\n\n    parser = Parser(description="Prepare and verify a locked legacy research backup.")\n    parser.add_argument("--work", required=True)\n    inputs = parser.add_mutually_exclusive_group(required=True)\n    inputs.add_argument("--outputs")\n    inputs.add_argument("--reopen", metavar="PRIVATE_CTL_BUNDLE")\n    parser.add_argument("--verify-registered", action="store_true",\n                        help="Approve opaque hashing of all reviewed registered outputs")\n    parser.add_argument("--prepare", metavar="PRIVATE_CTL_BUNDLE")\n    parser.add_argument("--approve-staging", action="store_true")\n    args = parser.parse_args(argv)\n    try:\n        _require(bool(args.prepare) == args.approve_staging,\n                 "STAGING_APPROVAL_REQUIRED")\n        _require(not args.reopen or (not args.prepare and not args.approve_staging),\n                 "INVALID_LOCAL_IMPORT_ARGUMENTS")\n        _require(not (args.prepare or args.reopen) or args.verify_registered,\n                 "FULL_ARTIFACT_SCOPE_REQUIRED")\n        scope = ()\n        if args.verify_registered:\n            with zipfile.ZipFile(args.work) as work:\n                _, _, _, artifacts = _pair_metadata(work)\n                # Explicit local operator approval for this reviewed backup\n                # convention. No unregistered members, source market archive,\n                # or dependency code is selected.\n                scope = tuple(sorted(artifacts))\n        if args.reopen:\n            report = inspect_staged_bundle(args.work, args.reopen, approved_artifacts=scope)\n        elif args.prepare:\n            report = stage_backup_pair(args.work,args.outputs,args.prepare,\n                                       approved_artifacts=scope,approved=True)\n        else:\n            report = inspect_output_backup(args.work,args.outputs,\n                                           approved_artifacts=scope)\n        print(json.dumps(report,sort_keys=True,ensure_ascii=True))\n        return 0\n    except PreflightBlocked as exc:\n        print(json.dumps({"status":"BLOCKED","reason":str(exc),\n                          "authority":"NONE","execution":"LOCKED",\n                          "holdout":"LOCKED","migration":"NOT_PERFORMED"}))\n        return 3\n    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,\n            sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError):\n        print(json.dumps({"status":"BLOCKED","reason":"LOCAL_IMPORT_UNAVAILABLE",\n                          "authority":"NONE","execution":"LOCKED",\n                          "holdout":"LOCKED","migration":"NOT_PERFORMED"}))\n        return 3\n\n\nif __name__ == "__main__":\n    raise SystemExit(local_import_main())\n', 'runner_research_store': '"""Private Lab-owned import store. Import is not execution authority.\nLegacy paths are retained as opaque evidence, never resolved. No market inputs.\n"""\nimport hashlib\nimport json\nimport re\nimport os\nfrom pathlib import Path\nimport sqlite3\nimport stat\nimport zipfile\n\nimport runner_migration_preflight as p\n\nSCHEMA = (\n    "CREATE TABLE metadata (name TEXT PRIMARY KEY, raw BLOB NOT NULL)",\n    "CREATE TABLE artifacts (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, digest TEXT NOT NULL, size INTEGER NOT NULL, raw BLOB NOT NULL)",\n    "CREATE TABLE completed (task TEXT NOT NULL, revision TEXT NOT NULL, owner TEXT NOT NULL, finished TEXT NOT NULL, PRIMARY KEY(task,revision))",\n    "CREATE TABLE checkpoint (id INTEGER PRIMARY KEY CHECK(id=1), raw TEXT NOT NULL)",\n    "CREATE TABLE import_state (id INTEGER PRIMARY KEY CHECK(id=1), phase TEXT NOT NULL CHECK(phase=\'IMPORTED_LOCKED\'))",\n)\n\n\n# Journal is separate from the immutable imported baseline. It accepts only\n# bounded local artificial progress, never arbitrary SQL, paths or science.\nJOURNAL_SCHEMA = "CREATE TABLE lab_events (seq INTEGER PRIMARY KEY, operation_id TEXT NOT NULL UNIQUE, raw TEXT NOT NULL, digest TEXT NOT NULL)"\nMAX_EVENTS = 64\nTERMINAL_SCHEMA = "CREATE TABLE lab_terminals (session_id TEXT PRIMARY KEY, raw TEXT NOT NULL, digest TEXT NOT NULL)"\nMAX_TERMINALS = 15\nCUTOVER_SCHEMA = "CREATE TABLE lab_cutover (id INTEGER PRIMARY KEY CHECK(id=1), raw TEXT NOT NULL, digest TEXT NOT NULL)"\n\ndef _history(raw):\n    p._inspect_database(raw)\n    db = sqlite3.connect(":memory:")\n    try:\n        db.deserialize(raw)\n        db.execute("PRAGMA trusted_schema=OFF")\n        db.execute("PRAGMA query_only=ON")\n        return (db.execute("SELECT checkpoint FROM guard WHERE id=1").fetchone()[0],\n                db.execute("SELECT task,revision,owner,finished FROM completed ORDER BY task,revision").fetchall())\n    finally:\n        db.close()\n\n\ndef _private_path(path):\n    path = Path(path)\n    p._require(path.is_absolute() and path.name == "research_store.sqlite",\n               "INVALID_STORE_PATH")\n    for parent in path.parents:\n        st = parent.lstat()\n        p._require(stat.S_ISDIR(st.st_mode) and\n                   not getattr(st, "st_file_attributes", 0) & 0x400, "INVALID_STORE_PATH")\n    return path\n\n\ndef _readback(db, verify_artifacts):\n    actual = db.execute("SELECT type,sql FROM sqlite_master WHERE name NOT LIKE \'sqlite_%\'").fetchall()\n    base = {("table", sql) for sql in SCHEMA}\n    allowed=base | {("table",JOURNAL_SCHEMA),("table",TERMINAL_SCHEMA),("table",CUTOVER_SCHEMA)}\n    p._require(base <= set(actual) <= allowed, "STORE_SCHEMA")\n    if ("table",CUTOVER_SCHEMA) in actual:\n        cutover = _cutover_read(db)\n        p._require(cutover["baseline"] == _baseline_binding(db), "LAB_CUTOVER_BASELINE_CHANGED")\n    if ("table",TERMINAL_SCHEMA) in actual:\n        _terminals(db)\n    if ("table",JOURNAL_SCHEMA) in actual:\n        _journal(db)\n    p._require(db.execute("SELECT id,phase FROM import_state").fetchall() ==\n               [(1,"IMPORTED_LOCKED")], "STORE_NOT_COMMITTED")\n    meta = dict(db.execute("SELECT name,raw FROM metadata"))\n    p._require(set(meta) == {p.REGISTRY,p.CATALOG,p.GUARD}, "STORE_METADATA")\n    report, _ = p._inspect_metadata(p._json(meta[p.REGISTRY]),p._json(meta[p.CATALOG]),meta[p.GUARD])\n    checkpoint, completed = _history(meta[p.GUARD])\n    p._require(db.execute("SELECT id,raw FROM checkpoint").fetchall() == [(1,checkpoint)]\n               and db.execute("SELECT task,revision,owner,finished FROM completed ORDER BY task,revision").fetchall() == completed,\n               "STORE_HISTORY_CHANGED")\n    catalog = p._json(meta[p.CATALOG])["artifacts"]\n    rows = db.execute("SELECT id,name,digest,size,length(raw) FROM artifacts ORDER BY name").fetchall()\n    p._require(len(rows) == len(catalog), "STORE_ARTIFACTS")\n    for rowid,name,digest,size,length in rows:\n        entry = catalog.get(name)\n        p._require(entry is not None and (digest,size,length) ==\n                   (entry["sha256"],entry["size"],entry["size"]), "STORE_ARTIFACTS")\n        if verify_artifacts:\n            h = hashlib.sha256()\n            with db.blobopen("artifacts","raw",rowid,readonly=True) as blob:\n                while chunk := blob.read(1024*1024):\n                    h.update(chunk)\n            p._require(h.hexdigest() == digest, "STORE_ARTIFACT_CHANGED")\n    return {"status":"LAB_STORE_IMPORTED_LOCKED", "artifact_count":len(rows),\n            "hash_matches":len(rows) if verify_artifacts else 0,\n            "completion_total":report["completion_total"], "checkpoint":"MATCH",\n            "authority":"NONE","execution":"LOCKED","holdout":"LOCKED",\n            "old_writer_retirement":"UNVERIFIED"}\n\n\ndef _import_selected(archive, dest, raw, artifacts, scope, members):\n    checkpoint, completed = _history(raw[2])\n    fd = os.open(dest, os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)\n    os.close(fd)\n    db = sqlite3.connect(dest.as_uri()+"?mode=rw",uri=True,isolation_level=None)\n    try:\n        db.execute("PRAGMA trusted_schema=OFF")\n        db.execute("PRAGMA synchronous=FULL")\n        db.execute("BEGIN IMMEDIATE")\n        for sql in SCHEMA:\n            db.execute(sql)\n        db.executemany("INSERT INTO metadata VALUES (?,?)",zip((p.REGISTRY,p.CATALOG,p.GUARD),raw))\n        db.executemany("INSERT INTO completed VALUES (?,?,?,?)",completed)\n        db.execute("INSERT INTO checkpoint VALUES (1,?)",(checkpoint,))\n        for name in sorted(scope):\n            entry = artifacts[name]\n            cursor = db.execute("INSERT INTO artifacts(name,digest,size,raw) VALUES (?,?,?,zeroblob(?))",\n                                (name,entry["sha256"],entry["size"],entry["size"]))\n            with db.blobopen("artifacts","raw",cursor.lastrowid) as blob:\n                class Sink:\n                    def write(self, chunk):\n                        blob.write(chunk)\n                        return len(chunk)\n                p._stream_output(archive,members[name],entry,Sink())\n        db.execute("INSERT INTO import_state VALUES (1,\'IMPORTED_LOCKED\')")\n        report = _readback(db,True)\n        db.commit()\n    except BaseException:\n        db.rollback()\n        raise\n    finally:\n        db.close()\n    return report\n\n\ndef import_pair(work_path, outputs_path, destination, *, approved=False, approved_artifacts=()):\n    """Import two selected original archives directly; no intermediate bundle."""\n    p._require(approved is True,"STORE_APPROVAL_REQUIRED")\n    try:\n        dest = _private_path(destination)\n        p._require(not os.path.lexists(dest),"STORE_ALREADY_EXISTS")\n        with zipfile.ZipFile(work_path,"r") as work, zipfile.ZipFile(outputs_path,"r") as outputs:\n            _, _, raw, artifacts = p._pair_metadata(work)\n            scope = p._selected_scope(approved_artifacts,artifacts)\n            p._require(scope == set(artifacts),"FULL_ARTIFACT_SCOPE_REQUIRED")\n            members = p._output_members(outputs,artifacts)\n            return _import_selected(outputs,dest,raw,artifacts,scope,members)\n    except p.PreflightBlocked:\n        raise\n    except FileExistsError:\n        raise p.PreflightBlocked("STORE_ALREADY_EXISTS") from None\n    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError,\n            sqlite3.Error,zipfile.BadZipFile,RuntimeError,NotImplementedError):\n        raise p.PreflightBlocked("STORE_UNAVAILABLE_OR_INCOMPLETE") from None\n\n\ndef import_bundle(work_path, bundle_path, destination, *, approved=False, approved_artifacts=()):\n    """One-time explicit import to a NEW Lab-managed SQLite store.\n    Exclusive create; one transaction; a failed file is never reused/overwritten.\n    No registration or activation of scientific jobs.\n    """\n    p._require(approved is True,"STORE_APPROVAL_REQUIRED")\n    try:\n        dest = _private_path(destination)\n        p._require(not os.path.lexists(dest),"STORE_ALREADY_EXISTS")\n        with zipfile.ZipFile(work_path,"r") as work:\n            _, private, raw, artifacts = p._pair_metadata(work)\n        scope = p._selected_scope(approved_artifacts,artifacts)\n        p._require(scope == set(artifacts),"FULL_ARTIFACT_SCOPE_REQUIRED")\n        p._require(Path(bundle_path).suffix == ".ctl-bundle","INVALID_STAGE_DESTINATION")\n        with zipfile.ZipFile(bundle_path,"r") as staged:\n            p._verify_staged_bundle(staged,private,raw,scope)\n            members = p._output_members(staged,artifacts)\n            report = _import_selected(staged, dest, raw, artifacts, scope, members)\n        return report\n    except p.PreflightBlocked:\n        raise\n    except FileExistsError:\n        raise p.PreflightBlocked("STORE_ALREADY_EXISTS") from None\n    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError,\n            sqlite3.Error,zipfile.BadZipFile,RuntimeError,NotImplementedError):\n        raise p.PreflightBlocked("STORE_UNAVAILABLE_OR_INCOMPLETE") from None\n\n\ndef inspect_store(path, *, verify_artifacts=False, include_cutover_phase=False):\n    """Reopen committed Lab-owned data without any Work path or write."""\n    try:\n        path = _private_path(path)\n        p._regular_identity(path.lstat())\n        p._no_sidecars(path)\n        db = sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)\n        try:\n            db.execute("PRAGMA trusted_schema=OFF")\n            db.execute("PRAGMA query_only=ON")\n            db.execute("BEGIN")\n            report = _readback(db,verify_artifacts)\n            if include_cutover_phase:\n                cutover = _cutover_read(db)\n                report["cutover_phase"] = cutover["phase"] if cutover else "NONE"\n            return report\n        finally:\n            db.close()\n    except p.PreflightBlocked:\n        raise\n    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError,\n            sqlite3.Error,RuntimeError,NotImplementedError):\n        raise p.PreflightBlocked("STORE_UNAVAILABLE_OR_INCOMPLETE") from None\n\n\ndef _encoded(value):\n    return json.dumps(value,sort_keys=True,ensure_ascii=True,allow_nan=False,separators=(",",":"))\n\n\ndef _event(value):\n    p._require(type(value) is dict and set(value)=={"operation_id","expected_seq","job_id","kind","step","total","result_digest"},\n               "LAB_EVENT_SCHEMA")\n    p._require(type(value["operation_id"]) is str and re.fullmatch(r"[0-9a-f]{32}",value["operation_id"]) is not None\n               and type(value["job_id"]) is str and re.fullmatch(r"[0-9a-f]{32}",value["job_id"]) is not None,\n               "LAB_EVENT_ID")\n    p._require(type(value["expected_seq"]) is int and 0<=value["expected_seq"]<MAX_EVENTS\n               and type(value["step"]) is int and type(value["total"]) is int\n               and 1<=value["total"]<=8 and 0<=value["step"]<=value["total"], "LAB_EVENT_RANGE")\n    kind=value["kind"]\n    digest=value["result_digest"]\n    p._require((kind=="START" and value["step"]==0 and digest is None)\n               or (kind=="CHECKPOINT" and 0<value["step"]<value["total"] and digest is None)\n               or (kind=="RESULT" and value["step"]==value["total"] and type(digest) is str\n                   and re.fullmatch(r"[0-9a-f]{64}",digest) is not None), "LAB_EVENT_KIND")\n    return value\n\n\ndef _advance(previous, event, completed):\n    if previous is None or previous["kind"]=="RESULT":\n        p._require(event["kind"]=="START" and event["job_id"] not in completed,"LAB_EVENT_ORDER")\n    else:\n        p._require(event["job_id"]==previous["job_id"] and event["total"]==previous["total"]\n                   and event["step"]==previous["step"]+1 and event["kind"]!="START","LAB_EVENT_ORDER")\n    if event["kind"]=="RESULT":\n        completed.add(event["job_id"])\n\n\ndef _journal(db):\n    present=db.execute("SELECT 1 FROM sqlite_master WHERE name=\'lab_events\'").fetchone()\n    if not present:\n        return []\n    rows=db.execute("SELECT seq,operation_id,raw,digest FROM lab_events ORDER BY seq LIMIT ?",(MAX_EVENTS+1,)).fetchall()\n    p._require(len(rows)<=MAX_EVENTS,"LAB_EVENT_LIMIT")\n    events=[]\n    completed=set()\n    previous_digest="0"*64\n    for seq,op,raw,digest in rows:\n        p._require(type(raw) is str and len(raw)<=1024,"LAB_EVENT_SCHEMA")\n        event=_event(p._json(raw))\n        p._require(seq==len(events)+1 and event["expected_seq"]==seq-1\n                   and event["operation_id"]==op and _encoded(event)==raw\n                   and hashlib.sha256((previous_digest+raw).encode("ascii")).hexdigest()==digest,\n                   "LAB_JOURNAL_CHANGED")\n        _advance(events[-1] if events else None,event,completed)\n        events.append(event)\n        previous_digest=digest\n    return events\n\n\ndef progress_status(path, *, authorized):\n    """Local trusted-host read. Return only fixed counters, never imported data."""\n    p._require(authorized() is True,"LAB_ACCESS_DENIED")\n    try:\n        path=_private_path(path)\n        p._regular_identity(path.lstat())\n        p._no_sidecars(path)\n        db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)\n        try:\n            db.execute("PRAGMA trusted_schema=OFF")\n            db.execute("PRAGMA query_only=ON")\n            db.execute("BEGIN")\n            _readback(db,False)\n            events=_journal(db)\n            p._require(authorized() is True,"LAB_ACCESS_DENIED")\n            return _progress(events)\n        finally:\n            db.close()\n    except p.PreflightBlocked:\n        raise\n    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,RuntimeError,RecursionError,OverflowError):\n        raise p.PreflightBlocked("LAB_STORE_UNAVAILABLE") from None\n\n\ndef _progress(events):\n    last=events[-1] if events else None\n    return {"scope":"SYNTHETIC_ONLY","saved_events":len(events),\n            "completed_jobs":sum(e["kind"]=="RESULT" for e in events),\n            "phase":last["kind"] if last else "IDLE",\n            "step":last["step"] if last else 0,"total":last["total"] if last else 0,\n            "execution":"LOCKED","holdout":"LOCKED"}\n\n\ndef save_progress(path, event, *, authorized):\n    """Trusted Lab host only. Fixed artificial events; no scientific authority.\n    Callback must be supplied by host, not a request flag. SQLite serializes\n    competing writers; retries with the exact operation ID are idempotent.\n    """\n    p._require(authorized() is True,"LAB_ACCESS_DENIED")\n    event=_event(event)\n    raw=_encoded(event)\n    try:\n        path=_private_path(path)\n        p._regular_identity(path.lstat())\n        p._no_sidecars(path)\n        db=sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,isolation_level=None,timeout=2)\n        try:\n            db.execute("PRAGMA trusted_schema=OFF")\n            db.execute("PRAGMA synchronous=FULL")\n            db.execute("BEGIN IMMEDIATE")\n            _readback(db,False)\n            p._require(authorized() is True,"LAB_ACCESS_DENIED")\n            events=_journal(db)\n            for prior in events:\n                if prior["operation_id"]==event["operation_id"]:\n                    p._require(_encoded(prior)==raw,"LAB_OPERATION_REBIND")\n                    db.rollback()\n                    return {**_progress(events),"receipt":"REPLAY","operation_seq":prior["expected_seq"]+1}\n            p._require(len(events)<MAX_EVENTS and event["expected_seq"]==len(events),"LAB_EVENT_STALE")\n            _advance(events[-1] if events else None,event,{e["job_id"] for e in events if e["kind"]=="RESULT"})\n            if not db.execute("SELECT 1 FROM sqlite_master WHERE name=\'lab_events\'").fetchone():\n                db.execute(JOURNAL_SCHEMA)\n            last=db.execute("SELECT digest FROM lab_events ORDER BY seq DESC LIMIT 1").fetchone()\n            digest=hashlib.sha256(((last[0] if last else "0"*64)+raw).encode("ascii")).hexdigest()\n            db.execute("INSERT INTO lab_events VALUES (?,?,?,?)",(len(events)+1,event["operation_id"],raw,digest))\n            verified=_journal(db)\n            p._require(authorized() is True,"LAB_ACCESS_DENIED")\n            db.commit()\n            return {**_progress(verified),"receipt":"SAVED","operation_seq":len(verified)}\n        except BaseException:\n            db.rollback()\n            raise\n        finally:\n            db.close()\n    except p.PreflightBlocked:\n        raise\n    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,RuntimeError,RecursionError,OverflowError):\n        raise p.PreflightBlocked("LAB_STORE_UNAVAILABLE") from None\n\n\ndef _terminal(value):\n    p._require(type(value) is dict and set(value)=={"state","completed_cycles","reason","scope",\n        "computation","scientific_evaluation","independent_review","research_access","holdout"},\n        "LAB_TERMINAL_SCHEMA")\n    p._require(value["scope"]=="LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY"\n        and value["computation"]=="SHARED_FIXED_FIXTURE_ONLY"\n        and value["scientific_evaluation"]=="NOT_PERFORMED"\n        and value["independent_review"]=="UNVERIFIED"\n        and value["research_access"]==value["holdout"]=="LOCKED"\n        and type(value["completed_cycles"]) is int and 0<=value["completed_cycles"]<=2\n        and ((value["state"]=="COMPLETE" and value["completed_cycles"]==2 and value["reason"]=="FINITE_CYCLE_BUDGET")\n             or (value["state"]=="STOPPED" and value["reason"]=="EVALUATOR_STOP" and value["completed_cycles"]>=1)\n             or (value["state"]=="STOPPED" and value["reason"] in\n                 ("NO_PROPOSAL","DUPLICATE_QUESTION","REVISION_STOP","FINAL_STOP_FAILED","FINAL_STOP_UNCERTAIN")\n                 and value["completed_cycles"]<=1)), "LAB_TERMINAL_SCOPE")\n    return value\n\n\ndef _terminals(db):\n    if not db.execute("SELECT 1 FROM sqlite_master WHERE name=\'lab_terminals\'").fetchone():\n        return {}\n    rows=db.execute("SELECT session_id,raw,digest FROM lab_terminals ORDER BY session_id LIMIT ?",(MAX_TERMINALS+1,)).fetchall()\n    p._require(len(rows)<=MAX_TERMINALS,"LAB_TERMINAL_LIMIT")\n    result={}\n    for sid,raw,sha in rows:\n        p._require(type(sid) is str and re.fullmatch(r"[0-9a-f]{32}",sid) is not None\n                   and type(raw) is str and len(raw)<=2048,"LAB_TERMINAL_SCHEMA")\n        value=_terminal(p._json(raw))\n        p._require(_encoded(value)==raw and hashlib.sha256(raw.encode("ascii")).hexdigest()==sha,\n                   "LAB_TERMINAL_CHANGED")\n        result[sid]=value\n    return result\n\n\ndef _baseline_binding(db):\n    return p._canonical_digest([(name,hashlib.sha256(raw).hexdigest())\n        for name,raw in db.execute("SELECT name,raw FROM metadata ORDER BY name")])\n\n\ndef store_binding(path, *, require_capacity=False):\n    """Local private identity of the immutable imported baseline."""\n    path=_private_path(path)\n    p._regular_identity(path.lstat())\n    p._no_sidecars(path)\n    db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)\n    try:\n        db.execute("PRAGMA trusted_schema=OFF")\n        db.execute("PRAGMA query_only=ON")\n        db.execute("BEGIN")\n        _readback(db,False)\n        if require_capacity:\n            p._require(len(_terminals(db)) < MAX_TERMINALS,"LAB_TERMINAL_LIMIT")\n        return _baseline_binding(db)\n    finally:\n        db.close()\n\n\ndef saved_terminal_status(path, session_id, value, *, expected_binding):\n    """Trusted local read-only comparison. Never returns private values."""\n    try:\n        path=_private_path(path)\n        p._regular_identity(path.lstat())\n        p._no_sidecars(path)\n        p._require(_hex_id(session_id,32),"LAB_EVENT_ID")\n        raw=_encoded(_terminal(value))\n        db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=2)\n        try:\n            db.execute("PRAGMA trusted_schema=OFF")\n            db.execute("PRAGMA query_only=ON")\n            db.execute("BEGIN")\n            _readback(db,False)\n            p._require(_baseline_binding(db)==expected_binding,"LAB_STORE_BINDING_CHANGED")\n            saved=_terminals(db)\n            p._no_sidecars(path)\n            if session_id not in saved:\n                return "NOT_SAVED"\n            return "SAVED" if _encoded(saved[session_id])==raw else "UNKNOWN"\n        finally:\n            db.close()\n    except Exception:\n        return "UNKNOWN"\n\n\ndef save_terminal(path, session_id, value, *, authorized, expected_binding=None):\n    """Store a trusted fixed synthetic terminal receipt; no new execution grant."""\n    p._require(authorized() is True,"LAB_ACCESS_DENIED")\n    p._require(type(session_id) is str and re.fullmatch(r"[0-9a-f]{32}",session_id) is not None,"LAB_EVENT_ID")\n    raw=_encoded(_terminal(value))\n    try:\n        path=_private_path(path)\n        p._regular_identity(path.lstat())\n        p._no_sidecars(path)\n        db=sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,isolation_level=None,timeout=2)\n        try:\n            db.execute("PRAGMA trusted_schema=OFF")\n            db.execute("PRAGMA synchronous=FULL")\n            db.execute("BEGIN IMMEDIATE")\n            _readback(db,False)\n            p._require(authorized() is True,"LAB_ACCESS_DENIED")\n            p._require(expected_binding is None or _baseline_binding(db)==expected_binding,"LAB_STORE_BINDING_CHANGED")\n            saved=_terminals(db)\n            if session_id in saved:\n                p._require(_encoded(saved[session_id])==raw,"LAB_TERMINAL_REBIND")\n                db.rollback()\n                return {"receipt":"REPLAY","saved_terminals":len(saved),"execution":"LOCKED"}\n            p._require(len(saved)<MAX_TERMINALS,"LAB_TERMINAL_LIMIT")\n            if not db.execute("SELECT 1 FROM sqlite_master WHERE name=\'lab_terminals\'").fetchone():\n                db.execute(TERMINAL_SCHEMA)\n            db.execute("INSERT INTO lab_terminals VALUES (?,?,?)",\n                       (session_id,raw,hashlib.sha256(raw.encode("ascii")).hexdigest()))\n            verified=_terminals(db)\n            p._require(authorized() is True,"LAB_ACCESS_DENIED")\n            db.commit()\n            return {"receipt":"SAVED","saved_terminals":len(verified),"execution":"LOCKED"}\n        except BaseException:\n            db.rollback()\n            raise\n        finally:\n            db.close()\n    except p.PreflightBlocked:\n        raise\n    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,RuntimeError,RecursionError,OverflowError):\n        raise p.PreflightBlocked("LAB_STORE_UNAVAILABLE") from None\n\n\n# Authority transition contract. The only possible new remote state is a\n# generation-1 LOCKED fence, never a scientific grant. No network here.\ndef _hex_id(value, size):\n    return type(value) is str and re.fullmatch("[0-9a-f]{%d}"%size,value) is not None\n\n\ndef _idle_legacy(value):\n    return (type(value) is dict and type(value.get("schema_version")) is int\n            and value["schema_version"]==1 and value.get("status")=="idle"\n            and "owner" in value and value["owner"] is None\n            and value.get("task_ids")==[] and "expires_utc" in value and value["expires_utc"] is None)\n\n\ndef _fence(intent):\n    return {"schema_version":2,"status":"fenced_locked","generation":1,\n            "cutover_id":intent["cutover_id"],"owner":None,"task_ids":[],\n            "expires_utc":None,"research_access":"LOCKED","holdout":"LOCKED"}\n\n\ndef _cutover_read(db):\n    if not db.execute("SELECT 1 FROM sqlite_master WHERE name=\'lab_cutover\'").fetchone():\n        return None\n    rows=db.execute("SELECT id,raw,digest FROM lab_cutover").fetchall()\n    p._require(len(rows)==1 and rows[0][0]==1,"LAB_CUTOVER_RECORD")\n    _,raw,sha=rows[0]\n    p._require(type(raw) is str and len(raw)<=2048 and _hex_id(sha,64),"LAB_CUTOVER_RECORD")\n    value=p._json(raw)\n    p._require(type(value) is dict and set(value)=={"cutover_id","baseline","legacy_blob","legacy_digest",\n        "retirement_digest","phase","fenced_blob"} and _encoded(value)==raw\n        and hashlib.sha256(raw.encode("ascii")).hexdigest()==sha,"LAB_CUTOVER_RECORD")\n    p._require(_hex_id(value["cutover_id"],32) and _hex_id(value["baseline"],64)\n        and _hex_id(value["legacy_blob"],40) and _hex_id(value["legacy_digest"],64)\n        and _hex_id(value["retirement_digest"],64)\n        and ((value["phase"] in ("PREPARED","REQUESTED") and value["fenced_blob"] is None)\n             or (value["phase"]=="FENCED_LOCKED" and _hex_id(value["fenced_blob"],40)\n                 and value["fenced_blob"]!=value["legacy_blob"])),"LAB_CUTOVER_RECORD")\n    return value\n\n\ndef _cutover_write(db,value):\n    raw=_encoded(value)\n    if not db.execute("SELECT 1 FROM sqlite_master WHERE name=\'lab_cutover\'").fetchone():\n        db.execute(CUTOVER_SCHEMA)\n    db.execute("INSERT INTO lab_cutover VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET raw=excluded.raw,digest=excluded.digest",\n               (raw,hashlib.sha256(raw.encode("ascii")).hexdigest()))\n    p._require(_cutover_read(db)==value,"LAB_CUTOVER_RECORD")\n\n\ndef _cutover_tx(path, action):\n    path=_private_path(path)\n    p._regular_identity(path.lstat())\n    p._no_sidecars(path)\n    db=sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,isolation_level=None,timeout=2)\n    try:\n        db.execute("PRAGMA trusted_schema=OFF")\n        db.execute("PRAGMA synchronous=FULL")\n        db.execute("BEGIN IMMEDIATE")\n        _readback(db,False)\n        value=action(db,_cutover_read(db))\n        db.commit()\n        return value\n    except BaseException:\n        db.rollback()\n        raise\n    finally:\n        db.close()\n\n\ndef prepare_cutover(path, *, cutover_id, legacy_blob, legacy, retirement_digest, authorized, retired):\n    """Record immutable local intent; no remote mutation, no authority.\n    Trusted host callbacks must independently validate retirement evidence.\n    An idle shared lease or an archived released guard alone is insufficient.\n    """\n    p._require(authorized() is True and retired(retirement_digest) is True,"LAB_CUTOVER_CONSENT")\n    p._require(_hex_id(cutover_id,32) and _hex_id(legacy_blob,40)\n               and _hex_id(retirement_digest,64) and _idle_legacy(legacy),"LAB_CUTOVER_LEGACY")\n    def action(db,prior):\n        p._require(authorized() is True and retired(retirement_digest) is True,"LAB_CUTOVER_CONSENT")\n        value=dict(cutover_id=cutover_id,baseline=_baseline_binding(db),legacy_blob=legacy_blob,\n                   legacy_digest=p._canonical_digest(legacy),retirement_digest=retirement_digest,\n                   phase="PREPARED",fenced_blob=None)\n        if prior is not None:\n            p._require(prior==value,"LAB_CUTOVER_ALREADY_BOUND")\n        else:\n            _cutover_write(db,value)\n        return _fence(value)\n    return _cutover_tx(path,action)\n\n\ndef cutover_status(path):\n    """Read-only local state; no private identity hashes returned."""\n    path=_private_path(path)\n    p._regular_identity(path.lstat())\n    p._no_sidecars(path)\n    db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)\n    try:\n        db.execute("PRAGMA trusted_schema=OFF")\n        db.execute("PRAGMA query_only=ON")\n        db.execute("BEGIN")\n        _readback(db,False)\n        prior=_cutover_read(db)\n        return {"phase":prior["phase"] if prior else "NONE",\n                "authority":"NONE","execution":"LOCKED","holdout":"LOCKED"}\n    finally:\n        db.close()\n\n\ndef fence_once(path, *, observe, compare_and_swap, authorized, retired):\n    """One trusted-host CAS attempt. Intent precedes mutation, no retry.\n    observe() returns (blob_sha, record); compare_and_swap(expected_blob,record)\n    must be an atomic CAS. Neither callback is supplied by an AI request.\n    Actual deployment binding is deliberately absent.\n    """\n    def request(db,prior):\n        p._require(prior is not None and prior["phase"]=="PREPARED","LAB_CUTOVER_NO_RETRY")\n        p._require(authorized() is True and retired(prior["retirement_digest"]) is True\n                   and _baseline_binding(db)==prior["baseline"],"LAB_CUTOVER_CONSENT")\n        blob,record=observe()\n        p._require(blob==prior["legacy_blob"] and _idle_legacy(record)\n                   and p._canonical_digest(record)==prior["legacy_digest"],"LAB_CUTOVER_STALE")\n        p._require(authorized() is True and retired(prior["retirement_digest"]) is True,"LAB_CUTOVER_CONSENT")\n        value=dict(prior,phase="REQUESTED")\n        _cutover_write(db,value)\n        return value\n    intent=_cutover_tx(path,request)\n    p._require(authorized() is True and retired(intent["retirement_digest"]) is True,"LAB_CUTOVER_CONSENT")\n    # A lost response leaves REQUESTED and may only be reconciled by observation.\n    compare_and_swap(intent["legacy_blob"],_fence(intent))\n    return reconcile_fence(path,observe=observe,authorized=authorized,retired=retired)\n\n\ndef reconcile_fence(path, *, observe, authorized, retired):\n    """No CAS or computation on recovery; verify an exact observed fence."""\n    def reconcile(db,prior):\n        p._require(prior is not None and prior["phase"] in ("REQUESTED","FENCED_LOCKED"),"LAB_CUTOVER_NOT_REQUESTED")\n        p._require(authorized() is True and retired(prior["retirement_digest"]) is True\n                   and _baseline_binding(db)==prior["baseline"],"LAB_CUTOVER_CONSENT")\n        blob,record=observe()\n        p._require(_hex_id(blob,40) and blob!=prior["legacy_blob"]\n                   and p._canonical_digest(record)==p._canonical_digest(_fence(prior)),"LAB_CUTOVER_UNCERTAIN")\n        p._require(authorized() is True and retired(prior["retirement_digest"]) is True,"LAB_CUTOVER_CONSENT")\n        if prior["phase"]=="FENCED_LOCKED":\n            p._require(prior["fenced_blob"]==blob,"LAB_CUTOVER_FENCE_CHANGED")\n        else:\n            _cutover_write(db,dict(prior,phase="FENCED_LOCKED",fenced_blob=blob))\n        return {"phase":"FENCED_LOCKED","authority":"NONE","execution":"LOCKED","holdout":"LOCKED"}\n    return _cutover_tx(path,reconcile)\n', 'runner_hlt_v2_wire': '"""Version 2 wire codec for the frozen fixed synthetic HLT profile.\n\nSource candidate only; not yet included in the signed desktop bundle.\nNo network, journal mutation, grant, or automatic v1 fallback.\nThe existing v1 codec and stage semantic digest are unchanged.\n"""\nimport hashlib\nimport hmac\nimport json\nimport re\nimport runner_hlt_wire as legacy\n\nPROFILE = "3867576122e5775d84b4084f80399326696ca36e25f59a8250ca1111d285a22a"\nLIMIT = 65536\nPAYLOAD_LIMIT = 32768\nREQUEST_FIELDS = legacy.FIELDS | {"profile_sha256"}\nRESPONSE_FIELDS = (REQUEST_FIELDS - {"issued"}) | {"request_sha256"}\n\n\ndef _validate(value, depth=0):\n    if type(value) in (dict, list):\n        depth += 1\n        if depth > 32:\n            raise ValueError("MALFORMED:DEPTH")\n        if type(value) is dict:\n            for key, item in value.items():\n                if type(key) is not str:\n                    raise ValueError("MALFORMED:KEY")\n                key.encode("utf-8", "strict")\n                _validate(item, depth)\n        else:\n            for item in value:\n                _validate(item, depth)\n    elif type(value) is str:\n        value.encode("utf-8", "strict")\n    elif type(value) is int:\n        if not -(2**63) <= value < 2**63:\n            raise ValueError("MALFORMED:INT64")\n    elif value is not None and type(value) is not bool:\n        raise ValueError("MALFORMED:TYPE")\n\n\ndef canonical(value):\n    _validate(value)\n    return json.dumps(value, ensure_ascii=False, sort_keys=True,\n                      separators=(",", ":"), allow_nan=False).encode("utf-8")\n\n\ndef decode(raw):\n    if type(raw) is not bytes or not 0 < len(raw) <= LIMIT:\n        raise ValueError("CAPACITY:FRAME")\n    text = raw.decode("utf-8", "strict")\n    depth = 0\n    quoted = escaped = False\n    for char in text:\n        if quoted:\n            if escaped:\n                escaped = False\n            elif char == chr(92):\n                escaped = True\n            elif char == \'"\':\n                quoted = False\n        elif char == \'"\':\n            quoted = True\n        elif char in "[{":\n            depth += 1\n            if depth > 32:\n                raise ValueError("MALFORMED:DEPTH")\n        elif char in "]}":\n            depth -= 1\n            if depth < 0:\n                raise ValueError("MALFORMED:DEPTH")\n    obj = json.loads(text, object_pairs_hook=legacy._object,\n                     parse_constant=legacy._invalid_constant)\n    if type(obj) is not dict or canonical(obj) != raw:\n        raise ValueError("MALFORMED:CANONICAL")\n    return obj\n\n\ndef _hex(value, length):\n    return type(value) is str and re.fullmatch("[0-9a-f]{%d}" % length, value) is not None\n\n\ndef _domain(name, value):\n    return ("CQ01-HLT-V2-" + name).encode("ascii") + bytes([0]) + canonical(value)\n\n\ndef request_digest(unsigned):\n    return hashlib.sha256(_domain("REQUEST-ID", unsigned)).hexdigest()\n\n\ndef journal_result_digest(value):\n    return hashlib.sha256(_domain("JOURNAL-RESULT", value)).hexdigest()\n\n\ndef _mac(key, role, value):\n    if type(key) is not bytes or len(key) != 32:\n        raise ValueError("UNAUTHENTICATED:KEY")\n    return hmac.new(key, _domain(role.upper(), value), hashlib.sha256).hexdigest()\n\n\ndef _verify(raw, role, key, pairing_id, session_id):\n    obj = decode(raw)\n    fields = REQUEST_FIELDS if role == "request" else RESPONSE_FIELDS\n    if set(obj) != fields or not _hex(obj.get("mac"), 64):\n        raise ValueError("MALFORMED:ENVELOPE")\n    unsigned = dict(obj)\n    mac = unsigned.pop("mac")\n    if not hmac.compare_digest(mac, _mac(key, role, unsigned)):\n        raise ValueError("UNAUTHENTICATED:MAC")\n    if type(unsigned["v"]) is not int or unsigned["v"] != 2 or unsigned["kind"] != role:\n        raise ValueError("MALFORMED:VERSION_ROLE")\n    if unsigned["profile_sha256"] != PROFILE:\n        raise ValueError("PROFILE_MISMATCH")\n    if (not _hex(pairing_id, 32) or not _hex(session_id, 32)\n            or unsigned["pairing_id"] != pairing_id or unsigned["session_id"] != session_id\n            or not _hex(unsigned["request_id"], 32)\n            or type(unsigned["op"]) is not str or unsigned["op"] not in legacy.OPS\n            or type(unsigned["body"]) is not dict):\n        raise ValueError("MALFORMED:BINDING")\n    return unsigned\n\n\ndef verify_request(raw, *, key, pairing_id, session_id, now):\n    unsigned = _verify(raw, "request", key, pairing_id, session_id)\n    if (type(now) is not int or type(unsigned["issued"]) is not int\n            or not 0 < unsigned["issued"] < 2**63\n            or abs(now - unsigned["issued"]) > 60):\n        raise ValueError("STALE:ISSUED")\n    # Reuse existing typed HLT v1 operation and stage envelope validation.\n    legacy._body(unsigned["op"], unsigned["seq"], unsigned["body"])\n    if unsigned["op"] == "tick":\n        decision = unsigned["body"]["response"]\n        if decision is not None and len(canonical(decision["payload"])) > PAYLOAD_LIMIT:\n            raise ValueError("CAPACITY:PAYLOAD")\n    return unsigned\n\n\ndef sign(unsigned, role, *, key):\n    if role not in ("request", "response") or "mac" in unsigned:\n        raise ValueError("MALFORMED:SIGN_ROLE")\n    raw = canonical(dict(unsigned, mac=_mac(key, role, unsigned)))\n    if len(raw) > LIMIT:\n        raise ValueError("CAPACITY:FRAME")\n    return raw\n\n\ndef verify_response(raw, request, *, key, pairing_id, session_id):\n    response = _verify(raw, "response", key, pairing_id, session_id)\n    if (response["request_id"] != request["request_id"]\n            or response["request_sha256"] != request_digest(request)\n            or response["op"] != request["op"]\n            or type(response["seq"]) is not type(request["seq"])\n            or response["seq"] != request["seq"]):\n        raise ValueError("MALFORMED:RESPONSE_BINDING")\n    # Response-body semantics and pin/grant checks belong to G2/G4.\n    return response\n', 'runner_hlt_v2_contract': '"""Version 2 contract confirmation and local pin storage.\n\nSource candidate only; no automatic pairing, grant creation or activation.\nA verified contract is not execution authority. Callers must supply an\nexisting trusted key and separately enforce current execution consent.\n"""\nimport hashlib\nimport hmac\nimport os\nimport secrets\nimport stat\nfrom runner_job_controller import _directory\nimport runner_hlt_v2_wire as codec\n\nPROTOCOL="CQ01-HLT-V2-NEGOTIATION"\nCONFIRM="CQ01-HLT-V2-CONFIRM"\nRECONNECT="CQ01-HLT-V2-RECONNECT"\nPROFILE={"id":"CQ01-P1-UTF8-C32K","sha256":codec.PROFILE}\nNAME="hlt_v2_contract_candidate.local.json"\n\ndef require(ok):\n    if not ok:raise ValueError("PROFILE_MISMATCH:CONTROL")\n\ndef digest(value):\n    return hashlib.sha256(codec.canonical(value)).hexdigest()\n\ndef tag(key,domain,body):\n    require(type(key) is bytes and len(key)==32)\n    return hmac.new(key,domain.encode("ascii")+b"\\0"+codec.canonical(body),\n                    hashlib.sha256).hexdigest()\n\ndef offer(nonce):\n    require(codec._hex(nonce,32))\n    return dict(schema=1,protocol=PROTOCOL,role="LAB",nonce=nonce,profiles=[dict(PROFILE)])\n\ndef transcript(hub,lab,pairing,session):\n    for obj,role in ((hub,"HUB"),(lab,"LAB")):\n        require(type(obj) is dict and set(obj)=={"schema","protocol","role","nonce","profiles"})\n        require(type(obj["schema"]) is int and obj["schema"]==1 and obj["protocol"]==PROTOCOL\n                and obj["role"]==role and codec._hex(obj["nonce"],32) and obj["profiles"]==[PROFILE])\n    require(codec._hex(pairing,32) and codec._hex(session,32) and hub["nonce"]!=lab["nonce"])\n    return dict(schema=1,protocol=PROTOCOL,pairing_id=pairing,session_id=session,\n                hub_offer_sha256=digest(hub),lab_offer_sha256=digest(lab),\n                profile=dict(PROFILE),authority="NOT_ESTABLISHED",production_execution=False)\n\ndef confirmation(key,role,t):\n    require(role in ("HUB","LAB"))\n    body=dict(domain=CONFIRM,role=role,transcript_sha256=digest(t))\n    return dict(body,mac=tag(key,CONFIRM,body))\n\ndef check_proof(actual,expected):\n    require(type(actual) is dict and set(actual)==set(expected)\n            and all(type(actual[k]) is type(v) and actual[k]==v for k,v in expected.items() if k!="mac")\n            and codec._hex(actual.get("mac"),64) and hmac.compare_digest(actual["mac"],expected["mac"]))\n\ndef candidate(key,hub,lab,pairing,session,hc,lc):\n    t=transcript(hub,lab,pairing,session)\n    check_proof(hc,confirmation(key,"HUB",t))\n    check_proof(lc,confirmation(key,"LAB",t))\n    body=dict(schema=1,role="LAB",hub=hub,lab=lab,hub_confirmation=hc,lab_confirmation=lc,\n              contract=dict(transcript=t,contract_sha256=digest(t),state="CONFIRMED",\n                            authority="NOT_ESTABLISHED",production_execution=False))\n    return codec.decode(codec.canonical(dict(body=body,sha256=digest(body))))\n\ndef validate(record,key,pairing,session):\n    require(type(record) is dict and set(record)=={"body","sha256"} and digest(record["body"])==record["sha256"])\n    b=record["body"]\n    expected=candidate(key,b["hub"],b["lab"],pairing,session,b["hub_confirmation"],b["lab_confirmation"])\n    require(codec.canonical(record)==codec.canonical(expected))\n    return expected\n\ndef read_pin(root,key,pairing,session):\n    path=_directory(root)/NAME\n    info=path.lstat()\n    require(stat.S_ISREG(info.st_mode) and not path.is_symlink()\n            and not (getattr(info,\'st_file_attributes\',0)&0x400))\n    with path.open("rb") as stream:raw=stream.read(codec.LIMIT+1)\n    return validate(codec.decode(raw),key,pairing,session)\n\ndef save_pin(root,key,pairing,session,record):\n    expected=validate(record,key,pairing,session)\n    path=_directory(root)/NAME\n    try:\n        with path.open("xb") as stream:\n            stream.write(codec.canonical(expected));stream.flush();os.fsync(stream.fileno())\n    except FileExistsError:\n        pass\n    require(read_pin(root,key,pairing,session)==expected)\n    return expected\n\ndef proof(root,key,pairing,session,challenge):\n    require(codec._hex(challenge,32))\n    p=read_pin(root,key,pairing,session)\n    body=dict(domain=RECONNECT,role="LAB",challenge=challenge,\n              contract_sha256=p["body"]["contract"]["contract_sha256"])\n    return dict(body,mac=tag(key,RECONNECT,body))\n\nclass Connection:\n    def __init__(self,root,key,pairing,session):\n        self.root=root;self.key=key;self.pairing=pairing;self.session=session\n        self.invalidate()\n\n    def invalidate(self):\n        self.challenge=None;self.verified=None\n\n    def begin(self):\n        self.invalidate();self.challenge=secrets.token_hex(16)\n        return self.challenge\n\n    def accept(self,peer):\n        challenge=self.challenge\n        self.invalidate()\n        require(challenge is not None)\n        pin=read_pin(self.root,self.key,self.pairing,self.session)\n        sha=pin["body"]["contract"]["contract_sha256"]\n        body=dict(domain=RECONNECT,role="HUB",challenge=challenge,contract_sha256=sha)\n        check_proof(peer,dict(body,mac=tag(self.key,RECONNECT,body)))\n        self.verified=sha\n        return self.read()\n\n    def read(self):\n        p=read_pin(self.root,self.key,self.pairing,self.session)\n        require(self.verified is not None and p["body"]["contract"]["contract_sha256"]==self.verified)\n        return dict(profile_sha256=codec.PROFILE,contract_sha256=self.verified,\n                    pairing_id=self.pairing,session_id=self.session)\n', 'runner_hlt_v2_plan': '"""Pure projection for the fixed synthetic HLT v2 scope.\n\nNo filesystem, SQLite or scientific computation. Trusted typed validators\nand a fixed expected fixture result are supplied by the host. No authority\nis created here. Source candidate only; not in the desktop bundle.\n"""\nimport hashlib\nimport threading\nimport json\nfrom types import SimpleNamespace\n\nimport runner_hlt_v2_wire as codec\nimport runner_synthetic_cycles as cycles\n\nFILES = frozenset(\n    [cycles.SESSION, cycles.REVOKED, "synthetic_cycle_terminal.local.json",\n     "synthetic_cycle_fixture.local.json", "synthetic_cycle_fixture_claim.local.json"]\n    + [f"synthetic_cycle_{n:02d}/{stage}.local.json"\n       for n in (1, 2) for stage in ("plan","critique","revision","reassess","analysis")]\n)\n\n\ndef snapshot_digest(records):\n    if type(records) is not dict or not set(records) <= FILES:\n        raise ValueError("MALFORMED:SNAPSHOT")\n    for name, raw in records.items():\n        if type(raw) is not bytes:\n            raise ValueError("MALFORMED:RECORD")\n        codec.decode(raw)\n    return hashlib.sha256(codec.canonical(\n        {name: hashlib.sha256(raw).hexdigest() for name,raw in records.items()}\n    )).hexdigest()\n\n\ndef _envelope(req, body):\n    return dict(v=2, kind="response", pairing_id=req["pairing_id"],\n        session_id=req["session_id"], profile_sha256=codec.PROFILE,\n        request_id=req["request_id"], request_sha256=codec.request_digest(req),\n        op=req["op"], seq=req["seq"], body=body)\n\n\ndef _capacity(req, result, key):\n    direct = codec.sign(_envelope(req,result),"response",key=key)\n    # The authenticated receipt request has a separate ID; its hex length\n    # is fixed. The embedded digest is the mutation request\'s exact digest.\n    receipt_req = dict(req,op="receipt",seq=None,body={\n        "seq":req["seq"],"request_sha256":codec.request_digest(req)})\n    body=dict(state="FOUND",seq=req["seq"],\n              request_sha256=codec.request_digest(req),result=result)\n    receipt=codec.sign(_envelope(receipt_req,body),"response",key=key)\n    if len(codec.canonical(result))>codec.LIMIT:\n        raise ValueError("CAPACITY:JOURNAL_RESULT")\n    return max(len(direct),len(receipt))\n\n\ndef project(records, session, runtime, request, *, now, authorized, key,\n            fixed_result_bound=None):\n    """Pure candidate plan: return bytes/effects, never execute them.\n\n    runtime must be the isolated trusted extracted fixture validators, not\n    arbitrary callbacks. The only result schema supported is the fixed\n    existing pilot result, independently checked by the real kernel.\n    """\n    base = snapshot_digest(records)\n    if authorized is not True or type(now) is not int:\n        raise ValueError("UNAUTHORIZED")\n    if request["profile_sha256"] != codec.PROFILE or request["op"]!="tick":\n        raise ValueError("PROFILE_MISMATCH")\n    if codec.decode(records[cycles.SESSION])!=session:\n        raise ValueError("STALE:SESSION")\n    if not session["issued"]<=now<session["expires"] or cycles.REVOKED in records:\n        raise ValueError("UNAUTHORIZED")\n    if codec.verify_request(codec.sign(request,"request",key=key),key=key,\n            pairing_id=request["pairing_id"],session_id=session["session_id"],now=now)!=request:\n        raise ValueError("MALFORMED:REQUEST")\n\n    state=dict(records)\n    effects=[]\n    compute_intents=[]\n    class VPath:\n        def __init__(self,name=""): self.name=name\n        def __truediv__(self,part):\n            return VPath((self.name+"/" if self.name else "")+part)\n        def exists(self): return self.name in state\n        def mkdir(self,exist_ok=False):\n            if self.name not in ("synthetic_cycle_01","synthetic_cycle_02"):\n                raise ValueError("MALFORMED:PATH")\n    def read(path):\n        return codec.decode(state[path.name])\n    def once(path,value):\n        if path.name not in FILES:\n            raise ValueError("MALFORMED:PATH")\n        if path.name in state:\n            raise FileExistsError(path.name)\n        raw=codec.canonical(value)\n        if len(raw)>codec.LIMIT:raise ValueError("CAPACITY:RECORD")\n        state[path.name]=raw\n        effects.append((path.name,raw))\n    def bounded_compute():\n        if fixed_result_bound is None:\n            raise ValueError("UNSUPPORTED_CAPABILITY:RESULT_BOUND")\n        # Exact fixed result is the only supported bound in this profile.\n        expected=runtime["pilot_expected"]()\n        if codec.canonical(fixed_result_bound)!=codec.canonical(expected):\n            raise ValueError("UNSUPPORTED_CAPABILITY:RESULT_BOUND")\n        compute_intents.append("FIXED_COMPUTATION")\n        return codec.decode(codec.canonical(expected))\n    io=SimpleNamespace(directory=lambda path:path,read=read,once=once,\n                       exists=lambda path:path.exists(),mkdir=lambda path:path.mkdir(exist_ok=True),\n                       encode_decision=lambda value:json.dumps(value,ensure_ascii=False))\n    rt=dict(runtime,pilot_compare=bounded_compute)\n    def run(answer):\n        return cycles.tick(VPath(),session,rt,now=lambda:now,authorized=lambda _:authorized,\n                    execution_lock=threading.Lock(),response=answer,record_io=io)\n    result=run(request["body"]["response"])\n    if result["state"]=="STOPPED" and "reason" not in result:\n        result=dict(result,reason="STOP_REASON_UNAVAILABLE")\n    maximum=_capacity(request,result,key)\n    planned=tuple(effects)\n    intents=tuple(compute_intents)\n    # Lookahead is pure; only the first transition\'s effects are returned.\n    # Use a worst-case two-digit mutation sequence for the next tick wrapper.\n    later=result\n    next_req=dict(request,seq=40,request_id="f"*32,body={"response":None})\n    for _ in range(3):\n        if later["state"]!="SAVED":break\n        later=run(None)\n        maximum=max(maximum,_capacity(next_req,later,key))\n    else:\n        if later["state"]=="SAVED":raise ValueError("UNSUPPORTED_CAPABILITY:LOOKAHEAD")\n    return dict(snapshot_sha256=base,request_sha256=codec.request_digest(request),\n                result=result,writes=planned,compute_intents=intents,\n                max_envelope=maximum,next_state=later["state"])\n\n\ndef revalidate(plan, records, request, *, authorized):\n    if authorized is not True:\n        raise ValueError("UNAUTHORIZED")\n    if (snapshot_digest(records)!=plan["snapshot_sha256"]\n            or codec.request_digest(request)!=plan["request_sha256"]):\n        raise ValueError("STALE:PLAN")\n    return True\n', 'runner_hlt_v2_validators': '"""Explicit HLT v2 capacity policy for the existing stage validators.\n\nOnly a trusted host chooses the frozen policy; model payloads cannot select\nit. Semantic checks, fixed research scope, budgets and hashes remain in the\nshared existing functions. Legacy callers omit the optional capacity argument.\nNot included in the released desktop bundle yet.\n"""\nfrom functools import partial\nimport runner_hlt_v2_wire as wire\n\nclass _Capacity:\n    raw_limit=wire.LIMIT\n\n    @staticmethod\n    def check_payload(value):\n        if type(value) is not dict:\n            raise ValueError("MALFORMED:PAYLOAD")\n        if len(wire.canonical(value))>wire.PAYLOAD_LIMIT:\n            raise ValueError("CAPACITY:PAYLOAD")\n\nPOLICY=_Capacity()\nPOLICY_FUNCTIONS=("plan_validate","plan_review","critique_evaluate","revision_evaluate",\n                  "reassess_evaluate","pilot_analysis_evaluate","critique_record",\n                  "revision_record","reassess_record")\n\ndef bind_runtime(runtime):\n    bound=dict(runtime)\n    for name in POLICY_FUNCTIONS:\n        bound[name]=partial(runtime[name],capacity=POLICY)\n    return bound\n', 'runner_hlt_v2_journal': '"""Version 2 engineering journal; not installed or connected to scientific DB.\n\nReuses the legacy SQLite connection safety and durable ledger transaction shape.\nA separate file and explicit profile identity prevent implicit migration.\nCaller must hold the trusted transition/mutation lock across snapshot, claim\nand execution. Cross-resource atomicity is NOT provided by SQLite alone.\n"""\nimport os\nimport runner_hlt_journal as old\nimport runner_hlt_v2_wire as codec\nimport runner_hlt_v2_plan as planner\n\nNAME="hlt_v2_candidate.local.sqlite3"\n\n\ndef _path(root):\n    return old._directory(root)/NAME\n\n\ndef _connection(root, *, write=False):\n    return old._connection_path(_path(root),write=write)\n\n\ndef provision(root,pairing,session,ceiling,*,profile,contract_sha256):\n    if profile!=codec.PROFILE or not old._hex(contract_sha256,64) or not old._hex(pairing,32) or not old._hex(session,32) or not old._count(ceiling):\n        raise ValueError("PROFILE_MISMATCH")\n    fd=os.open(_path(root),os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)\n    os.close(fd)\n    with _connection(root,write=True) as db:\n        db.execute("CREATE TABLE identity (pairing TEXT, session TEXT, profile TEXT, contract_sha TEXT, ceiling INTEGER, last_clock INTEGER)")\n        db.execute("INSERT INTO identity VALUES (?,?,?,?,?,0)",(pairing,session,profile,contract_sha256,ceiling))\n        db.execute("CREATE TABLE seen_request (request_id TEXT PRIMARY KEY, issued INTEGER NOT NULL)")\n        db.execute("CREATE TABLE replay_clock (last_clock INTEGER NOT NULL)")\n        db.execute("INSERT INTO replay_clock VALUES (0)")\n        db.execute("CREATE TABLE control (stopped INTEGER NOT NULL)")\n        db.execute("INSERT INTO control VALUES (0)")\n        db.execute("CREATE TABLE mutation (seq INTEGER PRIMARY KEY, request_id TEXT UNIQUE NOT NULL, request_sha TEXT NOT NULL, snapshot_sha TEXT NOT NULL, expected_result_sha TEXT NOT NULL, receipt BLOB, receipt_sha TEXT)")\n\n\ndef _inspect(db,pairing,session,profile,contract_sha256):\n    if profile!=codec.PROFILE or not old._hex(contract_sha256,64):raise ValueError("PROFILE_MISMATCH")\n    identity=db.execute("SELECT pairing,session,profile,contract_sha,ceiling,last_clock FROM identity").fetchall()\n    if len(identity)!=1 or identity[0][:4]!=(pairing,session,profile,contract_sha256):\n        raise ValueError("PROFILE_MISMATCH")\n    ceiling,clock=identity[0][4:]\n    if not old._count(ceiling) or type(clock) is not int or clock<0:\n        raise ValueError("UNCERTAIN_COMMIT:IDENTITY")\n    rows=db.execute("SELECT seq,request_id,request_sha,snapshot_sha,expected_result_sha,receipt,receipt_sha FROM mutation ORDER BY seq").fetchall()\n    if len(rows)>ceiling:raise ValueError("UNCERTAIN_COMMIT:CEILING")\n    for i,(seq,rid,sha,snap,expected,raw,saved) in enumerate(rows,1):\n        if seq!=i or not old._hex(rid,32) or not all(old._hex(x,64) for x in (sha,snap,expected)):\n            raise ValueError("UNCERTAIN_COMMIT:LEDGER")\n        if raw is None:\n            if saved is not None or i!=len(rows):raise ValueError("UNCERTAIN_COMMIT:PENDING")\n        elif type(raw) is not bytes or codec.journal_result_digest(codec.decode(raw))!=saved or saved!=expected:\n            raise ValueError("UNCERTAIN_COMMIT:RESULT")\n    return ceiling,clock,rows\n\n\ndef _binding(req):\n    return req["pairing_id"],req["session_id"],req["profile_sha256"]\n\n\ndef claim(root,req,plan,*,snapshot,now,authorized,contract_sha256):\n    """Commit once, rechecking the trusted snapshot and grant in the transaction.\n\n    Snapshot callback must be read-only, under caller\'s transition lock.\n    Security freshness bookkeeping remains a distinct G4 integration task.\n    """\n    if req["op"]!="tick" or not old._count(req["seq"]) or not old._hex(req["request_id"],32):\n        raise ValueError("MALFORMED:REQUEST")\n    if type(now) is not int or now<1 or authorized() is not True:\n        raise ValueError("UNAUTHORIZED")\n    sha=codec.request_digest(req)\n    with _connection(root,write=True) as db:\n        ceiling,clock,rows=_inspect(db,*_binding(req),contract_sha256)\n        if _stop_value(db):raise ValueError("UNAUTHORIZED:STOPPED")\n        if now<clock:raise ValueError("STALE:CLOCK")\n        if rows and rows[-1][5] is None:raise ValueError("UNCERTAIN_COMMIT:PENDING")\n        if req["seq"]!=len(rows)+1 or req["seq"]>ceiling or any(r[1]==req["request_id"] for r in rows):\n            raise ValueError("STALE:SEQUENCE")\n        planner.revalidate(plan,snapshot(),req,authorized=authorized())\n        if authorized() is not True:raise ValueError("UNAUTHORIZED")\n        expected=codec.journal_result_digest(plan["result"])\n        db.execute("INSERT INTO mutation(seq,request_id,request_sha,snapshot_sha,expected_result_sha) VALUES (?,?,?,?,?)",\n            (req["seq"],req["request_id"],sha,plan["snapshot_sha256"],expected))\n        db.execute("UPDATE identity SET last_clock=?",(now,))\n    return sha\n\n\ndef save_receipt(root,req,result,*,contract_sha256):\n    raw=codec.canonical(result)\n    if type(result) is not dict or len(raw)>codec.LIMIT:raise ValueError("CAPACITY:RESULT")\n    sha=codec.request_digest(req)\n    actual=codec.journal_result_digest(result)\n    with _connection(root,write=True) as db:\n        _,_,rows=_inspect(db,*_binding(req),contract_sha256)\n        if not rows or req["seq"]!=len(rows) or rows[-1][2]!=sha or rows[-1][5] is not None:\n            raise ValueError("UNCERTAIN_COMMIT:BINDING")\n        if rows[-1][4]!=actual:raise ValueError("UNCERTAIN_COMMIT:RESULT_MISMATCH")\n        db.execute("UPDATE mutation SET receipt=?,receipt_sha=? WHERE seq=?",(raw,actual,req["seq"]))\n\n\ndef status(root,pairing,session,profile,*,contract_sha256):\n    with _connection(root) as db:\n        ceiling,_,rows=_inspect(db,pairing,session,profile,contract_sha256)\n        pending=bool(rows and rows[-1][5] is None)\n        saved=rows[:-1] if pending else rows\n        return dict(max_ticks=ceiling,next_seq=len(rows)+(0 if pending else 1),\n            pending_claim=pending,last_receipt=None if not saved else\n            dict(seq=saved[-1][0],request_sha256=saved[-1][2]))\n\n\ndef receipt(root,pairing,session,profile,seq,sha,*,can_read,contract_sha256):\n    if not old._count(seq) or not old._hex(sha,64):raise ValueError("MALFORMED:RECEIPT")\n    with _connection(root) as db:\n        _,_,rows=_inspect(db,pairing,session,profile,contract_sha256)\n        out=dict(state="NOT_FOUND",seq=seq,request_sha256=sha)\n        if seq>len(rows):return out\n        row=rows[seq-1]\n        if row[2]!=sha:raise ValueError("STALE:RECEIPT")\n        if row[5] is None:\n            out["state"]="NEEDS_REVIEW"\n        elif can_read() is True:\n            out.update(state="FOUND",result=codec.decode(row[5]))\n        else:\n            out["state"]="METADATA_ONLY"\n        return out\n\n\ndef accept_fresh(root,req,*,now,contract_sha256):\n    """Reuse legacy durable freshness semantics in the separate v2 DB.\n    This records only authenticated security metadata, not research progress.\n    """\n    if req["profile_sha256"]!=codec.PROFILE:raise ValueError("PROFILE_MISMATCH")\n    return old._reserve_fresh(root,req,now=now,connection=_connection,\n        inspect=lambda db,pair,sid:_inspect(db,pair,sid,codec.PROFILE,contract_sha256))\n\n\ndef _stop_value(db):\n    rows=db.execute("SELECT stopped FROM control").fetchall()\n    if rows not in ([(0,)],[(1,)]):raise ValueError("UNCERTAIN_COMMIT:CONTROL")\n    return bool(rows[0][0])\n\n\ndef stopped(root,pairing,session,profile,*,contract_sha256):\n    with _connection(root) as db:\n        _inspect(db,pairing,session,profile,contract_sha256)\n        return _stop_value(db)\n\n\ndef latch_stop(root,pairing,session,profile,*,contract_sha256):\n    with _connection(root,write=True) as db:\n        _inspect(db,pairing,session,profile,contract_sha256)\n        _stop_value(db)\n        db.execute("UPDATE control SET stopped=1")\n', 'runner_hlt_v2_receiver': '"""Version 2 receiver source candidate, not activated.\n\nThe trusted host provides a pinned profile reader, authority, snapshot and\ntransition callbacks. The same mutation lock must protect every writer of\nthe fixture state. The kernel owns its separate execution lock. Stop must\nlatch independently of that mutation lock. Security replay bookkeeping and\nfull response semantic validation are separate G4 tasks.\n"""\nimport runner_hlt_v2_wire as codec\nimport runner_hlt_v2_plan as planner\nimport runner_hlt_v2_journal as journal\n\n\ndef read_binding(pin,pairing,session):\n    value=pin()\n    if (type(value) is not dict or set(value)!={"profile_sha256","contract_sha256","pairing_id","session_id"}\n            or value["profile_sha256"]!=codec.PROFILE\n            or value["pairing_id"]!=pairing or value["session_id"]!=session\n            or not codec._hex(value["contract_sha256"],64)):\n        raise ValueError("PROFILE_MISMATCH")\n    return dict(value)\n\n\ndef tick(raw, *, root, key, pairing, session, runtime, now, pin, authorized,\n         snapshot, transition, mutation_lock, fixed_result_bound=None):\n    req=codec.verify_request(raw,key=key,pairing_id=pairing,\n                             session_id=session["session_id"],now=now())\n    if req["op"]!="tick":\n        raise ValueError("MALFORMED:OP")\n    def signed(result):\n        return codec.sign(planner._envelope(req,result),"response",key=key)\n    binding=read_binding(pin,pairing,session[\'session_id\'])\n    contract=binding[\'contract_sha256\']\n    def live():\n        return read_binding(pin,pairing,session[\'session_id\'])==binding and authorized() is True\n    if not mutation_lock.acquire(blocking=False):\n        return signed(dict(state="BLOCKED",reason="MUTATION_BUSY",completed_cycles=None))\n    try:\n        if read_binding(pin,pairing,session["session_id"])!=binding:raise ValueError("PROFILE_MISMATCH")\n        if not live():raise ValueError("UNAUTHORIZED")\n        moment=now()\n        before=snapshot()\n        plan=planner.project(before,session,runtime,req,now=moment,\n            authorized=live(),key=key,fixed_result_bound=fixed_result_bound)\n        def commit_authority():\n            t=now()\n            return live() and type(t) is int and session["issued"]<=t<session["expires"] and abs(t-req["issued"])<=60\n        journal.claim(root,req,plan,snapshot=snapshot,now=moment,authorized=commit_authority,contract_sha256=contract)\n        try:\n            if not commit_authority():\n                raise ValueError("UNAUTHORIZED:AFTER_CLAIM")\n            result=transition(req["body"]["response"])\n            if codec.canonical(result)!=codec.canonical(plan["result"]):\n                raise ValueError("UNCERTAIN_COMMIT:RESULT_MISMATCH")\n            planner._capacity(req,result,key)\n            # Verify actual immutable effects, not only the return value.\n            current=snapshot()\n            # The trusted snapshot reader is called under the same lock.\n            # Plan snapshot digest was verified before claim.\n            if current!=dict(before,**dict(plan["writes"])):\n                raise ValueError("UNCERTAIN_COMMIT:EFFECT_MISMATCH")\n            journal.save_receipt(root,req,result,contract_sha256=contract)\n            if not commit_authority():\n                return signed(dict(state="STOPPED",reason="AUTHORITY_INACTIVE",\n                                   completed_cycles=result.get("completed_cycles")))\n            return signed(result)\n        except Exception:\n            return signed(dict(state="NEEDS_REVIEW",reason="TRANSITION_UNCERTAIN",\n                               completed_cycles=None))\n    finally:\n        mutation_lock.release()\n', 'runner_hlt_v2_rpc': '"""Version 2 dispatcher source candidate. No pairing creation or activation.\nTrusted pin reader and existing authority/stop callbacks required.\n"""\nimport runner_hlt_v2_wire as codec\nimport runner_hlt_v2_plan as planner\nimport runner_hlt_v2_journal as journal\nimport runner_hlt_v2_receiver as receiver\n\n\ndef dispatch(raw,*,root,key,pairing,session,runtime,now,pin,authorized,\n             can_read,snapshot,transition,mutation_lock,cancel,revoke,\n             public_status,app_version,fixed_result_bound=None):\n    sid=session["session_id"]\n    req=codec.verify_request(raw,key=key,pairing_id=pairing,session_id=sid,now=now())\n    profile=codec.PROFILE\n    def signed(body):\n        return codec.sign(planner._envelope(req,body),"response",key=key)\n    binding=receiver.read_binding(pin,pairing,sid)\n    contract=binding[\'contract_sha256\']\n    def pin_ok():\n        return receiver.read_binding(pin,pairing,sid)==binding\n    def pinned():\n        if not pin_ok():raise ValueError(\'PROFILE_MISMATCH\')\n        return dict(binding)\n    # Invalid or unavailable new pin does not activate v1 tick. The existing\n    # independently authenticated v1 stop remains a separate host route.\n    if not pin_ok():raise ValueError("PROFILE_MISMATCH")\n    if req["op"]=="stop":\n        # Authentication and current pin checked. Latch cancellation before\n        # touching SQLite or the research mutation lock. No research grant.\n        cancel.set()\n        try:\n            if not journal.accept_fresh(root,req,now=now(),contract_sha256=contract):\n                return signed(dict(state="STOP_PENDING",reason="STOP_REPLAY"))\n            journal.latch_stop(root,pairing,sid,profile,contract_sha256=contract)\n            done=revoke() is True\n            return signed(dict(state="STOPPED" if done else "STOP_PENDING",\n                               reason="REVOKED" if done else "REVOCATION_PENDING"))\n        except Exception:\n            return signed(dict(state="NEEDS_REVIEW",reason="REVOCATION_UNCERTAIN"))\n    if not journal.accept_fresh(root,req,now=now(),contract_sha256=contract):\n        raise ValueError("STALE:REPLAY")\n    def live():\n        moment=now()\n        return (not cancel.is_set() and pin_ok() and authorized() is True\n                and type(moment) is int and session["issued"]<=moment<session["expires"]\n                and not journal.stopped(root,pairing,sid,profile,contract_sha256=contract))\n    def readable():\n        return live() and can_read() is True\n    if req["op"]=="status":\n        stat=journal.status(root,pairing,sid,profile,contract_sha256=contract)\n        current=public_status()\n        active=live()\n        pending=stat["pending_claim"]\n        state="NEEDS_REVIEW" if pending else current["state"] if active else "STOPPED"\n        reason="PENDING_CLAIM" if pending else current["reason"] if active else "AUTHORITY_INACTIVE"\n        return signed(dict(state=state,app="Chappy-Trading-Lab",app_version=app_version,\n            capabilities=["status","tick","receipt","stop"],scope="LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY",\n            authorized=active,expires=session["expires"],max_ticks=stat["max_ticks"],\n            next_seq=stat["next_seq"],completed_cycles=current["completed_cycles"],\n            last_receipt=stat["last_receipt"],reason=reason,research_access="LOCKED",holdout="LOCKED"))\n    if req["op"]=="receipt":\n        seq=req["body"]["seq"];sha=req["body"]["request_sha256"]\n        # Avoid nested SQLite access inside journal.receipt callback.\n        permitted=readable()\n        out=journal.receipt(root,pairing,sid,profile,seq,sha,can_read=lambda:permitted,contract_sha256=contract)\n        if out["state"]=="FOUND" and not readable():\n            out=dict(state="METADATA_ONLY",seq=seq,request_sha256=sha)\n        return signed(out)\n    if not readable():\n        return signed(dict(state="STOPPED",reason="AUTHORITY_INACTIVE",completed_cycles=None))\n    # The transaction-time authority callback cannot read the same ledger:\n    # claim itself checks its durable stop latch under the write transaction.\n    def current_authority():\n        moment=now()\n        return (not cancel.is_set() and pin_ok() and authorized() is True and can_read() is True\n                and type(moment) is int and session["issued"]<=moment<session["expires"])\n    return receiver.tick(raw,root=root,key=key,pairing=pairing,session=session,\n        runtime=runtime,now=now,pin=pinned,authorized=current_authority,snapshot=snapshot,\n        transition=transition,mutation_lock=mutation_lock,fixed_result_bound=fixed_result_bound)\n', 'runner_hlt_v2_host': '"""Version 2 host/listener source candidate for the fixed synthetic profile.\n\nReuse v1 loopback lifecycle, bounded workers and generic refusals without\nchanging its endpoint. No automatic startup, pairing, grant, or real data.\nThe host caller owns lifecycle, trusted current grant and all writer locks.\n"""\nimport re\nfrom http.server import ThreadingHTTPServer\nimport threading\n\nimport runner_hlt_http as legacy\nimport runner_hlt_v2_wire as codec\nimport runner_hlt_v2_rpc as dispatcher\nimport runner_hlt_v2_receiver as receiver\nimport runner_hlt_v2_journal as journal\n\nPATH="/hlt/v2/rpc"\n\n\nclass Handler(legacy._Handler):\n    route=PATH\n    ceiling=codec.LIMIT\n\n    def _route(self):\n        return self.route,self.ceiling,self.server.dispatch\n\n    def do_POST(self):\n        self.close_connection=True\n        route,ceiling,dispatch=self._route()\n        expected_host="127.0.0.1:%d"%self.server.server_port\n        headers=self.headers\n        lengths=headers.get_all("Content-Length",[])\n        if (self.requestline.split()[1:2]!=[route] or self.path!=route\n                or headers.get_all("Host",[])!=[expected_host]\n                or headers.get_all("Content-Type",[])!=["application/json"]\n                or any(headers.get_all(name,[]) for name in\n                    ("Origin","Transfer-Encoding","Expect","Content-Encoding"))\n                or len(lengths)!=1 or re.fullmatch("[0-9]{1,6}",lengths[0]) is None\n                or not 0<int(lengths[0])<=ceiling):\n            self.send_error(400);return\n        try:\n            raw=self.rfile.read(int(lengths[0]))\n            if len(raw)!=int(lengths[0]):raise ValueError("MALFORMED:LENGTH")\n            reply=dispatch(raw)\n            if type(reply) is not bytes or not 0<len(reply)<=ceiling:\n                raise ValueError("CAPACITY:RESPONSE")\n        except (ValueError,OSError,RecursionError):\n            self.send_error(400);return\n        except Exception:\n            self.send_error(500);return\n        self._reply(200,reply,"application/json")\n\n\nclass LoopbackServer(legacy.LoopbackServer):\n    def __init__(self,port,dispatch,*,fixture_ephemeral=False,handler=Handler):\n        if (type(port) is not int or not (1<=port<=65535 or\n                (port==0 and fixture_ephemeral is True)) or not callable(dispatch)):\n            raise ValueError("MALFORMED:LISTENER_CONFIG")\n        self.dispatch=dispatch\n        self._slots=threading.BoundedSemaphore(4)\n        ThreadingHTTPServer.__init__(self,("127.0.0.1",port),handler)\n\n\nclass Host:\n    """Immutable contract binding plus existing dispatcher, not a grant.\n\n    Fresh connection proofs can be renewed for the same contract. Invalid\n    or different pins fail before calling the dispatcher (including stop).\n    Old independently authenticated stop is still a separate host route.\n    """\n    def __init__(self,*,fixture_ephemeral=False,**args):\n        if type(fixture_ephemeral) is not bool:raise ValueError(\'MALFORMED:LISTENER_CONFIG\')\n        self._fixture_ephemeral=fixture_ephemeral\n        self._args=dict(args)\n        self._pin=args["pin"]\n        self._binding=receiver.read_binding(self._pin,args["pairing"],args["session"]["session_id"])\n        b=self._binding\n        journal.status(args["root"],b["pairing_id"],b["session_id"],b["profile_sha256"],\n                       contract_sha256=b["contract_sha256"])\n        self._args["pin"]=self.read_binding\n\n    def read_binding(self):\n        if receiver.read_binding(self._pin,self._binding["pairing_id"],\n                                 self._binding["session_id"])!=self._binding:\n            raise ValueError("PROFILE_MISMATCH")\n        return dict(self._binding)\n\n    def dispatch(self,raw):\n        self.read_binding()\n        return dispatcher.dispatch(raw,**self._args)\n\n    def listener(self,port):\n        # Existing ListenerLifecycle uses this interface. Recheck before bind;\n        # do not provision a pairing, a new journal or a new grant on startup.\n        self.read_binding()\n        return LoopbackServer(port,self.dispatch,fixture_ephemeral=self._fixture_ephemeral)\n', 'runner_hlt_v2_records': '"""Fixed local record adapter for the HLT v2 synthetic kernel.\n\nCaller owns the trusted private root and transition lock. No migration,\nauthority creation, arbitrary paths or automatic research execution.\n"""\nimport json\nimport os\nimport stat\nfrom pathlib import Path\n\nfrom runner_job_controller import _directory\nimport runner_hlt_v2_wire as wire\nfrom runner_hlt_v2_plan import FILES\n\nFOLDERS=frozenset(("synthetic_cycle_01","synthetic_cycle_02"))\n\nclass RecordIO:\n    def __init__(self,root):\n        self.root=_directory(root)\n\n    def _relative(self,path,allowed):\n        path=Path(path)\n        try:name=path.relative_to(self.root).as_posix()\n        except ValueError:raise ValueError("MALFORMED:RECORD_PATH") from None\n        if name not in allowed:raise ValueError("MALFORMED:RECORD_PATH")\n        _directory(self.root)\n        if path.parent!=self.root and os.path.lexists(path.parent):\n            _directory(path.parent)\n        return path\n\n    def directory(self,path):\n        path=Path(path)\n        if path==self.root:return _directory(path)\n        return _directory(self._relative(path,FOLDERS))\n\n    def mkdir(self,path):\n        path=self._relative(path,FOLDERS)\n        path.mkdir(exist_ok=True)\n        _directory(path)\n\n    def _raw(self,path):\n        path=self._relative(path,FILES)\n        _directory(path.parent)\n        info=path.lstat()\n        if not stat.S_ISREG(info.st_mode) or path.is_symlink() or getattr(info,"st_file_attributes",0)&0x400:\n            raise ValueError("MALFORMED:RECORD_FILE")\n        with path.open("rb") as stream:raw=stream.read(wire.LIMIT+1)\n        wire.decode(raw)\n        return raw\n\n    def exists(self,path):\n        path=self._relative(path,FILES)\n        if not os.path.lexists(path):return False\n        self._raw(path)\n        return True\n\n    def read(self,path):\n        return wire.decode(self._raw(path))\n\n    def once(self,path,value):\n        path=self._relative(path,FILES)\n        _directory(path.parent)\n        raw=wire.canonical(value)\n        wire.decode(raw)\n        with path.open("xb") as stream:\n            stream.write(raw);stream.flush();os.fsync(stream.fileno())\n\n    def snapshot(self):\n        result={}\n        for name in sorted(FILES):\n            path=self.root/name\n            self._relative(path,FILES)\n            if os.path.lexists(path):result[name]=self._raw(path)\n        return result\n\n    @staticmethod\n    def encode_decision(value):\n        return json.dumps(value,ensure_ascii=False)\n', 'runner_hlt_v2_pairing': '"""Explicit version-2 protected pairing record, no grant or auto migration.\n\nCompatible with Hub\'s proposed schema2 import. Existing Windows current-user\nDPAPI is reused. The trusted caller owns the setup lock and supplies a fresh\ndedicated root; this function never creates a session, journal or pin.\n"""\nimport os\nimport stat\nfrom runner_job_controller import _directory\nimport runner_hlt_pairing as legacy\nimport runner_hlt_v2_wire as wire\n\nNAME="hlt_v2_pairing.dpapi"\nFIELDS={"schema","app","scope","port","pairing_id","session_id","key_hex","profile_sha256"}\n\ndef record(value):\n    if (type(value) is not dict or set(value)!=FIELDS or type(value["schema"]) is not int\n            or value["schema"]!=2 or value["profile_sha256"]!=wire.PROFILE):\n        raise ValueError("PROFILE_MISMATCH:PAIRING")\n    # Reuse exact v1 identity, scope, port and key type checks.\n    legacy._record(dict({k:v for k,v in value.items() if k!="profile_sha256"},schema=1))\n    return dict(value)\n\ndef _path(root):\n    path=_directory(root)/NAME\n    if os.path.lexists(path):\n        info=path.lstat()\n        if not stat.S_ISREG(info.st_mode) or path.is_symlink() or getattr(info,"st_file_attributes",0)&0x400:\n            raise ValueError("MALFORMED:PAIRING_FILE")\n    return path\n\ndef _crypto(data,protect):\n    from vault import dpapi\n    return dpapi(data,protect)\n\ndef load(root,*,crypto=_crypto):\n    path=_path(root)\n    if not os.path.lexists(path):return None\n    with path.open("rb") as stream:data=stream.read(16385)\n    if not 1<=len(data)<=16384:raise ValueError("MALFORMED:PAIRING_SIZE")\n    try:\n        raw=crypto(data,False)\n        if type(raw) is not bytes or not 1<=len(raw)<=2048:raise ValueError()\n        return record(wire.decode(raw))\n    except Exception:\n        raise ValueError("MALFORMED:PAIRING_UNREADABLE") from None\n\ndef provision(root,value,*,approved=False,crypto=_crypto):\n    if approved is not True:raise ValueError("UNAUTHORIZED:PAIRING_SETUP")\n    value=record(value)\n    root=_directory(root)\n    if os.path.lexists(root/legacy.NAME):raise ValueError("PROFILE_MISMATCH:LEGACY_PAIRING")\n    path=_path(root)\n    if os.path.lexists(path):raise FileExistsError("PAIRING_ALREADY_BOUND")\n    data=crypto(wire.canonical(value),True)\n    if type(data) is not bytes or not 1<=len(data)<=16384:raise ValueError("MALFORMED:PROTECTED_BLOB")\n    # Exclusive creation. A partial write is review-only, never reset.\n    with path.open("xb") as stream:\n        stream.write(data);stream.flush();os.fsync(stream.fileno())\n    if load(root,crypto=crypto)!=value:raise ValueError("UNCERTAIN_COMMIT:PAIRING")\n    return path\n', 'runner_hlt_v2_control': '"""Independent Lab control endpoint for the reviewed Hub control proposal.\n\nSetup consent and execution consent are independent. This module never\ncreates a research session, mutation ledger or execution grant. One durable\ninitial intent; ambiguous setup remains review-only. Reconnect challenges\nare process-local, single-use and expire after 60 seconds.\n"""\nimport hmac\nimport os\nimport secrets\nimport threading\n\nfrom runner_job_controller import _directory\nfrom runner_hlt_journal import _connection_path\nimport runner_hlt_v2_contract as contract\nimport runner_hlt_v2_wire as wire\nfrom runner_hlt_v2_host import Handler, LoopbackServer\n\nPATH="/hlt/v2/control"\nLIMIT=8192\nNAME="hlt_v2_control.local.sqlite3"\nMAX_REQUESTS=256  # Proposed bounded control metadata, not an AI text limit.\nOPS={\n    "OFFER":({"hub"},{"lab","lab_confirmation"}),\n    "CONFIRM":({"hub","lab","hub_confirmation","lab_confirmation"},{"contract_sha256"}),\n    "RECONNECT":({"challenge"},{"proof","challenge"}),\n    "PROVE":({"proof"},{"contract_sha256"})\n}\n\ndef _require(ok,reason):\n    if not ok:raise ValueError(reason)\n\ndef _db(root,write=False):\n    return _connection_path(_directory(root)/NAME,write=write)\n\ndef provision(root,pairing,session,*,approved=False):\n    _require(approved is True,"UNAUTHORIZED:CONTROL_SETUP")\n    _require(wire._hex(pairing,32) and wire._hex(session,32),"MALFORMED:CONTROL_ID")\n    path=_directory(root)/NAME\n    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)\n    os.close(fd)\n    with _db(root,True) as db:\n        db.execute("CREATE TABLE identity(pairing TEXT,session TEXT,profile TEXT,clock INTEGER,state TEXT,offer_sha TEXT,contract_sha TEXT)")\n        db.execute("INSERT INTO identity VALUES (?,?,?,0,\'NEW\',NULL,NULL)",(pairing,session,wire.PROFILE))\n        db.execute("CREATE TABLE seen(request_id TEXT PRIMARY KEY,issued INTEGER NOT NULL)")\n\ndef _inspect(db,pairing,session):\n    rows=db.execute("SELECT pairing,session,profile,clock,state,offer_sha,contract_sha FROM identity").fetchall()\n    _require(len(rows)==1 and rows[0][:3]==(pairing,session,wire.PROFILE),"PROFILE_MISMATCH:CONTROL_DB")\n    clock,state,offer_sha,sha=rows[0][3:]\n    _require(type(clock) is int and clock>=0 and (\n        (state=="NEW" and offer_sha is None and sha is None) or\n        (state=="PENDING" and wire._hex(offer_sha,64) and sha is None) or\n        (state=="CONFIRMED" and wire._hex(offer_sha,64) and wire._hex(sha,64))),\n        "UNCERTAIN_COMMIT:CONTROL_DB")\n    return clock,state,offer_sha,sha\n\ndef _shape(value,pairing,session,kind):\n    fields={"schema","protocol","kind","pairing_id","session_id","request_id","op","body"}\n    fields.add("issued" if kind=="request" else "request_sha256")\n    _require(type(value) is dict and set(value)==fields and type(value["schema"]) is int\n        and value["schema"]==1 and value["protocol"]==contract.PROTOCOL and value["kind"]==kind\n        and value["pairing_id"]==pairing and value["session_id"]==session\n        and wire._hex(value["request_id"],32) and type(value["op"]) is str\n        and value["op"] in OPS and type(value["body"]) is dict\n        and set(value["body"])==OPS[value["op"]][0 if kind=="request" else 1],\n        "MALFORMED:CONTROL_ENVELOPE")\n    if kind=="request":\n        _require(type(value["issued"]) is int and 1<=value["issued"]<2**63,"STALE:CONTROL_TIME")\n    else:\n        _require(wire._hex(value["request_sha256"],64),"MALFORMED:CONTROL_BINDING")\n\ndef verify_request(raw,key,pairing,session,now):\n    _require(type(raw) is bytes and 0<len(raw)<=LIMIT,"CAPACITY:CONTROL")\n    value=wire.decode(raw)\n    mac=value.pop("mac",None)\n    _require(wire._hex(mac,64) and hmac.compare_digest(mac,contract.tag(key,contract.PROTOCOL,value)),\n             "UNAUTHENTICATED:CONTROL")\n    _shape(value,pairing,session,"request")\n    _require(type(now) is int and 1<=now<2**63 and abs(now-value["issued"])<=60,"STALE:CONTROL_TIME")\n    return value\n\ndef sign_response(req,key,body):\n    value=dict(schema=1,protocol=contract.PROTOCOL,kind="response",pairing_id=req["pairing_id"],\n        session_id=req["session_id"],request_id=req["request_id"],op=req["op"],\n        request_sha256=contract.digest(req),body=body)\n    _shape(value,req["pairing_id"],req["session_id"],"response")\n    raw=wire.canonical(dict(value,mac=contract.tag(key,contract.PROTOCOL,value)))\n    _require(len(raw)<=LIMIT,"CAPACITY:CONTROL")\n    return raw\n\nclass ControlHandler(Handler):\n    route=PATH\n    ceiling=LIMIT\n\nclass ControlHost:\n    def __init__(self,root,key,pairing,session,*,allowed,now,fixture_ephemeral=False):\n        self.root=_directory(root);self.key=key;self.pairing=pairing;self.session=session\n        self.allowed=allowed;self.now=now;self.fixture_ephemeral=fixture_ephemeral\n        self._lock=threading.Lock()\n        self.connection=contract.Connection(self.root,key,pairing,session)\n        self._offer=None;self._offer_until=None;self._challenge_until=None\n        _require(type(key) is bytes and len(key)==32 and type(fixture_ephemeral) is bool,\n                 "MALFORMED:CONTROL_CONFIG")\n        with _db(self.root) as db:_inspect(db,pairing,session)\n\n    def _check(self):\n        _require(self.allowed() is True,"UNAUTHORIZED:CONTROL_SETUP")\n\n    def _reserve(self,req,now):\n        with _db(self.root,True) as db:\n            clock,state,offer_sha,sha=_inspect(db,self.pairing,self.session)\n            _require(now>=clock,"STALE:CONTROL_CLOCK")\n            _require(db.execute("SELECT COUNT(*) FROM seen").fetchone()[0]<MAX_REQUESTS,"CAPACITY:CONTROL_REPLAY")\n            _require(db.execute("SELECT 1 FROM seen WHERE request_id=?",(req["request_id"],)).fetchone() is None,\n                     "STALE:CONTROL_REPLAY")\n            self._check()\n            db.execute("INSERT INTO seen VALUES (?,?)",(req["request_id"],req["issued"]))\n            db.execute("UPDATE identity SET clock=?",(now,))\n            return state,offer_sha,sha\n\n    def read_binding(self):\n        with self._lock:\n            self._check()\n            with _db(self.root) as db:_,state,_,sha=_inspect(db,self.pairing,self.session)\n            _require(state=="CONFIRMED","UNCERTAIN_COMMIT:CONTROL_SETUP")\n            out=self.connection.read()\n            _require(out["contract_sha256"]==sha,"PROFILE_MISMATCH:CONTROL_PIN")\n            return out\n\n    def dispatch(self,raw):\n        now=self.now()\n        req=verify_request(raw,self.key,self.pairing,self.session,now)\n        _require(self._lock.acquire(blocking=False),"STALE:CONTROL_BUSY")\n        try:\n            self._check()\n            state,offer_sha,sha=self._reserve(req,now)\n            op,body=req["op"],req["body"]\n            if op=="OFFER":\n                _require(state=="NEW" and not os.path.lexists(self.root/contract.NAME),"UNCERTAIN_COMMIT:CONTROL_SETUP")\n                h=body["hub"];l=contract.offer(secrets.token_hex(16))\n                t=contract.transcript(h,l,self.pairing,self.session)\n                lc=contract.confirmation(self.key,"LAB",t)\n                pending=dict(hub=h,lab=l,lab_confirmation=lc)\n                with _db(self.root,True) as db:\n                    _require(_inspect(db,self.pairing,self.session)[1]=="NEW","STALE:CONTROL_SETUP")\n                    self._check()\n                    db.execute("UPDATE identity SET state=\'PENDING\',offer_sha=?",(contract.digest(pending),))\n                self._offer=wire.decode(wire.canonical(pending));self._offer_until=now+60\n                out=dict(lab=l,lab_confirmation=lc)\n            elif op=="CONFIRM":\n                pending=self._offer;deadline=self._offer_until\n                self._offer=self._offer_until=None\n                _require(state=="PENDING" and pending is not None and now<=deadline\n                    and contract.digest(pending)==offer_sha\n                    and all(body[k]==pending[k] for k in pending),"UNCERTAIN_COMMIT:CONTROL_SETUP")\n                record=contract.candidate(self.key,body["hub"],body["lab"],self.pairing,self.session,\n                                          body["hub_confirmation"],body["lab_confirmation"])\n                sha=record["body"]["contract"]["contract_sha256"]\n                self._check()\n                contract.save_pin(self.root,self.key,self.pairing,self.session,record)\n                with _db(self.root,True) as db:\n                    _require(_inspect(db,self.pairing,self.session)[1:]==("PENDING",offer_sha,None),\n                             "UNCERTAIN_COMMIT:CONTROL_SETUP")\n                    self._check()\n                    db.execute("UPDATE identity SET state=\'CONFIRMED\',contract_sha=?",(sha,))\n                out=dict(contract_sha256=sha)\n            elif op=="RECONNECT":\n                _require(state=="CONFIRMED" and wire._hex(body["challenge"],32),"PROFILE_MISMATCH:CONTROL_SETUP")\n                p=contract.read_pin(self.root,self.key,self.pairing,self.session)\n                _require(p["body"]["contract"]["contract_sha256"]==sha,"PROFILE_MISMATCH:CONTROL_PIN")\n                challenge=self.connection.begin()\n                self._challenge_until=now+60\n                out=dict(proof=contract.proof(self.root,self.key,self.pairing,self.session,body["challenge"]),\n                         challenge=challenge)\n            else:\n                deadline=self._challenge_until\n                self._challenge_until=None\n                _require(state=="CONFIRMED" and deadline is not None and now<=deadline,"STALE:CONTROL_CHALLENGE")\n                binding=self.connection.accept(body["proof"])\n                _require(binding["contract_sha256"]==sha,"PROFILE_MISMATCH:CONTROL_PIN")\n                out=dict(contract_sha256=sha)\n            self._check()\n            return sign_response(req,self.key,out)\n        except BaseException:\n            self.connection.invalidate();self._challenge_until=None\n            raise\n        finally:self._lock.release()\n\n    def listener(self,port):\n        self._check()\n        return LoopbackServer(port,self.dispatch,fixture_ephemeral=self.fixture_ephemeral,\n                              handler=ControlHandler)\n\n\nclass CombinedHandler(Handler):\n    """Exact paths only. Each route retains its original independent ceiling."""\n    def _route(self):\n        if self.path==PATH:\n            return PATH,LIMIT,self.server.control_dispatch\n        return self.route,self.ceiling,self.server.dispatch\n\n\nclass CombinedHost:\n    """One listener, two independently authorized routes.\n\n    The desktop owns explicit setup and execution consent, and must hold\n    its existing all-writer exclusion for this listener lifetime.\n    Attaching a previously provisioned data host never creates authority.\n    No v1 fallback; local owner stop remains a separate desktop operation.\n    """\n    def __init__(self,control):\n        from runner_hlt_v2_host import Host\n        if not isinstance(control,ControlHost):\n            raise ValueError("MALFORMED:CONTROL_HOST")\n        self.control=control\n        self._data=None\n        self._lock=threading.Lock()\n\n    def attach(self,host,*,approved=False):\n        from runner_hlt_v2_host import Host\n        _require(approved is True and isinstance(host,Host),"UNAUTHORIZED:DATA_ATTACH")\n        with self._lock:\n            _require(self._data is None,"STALE:DATA_ALREADY_BOUND")\n            _require(host._args["root"]==self.control.root\n                and host._args["key"]==self.control.key\n                and host._args["pin"]()==self.control.read_binding()\n                and host._args["authorized"]() is True,"UNAUTHORIZED:DATA_BINDING")\n            # Same live proof reader is required, not a cached binding.\n            _require(host._pin==self.control.read_binding,"PROFILE_MISMATCH:DATA_PIN_READER")\n            self._data=host\n\n    def dispatch(self,raw):\n        with self._lock:host=self._data\n        _require(host is not None,"UNAUTHORIZED:DATA_NOT_BOUND")\n        # Do not hold attachment lock across a tick or stop.\n        _require(host.read_binding()==self.control.read_binding(),"PROFILE_MISMATCH:DATA_PIN")\n        return host.dispatch(raw)\n\n    def listener(self,port):\n        self.control._check()\n        server=LoopbackServer(port,self.dispatch,fixture_ephemeral=self.control.fixture_ephemeral,\n                              handler=CombinedHandler)\n        server.control_dispatch=self.control.dispatch\n        return server\n', 'runner_hlt_v2_desktop': '"""Trusted desktop binding for an already approved v2 fixed synthetic session.\n\nExplicit local setup and finite consent only; no automatic grant, scheduler or GUI auto-start.\nThe desktop owns all writer exclusion and the existing execution lock.\nOnly the GUI thread samples token entry widgets; HTTP workers never use Tk.\n"""\nimport os\nimport secrets\nimport threading\nfrom pathlib import Path\n\nfrom runner_job_controller import _directory, _read, _once\nimport runner_hlt_desktop as legacy\nimport runner_synthetic_cycles as cycles\nimport runner_hlt_v2_wire as wire\nimport runner_hlt_v2_pairing as pairing\nimport runner_hlt_v2_contract as contract\nimport runner_hlt_v2_journal as journal\nimport runner_hlt_v2_validators as validators\nfrom runner_hlt_v2_records import RecordIO\nfrom runner_hlt_v2_host import Host\nfrom runner_hlt_v2_control import ControlHost, CombinedHost, provision as provision_control\nfrom runner_hlt_lifecycle import ListenerLifecycle\nfrom runner_private_results import _digest\n\nSETUP_CONSENT="hlt_v2_setup_consent.local.json"\nEXECUTION_CONSENT="hlt_v2_execution_consent.local.json"\nFOLDER="hlt_v2"\nSETUP_STOP="hlt_v2_setup_stopped.local.json"\nSETUP_CLAIM="hlt_v2_setup_claim.local.json"\nEXECUTION_CLAIM="hlt_v2_execution_claim.local.json"\n\ndef require(ok,reason):\n    if not ok:raise ValueError(reason)\n\ndef setup_record(record,token):\n    # Bind identity without putting plaintext keys or tokens into consent files.\n    return dict(schema=2,scope=pairing.legacy.SCOPE,profile_sha256=wire.PROFILE,\n        pairing_id=record["pairing_id"],session_id=record["session_id"],port=record["port"],\n        key_sha256=contract.digest(record["key_hex"]),auth_sha256=legacy.auth_digest(token))\n\ndef execution_record(record,session,binding,token):\n    return dict(schema=2,scope=pairing.legacy.SCOPE,profile_sha256=wire.PROFILE,\n        pairing_id=record["pairing_id"],session_id=record["session_id"],\n        contract_sha256=binding["contract_sha256"],session_sha256=_digest(session),\n        auth_sha256=legacy.auth_digest(token))\n\ndef prepare_setup(owner,*,approved=False,port=legacy.PORT,crypto=pairing._crypto,fresh=False):\n    """Explicit local setup only. No execution session, journal or grant.\n\n    The owner thread must have excluded all other writers. A partial setup\n    is preserved, never completed or overwritten by a second call.\n    """\n    require(approved is True,"UNAUTHORIZED:DESKTOP_SETUP")\n    def idle():\n        return not (owner.busy or owner.resident or owner.parquet_busy or owner.catalog_busy\n                    or owner.folder_dialog is not None or owner.closing)\n    def auth():\n        return bool(owner.saved_token) and owner.token.get().strip()==owner.saved_token\n    require(idle() and auth(),"UNAUTHORIZED:DESKTOP_SETUP")\n    lock=owner.runner_execution_lock\n    require(lock.acquire(blocking=False),"STALE:DESKTOP_BUSY")\n    try:\n        require(idle() and auth(),"UNAUTHORIZED:DESKTOP_SETUP")\n        base=_directory(Path(owner.path).parent)\n        old=legacy.current_root(base)\n        if os.path.lexists(old/legacy.SETUP):\n            require(legacy.previous_closed(old,legacy.PairingVault),"UNAUTHORIZED:LEGACY_ACTIVE")\n        require(type(port) is int and 1<=port<=65535,"MALFORMED:PORT")\n        import runner_hlt_v2_trials as trials\n        require(type(fresh) is bool,"MALFORMED:TRIAL_MODE")\n        history=trials.roots(base)\n        if fresh:\n            link=getattr(owner,"hlt_link",None)\n            require(bool(history) and link is not None and link.root==history[-1]\n                and not link.blocks_update() and link.idle()\n                and not getattr(owner,"hlt_v2_queue_pending",False),\n                "STALE:PREVIOUS_LISTENER")\n        else:\n            require(not history,"UNAUTHORIZED:EXISTING_SETUP")\n        root=trials.allocate_next(base,approved=True,drained=True,crypto=crypto)\n        record=dict(schema=2,app="Chappy-Trading-Lab",scope=pairing.legacy.SCOPE,\n            port=port,pairing_id=secrets.token_hex(16),session_id=secrets.token_hex(16),\n            key_hex=secrets.token_hex(32),profile_sha256=wire.PROFILE)\n        _once(root/SETUP_CLAIM,dict(schema=2,scope=pairing.legacy.SCOPE,\n            profile_sha256=wire.PROFILE))\n        pairing.provision(root,record,approved=True,crypto=crypto)\n        provision_control(root,record["pairing_id"],record["session_id"],approved=True)\n        require(auth(),"UNAUTHORIZED:DESKTOP_SETUP")\n        _once(root/SETUP_CONSENT,setup_record(record,owner.saved_token))\n        return root/pairing.NAME\n    finally:lock.release()\n\nclass DesktopBinding:\n    def __init__(self,owner,runtime,*,now,crypto=pairing._crypto,auto_restore=False):\n        self.owner=owner;self.runtime=validators.bind_runtime(runtime)\n        self.base=_directory(Path(owner.path).parent)\n        import runner_hlt_v2_trials as trials\n        self.root=self.base/FOLDER\n        try:\n            self.root=trials.current_root(self.base)\n            _directory(self.root);root_error=False\n        except (ValueError,OSError):root_error=True\n        self.root_error=root_error\n        self.now=now;self.crypto=crypto\n        self.auth_valid=False;self.token=None;self.record=None\n        self.cancel=threading.Event();self.lifecycle=None;self.reserved=False\n        self.control=None;self.combined=None;self.host=None\n        self.session=None;self.binding=None;self.blocked=root_error\n        self.storage_state=\'NOT_BOUND\';self.storage_attempted=False\n        self.evidence_state=\'NOT_FINAL\';self.evidence_attempted=False\n        self.auto_restore=auto_restore is True;self.attempted=False\n        self.status=\'v2 設定要確認 / 自動再作成なし\' if root_error else \'v2 接続準備中\'\n\n    def idle(self):\n        o=self.owner\n        return not (o.busy or o.resident or o.parquet_busy or o.catalog_busy or\n                    o.folder_dialog is not None or o.closing)\n\n    def sample_auth(self):\n        o=self.owner\n        self.auth_valid=bool(o.saved_token) and o.token.get().strip()==o.saved_token\n\n    def setup_allowed(self):\n        try:\n            import runner_hlt_v2_trials as trials\n            return (self.auth_valid and not self.blocked and not self.owner.closing\n                and self.root==trials.current_root(self.base)\n                and self.owner.saved_token==self.token and self.record is not None\n                and not os.path.lexists(self.root/SETUP_STOP)\n                and pairing.load(self.root,crypto=self.crypto)==self.record\n                and _read(self.root/SETUP_CONSENT)==setup_record(self.record,self.token))\n        except Exception:return False\n\n    def execution_allowed(self):\n        try:\n            moment=self.now()\n            return (self.setup_allowed() and not self.cancel.is_set() and self.reserved\n                and self.session is not None and self.binding is not None\n                and type(moment) is int and self.session["issued"]<=moment<self.session["expires"]\n                and not os.path.lexists(self.root/cycles.REVOKED)\n                and self.io.read(self.root/cycles.SESSION)==self.session\n                and _read(self.root/EXECUTION_CONSENT)==execution_record(\n                    self.record,self.session,self.binding,self.token))\n        except Exception:return False\n\n    def start(self,*,approved=False):\n        require(approved is True and not self.blocked and self.idle() and not self.reserved and self.lifecycle is None,\n                "UNAUTHORIZED:DESKTOP_SETUP")\n        # The legacy listener cannot be running, nor can an unrevoked old trial\n        # be silently superseded. The caller must drain every existing writer.\n        old=legacy.current_root(self.base)\n        if os.path.lexists(old/legacy.SETUP):\n            require(legacy.previous_closed(old,legacy.PairingVault),"UNAUTHORIZED:LEGACY_ACTIVE")\n        lock=self.owner.runner_execution_lock\n        require(lock.acquire(blocking=False),"STALE:DESKTOP_BUSY")\n        try:\n            self.sample_auth();self.token=self.owner.saved_token\n            self.record=pairing.load(self.root,crypto=self.crypto)\n            require(self.setup_allowed(),"UNAUTHORIZED:DESKTOP_SETUP")\n            self.control=ControlHost(self.root,bytes.fromhex(self.record["key_hex"]),\n                self.record["pairing_id"],self.record["session_id"],allowed=self.setup_allowed,now=self.now)\n            self.combined=CombinedHost(self.control)\n            self.lifecycle=ListenerLifecycle(self.combined,self.record["port"])\n            self.owner.busy=self.owner.parquet_busy=True;self.reserved=True\n            self.owner.buttons()\n            self.lifecycle.start()\n            self.attempted=True;self.status=\'v2 接続認証待ち / 実行権限は別途\'\n        except BaseException:\n            self.blocked=True\n            if self.lifecycle is not None and self.lifecycle.blocks_update():\n                self.lifecycle.begin_drain()\n            elif self.reserved:\n                self.owner.busy=self.owner.parquet_busy=False;self.reserved=False\n                self.owner.buttons()\n            raise\n        finally:lock.release()\n\n    def authorize_execution(self,queue_record,*,approved=False,seconds=1800,storage_approved=False):\n        """Explicit owner approval for one finite synthetic session.\n\n        A trusted desktop caller supplies its already verified queue record.\n        No remote approval, renewal, fallback or implicit recovery. This\n        saves consent only; attach_existing is a separate operation.\n        """\n        require(approved is True and self.reserved and self.host is None\n                and self.setup_allowed() and not self.cancel.is_set()\n                and self.lifecycle is not None and self.lifecycle.blocks_update(),\n                "UNAUTHORIZED:DESKTOP_EXECUTION")\n        lock=self.owner.runner_execution_lock\n        require(lock.acquire(blocking=False),"STALE:DESKTOP_BUSY")\n        try:\n            self.sample_auth()\n            require(self.setup_allowed(),"UNAUTHORIZED:DESKTOP_EXECUTION")\n            binding=self.control.read_binding()\n            moment=self.now()\n            require(type(moment) is int and moment>=1 and type(seconds) is int\n                and 1<=seconds<=1800 and type(queue_record) is dict\n                and queue_record.get("scope")=="PROPOSAL_ONLY"\n                and queue_record.get("research_access")=="LOCKED"\n                and queue_record.get("holdout")=="LOCKED","MALFORMED:EXECUTION_SCOPE")\n            import runner_hlt_v2_evidence as evidence\n            import runner_research_store as store\n            require(type(storage_approved) is bool,"MALFORMED:STORAGE_CONSENT")\n            names=(EXECUTION_CLAIM,EXECUTION_CONSENT,cycles.SESSION,cycles.REVOKED,journal.NAME,evidence.STORAGE)\n            baseline=store.store_binding(self.base/"research_store.sqlite",require_capacity=True) if storage_approved else None\n            require(not any(os.path.lexists(self.root/name) for name in names),\n                "UNCERTAIN_COMMIT:EXECUTION_ALREADY_BOUND")\n            session=dict(schema=1,scope=pairing.legacy.SCOPE,session_id=self.record["session_id"],\n                issued=moment,expires=moment+seconds,max_cycles=2,max_revisions=1,\n                queue_record=queue_record,independent_review="UNVERIFIED",\n                research_access="LOCKED",holdout="LOCKED")\n            # Check canonical size before creating any execution files.\n            wire.decode(wire.canonical(session))\n            io=RecordIO(self.root)\n            _once(self.root/EXECUTION_CLAIM,dict(schema=2,contract_sha256=binding["contract_sha256"],\n                session_sha256=_digest(session)))\n            io.once(self.root/cycles.SESSION,session)\n            journal.provision(self.root,self.record["pairing_id"],self.record["session_id"],40,\n                profile=wire.PROFILE,contract_sha256=binding["contract_sha256"])\n            require(self.setup_allowed() and self.control.read_binding()==binding,\n                "UNAUTHORIZED:DESKTOP_EXECUTION")\n            if baseline is not None:\n                _once(self.root/evidence.STORAGE,evidence.storage_record(session,binding["contract_sha256"],baseline))\n            _once(self.root/EXECUTION_CONSENT,execution_record(self.record,session,binding,self.token))\n            require(io.read(self.root/cycles.SESSION)==session,"UNCERTAIN_COMMIT:SESSION")\n            return session\n        finally:lock.release()\n\n    def attach_existing(self,*,approved=False):\n        require(approved is True and self.reserved and self.host is None and self.setup_allowed()\n                and self.lifecycle is not None and self.lifecycle.blocks_update(),\n                "UNAUTHORIZED:DESKTOP_EXECUTION")\n        lock=self.owner.runner_execution_lock\n        require(lock.acquire(blocking=False),"STALE:DESKTOP_BUSY")\n        try:\n            self.io=RecordIO(self.root)\n            self.binding=self.control.read_binding()\n            self.session=self.io.read(self.root/cycles.SESSION)\n            s=self.session\n            require(s["session_id"]==self.record["session_id"]\n                and s["scope"]==pairing.legacy.SCOPE and s["research_access"]=="LOCKED"\n                and s["holdout"]=="LOCKED" and s["max_cycles"]==2 and s["max_revisions"]==1\n                and type(s["issued"]) is int and type(s["expires"]) is int\n                and 1<=s["expires"]-s["issued"]<=1800,\n                "PROFILE_MISMATCH:DESKTOP_SESSION")\n            require(self.execution_allowed(),"UNAUTHORIZED:DESKTOP_EXECUTION")\n            host=Host(root=self.root,key=bytes.fromhex(self.record["key_hex"]),\n                pairing=self.record["pairing_id"],session=s,runtime=self.runtime,now=self.now,\n                pin=self.control.read_binding,authorized=self.execution_allowed,\n                can_read=self.execution_allowed,snapshot=self.io.snapshot,transition=self.transition,\n                mutation_lock=threading.Lock(),cancel=self.cancel,revoke=self.revoke,\n                public_status=self.public_status,app_version=self.runtime["VERSION"],\n                fixed_result_bound=self.runtime["pilot_expected"]())\n            self.combined.attach(host,approved=True);self.host=host\n            self.status=\'v2 研究通信待受 / 保存済み許可\'\n        finally:lock.release()\n\n    def transition(self,response):\n        return cycles.tick(self.root,self.session,self.runtime,now=self.now,\n            authorized=lambda s:s==self.session and self.execution_allowed(),\n            execution_lock=self.owner.runner_execution_lock,response=response,record_io=self.io)\n\n    def public_status(self):\n        path=self.root/"synthetic_cycle_terminal.local.json"\n        if not self.io.exists(path):\n            return dict(state="WAITING",reason=None,completed_cycles=None)\n        saved=self.io.read(path)\n        require(saved["scope"]==pairing.legacy.SCOPE and saved["state"] in ("COMPLETE","STOPPED")\n            and type(saved["completed_cycles"]) is int and 0<=saved["completed_cycles"]<=2,\n            "UNCERTAIN_COMMIT:TERMINAL")\n        return {k:saved[k] for k in ("state","reason","completed_cycles")}\n\n    def revoke(self):\n        # Local owner stop must not depend on a currently authenticated peer.\n        self.cancel.set()\n        require(self.session is not None and self.io.read(self.root/cycles.SESSION)==self.session,\n                "STALE:DESKTOP_SESSION")\n        path=self.root/cycles.REVOKED\n        value=dict(session_sha256=_digest(self.session))\n        try:self.io.once(path,value)\n        except FileExistsError:require(self.io.read(path)==value,"UNCERTAIN_COMMIT:REVOCATION")\n        return self.host is None or not self.host._args["mutation_lock"].locked()\n\n    def revoke_inactive(self,*,approved=False):\n        """Owner-only permanent stop without a listener or fresh peer proof.\n\n        Revocation reduces authority; a changed GitHub token must not prevent\n        it. Verify protected identity and immutable setup binding, not a new\n        token. Never provision or repair a partial setup.\n        """\n        require(approved is True and self.idle() and not self.blocks_update(),\n                "UNAUTHORIZED:DESKTOP_STOP")\n        lock=self.owner.runner_execution_lock\n        require(lock.acquire(blocking=False),"STALE:DESKTOP_BUSY")\n        try:\n            require(self.idle() and not self.blocks_update(),"STALE:DESKTOP_BUSY")\n            self.cancel.set();self.blocked=True\n            root=_directory(self.root)\n            record=pairing.load(root,crypto=self.crypto)\n            require(record is not None,"STALE:DESKTOP_SETUP")\n            saved=_read(root/SETUP_CONSENT)\n            expected=setup_record(record,"revocation-check-only")\n            expected["auth_sha256"]=saved.get("auth_sha256")\n            require(wire._hex(expected["auth_sha256"],64) and saved==expected,\n                    "PROFILE_MISMATCH:SETUP_CONSENT")\n            value=dict(schema=2,pairing_id=record["pairing_id"],session_id=record["session_id"])\n            # Latch setup stop first. Even if the session is damaged, no\n            # subsequent startup may reactivate it.\n            try:_once(root/SETUP_STOP,value)\n            except FileExistsError:require(_read(root/SETUP_STOP)==value,"UNCERTAIN_COMMIT:SETUP_STOP")\n            self.record=record\n            if os.path.lexists(root/cycles.SESSION):\n                self.io=RecordIO(root)\n                self.session=self.io.read(root/cycles.SESSION)\n                require(self.session.get("session_id")==record["session_id"]\n                    and self.session.get("scope")==pairing.legacy.SCOPE,\n                    "PROFILE_MISMATCH:DESKTOP_SESSION")\n                self.revoke()\n            self.status=\'v2 取消済み / 保存結果保持\'\n        finally:lock.release()\n\n    def stop(self,*,approved=False):\n        require(approved is True,"UNAUTHORIZED:DESKTOP_STOP")\n        self.cancel.set()\n        try:\n            if self.session is None and os.path.lexists(self.root/cycles.SESSION):\n                self.io=RecordIO(self.root)\n                self.session=self.io.read(self.root/cycles.SESSION)\n                require(self.record is not None and self.session[\'session_id\']==self.record[\'session_id\'],\n                        \'STALE:DESKTOP_SESSION\')\n            if self.session is not None:self.revoke()\n            if self.record is not None:\n                value=dict(schema=2,pairing_id=self.record[\'pairing_id\'],session_id=self.record[\'session_id\'])\n                try:_once(self.root/SETUP_STOP,value)\n                except FileExistsError:require(_read(self.root/SETUP_STOP)==value,\'UNCERTAIN_COMMIT:SETUP_STOP\')\n            self.status=\'v2 取消済み / 保存結果保持\'\n        finally:self.shutdown()\n\n    def shutdown(self):\n        self.blocked=True;self.cancel.set()\n        if self.lifecycle is not None:self.lifecycle.begin_drain()\n\n    def blocks_update(self):\n        return self.reserved or (self.lifecycle is not None and self.lifecycle.blocks_update())\n\n    def capture_evidence(self):\n        """Only after drain, or while inactive with common lock held."""\n        if self.evidence_attempted or not os.path.lexists(self.root/EXECUTION_CONSENT):return\n        lock=self.owner.runner_execution_lock\n        if not lock.acquire(blocking=False):return\n        try:\n            import runner_hlt_v2_evidence as evidence\n            if (os.path.lexists(self.root/evidence.STORAGE) and not self.storage_attempted\n                    and not os.path.lexists(self.root/cycles.REVOKED) and self.session is not None\n                    and self.now()<self.session["expires"]):\n                return\n            self.evidence_attempted=True\n            self.evidence_state,report=evidence.capture(self.base,version=self.runtime["VERSION"],\n                now=self.now(),crypto=self.crypto,trial_root=self.root)\n            if self.evidence_state in ("SAVED","REPLAY"):\n                self.storage_state=report["db_save"]\n                self.status+=" / "+legacy.DesktopLink.storage_text(self.storage_state)+" / ローカル証拠保存済み"\n        except Exception:\n            self.evidence_state="NEEDS_REVIEW"\n            self.status+=" / ローカル証拠保存要確認"\n        finally:lock.release()\n\n    def save_committed_terminal(self):\n        """Run once after the receipt is committed; never run a kernel tick.\n\n        A busy worker is not a failed attempt. After acquiring both locks,\n        preserve an ambiguous outcome for review rather than retry in a loop.\n        """\n        if self.storage_attempted:return self.storage_state\n        if self.host is None:return "PENDING"\n        mutation=self.host._args["mutation_lock"]\n        if not mutation.acquire(blocking=False):return "PENDING"\n        lock=self.owner.runner_execution_lock\n        if not lock.acquire(blocking=False):\n            mutation.release();return "PENDING"\n        try:\n            import runner_hlt_v2_evidence as evidence\n            baseline=evidence.storage_binding(self.root,self.session,self.binding["contract_sha256"])\n            if baseline is None:\n                self.storage_attempted=True;self.storage_state="NOT_BOUND";return self.storage_state\n            terminal=self.io.read(self.root/"synthetic_cycle_terminal.local.json")\n            if not evidence.counts(self.root,self.record["pairing_id"],self.record["session_id"],\n                    self.binding["contract_sha256"],terminal)["terminal_match"]:\n                return "PENDING"\n            self.storage_attempted=True\n            def allowed():\n                return (self.execution_allowed() and self.control.read_binding()==self.binding\n                    and not journal.stopped(self.root,self.record["pairing_id"],self.record["session_id"],\n                        wire.PROFILE,contract_sha256=self.binding["contract_sha256"]))\n            self.storage_state=evidence.persist_terminal(self.root,self.base/"research_store.sqlite",\n                self.record["pairing_id"],self.session,self.binding["contract_sha256"],authorized=allowed)\n        except Exception:\n            self.storage_attempted=True;self.storage_state="NEEDS_REVIEW"\n        finally:\n            lock.release();mutation.release()\n        return self.storage_state\n\n    def poll(self):\n        self.sample_auth()\n        if self.lifecycle is None:\n            # Restore only previously approved setup; never create authority.\n            if self.auto_restore and not self.attempted and not self.blocked and self.idle() and self.auth_valid:\n                self.attempted=True\n                if os.path.lexists(self.root/SETUP_STOP) or os.path.lexists(self.root/cycles.REVOKED):\n                    self.status=\'v2 取消済み / 保存結果保持\';self.blocked=True\n                    self.capture_evidence()\n                    return\n                try:self.start(approved=True)\n                except Exception:\n                    self.status=\'v2 設定要確認 / 自動再作成なし\';self.blocked=True\n            return\n        if self.lifecycle.drained():\n            if self.reserved:\n                self.capture_evidence()\n                self.owner.busy=self.owner.parquet_busy=False;self.reserved=False\n                self.owner.buttons()\n            return\n        if not self.setup_allowed():\n            self.status=\'v2 接続停止 / 設定・認証を確認\'\n            self.shutdown();return\n        try:\n            if self.host is None:\n                # The connection proof is process-local. Missing proof is\n                # normal until Hub reconnects. No new consent is inferred.\n                try:self.control.read_binding()\n                except (ValueError,OSError):return\n                if not os.path.lexists(self.root/EXECUTION_CONSENT):\n                    self.status=\'v2 接続認証済み / 実行同意待ち\'\n                    if any(os.path.lexists(self.root/n) for n in (EXECUTION_CLAIM,cycles.SESSION,journal.NAME)):\n                        raise ValueError(\'UNCERTAIN_COMMIT:PARTIAL_EXECUTION\')\n                    return\n                self.attach_existing(approved=True)\n            if not self.execution_allowed():\n                self.status=\'v2 実行権限終了 / 保存結果保持\'\n                self.shutdown();return\n            counters=journal.status(self.root,self.record[\'pairing_id\'],self.record[\'session_id\'],\n                wire.PROFILE,contract_sha256=self.binding[\'contract_sha256\'])\n            pending=counters[\'pending_claim\']\n            snap=self.public_status()\n            state=\'処理中\' if pending and self.host._args[\'mutation_lock\'].locked() else (\n                \'記録要確認 / 自動再実行なし\' if pending else (\n                \'終了済み / 保存結果保持\' if snap[\'state\'] in (\'COMPLETE\',\'STOPPED\') else \'研究通信待受\'))\n            self.status=\'v2 \'+state+\' / 状態変更枠 %d/%d\'%(\n                counters[\'next_seq\']-(0 if pending else 1),counters[\'max_ticks\'])\n            if not pending and snap[\'state\'] in (\'COMPLETE\',\'STOPPED\'):\n                self.status+=\' / \'+legacy.DesktopLink.storage_text(self.save_committed_terminal())\n        except Exception:\n            self.status=\'v2 記録要確認 / 自動再実行なし\';self.shutdown()\n', 'runner_hlt_v2_evidence': '"""Read-only historical v2 evidence and exclusive local summary save.\n\nCaller must hold the existing desktop execution lock and drain all workers.\nThis is not a live peer proof, new authority, scientific result or publication.\nOnly the fixed v2 private root is selected; no legacy fallback.\n"""\nimport os\nfrom runner_job_controller import _directory, _read, _once\nimport runner_hlt_v2_desktop as desktop\nimport runner_hlt_desktop as legacy\nimport runner_hlt_v2_pairing as pairing\nimport runner_hlt_v2_contract as contract\nimport runner_hlt_v2_wire as wire\nimport runner_hlt_v2_journal as journal\nimport runner_hlt_v2_records as records\nimport runner_synthetic_cycles as cycles\nimport runner_research_store as store\nfrom runner_private_results import _digest\n\nNAME="hlt_v2_final_evidence.local.json"\nSTORAGE="hlt_v2_storage_consent.local.json"\n\ndef require(ok):\n    if not ok:raise ValueError("UNCERTAIN_COMMIT:EVIDENCE")\n\ndef counts(root,pid,sid,sha,terminal):\n    """Read only, with v2 digest domain and exact final receipt equality."""\n    path=journal._path(root)\n    def clean():\n        return not any(os.path.lexists(str(path)+suffix) for suffix in ("-wal","-shm","-journal"))\n    require(clean())\n    if terminal is not None:store._terminal(terminal)\n    with journal._connection(root) as db:\n        ceiling,_,rows=journal._inspect(db,pid,sid,wire.PROFILE,sha)\n        pending=bool(rows and rows[-1][5] is None)\n        result=dict(max_ticks=ceiling,mutations=len(rows),committed=len(rows)-int(pending),\n                    pending=pending,terminal_match=bool(rows and not pending and terminal is not None\n                        and rows[-1][6]==wire.journal_result_digest(terminal)\n                        and wire.decode(rows[-1][5])==terminal))\n        require(clean())\n        return result\n\ndef storage_record(session,sha,baseline):\n    require(wire._hex(sha,64) and wire._hex(baseline,64))\n    return dict(schema=2,profile_sha256=wire.PROFILE,contract_sha256=sha,\n                session_sha256=_digest(session),baseline=baseline)\n\ndef storage_binding(root,session,sha):\n    path=_directory(root)/STORAGE\n    if not os.path.lexists(path):return None\n    value=_read(path)\n    require(type(value) is dict and value==storage_record(session,sha,value.get("baseline")))\n    return value["baseline"]\n\ndef persist_terminal(root,db_path,pid,session,sha,*,authorized):\n    """Caller owns mutation + common execution locks and current consent.\n\n    One committed fixed synthetic terminal only. No tick, new authority,\n    data import, automatic repair or retry after ambiguous failure.\n    """\n    root=_directory(root)\n    baseline=storage_binding(root,session,sha)\n    if baseline is None:return "NOT_BOUND"\n    io=records.RecordIO(root)\n    sid=session["session_id"]\n    def allowed():\n        try:\n            return (authorized() is True and io.read(root/cycles.SESSION)==session\n                    and storage_binding(root,session,sha)==baseline\n                    and not io.exists(root/cycles.REVOKED))\n        except Exception:return False\n    require(allowed())\n    terminal=io.read(root/"synthetic_cycle_terminal.local.json")\n    require(counts(root,pid,sid,sha,terminal)["terminal_match"])\n    if store.saved_terminal_status(db_path,sid,terminal,expected_binding=baseline)=="SAVED":\n        require(allowed())\n        return "SAVED"\n    result=store.save_terminal(db_path,sid,terminal,authorized=allowed,expected_binding=baseline)\n    require(result["receipt"] in ("SAVED","REPLAY"))\n    require(store.saved_terminal_status(db_path,sid,terminal,expected_binding=baseline)=="SAVED")\n    return "SAVED"\n\ndef capture(base,*,version,now,read_only=False,crypto=pairing._crypto,trial_root=None):\n    import runner_hlt_v2_trials as trials\n    history=trials.roots(base)\n    root=trials.current_root(base) if trial_root is None else trial_root\n    require(root in history)\n    root=_directory(root)\n    if not os.path.lexists(root/desktop.EXECUTION_CONSENT):\n        if trials.previous_closed(root,crypto=crypto)=="SETUP_ONLY_CLOSED":\n            return "NOT_FINAL",None\n    io=records.RecordIO(root)\n    record=pairing.load(root,crypto=crypto)\n    require(record is not None)\n    pid,sid=record["pairing_id"],record["session_id"]\n    key=bytes.fromhex(record["key_hex"])\n    pin=contract.read_pin(root,key,pid,sid)\n    sha=pin["body"]["contract"]["contract_sha256"]\n    binding=dict(contract_sha256=sha)\n    session=io.read(root/cycles.SESSION)\n    require(session["session_id"]==sid and session["scope"]==pairing.legacy.SCOPE\n            and session["research_access"]==session["holdout"]=="LOCKED"\n            and session["max_cycles"]==2 and session["max_revisions"]==1\n            and type(session["issued"]) is int and type(session["expires"]) is int\n            and 1<=session["expires"]-session["issued"]<=1800)\n    setup=_read(root/desktop.SETUP_CONSENT)\n    consent=_read(root/desktop.EXECUTION_CONSENT)\n    expected_setup=desktop.setup_record(record,"historical-only")\n    expected_consent=desktop.execution_record(record,session,binding,"historical-only")\n    auth=setup.get("auth_sha256")\n    require(wire._hex(auth,64))\n    expected_setup["auth_sha256"]=expected_consent["auth_sha256"]=auth\n    require(setup==expected_setup and consent==expected_consent)\n    session_hash=_digest(session)\n    require(_read(root/desktop.EXECUTION_CLAIM)==dict(schema=2,contract_sha256=sha,session_sha256=session_hash))\n    path=root/NAME\n    identity=dict(schema=2,profile_sha256=wire.PROFILE,contract_sha256=sha,\n                  session_id=sid,session_sha256=session_hash)\n    def readback():\n        saved=_read(path)\n        require(type(saved) is dict and set(saved)==set(identity)|{"report","report_sha256"}\n                and all(saved[k]==v for k,v in identity.items())\n                and contract.digest(saved["report"])==saved["report_sha256"])\n        return legacy.evidence_summary(saved["report"])\n    if os.path.lexists(path):return "REPLAY",readback()\n    if read_only:return "MISSING",None\n\n    def observe():\n        require(type(now) is int and now>=session["issued"])\n        if io.exists(root/cycles.REVOKED):\n            require(io.read(root/cycles.REVOKED)==dict(session_sha256=session_hash))\n            authority="REVOKED"\n        elif now>=session["expires"]:authority="EXPIRED"\n        else:authority="ACTIVE_AT_CAPTURE"\n        terminal_path=root/"synthetic_cycle_terminal.local.json"\n        terminal=io.read(terminal_path) if io.exists(terminal_path) else None\n        stat=counts(root,pid,sid,sha,terminal)\n        baseline=storage_binding(root,session,sha)\n        db_save="NOT_BOUND" if baseline is None else "UNKNOWN"\n        if stat["terminal_match"]:\n            if baseline is not None:\n                db_save=store.saved_terminal_status(_directory(base)/"research_store.sqlite",\n                    sid,terminal,expected_binding=baseline)\n                # A recoverable opted-in DB save must not be frozen as final\n                # evidence by manual capture or a different desktop process.\n                # After durable revoke/expiry there is no such recovery.\n                if authority=="ACTIVE_AT_CAPTURE" and db_save!="SAVED":\n                    return None\n            kind="TERMINAL";runtime=terminal["state"];done=terminal["completed_cycles"]\n        else:\n            if authority=="ACTIVE_AT_CAPTURE":return None\n            kind="PARTIAL_STOP";done=None\n            runtime="STOPPED" if terminal is None and not stat["pending"] else "UNKNOWN"\n        require(pairing.load(root,crypto=crypto)==record\n                and contract.read_pin(root,key,pid,sid)==pin\n                and io.read(root/cycles.SESSION)==session\n                and _read(root/desktop.SETUP_CONSENT)==setup\n                and _read(root/desktop.EXECUTION_CONSENT)==consent)\n        return legacy.evidence_summary(dict(schema=1,capture_version=version,scope=pairing.legacy.SCOPE,\n            kind=kind,runtime=runtime,authority=authority,\n            receipt="PENDING" if stat["pending"] else ("COMMITTED" if stat["committed"] else "NONE"),\n            db_save=db_save,mutations=stat["mutations"],max_ticks=stat["max_ticks"],\n            committed=stat["committed"],completed_cycles=done,research_access="LOCKED",holdout="LOCKED"))\n    report=observe()\n    if report is None:return "NOT_FINAL",None\n    require(observe()==report)\n    envelope=dict(identity,report=report,report_sha256=contract.digest(report))\n    try:_once(path,envelope)\n    except FileExistsError:\n        require(readback()==report);return "REPLAY",report\n    require(readback()==report)\n    return "SAVED",report\n', 'runner_hlt_v2_trials': '"""Append-only v2 trial selection and closure validation (Issue #97).\n\nAll callers that allocate a root must hold the common execution lock and\nprove every previous listener has drained. No credentials or grants are\ncreated here. Original hlt_v2 stays at its released path.\n"""\nimport os\nfrom runner_job_controller import _directory, _read\nimport runner_hlt_v2_desktop as desktop\nimport runner_hlt_v2_pairing as pairing\nimport runner_hlt_v2_control as control\nimport runner_hlt_v2_contract as contract\nimport runner_hlt_v2_wire as wire\nimport runner_hlt_v2_journal as journal\nimport runner_hlt_v2_records as records\nimport runner_hlt_v2_evidence as evidence\nimport runner_synthetic_cycles as cycles\nfrom runner_private_results import _digest\n\nTRIALS = "hlt_v2_trials"\nMAX_TRIALS = desktop.legacy.MAX_TRIALS\n\ndef require(ok, reason):\n    if not ok:\n        raise ValueError(reason)\n\ndef roots(base):\n    """Fixed ordered roots only; a missing or invalid index never falls back."""\n    base = _directory(base)\n    original = base / desktop.FOLDER\n    parent = base / TRIALS\n    if not os.path.lexists(parent):\n        return (_directory(original),) if os.path.lexists(original) else ()\n    original = _directory(original)\n    parent = _directory(parent)\n    names = sorted(p.name for p in parent.iterdir())\n    require(0 < len(names) <= MAX_TRIALS and\n            names == ["trial-%02d" % i for i in range(1, len(names)+1)],\n            "V2_TRIAL_INDEX")\n    return (original,) + tuple(_directory(parent / name) for name in names)\n\ndef current_root(base):\n    base = _directory(base)\n    history = roots(base)\n    return history[-1] if history else base / desktop.FOLDER\n\ndef _clean_database(path):\n    require(not any(os.path.lexists(str(path)+suffix)\n                    for suffix in ("-wal", "-shm", "-journal")),\n            "V2_PREVIOUS_DATABASE_DIRTY")\n\ndef previous_closed(root, *, crypto=pairing._crypto):\n    """Verify immutable closure without modifying any old file.\n\n    A setup-only stop needs neither execution claim nor journal. Any partial\n    execution, unresolved control handshake or pending mutation is review-only.\n    """\n    root = _directory(root)\n    rec = pairing.load(root, crypto=crypto)\n    require(rec is not None, "V2_PREVIOUS_PAIRING")\n    pid, sid = rec["pairing_id"], rec["session_id"]\n    setup = _read(root / desktop.SETUP_CONSENT)\n    expected = desktop.setup_record(rec, "historical-only")\n    expected["auth_sha256"] = setup.get("auth_sha256")\n    require(wire._hex(expected["auth_sha256"], 64) and setup == expected\n            and _read(root / desktop.SETUP_CLAIM) == dict(schema=2,\n                scope=pairing.legacy.SCOPE, profile_sha256=wire.PROFILE),\n            "V2_PREVIOUS_SETUP")\n    require(_read(root / desktop.SETUP_STOP) ==\n            dict(schema=2, pairing_id=pid, session_id=sid),\n            "V2_PREVIOUS_STOP")\n    db_path = root / control.NAME\n    _clean_database(db_path)\n    with control._db(root) as db:\n        _, state, _, sha = control._inspect(db, pid, sid)\n    _clean_database(db_path)\n    require(state in ("NEW", "CONFIRMED"), "V2_PREVIOUS_CONTROL_PARTIAL")\n    if state == "NEW":\n        require(not os.path.lexists(root / contract.NAME), "V2_PREVIOUS_PIN")\n    else:\n        pin = contract.read_pin(root, bytes.fromhex(rec["key_hex"]), pid, sid)\n        require(pin["body"]["contract"]["contract_sha256"] == sha, "V2_PREVIOUS_PIN")\n    required = (desktop.EXECUTION_CLAIM, desktop.EXECUTION_CONSENT,\n                cycles.SESSION, cycles.REVOKED, journal.NAME)\n    present = [os.path.lexists(root / name) for name in required]\n    if not any(present):\n        require(not any(os.path.lexists(root / name) for name in\n                    (evidence.STORAGE, evidence.NAME,\n                     "synthetic_cycle_terminal.local.json")),\n                "V2_PREVIOUS_PARTIAL_EXECUTION")\n        return "SETUP_ONLY_CLOSED"\n    require(all(present) and state == "CONFIRMED", "V2_PREVIOUS_PARTIAL_EXECUTION")\n    io = records.RecordIO(root)\n    session = io.read(root / cycles.SESSION)\n    session_hash = _digest(session)\n    require(session.get("session_id") == sid and session.get("scope") == pairing.legacy.SCOPE\n            and session.get("research_access") == session.get("holdout") == "LOCKED"\n            and session.get("max_cycles") == 2 and session.get("max_revisions") == 1\n            and type(session.get("issued")) is int and type(session.get("expires")) is int\n            and 1 <= session["expires"] - session["issued"] <= 1800,\n            "V2_PREVIOUS_SESSION")\n    consent = desktop.execution_record(rec, session, dict(contract_sha256=sha), "historical-only")\n    consent["auth_sha256"] = expected["auth_sha256"]\n    require(_read(root / desktop.EXECUTION_CONSENT) == consent\n            and _read(root / desktop.EXECUTION_CLAIM) ==\n            dict(schema=2, contract_sha256=sha, session_sha256=session_hash)\n            and io.read(root / cycles.REVOKED) == dict(session_sha256=session_hash),\n            "V2_PREVIOUS_EXECUTION_BINDING")\n    _clean_database(root / journal.NAME)\n    status = journal.status(root, pid, sid, wire.PROFILE, contract_sha256=sha)\n    _clean_database(root / journal.NAME)\n    require(not status["pending_claim"], "V2_PREVIOUS_PENDING")\n    evidence.storage_binding(root, session, sha)\n    return "EXECUTION_CLOSED"\n\ndef allocate_next(base, *, approved=False, drained=False, crypto=pairing._crypto):\n    """Reserve a new directory only under the caller\'s common lock.\n\n    Failure after reservation leaves a partial root; never delete or reuse it.\n    The caller must provision pairing and setup consent separately.\n    """\n    require(approved is True and drained is True, "V2_TRIAL_APPROVAL")\n    base = _directory(base)\n    history = roots(base)\n    if not history:\n        target = base / desktop.FOLDER\n    else:\n        # Verify all prior roots, not just the newest. No hidden old grant.\n        for root in history:\n            previous_closed(root, crypto=crypto)\n        index = len(history)\n        require(index <= MAX_TRIALS, "V2_TRIAL_LIMIT")\n        parent = base / TRIALS\n        if index == 1:\n            parent.mkdir(exist_ok=False)\n        _directory(parent)\n        target = parent / ("trial-%02d" % index)\n    target.mkdir(exist_ok=False)\n    return _directory(target)\n', 'runner_synthetic_offline_cycles': '"""Unsigned, offline-only review adapter for the existing local cycle engine.\n\nThis module is not bundled by the launcher or imported by live HLT. The\ncaller supplies a trusted local fixture runtime, clock and execution lock.\nIt neither obtains authority nor connects to any provider or market.\n"""\nfrom contextlib import nullcontext\nfrom functools import lru_cache\nimport os\nfrom pathlib import Path\nimport re\n\nfrom runner_job_controller import _directory, _once, _read\nfrom runner_private_results import _digest\n\nSCOPE = "LOCAL_CONFIGURABLE_SYNTHETIC_CYCLES_ONLY"\nSESSION = "offline_cycle_session.local.json"\nBINDING = "offline_cycle_binding.local.json"\nREVOKED = "offline_cycle_revoked.local.json"\nTERMINAL = "synthetic_cycle_terminal.local.json"\n_HEX64 = re.compile(r"[0-9a-f]{64}")\n_SESSION_FIELDS = {\n    "schema", "scope", "session_id", "issued", "expires", "max_cycles",\n    "max_revisions", "queue_record", "independent_review", "research_access", "holdout",\n}\n\n\ndef _limit(value):\n    if type(value) is not int or not 1 <= value <= 5:\n        raise ValueError("OFFLINE_CYCLE_LIMIT")\n    return value\n\n\ndef _analysis_binding(session, cycle, entry):\n    return _digest({\n        "session_sha256": _digest(session), "cycle": cycle,\n        "request_sha256": entry["request_sha256"], "value": entry["value"],\n    })\n\n\ndef _decision_entry(session, cycle, stage, request_sha256, value):\n    entry = dict(request_sha256=request_sha256, value=value)\n    if stage == "ANALYSIS":\n        entry["analysis_binding"] = _analysis_binding(session, cycle, entry)\n    return entry\n\n\ndef _decision_shape(session, cycle, stage, saved):\n    if type(saved) is not dict:\n        return False\n    keys = {"request_sha256", "value"}\n    if stage != "ANALYSIS":\n        return set(saved) == keys\n    if set(saved) != keys | {"analysis_binding"}:\n        return False\n    value = saved["value"]\n    return (type(saved["request_sha256"]) is str\n            and _HEX64.fullmatch(saved["request_sha256"]) is not None\n            and type(value) is dict and value.get("state") in ("CYCLE_STOPPED", "NEXT_HYPOTHESIS_DRAFT_ONLY")\n            and saved["analysis_binding"] == _analysis_binding(session, cycle, saved))\n\n\ndef _candidate_engine():\n    from runner_offline_review_engine import create_session, revoke, tick\n    return dict(create_session=create_session, revoke=revoke, tick=tick)\n\n\ndef _binding(session):\n    return dict(scope=SCOPE, session_id=session["session_id"],\n                max_cycles=session["max_cycles"], session_sha256=_digest(session))\n\n\ndef _session(root):\n    session = _read(root / SESSION)\n    if (type(session) is not dict or set(session) != _SESSION_FIELDS\n            or type(session["schema"]) is not int or session["schema"] != 1\n            or session["scope"] != SCOPE or session["research_access"] != "LOCKED"\n            or session["holdout"] != "LOCKED" or session["independent_review"] != "UNVERIFIED"\n            or type(session["session_id"]) is not str\n            or re.fullmatch(r"[0-9a-f]{32}", session["session_id"]) is None\n            or type(session["max_revisions"]) is not int or session["max_revisions"] != 1\n            or type(session["issued"]) is not int or session["issued"] < 1\n            or type(session["expires"]) is not int\n            or not 1 <= session["expires"] - session["issued"] <= 1800):\n        raise ValueError("OFFLINE_CYCLE_SESSION")\n    _limit(session["max_cycles"])\n    q = session["queue_record"]\n    if (type(q) is not dict or q.get("scope") != "PROPOSAL_ONLY"\n            or q.get("research_access") != "LOCKED" or q.get("holdout") != "LOCKED"):\n        raise ValueError("OFFLINE_CYCLE_SCOPE")\n    saved = _read(root / BINDING)\n    if type(saved) is not dict or type(saved.get("max_cycles")) is not int or saved != _binding(session):\n        raise ValueError("OFFLINE_CYCLE_BINDING_CHANGED")\n    if os.path.lexists(root / REVOKED) and _read(root / REVOKED) != {"session_sha256": _digest(session)}:\n        raise ValueError("OFFLINE_CYCLE_REVOKE_CHANGED")\n    return session\n\n\ndef _projection(root, session):\n    limit = session["max_cycles"]\n    completed = 0\n    ended = False\n    for name in root.iterdir():\n        if re.fullmatch(r"synthetic_cycle_[0-9]+", name.name):\n            n = int(name.name.rsplit("_", 1)[1])\n            if not 1 <= n <= limit or name.name != "synthetic_cycle_%02d" % n:\n                raise ValueError("OFFLINE_CYCLE_OVERRUN")\n            _directory(name)\n    for cycle in range(1, limit + 1):\n        record = root / ("synthetic_cycle_%02d" % cycle) / "analysis.local.json"\n        if not os.path.lexists(record):\n            continue\n        if ended or cycle != completed + 1:\n            raise ValueError("OFFLINE_CYCLE_PREFIX")\n        saved = _read(record)\n        if not _decision_shape(session, cycle, "ANALYSIS", saved):\n            raise ValueError("OFFLINE_CYCLE_ANALYSIS_CHANGED")\n        completed = cycle\n        ended = saved["value"]["state"] == "CYCLE_STOPPED"\n    if os.path.lexists(root / TERMINAL):\n        saved = _read(root / TERMINAL)\n        if (type(saved) is not dict or saved.get("scope") != SCOPE\n                or type(saved.get("completed_cycles")) is not int or saved["completed_cycles"] != completed\n                or saved.get("state") not in ("STOPPED", "COMPLETE")\n                or (saved["state"] == "COMPLETE" and completed != limit)\n                or saved.get("research_access") != "LOCKED" or saved.get("holdout") != "LOCKED"):\n            raise ValueError("OFFLINE_CYCLE_TERMINAL_CHANGED")\n    return dict(scope=SCOPE, session_id=session["session_id"], max_cycles=limit,\n                completed_cycles=completed, remaining_cycles=limit-completed,\n                research_access="LOCKED", holdout="LOCKED")\n\n\ndef create_session(root, session_id, issued, seconds, queue_record, *, approved=False, max_cycles=2):\n    """Create one approved offline trial in a new empty private fixture root."""\n    _limit(max_cycles)\n    root = _directory(root)\n    if any(root.iterdir()):\n        raise FileExistsError("OFFLINE_CYCLE_ROOT_NOT_EMPTY")\n    session = _candidate_engine()["create_session"](\n        root, session_id, issued, seconds, queue_record, approved=approved, max_cycles=max_cycles)\n    _once(root / BINDING, _binding(session))\n    return session\n\n\ndef status(root, *, execution_lock):\n    """Recover a bounded, metadata-only projection without running a decision."""\n    with execution_lock:\n        root = _directory(root)\n        return _projection(root, _session(root))\n\n\ndef revoke(root, *, execution_lock):\n    """Stop this saved trial; its consumed budget is not reset."""\n    with execution_lock:\n        root = _directory(root)\n        session = _session(root)\n        _projection(root, session)\n        _candidate_engine()["revoke"](root)\n\n\ndef tick(root, runtime, *, now, authorized, execution_lock, response=None):\n    """Advance using an explicit offline-only context, never a peer-supplied cap."""\n    with execution_lock:\n        root = _directory(root)\n        session = _session(root)\n        progress = _projection(root, session)\n        if response is not None:\n            if os.path.lexists(root / TERMINAL) or progress["remaining_cycles"] == 0:\n                raise ValueError("OFFLINE_CYCLE_BUDGET_EXHAUSTED")\n            if (type(response) is not dict or set(response) != {"cycle", "stage", "request_sha256", "payload"}\n                    or type(response["cycle"]) is not int\n                    or response["cycle"] != progress["completed_cycles"] + 1):\n                raise ValueError("OFFLINE_CYCLE_RESPONSE")\n        out = _candidate_engine()["tick"](\n            root, session, runtime, now=now, authorized=authorized,\n            execution_lock=nullcontext(), response=response)\n        return dict(out, **_projection(root, _session(root)))\n', 'runner_offline_review_engine': '"""Two local artificial research cycles using the existing plan/review engine.\n\nNo network, AI SDK, market input, new calculator or scientific authority.\nA trusted controller supplies typed decisions only when requested. Fixed\nfixture measurements are shared across cycles, never recomputed on resume.\n"""\nimport json\nimport os\nimport re\n\nfrom runner_job_controller import _directory, _read, _once\nfrom runner_private_results import _digest\n\nSESSION=\'offline_cycle_session.local.json\'\nREVOKED=\'offline_cycle_revoked.local.json\'\n\n\ndef create_session(root,session_id,issued,seconds,queue_record,*,approved=False,max_cycles=2):\n    if approved is not True:\n        raise ValueError(\'CYCLE_APPROVAL\')\n    if (type(session_id) is not str or re.fullmatch(\'[0-9a-f]{32}\',session_id) is None or\n            type(issued) is not int or issued<1 or type(seconds) is not int or not 1<=seconds<=1800 or\n            type(queue_record) is not dict or queue_record.get(\'scope\')!=\'PROPOSAL_ONLY\' or\n            queue_record.get(\'research_access\')!=\'LOCKED\' or queue_record.get(\'holdout\')!=\'LOCKED\'):\n        raise ValueError(\'CYCLE_SESSION\')\n    root=_directory(root)\n    if os.path.lexists(root/SESSION) or os.path.lexists(root/REVOKED):\n        raise FileExistsError(\'CYCLE_ALREADY_BOUND\')\n    session=dict(schema=1,scope=\'LOCAL_CONFIGURABLE_SYNTHETIC_CYCLES_ONLY\',session_id=session_id,\n                 issued=issued,expires=issued+seconds,max_cycles=max_cycles,max_revisions=1,\n                 queue_record=queue_record,independent_review=\'UNVERIFIED\',\n                 research_access=\'LOCKED\',holdout=\'LOCKED\')\n    _once(root/SESSION,session)\n    return session\n\n\ndef revoke(root):\n    root=_directory(root)\n    value={\'session_sha256\':_digest(_read(root/SESSION))}\n    try:_once(root/REVOKED,value)\n    except FileExistsError:\n        if _read(root/REVOKED)!=value:raise ValueError(\'CYCLE_REVOKE_CHANGED\')\n\n\ndef tick(root,session,runtime,*,now,authorized,execution_lock,response=None,record_io=None):\n    """One bounded transition; return NEED_DECISION, SAVED, STOPPED or COMPLETE.\n\n    No-decision ticks do not invoke an AI. Decisions are bound to exact cycle,\n    stage and request hash. Saved responses are immutable; an old response is\n    never silently reinterpreted as the next stage. The host must hold valid\n    local scope and project access; scientific/remote scope is never inferred.\n    """\n    # Trusted host-only adapter; default v1 behavior remains identical.\n    # Resolve defaults at call time for existing regression harnesses.\n    if record_io is None:\n        directory,read,once,exists=_directory,_read,_once,os.path.lexists\n        mkdir=lambda path:path.mkdir(exist_ok=True)\n        fixture_exists=lambda path:path.exists()\n        encode_decision=json.dumps\n    else:\n        directory,read,once,exists=(record_io.directory,record_io.read,\n                                    record_io.once,record_io.exists)\n        mkdir,encode_decision=record_io.mkdir,record_io.encode_decision\n        fixture_exists=record_io.exists\n    with execution_lock:\n        root=directory(root)\n        if read(root/SESSION)!=session:\n            raise ValueError(\'CYCLE_SESSION_CHANGED\')\n        def live():\n            moment=now()\n            return (not exists(root/REVOKED) and type(moment) is int and\n                    session[\'issued\']<=moment<session[\'expires\'] and\n                    read(root/SESSION)==session and authorized(session) is True)\n        if not live():\n            # Expiry stops execution; it must not erase recorded progress.\n            terminal=root/\'synthetic_cycle_terminal.local.json\'\n            completed=None\n            if exists(terminal):\n                saved=read(terminal)\n                completed=saved.get(\'completed_cycles\')\n                if (type(completed) is not int or not 0<=completed<=session[\'max_cycles\'] or\n                        saved.get(\'scope\')!=session.get(\'scope\')):\n                    raise ValueError(\'CYCLE_TERMINAL_CHANGED\')\n            return dict(state=\'STOPPED\',reason=\'AUTHORITY_INACTIVE\',completed_cycles=completed,\n                        saved_results=\'PRESERVED\')\n        if (session.get(\'scope\')!=\'LOCAL_CONFIGURABLE_SYNTHETIC_CYCLES_ONLY\' or\n                _limit(session.get(\'max_cycles\'))!=session[\'max_cycles\'] or session.get(\'max_revisions\')!=1 or\n                session.get(\'research_access\')!=\'LOCKED\' or session.get(\'holdout\')!=\'LOCKED\'):\n            raise ValueError(\'CYCLE_SCOPE\')\n        pr=session[\'queue_record\']\n        previous=None\n        seen_questions=set()\n\n        def finish(state,completed,reason):\n            result=dict(state=state,completed_cycles=completed,reason=reason,\n                        scope=session[\'scope\'],computation=\'SHARED_FIXED_FIXTURE_ONLY\',\n                        scientific_evaluation=\'NOT_PERFORMED\',independent_review=\'UNVERIFIED\',\n                        research_access=\'LOCKED\',holdout=\'LOCKED\')\n            path=root/\'synthetic_cycle_terminal.local.json\'\n            try:once(path,result)\n            except FileExistsError:\n                if read(path)!=result:raise ValueError(\'CYCLE_TERMINAL_CHANGED\')\n            return result\n\n        def decision(folder,cycle,stage,context,validate):\n            path=folder/(stage.lower()+\'.local.json\')\n            if exists(path):\n                saved=read(path)\n                if (not _decision_shape(session,cycle,stage,saved) or saved[\'request_sha256\']!=_digest(context) or\n                        validate(saved[\'value\'])!=saved[\'value\']):\n                    raise ValueError(\'CYCLE_SAVED_CHANGED\')\n                return saved[\'value\'],None\n            request=dict(cycle=cycle,stage=stage,context=context,request_sha256=_digest(context))\n            if response is None:return None,dict(state=\'NEED_DECISION\',request=request,completed_cycles=cycle-1)\n            if (type(response) is not dict or set(response)!={\'cycle\',\'stage\',\'request_sha256\',\'payload\'} or\n                    response[\'cycle\']!=cycle or response[\'stage\']!=stage or\n                    response[\'request_sha256\']!=request[\'request_sha256\']):\n                raise ValueError(\'CYCLE_RESPONSE_IDENTITY\')\n            value=validate(response[\'payload\'])\n            if not live():return None,dict(state=\'STOPPED\',completed_cycles=cycle-1)\n            once(path,_decision_entry(session,cycle,stage,request[\'request_sha256\'],value))\n            return None,dict(state=\'SAVED\',cycle=cycle,stage=stage,completed_cycles=cycle-1)\n\n        for cycle in range(1,session[\'max_cycles\']+1):\n            folder=root/(\'synthetic_cycle_%02d\'%cycle)\n            mkdir(folder);directory(folder)\n            def validate_plan(value):\n                obj=runtime[\'plan_validate\'](encode_decision(value),pr)\n                if obj[\'kind\'] not in (\'synthetic_method\',\'no_proposal\') or obj[\'data_scope\']!=\'NONE\':\n                    raise ValueError(\'CYCLE_SYNTHETIC_ONLY\')\n                if previous is not None and obj[\'kind\']!=\'no_proposal\':\n                    prior=previous[\'response\']\n                    if (obj[\'question\']!=prior[\'next_question\'] or obj[\'method\']!=prior[\'next_method\'] or\n                            obj[\'expected_evidence\']!=prior[\'next_expected_evidence\'] or\n                            obj[\'stop_condition\']!=prior[\'next_stop_condition\'] or\n                            obj[\'max_tests\']>prior[\'max_tests\'] or obj[\'budget_minutes\']>prior[\'budget_minutes\']):\n                        raise ValueError(\'CYCLE_NEXT_PLAN_CHANGED\')\n                return obj\n            plan,out=decision(folder,cycle,\'PLAN\',dict(record=pr,previous=previous),validate_plan)\n            if out is not None:return out\n            saved=runtime[\'plan_evaluate\'](plan)\n            if plan[\'kind\']==\'no_proposal\':return finish(\'STOPPED\',cycle-1,\'NO_PROPOSAL\')\n            if plan[\'question\'] in seen_questions:\n                return finish(\'STOPPED\',cycle-1,\'DUPLICATE_QUESTION\')\n            seen_questions.add(plan[\'question\'])\n            effective_plan=plan\n            cr=runtime[\'critique_record\'](pr,saved)\n            def critique(value):\n                return runtime[\'critique_evaluate\'](encode_decision(value[\'response\']),cr,saved)\n            def critique_response(payload):\n                return runtime[\'critique_evaluate\'](encode_decision(payload),cr,saved)\n            # Saved evaluated values are revalidated with their raw response.\n            def critique_value(value):\n                return critique(value) if type(value) is dict and \'response\' in value else critique_response(value)\n            crit,out=decision(folder,cycle,\'CRITIQUE\',dict(record=cr,proposal=plan),critique_value)\n            if out is not None:return out\n            final=crit\n            if crit[\'state\']!=\'READY_FOR_OWNER_CONSIDERATION\':\n                rv=runtime[\'revision_record\'](pr,saved,crit)\n                def revision_value(value):\n                    raw=value[\'response\'] if type(value) is dict and \'response\' in value else value\n                    return runtime[\'revision_evaluate\'](encode_decision(raw),rv,pr,saved,crit)\n                revised,out=decision(folder,cycle,\'REVISION\',dict(record=rv,proposal=plan,critique=crit),revision_value)\n                if out is not None:return out\n                if revised[\'state\']!=\'REASSESSMENT_REQUIRED\':\n                    return finish(\'STOPPED\',cycle-1,\'REVISION_STOP\')\n                rr=runtime[\'reassess_record\'](pr,saved,crit,rv,revised)\n                def reassess_value(value):\n                    raw=value[\'response\'] if type(value) is dict and \'response\' in value else value\n                    return runtime[\'reassess_evaluate\'](encode_decision(raw),rr,revised)\n                final,out=decision(folder,cycle,\'REASSESS\',dict(record=rr,revision=revised),reassess_value)\n                if out is not None:return out\n                if final[\'state\']!=\'READY_FOR_OWNER_CONSIDERATION\':\n                    return finish(\'STOPPED\',cycle-1,final[\'state\'])\n                effective_plan=revised[\'response\'][\'proposal\']\n            fixture=root/\'synthetic_cycle_fixture.local.json\'\n            claim=root/\'synthetic_cycle_fixture_claim.local.json\'\n            expected=runtime[\'pilot_expected\']()\n            if fixture_exists(fixture):\n                measurements=read(fixture)\n                if measurements!=expected or read(claim)!={\'protocol\':runtime[\'PLAN_PILOT_PROTOCOL\']}:\n                    raise ValueError(\'CYCLE_FIXTURE_CHANGED\')\n            else:\n                if response is not None:\n                    raise ValueError(\'CYCLE_RESPONSE_ALREADY_USED\')\n                if not live():return dict(state=\'STOPPED\',completed_cycles=cycle-1)\n                try:once(claim,{\'protocol\':runtime[\'PLAN_PILOT_PROTOCOL\']})\n                except FileExistsError:raise ValueError(\'CYCLE_COMPUTE_UNCERTAIN\')\n                measurements=runtime[\'pilot_compare\']()\n                if measurements!=expected:raise ValueError(\'CYCLE_FIXTURE_MISMATCH\')\n                once(fixture,measurements)\n                return dict(state=\'SAVED\',cycle=cycle,stage=\'FIXED_COMPUTATION\',completed_cycles=cycle-1)\n            record=dict(protocol=runtime[\'PLAN_PILOT_PROTOCOL\'],proposal_sha256=_digest(effective_plan))\n            receipt=runtime[\'pilot_receipt\'](record,measurements)\n            ar=runtime[\'pilot_analysis_record\'](pr,(record,),receipt)\n            def analysis_value(value):\n                raw=value[\'response\'] if type(value) is dict and \'response\' in value else value\n                return runtime[\'pilot_analysis_evaluate\'](encode_decision(raw),ar)\n            analysis,out=decision(folder,cycle,\'ANALYSIS\',dict(record=ar,receipt=receipt,review=final),analysis_value)\n            if out is not None:return out\n            if analysis[\'state\']==\'CYCLE_STOPPED\':\n                return finish(\'STOPPED\',cycle,\'EVALUATOR_STOP\')\n            previous=analysis\n        return finish(\'COMPLETE\',session[\'max_cycles\'],\'FINITE_CYCLE_BUDGET\')\n\nfrom runner_synthetic_offline_cycles import _decision_entry, _decision_shape, _limit\n', 'runner_offline_installed': '"""Explicit installed artificial fixture worker; no real research or transport."""\nimport argparse\nfrom contextlib import contextmanager, nullcontext\nimport json\nimport os\nfrom pathlib import Path\nimport re\nimport sys\nimport time\n\nfrom runner_job_controller import _directory, _once, _read\nimport runner_synthetic_offline_cycles as offline\n\nPAUSED = "installed_offline_pause.local.json"\nRUNTIME = (\n    "plan_validate", "plan_evaluate", "critique_record", "critique_evaluate",\n    "revision_record", "revision_evaluate", "reassess_record", "reassess_evaluate",\n    "pilot_expected", "pilot_compare", "PLAN_PILOT_PROTOCOL", "pilot_receipt",\n    "pilot_analysis_record", "pilot_analysis_evaluate",\n)\n\n\ndef trial_record(g):\n    tasks = [dict(id="CTL-%03d" % i, priority=i, status="completed") for i in range(1, 7)]\n    tasks[0]["status"] = "blocked"\n    tasks[4]["decision"] = "no_go_for_new_predictive_models_on_this_branch"\n    tasks[5]["status"] = "approval_required"\n    q = dict(schema_version=1, revision=2, holdout=dict(year=2026, status="locked"), tasks=tasks)\n    lease = dict(schema_version=1, status="idle", owner=None, task_ids=[], expires_utc=None)\n    return g["plan_record"](g["job_snapshot"](q, lease))\n\n\ndef answer(g, record, request):\n    n, stage, ctx = request["cycle"], request["stage"], request["context"]\n    question = "What does the fixed invented session fixture show in synthetic round %d?"\n    method = "Compare the same invented session-boundary measurements."\n    evidence = "Counts from the fixed invented fixture only."\n    stop = "Stop after the existing fixed synthetic comparison."\n    if stage == "PLAN":\n        value = g["plan_template"](record)\n        value.update(kind="synthetic_method", question=question % n, method=method,\n                     novelty="Local artificial comparison only.", expected_evidence=evidence,\n                     stop_condition=stop, budget_minutes=5, max_tests=1, prior_tasks=[])\n    elif stage == "CRITIQUE":\n        value = g["critique_template"](ctx["record"])\n        for review in value["assessments"].values():\n            review.update(status="supported", evidence="Checked against artificial-only rules and inputs.")\n        value["improvement"] = "Keep all results labeled as an artificial fixture."\n    elif stage == "ANALYSIS":\n        value = g["pilot_analysis_template"](ctx["record"])\n        value.update(interpretation="Compare previously saved invented session-boundary counts.",\n                     limitations="No real or independent review evidence.",\n                     decision="propose", next_question=question % (n + 1), next_method=method,\n                     next_expected_evidence=evidence, next_stop_condition=stop,\n                     budget_minutes=5, max_tests=1)\n    else:\n        raise ValueError("OFFLINE_LAB_UNEXPECTED_STAGE")\n    return dict(cycle=n, stage=stage, request_sha256=request["request_sha256"], payload=value)\n\n\n@contextmanager\ndef lock(base, token, create):\n    path = base / ("." + token + ".lock")\n    if os.path.lexists(path):\n        if path.is_symlink() or not path.is_file() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:\n            raise ValueError("OFFLINE_LAB_LOCK_PATH")\n    flags = os.O_RDWR | (os.O_CREAT if create else 0) | getattr(os, "O_NOFOLLOW", 0)\n    with os.fdopen(os.open(path, flags, 0o600), "r+b") as handle:\n        if os.name == "nt":\n            import msvcrt\n            if os.fstat(handle.fileno()).st_size == 0:\n                handle.write(b"\\0")\n                handle.flush()\n            handle.seek(0)\n            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)\n        else:\n            import fcntl\n            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)\n        try:\n            yield\n        finally:\n            if os.name == "nt":\n                handle.seek(0)\n                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)\n            else:\n                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)\n\n\ndef run(args, g):\n    base = _directory(Path(os.environ["LOCALAPPDATA"]))\n    for part in ("CTL_Runner_v2", "offline_synthetic"):\n        child = base / part\n        if args.action == "start":\n            child.mkdir(exist_ok=True)\n        base = _directory(child)\n    root = base / args.trial_id\n    clock = lambda: int(time.time())\n    guard = nullcontext()\n    with lock(base, args.trial_id, args.action == "start"):\n        record = trial_record(g)\n        if args.action == "start":\n            root.mkdir()\n            offline.create_session(root, args.trial_id, clock(), 1800, record,\n                                   approved=True, max_cycles=args.max_cycles)\n        root = _directory(root)\n        snapshot = offline.status(root, execution_lock=guard)\n        session = offline._session(root)\n        if snapshot["session_id"] != args.trial_id or session["queue_record"] != record:\n            raise ValueError("OFFLINE_LAB_BINDING")\n        pause = root / PAUSED\n        identity = dict(scope=offline.SCOPE, session_id=args.trial_id,\n                        max_cycles=snapshot["max_cycles"])\n        paused = os.path.lexists(pause)\n        if paused and _read(pause) != identity:\n            raise ValueError("OFFLINE_LAB_PAUSE_CHANGED")\n        revoked = os.path.lexists(root / offline.REVOKED)\n        expired = not (session["issued"] <= clock() < session["expires"])\n        terminal = None\n        if os.path.lexists(root / offline.TERMINAL):\n            terminal = _read(root / offline.TERMINAL)["state"]\n        if args.action == "pause" and not (paused or revoked or terminal or expired):\n            _once(pause, identity)\n            paused = True\n        elif args.action == "revoke" and terminal is None:\n            offline.revoke(root, execution_lock=guard)\n            revoked = True\n        elif args.action == "resume":\n            if revoked or terminal or expired:\n                raise ValueError("OFFLINE_LAB_NOT_RESUMABLE")\n            if paused:\n                pause.unlink()\n                paused = False\n        elif args.action == "tick" and not (paused or revoked or terminal or expired):\n            runtime = {name: g[name] for name in RUNTIME}\n            before = snapshot["completed_cycles"]\n            def step(response=None):\n                return offline.tick(root, runtime, now=clock, authorized=lambda candidate: candidate == session,\n                                    execution_lock=guard, response=response)\n            for _ in range(16):\n                outcome = step()\n                if outcome["state"] == "NEED_DECISION":\n                    outcome = step(answer(g, record, outcome["request"]))\n                snapshot = offline.status(root, execution_lock=guard)\n                if outcome["state"] in ("COMPLETE", "STOPPED"):\n                    terminal = outcome["state"] if os.path.lexists(root / offline.TERMINAL) else None\n                    break\n                if snapshot["completed_cycles"] > before:\n                    if snapshot["remaining_cycles"] == 0:\n                        terminal = step()["state"]\n                    break\n            else:\n                raise ValueError("OFFLINE_LAB_TRANSITION_BOUND")\n            expired = not (session["issued"] <= clock() < session["expires"])\n        snapshot = offline.status(root, execution_lock=guard)\n        # Expiry/revocation prevents new execution, not historical evidence readback.\n        state = terminal or ("STOPPED" if revoked or expired else "PAUSED" if paused else "READY")\n        proof = dict(session_id=args.trial_id, max_cycles=snapshot["max_cycles"], analysis=[])\n        prefixes = []\n        for n in range(1, snapshot["completed_cycles"] + 1):\n            evidence = _read(root / ("synthetic_cycle_%02d" % n) / "analysis.local.json")\n            proof["analysis"].append(evidence["analysis_binding"])\n            prefixes.append(offline._digest(proof))\n        fixture = root / "synthetic_cycle_fixture.local.json"\n        computed = 0\n        if os.path.lexists(fixture):\n            claim = root / "synthetic_cycle_fixture_claim.local.json"\n            if (_read(fixture) != g["pilot_expected"]() or\n                    _read(claim) != {"protocol": g["PLAN_PILOT_PROTOCOL"]}):\n                raise ValueError("OFFLINE_LAB_FIXTURE_CHANGED")\n            computed = 1\n        return dict(snapshot, state=state, provider="NONE", evidence_sha256=offline._digest(proof),\n                    cycle_prefix_sha256=prefixes, fixed_computations=computed)\n\n\ndef cli(argv, g):\n    p = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)\n    sub = p.add_subparsers(dest="action", required=True)\n    for action in ("start", "status", "tick", "pause", "resume", "revoke"):\n        command = sub.add_parser(action, add_help=False, allow_abbrev=False, exit_on_error=False)\n        command.add_argument("--trial-id", required=True)\n        if action == "start":\n            command.add_argument("--max-cycles", type=int, choices=range(1, 6), default=2)\n    try:\n        # Exact argument shape prevents argparse from reflecting unknown values.\n        if (len(argv) not in (3, 5) or argv[0] not in ("start", "status", "tick", "pause", "resume", "revoke")\n                or argv[1] != "--trial-id" or re.fullmatch(r"[0-9a-f]{32}", argv[2]) is None\n                or (len(argv) == 5 and (argv[0] != "start" or argv[3] != "--max-cycles"\n                                       or re.fullmatch("[1-5]", argv[4]) is None))):\n            raise ValueError("OFFLINE_LAB_OPTIONS")\n        result = run(p.parse_args(argv), g)\n        output = (json.dumps(result, sort_keys=True) + "\\n").encode("ascii")\n        os.write(1, output)\n        return 0\n    except (argparse.ArgumentError, ValueError, RuntimeError, OSError, KeyError):\n        os.write(2, b"OFFLINE_LAB_REFUSED\\n")\n        return 2\n'}
# END REVIEWED CONTINUATION BUNDLE


def runner_waiting_text(parent,blocked=False):
    if blocked:
        return '自動実行 停止中 / 最新の停止理由はログ / 研究ロック中'
    if os.path.lexists(parent/'continuation_revoked.json'):
        return '追加人工枠 取消済み / 保存済み結果は保持 / 研究ロック中'
    if os.path.lexists(parent/'continuation_grant.json'):
        return '追加人工枠 期限外・未有効 / 履歴と上限は保持 / 研究ロック中'
    if all((seq_batch_path(parent,n)/SEQ_CLOSED).is_file() for n in range(1,4)):
        return '既存12件の完了記録あり / 追加枠は未許可 / 研究ロック中'
    return '自動待受 OFF / 有効な保存済み許可なし / 研究ロック中'


def install_runner_controls(owner):
    # Reserve the bottom strip before the expanding log/body receives space.
    # Keep the base desktop's geometry manager, and never put research buttons
    # in its already crowded link/update toolbar.
    root=owner.root
    packed=root.pack_slaves()
    gridded=root.grid_slaves()
    footer=ttk.Frame(root,padding=(8,4,8,6))
    if gridded:
        columns,rows=root.grid_size()
        footer.grid(row=rows,column=0,columnspan=max(1,columns),sticky='ew')
    elif packed:
        footer.pack(side='bottom',fill='x',before=packed[0])
    else:
        footer.pack(side='bottom',fill='x')
    owner.research_lock_label=ttk.Label(footer,
        text='実市場研究・2026封印データ: ロック中 / 人工試験のみ',
        anchor='w',wraplength=580)
    owner.research_lock_label.pack(fill='x',pady=(0,2))
    connection=ttk.Frame(footer)
    connection.pack(fill='x')
    connection.columnconfigure(0,weight=3)
    connection.columnconfigure(1,weight=1)
    connection.columnconfigure(2,weight=1)
    connection.columnconfigure(3,weight=1)
    connection.columnconfigure(4,weight=1)
    owner.auto_remote_btn=ttk.Button(connection,text='自動待受 ON/OFF',command=owner.toggle_remote_auto)
    owner.auto_remote_btn.grid(row=0,column=0,sticky='ew',padx=2,pady=2)
    owner.hlt_btn=ttk.Button(connection,text='Hub連携',command=lambda:owner.hlt_settings())
    owner.hlt_btn.grid(row=0,column=1,sticky='ew',padx=2,pady=2)
    if hasattr(owner,'hlt_copy_pairing_path'):
        owner.hlt_path_btn=ttk.Button(connection,text='接続ファイル場所コピー',command=owner.hlt_copy_pairing_path)
        owner.hlt_path_btn.grid(row=0,column=2,sticky='ew',padx=2,pady=2)
    if hasattr(owner,'hlt_check_readiness'):
        owner.hlt_ready_btn=ttk.Button(connection,text='接続準備確認',command=owner.hlt_check_readiness)
        owner.hlt_ready_btn.grid(row=0,column=3,sticky='ew',padx=2,pady=2)
    if hasattr(owner,'hlt_evidence_window'):
        owner.hlt_evidence_btn=ttk.Button(connection,text='試行の証拠',command=owner.hlt_evidence_window)
        owner.hlt_evidence_btn.grid(row=0,column=4,sticky='ew',padx=2,pady=2)
    owner.hlt_status_label=ttk.Label(footer,text='Hub連携: 未設定 / 研究ロック中',
                                    anchor='w',wraplength=580)
    owner.hlt_status_label.pack(fill='x',pady=(2,4))
    # Navigation only: neither selecting a tab nor constructing controls
    # starts diagnostics, touches research data or creates authorization.
    owner.runner_tabs=ttk.Notebook(footer)
    owner.runner_tabs.pack(fill='x')
    owner.runner_main_tab=ttk.Frame(owner.runner_tabs,padding=3)
    owner.runner_check_tab=ttk.Frame(owner.runner_tabs,padding=3)
    owner.runner_tabs.add(owner.runner_main_tab,text='研究管理')
    owner.runner_tabs.add(owner.runner_check_tab,text='詳細・検査')
    groups=(
        (owner.runner_main_tab,(
            ('folder_btn','研究データ設定',owner.configure_folders),
            ('catalog_btn','市場ZIP目録',owner.run_market_catalog),
            ('selection_btn','銘柄候補',owner.open_market_selection),
            ('job_manager_btn','ジョブ管理',owner.open_job_manager),
            ('control_plane_btn','研究実行管理',owner.run_control_plane),
            ('migration_btn','研究資産取込準備',owner.prepare_migration_backup),
            ('research_store_btn','研究DB取込・確認',owner.manage_research_store),
        )),
        (owner.runner_check_tab,(
            ('probe_btn','研究基盤テスト',owner.run_research_probe),
            ('ohlcv_btn','OHLCV人工検査',owner.run_ohlcv_probe),
            ('parquet_btn','Parquet環境',owner.configure_parquet),
            ('synthetic_run_btn','人工研究実行',owner.run_synthetic_research),
            ('footer_probe_btn','実Parquet構造',owner.run_footer_probe),
            ('batch_adapter_btn','実データ集計接続',owner.run_batch_adapter_probe),
            ('dual_guard_btn','排他・再開テスト',owner.run_dual_guard),
            ('diag_btn','デバッグ報告',owner.open_diagnostics),
        )),
    )
    for frame,items in groups:
        for i,(attr,label,command) in enumerate(items):
            btn=ttk.Button(frame,text=label,command=command)
            btn.grid(row=i//4,column=i%4,sticky='ew',padx=2,pady=2)
            setattr(owner,attr,btn)
        for column in range(4):
            frame.columnconfigure(column,weight=1,uniform='research')
    owner.runner_footer=footer


class DataDesktop(UpdateDesktop):
    def __init__(self, *args, **kwargs):
        self.folder_dialog = None
        self.parquet_busy = False
        self.parquet_results = queue.Queue()
        self.catalog_busy = False
        self.catalog_results = queue.Queue()
        super().__init__(*args, **kwargs)
        self.diag_results=queue.Queue()
        self.ctl001_snapshot_done=False
        self.ctl001_status_ready=False
        self.ctl001_status_attempted=False
        install_runner_controls(self)
        self.remote_auto_blocked=False
        self.remote_auto_cancel=None
        self.runner_execution_lock=threading.Lock()
        self.hlt_v2_selected=any(os.path.lexists(Path(self.path).parent/name)
                                 for name in ('hlt_v2','hlt_v2_trials'))
        self.hlt_modules=continuation_modules(include_v2=self.hlt_v2_selected)
        if self.hlt_v2_selected:
            self.hlt_link=self.hlt_modules['runner_hlt_v2_desktop'].DesktopBinding(
                self,globals(),now=lambda:int(time.time()),auto_restore=True)
        else:
            self.hlt_link=self.hlt_modules['runner_hlt_desktop'].DesktopLink(self,globals())
        self.root.after(3000,self.hlt_poll)
        self.root.after(800,self.auto_diagnostics)
        self.root.after(2000,self.auto_remote_poll)

    def hlt_poll(self):
        # Keep the owner reservation until the finite setup worker returns.
        # A drained listener alone does not mean the desktop is idle.
        if (getattr(self,'hlt_v2_queue_pending',False) and self.hlt_link.lifecycle is not None
                and self.hlt_link.lifecycle.drained()):
            self.root.after(500,self.hlt_poll)
            return
        self.hlt_link.poll()
        self.hlt_btn.configure(text='Hub連携 v2' if self.hlt_v2_selected else ('Hub待受・停止' if self.hlt_link.blocks_update() else 'Hub連携'))
        if getattr(self,'hlt_last_status',None)!=self.hlt_link.status:
            self.hlt_last_status=self.hlt_link.status
            self.hlt_status_label.configure(text='Hub連携: '+self.hlt_link.status)
            self.log('Hub連携: '+self.hlt_link.status)
        if not self.closing or self.hlt_link.blocks_update():
            self.root.after(500,self.hlt_poll)

    def hlt_diagnostic(self,code):
        # Fixed local messages only. Never interpolate exceptions, tokens or keys.
        messages={
            'BUSY':'他の処理中です。終了後に確認してください。',
            'CANCELLED':'設定を中止しました。新規許可なし。',
            'OLD_PERMISSION':'旧試験の許可・記録を確認してください。新規許可なし。',
            'AUTH':'保存済み認証を確認してください。',
            'QUEUE':'固定人工課題の取得・照合に失敗しました。認証と通信を確認してください。',
            'DB_FULL':'研究DBの保存上限です。既存結果を保持し、新規許可を作成しません。',
            'DB':'研究DBを確認してください。自動修復・上書きなし。',
            'PARTIAL':'接続設定が不完全、または保存に失敗しました。既存記録を確認してください。',
            'CHANGED':'設定確認中に状態が変化しました。新規許可なし。',
            'PATH':'接続ファイルを確認できません。既存設定を確認してください。',
            'UNKNOWN':'原因未確認。既存記録を保持し、自動再実行しません。'}
        code=code if code in messages else 'UNKNOWN'
        self.log('Hub連携 ['+code+'] '+messages[code])

    def hlt_evidence_sources(self):
        """Explicit local source routing, not a change in selected protocol."""
        base=Path(self.path).parent
        legacy=self.hlt_modules['runner_hlt_desktop']
        items=[('v1',p) for p in legacy.evidence_roots(base)]
        if any(os.path.lexists(base/name) for name in ('hlt_v2','hlt_v2_trials')):
            trials=self.hlt_modules.get('runner_hlt_v2_trials')
            if trials is None:trials=continuation_modules(include_v2=True)['runner_hlt_v2_trials']
            items.extend(('v2',p) for p in trials.roots(base))
        return tuple(items)

    def hlt_evidence_read(self,source,*,save=False):
        base=Path(self.path).parent
        if source not in self.hlt_evidence_sources():
            raise ValueError('HLT_EVIDENCE_SELECTION')
        version,root=source
        if version=='v1':
            module=self.hlt_modules['runner_hlt_desktop']
            return module.capture_final_evidence(base,root,module.PairingVault,
                version=VERSION,now=int(time.time()),read_only=not save)
        if version!='v2':
            raise ValueError('HLT_EVIDENCE_SELECTION')
        # Evidence inspection does not activate the protocol or create grants.
        module=self.hlt_modules.get('runner_hlt_v2_evidence')
        if module is None:
            module=continuation_modules(include_v2=True)['runner_hlt_v2_evidence']
        return module.capture(base,version=VERSION,now=int(time.time()),read_only=not save,trial_root=root)

    def hlt_evidence_window(self):
        if self.closing:
            return
        import json
        try:
            roots=self.hlt_evidence_sources()
        except Exception:
            self.log('Hub連携：試行一覧を確認できません。既存記録を保持。')
            return
        if not roots:
            self.log('Hub連携：保存対象の試行はまだありません。')
            return
        dialog=tk.Toplevel(self.root)
        dialog.title('試行のローカル証拠')
        dialog.geometry('680x430')
        dialog.minsize(420,300)
        dialog.transient(self.root)
        footer=ttk.Frame(dialog,padding=8)
        footer.pack(side='bottom',fill='x')
        top=ttk.Frame(dialog,padding=8)
        top.pack(side='top',fill='x')
        ttk.Label(top,text='保存時点の集計です。現在の権限やDB状態の保証ではありません。',wraplength=380).pack(anchor='w')
        labels=[]
        old_count=0;v2_count=0
        for protocol,_ in roots:
            if protocol=='v2':
                labels.append('v2 初回試行' if v2_count==0 else 'v2 追加試行 %02d'%v2_count)
                v2_count+=1
            else:
                labels.append('v1 初回試行' if old_count==0 else 'v1 追加試行 %02d'%old_count)
                old_count+=1
        selection=ttk.Combobox(top,values=labels,state='readonly')
        selection.pack(fill='x',pady=4)
        selection.current(len(roots)-1)
        frame=ttk.Frame(dialog,padding=(8,0,8,0))
        frame.pack(fill='both',expand=True)
        view=tk.Text(frame,wrap='word',state='disabled',height=10)
        scroll=ttk.Scrollbar(frame,command=view.yview)
        view.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        view.pack(side='left',fill='both',expand=True)
        def show(text):
            view.configure(state='normal')
            view.delete('1.0','end')
            view.insert('end',text)
            view.configure(state='disabled')
        def inspect(save=False):
            if self.closing:
                return
            index=selection.current()
            if not 0<=index<len(roots):
                show('試行を選択してください。')
                return
            locked=False
            try:
                if self.hlt_evidence_sources()!=roots:
                    show('試行一覧が変化しました。画面を開き直してください。')
                    return
                if save:
                    if (not self.hlt_link.idle() or self.hlt_link.blocks_update()
                            or getattr(self,'hlt_setup_prompt',False) or getattr(self,'hlt_v2_queue_pending',False)):
                        show('処理中です。終了後に証拠を保存してください。')
                        return
                    locked=self.runner_execution_lock.acquire(blocking=False)
                    if not locked:
                        show('他の処理中です。証拠は変更しません。')
                        return
                state,report=self.hlt_evidence_read(roots[index],save=save)
                if report is None:
                    show('保存済み証拠なし / 未確定の試行は保存しません。')
                else:
                    show('保存時点の検証済み集計（現在状態ではありません）\n'+
                         json.dumps(report,ensure_ascii=False,indent=2,sort_keys=True))
            except Exception:
                show('証拠を確認・保存できません。既存記録保持 / 自動再実行なし。')
            finally:
                if locked:
                    self.runner_execution_lock.release()
        selection.bind('<<ComboboxSelected>>',lambda event:inspect())
        ttk.Button(footer,text='読込',command=inspect).pack(side='left',padx=2)
        ttk.Button(footer,text='未保存の確定証拠を保存',command=lambda:inspect(True)).pack(side='left',padx=2)
        ttk.Button(footer,text='閉じる',command=dialog.destroy).pack(side='right',padx=2)
        inspect()
        return dialog

    def hlt_check_readiness(self):
        # Local observation only: no queue fetch, socket bind, provisioning or consent.
        link=self.hlt_link
        if self.closing or getattr(self,'hlt_setup_prompt',False) or not link.idle():
            self.hlt_diagnostic('BUSY')
            return
        parent=Path(self.path).parent
        module=self.hlt_modules['runner_hlt_desktop']
        try:
            active=module.current_root(parent)
            if active!=parent or os.path.lexists(active/module.SETUP):
                module.previous_closed(active,module.PairingVault)
        except Exception:
            self.hlt_diagnostic('OLD_PERMISSION')
            return
        if not self.saved_token or self.token.get().strip()!=self.saved_token:
            self.hlt_diagnostic('AUTH')
            return
        if os.path.lexists(parent/'research_store.sqlite'):
            try:
                self.hlt_modules['runner_research_store'].store_binding(parent/'research_store.sqlite',require_capacity=True)
            except Exception as exc:
                self.hlt_diagnostic('DB_FULL' if str(exc)=='LAB_TERMINAL_LIMIT' else 'DB')
                return
            db='保存候補あり（空きの確認のみ）'
        else:
            db='専用DB未設定'
        self.log('Hub連携 [LOCAL_READY] 旧許可・保存済み認証を確認 / '+db+
                 ' / 課題取得・ポート・新規同意は未確認。接続設定で確認してください。')

    def hlt_copy_pairing_path(self):
        # Explicit local clipboard operation; encrypted file path only, never its contents.
        try:
            module=self.hlt_modules['runner_hlt_desktop']
            active=module.current_root(Path(self.path).parent)
            if self.hlt_v2_selected:
                trials=self.hlt_modules['runner_hlt_v2_trials']
                if self.hlt_link.root_error or self.hlt_link.root!=trials.current_root(Path(self.path).parent):
                    raise ValueError('PAIRING_PATH')
            target=(self.hlt_link.root/'hlt_v2_pairing.dpapi' if self.hlt_v2_selected else active/'hlt_pairing.dpapi')
            info=target.lstat()
            import stat
            if not stat.S_ISREG(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:
                raise ValueError('PAIRING_PATH')
            self.root.clipboard_clear()
            self.root.clipboard_append(str(target))
            self.log('Hub連携：暗号化接続ファイルの場所をコピーしました。鍵のコピーではありません。')
        except Exception:
            self.hlt_diagnostic('PATH')

    def hlt_settings(self):
        if self.closing:
            return
        if getattr(self,'hlt_setup_prompt',False):
            self.hlt_diagnostic('BUSY')
            return
        from tkinter import filedialog
        link=self.hlt_link
        if self.hlt_v2_selected:
            return self.hlt_v2_settings()
        if link.blocks_update():
            if messagebox.askyesno('Hub連携の停止','この人工セッションの許可を永続取消し、通信を終了しますか？',parent=self.root):
                try:link.stop()
                except Exception:self.log('Hub連携：取消保存を確認できません。今の起動中は停止。')
            return
        parent=Path(self.path).parent
        module=self.hlt_modules['runner_hlt_desktop']
        try:
            active=module.current_root(parent)
            if active!=parent or os.path.lexists(active/module.SETUP):
                module.previous_closed(active,module.PairingVault)
        except ValueError as exc:
            if str(exc)=='HLT_PREVIOUS_NOT_REVOKED' and link.idle() and active==link.root:
                if messagebox.askyesno('保存済みHub連携許可の取消',
                    '既存の人工セッションの許可を永続取消しますか？ 保存結果は保持し、新しい許可は作成しません。',
                    parent=self.root):
                    try:link.revoke_inactive(approved=True)
                    except Exception:self.log('Hub連携：取消保存を確認できません。新規試験を作成しません。')
                return
            self.hlt_diagnostic('OLD_PERMISSION')
            return
        except Exception:
            self.hlt_diagnostic('OLD_PERMISSION')
            return
        if not link.idle():
            self.hlt_diagnostic('BUSY')
            return
        if not self.saved_token or self.token.get().strip()!=self.saved_token:
            self.hlt_diagnostic('AUTH')
            return
        token=self.saved_token
        self.hlt_setup_prompt=True
        try:
            version=messagebox.askyesnocancel('Hub通信方式',
                'はい: 新しいUTF-8通信 v2（接続設定のみ）\nいいえ: 従来方式 v1\nキャンセル: 設定しない',parent=self.root)
            if version is None:return
            if self.closing or self.hlt_link is not link or not link.idle() or self.saved_token!=token or self.token.get().strip()!=token:
                self.hlt_diagnostic('CHANGED');return
            if version is True:
                modules=continuation_modules(include_v2=True)
                v2=modules['runner_hlt_v2_desktop']
                try:
                    v2.prepare_setup(self,approved=True)
                except Exception:
                    self.hlt_diagnostic('PARTIAL')
                finally:
                    if os.path.lexists(parent/'hlt_v2'):
                        self.hlt_modules=modules;self.hlt_v2_selected=True
                        self.hlt_link=v2.DesktopBinding(self,globals(),now=lambda:int(time.time()),auto_restore=True)
                if self.hlt_v2_selected:
                    self.log('Hub v2：接続設定を確認。接続ファイル場所コピーを使用してください。研究実行は別途同意。')
                return
            if not messagebox.askyesno('新規の有限Hub連携許可',
                '同じPCのHubに、固定人工計算1回を共有する最大2サイクル・40通信・30分のローカル実行を許可します。'
                '市場・2026・私有研究・公開投稿・外部AI送信は許可しません。'
                '旧試験は永続取消・消費・不確定記録を保持します。別の新規試験だけを作成します。Hub側のAI送信許可は別に設定します。許可しますか？',
                parent=self.root):
                self.hlt_diagnostic('CANCELLED')
                return
            storage_approved=False
            if os.path.lexists(parent/'research_store.sqlite'):
                storage_approved=messagebox.askyesno('Lab研究DBへの保存許可',
                    'この新しい人工試験の確定済み終端結果だけを、既存のLab専用研究DBに自動保存しますか？'
                    '実市場・2026・私有成果の外部送信は許可しません。',parent=self.root)
        finally:
            self.hlt_setup_prompt=False
        if self.hlt_link is not link or not link.idle() or self.saved_token!=token or self.token.get().strip()!=token:
            self.hlt_diagnostic('CHANGED')
            return
        self.busy=self.parquet_busy=True
        self.buttons()
        results=queue.Queue()
        def work():
            stage='CHANGED'
            try:
                with self.runner_execution_lock:
                    if self.closing or self.saved_token!=token:
                        raise ValueError('HLT_SETUP_STOP')
                    api=lambda endpoint,method='GET',body=None:dual_api(endpoint,method,body,token=token)
                    stage='QUEUE'
                    record=plan_record(job_fetch(api))
                    stage='CHANGED'
                    if self.closing or self.saved_token!=token:
                        raise ValueError('HLT_SETUP_STOP')
                    if storage_approved:
                        stage='DB'
                        self.hlt_modules['runner_research_store'].store_binding(parent/'research_store.sqlite',require_capacity=True)
                    stage='PARTIAL'
                    path=module.provision_next(parent,globals(),record,token,
                        now=int(time.time()),approved=True,storage_approved=storage_approved)
                results.put(('OK',path))
            except Exception as exc:
                # Exact allowlisted errors only; no raw diagnostic exception.
                if str(exc)=='LAB_TERMINAL_LIMIT':stage='DB_FULL'
                results.put((stage,None))
        def done():
            try:code,ok=results.get_nowait()
            except queue.Empty:
                self.root.after(100,done)
                return
            self.busy=self.parquet_busy=False
            self.buttons()
            if ok:
                self.hlt_link=module.DesktopLink(self,globals())
                self.log('Hub連携設定を暗号化保存。接続ファイル場所コピーでHub側の選択欄へ貼り付けできます。鍵の表示・コピーは不要です。')
            else:
                self.hlt_diagnostic(code)
        threading.Thread(target=work,daemon=False).start()
        self.root.after(100,done)

    def hlt_v2_settings(self):
        link=self.hlt_link
        if self.closing or getattr(self,'hlt_setup_prompt',False):return
        if not link.blocks_update():
            if not link.idle():
                self.hlt_diagnostic('BUSY');return
            module=self.hlt_modules['runner_hlt_v2_desktop']
            if link.root_error:
                self.hlt_diagnostic('PARTIAL');return
            if os.path.lexists(link.root/module.SETUP_STOP):
                token=self.saved_token
                if not token or self.token.get().strip()!=token:
                    self.hlt_diagnostic('AUTH');return
                self.hlt_setup_prompt=True
                path=None
                try:
                    if not messagebox.askyesno('Hub v2 新規接続試行',
                        '以前の取消・記録は保持します。新しい独立した接続設定を作りますか？ 実行許可は別途必要です。',parent=self.root):
                        return
                    if (self.closing or self.hlt_link is not link or not link.idle()
                            or link.blocks_update() or self.saved_token!=token or self.token.get().strip()!=token):
                        self.hlt_diagnostic('CHANGED');return
                    try:
                        path=module.prepare_setup(self,approved=True,fresh=True)
                    except Exception:
                        self.hlt_diagnostic('PARTIAL')
                    # On partial allocation never continue with the old root.
                    self.hlt_link=module.DesktopBinding(self,globals(),now=lambda:int(time.time()),auto_restore=True)
                    if path is not None:
                        self.log('Hub v2：新規接続設定を作成しました。接続ファイル場所コピーを使用してください。実行は別途同意。')
                finally:self.hlt_setup_prompt=False
                return
            self.hlt_setup_prompt=True
            try:
                if messagebox.askyesno('Hub v2 保存済み許可の取消',
                    '待受が停止中でも保存済み設定・実行許可を永続取消できます。結果は保持します。取消しますか？',parent=self.root):
                    if not self.closing and self.hlt_link is link and link.idle():
                        try:link.revoke_inactive(approved=True)
                        except Exception:self.log('Hub v2：取消記録を確認できません。自動再開しません。')
            finally:self.hlt_setup_prompt=False
            return
        self.hlt_setup_prompt=True
        started=False
        try:
            module=self.hlt_modules['runner_hlt_v2_desktop']
            can_authorize=link.host is None and not os.path.lexists(link.root/module.EXECUTION_CONSENT)
            if can_authorize:
                try:link.control.read_binding()
                except Exception:can_authorize=False
            if can_authorize:
                token=self.saved_token
                choice=messagebox.askyesnocancel('Hub v2 実行同意',
                    'はい: 最大2人工サイクル・40状態変更・30分の実行を許可。市場・2026・私有研究・公開投稿・外部AI送信は許可しません。\nいいえ: 接続を永続取消\nキャンセル: 変更しない',parent=self.root)
                if choice is None:return
                if choice is True:
                    if (self.closing or self.hlt_link is not link or not link.reserved or
                            link.cancel.is_set() or not link.setup_allowed() or
                            self.saved_token!=token or self.token.get().strip()!=token):
                        self.hlt_diagnostic('CHANGED');return
                    storage_approved=False
                    if os.path.lexists(Path(self.path).parent/'research_store.sqlite'):
                        storage_approved=messagebox.askyesno('Lab研究DBへの保存許可',
                            'この人工試験の確定済み終了結果だけを既存のLab専用研究DBに自動保存しますか？',parent=self.root)
                    if (self.closing or self.hlt_link is not link or not link.reserved or
                            link.cancel.is_set() or not link.setup_allowed() or
                            self.saved_token!=token or self.token.get().strip()!=token):
                        self.hlt_diagnostic('CHANGED');return
                    result=queue.Queue()
                    def work():
                        try:
                            api=lambda endpoint,method='GET',body=None:dual_api(endpoint,method,body,token=token)
                            result.put((True,plan_record(job_fetch(api))))
                        except Exception:result.put((False,None))
                    def done():
                        try:ok,record=result.get_nowait()
                        except queue.Empty:
                            self.root.after(100,done);return
                        self.hlt_v2_queue_pending=False
                        self.hlt_setup_prompt=False
                        if (self.hlt_link is not link or self.closing or link.cancel.is_set() or
                                not link.reserved or not link.setup_allowed() or
                                self.saved_token!=token or self.token.get().strip()!=token):
                            self.hlt_diagnostic('CHANGED');return
                        if not ok:
                            self.hlt_diagnostic('QUEUE');return
                        try:
                            link.authorize_execution(record,approved=True,storage_approved=storage_approved)
                            link.attach_existing(approved=True)
                        except Exception:self.hlt_diagnostic('PARTIAL')
                    self.hlt_v2_queue_pending=True
                    try:threading.Thread(target=work,daemon=False).start()
                    except BaseException:
                        self.hlt_v2_queue_pending=False
                        raise
                    started=True
                    self.root.after(100,done)
                    return
            elif not messagebox.askyesno('Hub v2 停止','接続・既存実行許可を永続取消しますか？',parent=self.root):
                return
            if self.hlt_link is not link or self.closing:return
            try:link.stop(approved=True)
            except Exception:self.log('Hub v2：取消保存を確認できません。通信停止。')
        finally:
            if not started:self.hlt_setup_prompt=False

    def stop(self):
        link=getattr(self,'hlt_link',None)
        if link is not None and link.blocks_update():
            try:
                if getattr(self,'hlt_v2_selected',False):link.stop(approved=True)
                else:link.stop()
            except Exception:self.log('Hub連携：取消保存を確認できません。通信は停止中。')
            return
        return super().stop()

    def close(self):
        if self.closing:
            return
        link=getattr(self,'hlt_link',None)
        if link is not None and link.blocks_update():
            # Latch closing before draining: no new jobs between listener
            # release and destruction by the existing Desktop.drain loop.
            self.closing=True
            link.shutdown()
            self.buttons()
            return
        return super().close()

    def toggle_remote_auto(self):
        if self.closing:
            return
        if getattr(self,'hlt_v2_selected',False):
            self.log('Hub v2 選択中：旧自動待受の新規許可なし。')
            return
        parent=Path(self.path).parent
        try:
            active=auto_remote_read(parent,int(time.time()))
        except Exception:
            active=True
        if not active:
            try:
                active=continuation_read(parent,int(time.time()))
            except Exception:
                active=True
        if active:
            self.remote_auto_blocked=True
            if self.remote_auto_cancel is not None:
                self.remote_auto_cancel.set()
            try:
                auto_remote_disable(parent)
                if (parent/'continuation_grant.json').exists():
                    continuation_stop(parent)
                self.auto_remote_btn.configure(text='自動待受 OFF')
                self.log('自動待受：許可取消。再起動後も停止します。')
            except Exception:
                self.log('自動待受：許可の保存に失敗。今の起動中は停止。設定ファイルを確認してください。')
            return
        if self.busy or self.resident or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        if not self.saved_token or self.token.get().strip()!=self.saved_token:
            self.log('自動待受：既存の暗号化トークン保存を先に有効にしてください。')
            return
        if os.path.lexists(parent/'research_store.sqlite'):
            self.log('旧自動待受：Lab専用DB優先のため新規許可を作成しません。保存済み履歴は保持。')
            return
        if any((parent/name).exists() for name in ('continuation_grant.json','continuation_revoked.json')):
            self.log('追加許可枠は設定済み・終了・失効・取消のいずれかです。枠の再作成は行いません。')
            return
        if all((seq_batch_path(parent,n)/SEQ_CLOSED).is_file() for n in range(1,4)):
            if messagebox.askyesno('追加の有限実行枠',
                    '完了済み12件の記録を保持し、同じPR #47で追加の人工計算を最大24件・24時間だけ許可します。'
                    '市場・封印データや私有成果の公開は許可しません。以後の個別操作は不要です。追加枠を許可しますか？',parent=self.root):
                self.enable_continuation()
            return
        if not messagebox.askyesno('自動待受の許可','起動・更新後も24時間以内、全履歴合計12件までの人工計算をPR #47から自動受信・返信します。市場・封印データは対象外。停止で取消できます。許可しますか？',parent=self.root):
            return
        status_approved=messagebox.askyesno('起動検査の公開許可','公開GitHub PR #47へ起動検査の固定状態（PASS/FAIL等・版番号）をこの許可枠で1回だけ自動返信しますか？ パス・研究数値・資格情報は送りません。いいえでも人工計算は利用できます。',parent=self.root)
        try:
            grant=auto_remote_enable(parent,int(time.time()),approved=True)
            self.ctl001_status_attempted=False
            if status_approved:
                try:
                    ctl001_status_allow(parent,grant,approved=True)
                except Exception:
                    self.log('起動検査公開許可の保存失敗：公開しません。')
            self.remote_auto_blocked=False
            self.auto_remote_btn.configure(text='自動待受 ON')
            self.log('自動待受：許可保存。次回起動・更新でも期限内なら自動再開。')
        except Exception:
            self.log('自動待受：許可保存失敗。開始しません。')

    def enable_continuation(self):
        # Called only after the explicit combined finite-scope consent above.
        parent=Path(self.path).parent
        token=self.saved_token
        self.parquet_busy=True
        self.busy=True
        self.buttons()
        results=queue.Queue()
        def run():
            try:
                with self.runner_execution_lock:
                    if self.closing or not token or self.saved_token!=token:
                        raise ValueError('CONTINUATION_AUTH')
                    api=lambda endpoint,method='GET',body=None:dual_api(endpoint,method,body,token=token)
                    continuation_enable(parent,api,int(time.time()),approved=True)
                results.put(True)
            except Exception:
                results.put(False)
        def poll():
            try:
                ok=results.get_nowait()
            except queue.Empty:
                self.root.after(150,poll)
                return
            self.parquet_busy=False
            self.busy=False
            self.buttons()
            if self.closing:
                return
            self.remote_auto_blocked=not ok
            self.log('追加許可枠を保存しました。自動待受で復帰します。' if ok else
                     '追加許可枠の設定を停止しました。既存履歴は保持します。')
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def auto_remote_poll(self):
        if self.closing:
            return
        if getattr(self,'hlt_v2_selected',False):
            self.remote_auto_blocked=True
            self.auto_remote_btn.configure(text='旧自動待受 停止 / Hub v2')
            return
        def later():
            if not self.closing:
                self.root.after(10000,self.auto_remote_poll)
        parent=Path(self.path).parent
        if os.path.lexists(parent/'research_store.sqlite'):
            self.remote_auto_blocked=True
            self.auto_remote_btn.configure(text='旧自動待受 停止 / Lab専用DB')
            return
        try:
            extra=continuation_read(parent,int(time.time()))
            grant=extra if extra is not None else auto_remote_read(parent,int(time.time()))
        except Exception:
            self.remote_auto_blocked=True
            self.auto_remote_btn.configure(text='自動待受 異常停止')
            later()
            return
        if grant is None or self.remote_auto_blocked:
            self.auto_remote_btn.configure(text=runner_waiting_text(parent,self.remote_auto_blocked))
            later()
            return
        self.auto_remote_btn.configure(text='自動待受 ON')
        if self.busy or self.resident or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            later()
            return
        if not self.saved_token or self.token.get().strip()!=self.saved_token:
            self.auto_remote_btn.configure(text='自動待受 認証待ち')
            later()
            return
        token=self.saved_token
        self.parquet_busy=True
        self.busy=True
        self.buttons()
        self.job_manager_btn.configure(state='disabled')
        self.cancel=threading.Event()
        cancel=self.cancel
        self.remote_auto_cancel=cancel
        results=queue.Queue()
        send_status=extra is None and self.ctl001_status_ready and not self.ctl001_status_attempted
        if send_status:
            self.ctl001_status_attempted=True
        def run():
            try:
                api=lambda endpoint,method='GET',body=None:dual_api(endpoint,method,body,token=token)
                if send_status:
                    try:
                        status=ctl001_status_publish(parent,api,cancel,grant,VERSION)
                    except Exception:
                        status='ERROR'
                else:
                    status=None
                if extra is not None:
                    state,count,report=continuation_host_tick(parent,api,cancel,self.runner_execution_lock,
                        lambda g:not self.closing and self.saved_token==token and not self.remote_auto_blocked)
                else:
                    state,count,report=auto_remote_tick(parent,api,cancel,grant)
                results.put((state,count,report,status))
            except Exception:
                results.put(('ERROR',0,'自動待受：異常停止。再送・再実行なし。',None))
        def poll():
            try:
                state,count,report,status=results.get_nowait()
            except queue.Empty:
                self.root.after(150,poll)
                return
            self.remote_auto_cancel=None
            self.parquet_busy=False
            self.busy=False
            self.buttons()
            self.job_manager_btn.configure(state='normal')
            if self.closing:
                return
            if status not in (None,'NOT_AUTHORIZED'):
                self.log('起動検査の公開返信：'+status)
            if state=='WAITING':
                self.auto_remote_btn.configure(text=('追加人工 %d/%d'%(count,extra['max_commands']) if extra is not None else '自動待受 %d/12'%count))
            else:
                self.remote_auto_blocked=True
                try:
                    if extra is not None:
                        if state!='COMPLETE':
                            continuation_stop(parent)
                    else:
                        auto_remote_disable(parent)
                    self.auto_remote_btn.configure(text='自動待受 OFF')
                except Exception:
                    self.auto_remote_btn.configure(text='自動待受 異常停止')
                    self.log('自動待受：許可取消の保存に失敗。今の起動中は停止。')
                self.log(report)
            later()
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def run_footer_probe(self):
        if self.closing or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        parent=Path(self.path).parent
        if not (parent/FOOTER_REPORT).is_file():
            if not messagebox.askyesno('実Parquet構造','保存済み候補の1銘柄だけ（32MiB以下）をメモリ展開し、構造情報を確認します。2026年の圧縮バイト・フッターに触れる場合がありますが、データ行の復号、研究・評価、展開ファイル保存は行いません。実行しますか？',parent=self.root):
                return
        self.parquet_busy=True
        self.footer_probe_btn.configure(state='disabled')
        results=queue.Queue()
        def run():
            try:
                results.put((True,footer_report_text(market_footer_probe(parent))))
            except Exception:
                results.put((False,'構造確認停止：未設定・不一致・容量超過・既試行・読み取り失敗のいずれか。再試行は自動実行しません。研究実行ロック中。'))
        def poll():
            try:
                ok,result=results.get_nowait()
            except queue.Empty:
                self.root.after(150,poll)
                return
            self.parquet_busy=False
            self.footer_probe_btn.configure(state='normal')
            self.log(result)
            if ok:
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(result)
                    self.log('構造確認報告をクリップボードにコピーしました。')
                except tk.TclError:
                    self.log('構造確認報告のコピーに失敗しました。')
        self.log('実Parquet構造確認：1候補・行復号なし。')
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def run_batch_adapter_probe(self):
        if self.closing or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        parent=Path(self.path).parent
        integration=(parent/BATCH_ADAPTER_REPORT).is_file()
        dest=parent/(SESSION_CONNECTION_REPORT if integration else BATCH_ADAPTER_REPORT)
        if not dest.is_file() and not messagebox.askyesno('実データ接続検査',
                '既存候補1銘柄の最初の観測済み取引日だけを1・5・15・30分足へ接続します。集計の整合性確認のみ。2026年の価格分析・科学研究・結果値の外部出力は行いません。' if integration else
                '既存候補1銘柄だけをメモリ展開し、日時順序と2025年以前のOHLCV形式を確認します。2026年日時列や境界の圧縮ページは内部復号される場合があります。2026年価格の分析・評価や科学研究は実行しません。',parent=self.root):
            return
        self.parquet_busy=True
        self.batch_adapter_btn.configure(state='disabled')
        results=queue.Queue()
        def run():
            try:
                report=market_batch_adapter_probe(parent,integration=integration)
                if integration:
                    results.put('実データ集計接続（1候補・1取引日）\n結果：'+report['status']+'\n1・5・15・30分足の整合性検査 / 研究実行ロック中\n2026年評価なし / 物理隔離未保証 / カレンダー完全性未検証\n価格・銘柄・日時・集計値の出力なし')
                else:
                    results.put(batch_adapter_text(report))
            except Exception:
                results.put('実データ接続検査：停止（設定・既試行・整合性・読み取りを確認）。研究実行ロック中。')
        def poll():
            try:
                result=results.get_nowait()
            except queue.Empty:
                self.root.after(150,poll)
                return
            self.parquet_busy=False
            self.batch_adapter_btn.configure(state='normal')
            self.log(result)
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(result)
                self.log('接続検査報告をクリップボードにコピーしました。')
            except tk.TclError:
                self.log('接続検査報告のコピーに失敗しました。')
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def open_job_manager(self):
        if self.closing or self.busy or self.resident or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        if os.path.lexists(Path(self.path).parent/'research_store.sqlite'):
            self.log('旧GitHubジョブ管理：Lab専用DB優先のため停止。既存履歴は保持。')
            return
        token=self.get_token()
        if not token:
            return
        self.parquet_busy=True
        self.busy=True
        self.buttons()
        self.job_manager_btn.configure(state='disabled')
        results=queue.Queue()
        def run():
            try:
                results.put(job_fetch(lambda endpoint:dual_api(endpoint,token=token)))
            except Exception:
                results.put(None)
        def poll():
            try:
                snapshot=results.get_nowait()
            except queue.Empty:
                self.root.after(150,poll)
                return
            self.parquet_busy=False
            self.busy=False
            self.buttons()
            self.job_manager_btn.configure(state='normal')
            if self.closing:
                return
            if snapshot is None:
                self.log('ジョブ管理：キューまたは共有実行権を確認できないため停止。')
                return
            self.show_job_manager(snapshot)
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def show_job_manager(self,snapshot):
        parent=Path(self.path).parent
        request=None
        saved=None
        invalid=False
        try:
            if (parent/HANDOFF_JOB_FILE).exists():
                request=resume_read(parent/HANDOFF_JOB_FILE)
                if request!=handoff_job_record(snapshot):
                    raise ValueError('RESULT_STALE_REQUEST')
                saved=handoff_result_saved(parent,request)
            elif (parent/HANDOFF_RESULT_FILE).exists():
                raise ValueError('RESULT_MISSING_REQUEST')
        except Exception:
            invalid=True
        win=tk.Toplevel(self.root)
        self.folder_dialog=win
        win.title('研究ジョブ管理（計画・選択）')
        win.transient(self.root)
        win.geometry('780x660')
        pane=ttk.Frame(win,padding=12)
        pane.pack(fill='both',expand=True)
        ttk.Label(pane,text='実行モード選択（現在は計画のみ。研究実行・常駐は開始しません。）',wraplength=620).pack(anchor='w')
        modes=ttk.Frame(pane)
        modes.pack(fill='x',pady=8)
        mode=tk.StringVar(value='manual')
        output=tk.StringVar()
        table=ttk.Treeview(pane,columns=('id','name','status'),show='headings',height=6,selectmode='browse')
        for col,title,width in (('id','課題ID',90),('name','研究課題',220),('status','状態',190)):
            table.heading(col,text=title)
            table.column(col,width=width,stretch=True)
        state_labels={'blocked':'環境・条件待ち','completed':'完了','approval_required':'承認待ち',
                      'pending':'準備待ち','ready':'キュー上の準備完了'}
        for row in snapshot['rows']:
            table.insert('','end',iid=row['id'],values=(row['id'],JOB_LABELS[row['id']],state_labels[row['status']]))
        def decision():
            selected=table.selection()
            return job_decision(snapshot,mode.get(),selected[0] if selected else None)
        def refresh(*_):
            result=decision()
            output.set(job_decision_text(result))
            if 'issue' in locals_ref:
                locals_ref['issue'].configure(state='normal' if handoff_job_allowed(result) and not invalid and saved is None else 'disabled')
        locals_ref={}
        for value,label in (('manual','手動'),('assisted','共同研究'),('autonomous','自律研究')):
            ttk.Radiobutton(modes,text=label,value=value,variable=mode,command=refresh).pack(side='left',padx=8)
        table.pack(fill='x')
        table.bind('<<TreeviewSelect>>',refresh)
        ttk.Label(pane,textvariable=output,justify='left',wraplength=620).pack(anchor='w',pady=10)
        ttk.Label(pane,text='取得時点の表示です。最新状態は閉じて再取得してください。').pack(anchor='w')
        status='保存状態不整合・停止' if invalid else (
            ('報告受理済み：'+saved['state']) if saved is not None else
            ('依頼保存済み：外部AI結果待ち' if request is not None else '依頼未発行'))
        ttk.Label(pane,text=status).pack(anchor='w',pady=4)
        if not invalid and saved is not None:
            ttk.Label(pane,text=job_next_text(saved),wraplength=650).pack(anchor='w')
        mailbar=ttk.Frame(pane)
        mailbar.pack(fill='x',pady=4)
        def mail(action):
            detail=('公開GitHub PR #47へ固定の依頼・回答形式のみを投稿します。私有パス・トークン・研究数値は送信しません。' if action=='send' else
                    '30秒ごとに最大20回、PR #47の回答を確認します。受信・停止・異常・上限で終了します。' if action=='auto' else
                    'PR #47から固定形式の回答を取得し、未検証の自己申告として保存します。')
            if not messagebox.askyesno('GitHub AI通信',detail+' 研究実行は開始しません。',parent=win):
                return
            close()
            if action=='auto':
                self.start_auto_job_mail()
            else:
                self.exchange_job_mail(action)
        mail_enabled=(not invalid and request is not None and saved is None and snapshot['remote']=='OBSERVED_IDLE_NOT_ACQUIRED')
        for action,label in (('send','GitHubへ依頼送信'),('receive','GitHubから結果受信'),('auto','自動受信開始')):
            ttk.Button(mailbar,text=label,command=lambda a=action:mail(a),state='normal' if mail_enabled else 'disabled').pack(side='left',padx=4)
        if not invalid and saved is not None and saved['state']=='BLOCKED':
            followbar=ttk.Frame(pane)
            followbar.pack(fill='x',pady=4)
            try:
                _,issued,followed=followup_context(parent,snapshot)
                if followed is not None:
                    ttk.Label(followbar,text='第2回報告：'+followed['state']+' / 追加自動発行なし').pack(anchor='w')
                    def copy_followed():
                        self.root.clipboard_clear()
                        self.root.clipboard_append(handoff_result_text(followed)+'\n'+job_next_text(followed))
                    ttk.Button(followbar,text='第2回結果をコピー',command=copy_followed).pack(side='left')
                else:
                    def follow(action):
                        detail=('前回結果は保持します。別AI用の第2回依頼を公開PR #47に送信します。' if action=='send' else
                                '第2回の回答だけを取得・保存します。')
                        if not messagebox.askyesno('再検証ジョブ',detail+' 研究実行は開始しません。',parent=win):
                            return
                        close()
                        self.exchange_job_mail('followup_'+action)
                    ttk.Button(followbar,text='第2回依頼を送信'+('（再確認）' if issued else ''),command=lambda:follow('send')).pack(side='left',padx=4)
                    ttk.Button(followbar,text='第2回結果受信',command=lambda:follow('receive'),state='normal' if issued else 'disabled').pack(side='left',padx=4)
            except Exception:
                ttk.Label(followbar,text='再検証ジョブ：保存状態または実行権不整合・停止').pack(anchor='w')
        planbar=ttk.Frame(pane)
        planbar.pack(fill='x',pady=4)
        try:
            pr=plan_record(snapshot)
            pp=parent/PLAN_REQUEST_FILE
            pi=pp.exists()
            if pi and resume_read(pp)!=pr:
                raise ValueError('PLAN_STALE_REQUEST')
            ps=plan_saved(parent,pr)
            if ps is not None:
                if not pi:
                    raise ValueError('PLAN_NO_REQUEST')
                ttk.Label(planbar,text='研究計画：'+ps['state']).pack(anchor='w')
                def view_plan():
                    messagebox.showinfo('AI研究計画（未検証・実行不可）',plan_display(ps),parent=win)
                ttk.Button(planbar,text='保存された研究計画',command=view_plan).pack(side='left')
                if ps['proposal']['kind']!='no_proposal':
                    review=plan_review_saved(parent,ps)
                    if review is not None:
                        ttk.Label(planbar,text='評価：'+review['state']).pack(anchor='w')
                    ttk.Button(planbar,text='研究計画を評価・確認',command=lambda:plan_review_dialog(parent,ps,win)).pack(side='left',padx=4)
                    crit=critique_record(pr,ps)
                    cp=parent/CRITIQUE_REQUEST_FILE
                    ci=cp.exists()
                    if ci and resume_read(cp)!=crit:
                        raise ValueError('CRITIQUE_STALE_REQUEST')
                    cs=critique_saved(parent,crit,ps)
                    critique_bar=ttk.Frame(pane)
                    critique_bar.pack(fill='x',pady=4)
                    if cs is not None:
                        if not ci:
                            raise ValueError('CRITIQUE_NO_REQUEST')
                        ttk.Button(critique_bar,text='AI批判評価・改善案（未検証）',command=lambda:messagebox.showinfo('AI批判評価',critique_display(cs),parent=win)).pack(side='left')
                        def start_pilot():
                            detail='固定人工データのセッション境界比較を1回実行します。AIの文章は実行せず、提案自体の科学的検証でもありません。市場ZIP・封印データを読みません。保存済みなら再実行しません。'
                            if messagebox.askyesno('人工接続テストの承認',detail,parent=win):
                                close()
                                self.exchange_job_mail('pilot_run')
                        if cs['state']=='READY_FOR_OWNER_CONSIDERATION' and ps['proposal']['kind']=='synthetic_method':
                            ttk.Button(critique_bar,text='固定人工接続テスト実行・確認',command=start_pilot).pack(side='left',padx=4)
                        if cs['state'] in ('REVISION_REQUIRED','EVIDENCE_REQUIRED'):
                            rv=revision_record(pr,ps,cs)
                            rp=parent/REVISION_REQUEST_FILE
                            ri=rp.exists()
                            if ri and resume_read(rp)!=rv:
                                raise ValueError('REVISION_STALE_REQUEST')
                            rs=revision_saved(parent,rv,pr,ps,cs)
                            revision_bar=ttk.Frame(pane)
                            revision_bar.pack(fill='x',pady=4)
                            if rs is not None:
                                if not ri:
                                    raise ValueError('REVISION_NO_REQUEST')
                                ttk.Button(revision_bar,text='改訂計画・対応内容（未検証）',command=lambda:messagebox.showinfo('改訂計画',revision_display(rs),parent=win)).pack(side='left')
                                if rs['state']=='REASSESSMENT_REQUIRED':
                                    rr=reassess_record(pr,ps,cs,rv,rs)
                                    ap=parent/REASSESS_REQUEST_FILE
                                    ai=ap.exists()
                                    if ai and resume_read(ap)!=rr:
                                        raise ValueError('REASSESS_STALE_REQUEST')
                                    final_review=reassess_saved(parent,rr,rs)
                                    final_bar=ttk.Frame(pane)
                                    final_bar.pack(fill='x',pady=4)
                                    if final_review is not None:
                                        if not ai:
                                            raise ValueError('REASSESS_NO_REQUEST')
                                        ttk.Button(final_bar,text='最終再評価・停止判定（未検証）',command=lambda:messagebox.showinfo('最終再評価',reassess_display(final_review),parent=win)).pack(side='left')
                                        if final_review['state']=='READY_FOR_OWNER_CONSIDERATION' and rs['response']['proposal']['kind']=='synthetic_method':
                                            ttk.Button(final_bar,text='固定人工接続テスト実行・確認',command=start_pilot).pack(side='left',padx=4)
                                    else:
                                        def reassess_action(action):
                                            detail=('公開PR #47へ改訂IDと固定評価依頼を送信します。' if action=='send' else '最終再評価の回答を保存します。')
                                            if messagebox.askyesno('改訂計画の最終再評価',detail+' 実行・追加改訂は行いません。',parent=win):
                                                close()
                                                self.exchange_job_mail('reassess_'+action)
                                        ttk.Button(final_bar,text='AIに最終再評価を依頼',command=lambda:reassess_action('send')).pack(side='left',padx=4)
                                        ttk.Button(final_bar,text='最終再評価を受信',command=lambda:reassess_action('receive'),state='normal' if ai else 'disabled').pack(side='left',padx=4)
                            else:
                                def revise(action):
                                    detail=('公開PR #47へ元提案と批判評価のIDのみを含む固定依頼を送信します。' if action=='send' else '改訂計画を受信・保存します。')
                                    if messagebox.askyesno('計画改訂（1回限定）',detail+' 研究実行は行いません。',parent=win):
                                        close()
                                        self.exchange_job_mail('revision_'+action)
                                ttk.Button(revision_bar,text='AIに計画改訂を依頼（1回）',command=lambda:revise('send')).pack(side='left',padx=4)
                                ttk.Button(revision_bar,text='改訂計画を受信',command=lambda:revise('receive'),state='normal' if ri else 'disabled').pack(side='left',padx=4)
                        if (parent/PLAN_PILOT_RESULT).exists():
                            _,_,ar=pilot_analysis_context(parent,pr)
                            request_path=parent/PILOT_ANALYSIS_REQUEST_FILE
                            issued_analysis=request_path.exists()
                            if issued_analysis and resume_read(request_path)!=ar:
                                raise ValueError('PILOT_ANALYSIS_STALE_REQUEST')
                            answer=pilot_analysis_saved(parent,ar)
                            analysis_bar=ttk.Frame(pane)
                            analysis_bar.pack(fill='x',pady=4)
                            if answer is not None:
                                if not issued_analysis:
                                    raise ValueError('PILOT_ANALYSIS_NO_REQUEST')
                                ttk.Button(analysis_bar,text='人工結果のAI解釈・次の仮説',command=lambda:messagebox.showinfo('人工結果分析（未検証）',pilot_analysis_display(answer),parent=win)).pack(side='left')
                            else:
                                def analyze(action):
                                    detail=('固定人工試験の公開可能な既知数値と提案IDをPR #47へ送信します。私有データとローカル評価は送信しません。' if action=='send' else 'AIの解釈・次の仮説を未検証の草案として保存します。')
                                    if messagebox.askyesno('人工結果分析',detail+' 次の研究は実行しません。',parent=win):
                                        close()
                                        self.exchange_job_mail('pilot_analysis_'+action)
                                ttk.Button(analysis_bar,text='AIに人工結果分析を依頼',command=lambda:analyze('send')).pack(side='left',padx=4)
                                ttk.Button(analysis_bar,text='分析・次の仮説を受信',command=lambda:analyze('receive'),state='normal' if issued_analysis else 'disabled').pack(side='left',padx=4)
                    else:
                        def critique_action(action):
                            detail=('公開PR #47に提案IDと固定評価依頼を送信します。ローカル評価や研究データは送信しません。' if action=='send' else '公開PR #47から未検証のAI評価・改善案を受信します。')
                            if messagebox.askyesno('AI批判評価',detail+' 実行承認ではありません。',parent=win):
                                close()
                                self.exchange_job_mail('critique_'+action)
                        ttk.Button(critique_bar,text='AIに批判評価を依頼',command=lambda:critique_action('send')).pack(side='left',padx=4)
                        ttk.Button(critique_bar,text='AI評価を受信',command=lambda:critique_action('receive'),state='normal' if ci else 'disabled').pack(side='left',padx=4)
            else:
                def plan_action(action):
                    detail=('公開PR #47へ固定の提案依頼を送信します。' if action=='send' else '公開PR #47から提案を取得し未検証の計画としてPC内に保存します。')
                    if not messagebox.askyesno('AI研究計画',detail+' 研究実行・承認は行いません。',parent=win):
                        return
                    close()
                    self.exchange_job_mail('plan_'+action)
                ttk.Button(planbar,text='AIに研究計画を依頼',command=lambda:plan_action('send')).pack(side='left',padx=4)
                ttk.Button(planbar,text='研究計画を受信',command=lambda:plan_action('receive'),state='normal' if pi else 'disabled').pack(side='left',padx=4)
        except Exception:
            ttk.Label(planbar,text='研究計画：状態不整合または実行権使用中・停止').pack(anchor='w')
        bar=ttk.Frame(pane)
        bar.pack(side='bottom',fill='x')
        def close():
            self.folder_dialog=None
            win.destroy()
        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(output.get())
            self.log('ジョブ計画をコピーしました。研究は未実行です。')
        ttk.Button(bar,text='計画をコピー',command=copy).pack(side='left')
        def issue_request():
            result=decision()
            if not handoff_job_allowed(result):
                return
            if not messagebox.askyesno('引き継ぎ依頼の承認','独立AIへの読取専用の引き継ぎ依頼を保存し、クリップボードへコピーします。研究・定期実行は開始しません。',parent=win):
                return
            chosen=table.selection()
            chosen=chosen[0] if chosen else None
            chosen_mode=mode.get()
            close()
            self.dispatch_handoff_job(snapshot,chosen_mode,chosen)
        locals_ref['issue']=ttk.Button(bar,text='引き継ぎ依頼を発行',command=issue_request,state='disabled')
        locals_ref['issue'].pack(side='left',padx=6)
        def accept_result():
            try:
                raw=self.root.clipboard_get()
                handoff_result_validate(raw,request)
            except Exception:
                messagebox.showerror('結果取込','依頼と一致するJSON回答のみをコピーしてください。',parent=win)
                return
            if not messagebox.askyesno('外部AI報告','報告を未検証の自己申告として保存します。研究承認・実行は行いません。',parent=win):
                return
            close()
            self.import_handoff_result(raw)
        if not invalid and request is not None and saved is None:
            ttk.Button(bar,text='結果を貼付・保存',command=accept_result).pack(side='left',padx=6)
        elif not invalid and saved is not None:
            def copy_saved():
                self.root.clipboard_clear()
                self.root.clipboard_append(handoff_result_text(saved))
            ttk.Button(bar,text='保存結果をコピー',command=copy_saved).pack(side='left',padx=6)
        def start_remote():
            close()
            self.start_remote_synthetic()
        ttk.Button(bar,text='遠隔人工実行の待受',command=start_remote).pack(side='left',padx=4)
        ttk.Button(bar,text='閉じる',command=close).pack(side='right')
        win.protocol('WM_DELETE_WINDOW',close)
        refresh()
        win.grab_set()

    def dispatch_handoff_job(self,snapshot,mode,selected):
        if self.closing or self.busy or self.resident or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        token=self.get_token()
        if not token:
            return
        self.parquet_busy=True
        self.busy=True
        self.buttons()
        self.job_manager_btn.configure(state='disabled')
        parent=Path(self.path).parent
        results=queue.Queue()
        def run():
            try:
                record=handoff_job_dispatch(parent,lambda endpoint:dual_api(endpoint,token=token),snapshot,mode,selected,approved=True)
                results.put(handoff_job_text(record))
            except Exception:
                results.put(None)
        def poll():
            try:
                report=results.get_nowait()
            except queue.Empty:
                self.root.after(150,poll)
                return
            self.parquet_busy=False
            self.busy=False
            self.buttons()
            self.job_manager_btn.configure(state='normal')
            if self.closing:
                return
            if report is None:
                self.log('引き継ぎ依頼停止：承認・最新キュー・実行権・既存報告・保存済み依頼を確認してください。')
                return
            self.log('引き継ぎ依頼：保存済み / 独立AI結果待ち / 研究未実行')
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(report)
            except tk.TclError:
                self.log('コピーできませんでした。既存依頼は保存済みです。')
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def import_handoff_result(self,raw):
        if self.closing or self.busy or self.resident or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        token=self.get_token()
        if not token:
            return
        self.parquet_busy=True
        self.busy=True
        self.buttons()
        self.job_manager_btn.configure(state='disabled')
        parent=Path(self.path).parent
        results=queue.Queue()
        def run():
            try:
                saved=handoff_result_import(parent,lambda endpoint:dual_api(endpoint,token=token),raw,approved=True)
                results.put(handoff_result_text(saved))
            except Exception:
                results.put(None)
        def poll():
            try:
                report=results.get_nowait()
            except queue.Empty:
                self.root.after(150,poll)
                return
            self.parquet_busy=False
            self.busy=False
            self.buttons()
            self.job_manager_btn.configure(state='normal')
            if self.closing:
                return
            if report is None:
                self.log('結果取込停止：依頼・JSON契約・最新状態・保存済み結果を確認してください。')
                return
            self.log(report)
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(report)
            except tk.TclError:
                self.log('結果コピーに失敗。保存済み報告は維持。')
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def exchange_job_mail(self,action):
        if self.closing or self.busy or self.resident or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        token=self.get_token()
        if not token:
            return
        self.parquet_busy=True
        self.busy=True
        self.buttons()
        self.job_manager_btn.configure(state='disabled')
        parent=Path(self.path).parent
        results=queue.Queue()
        def run():
            try:
                api=lambda endpoint,method='GET',body=None:dual_api(endpoint,method,body,token=token)
                if action.startswith('pilot_analysis_'):
                    results.put(pilot_analysis_exchange(parent,api,action[len('pilot_analysis_'):],approved=True))
                elif action=='pilot_run':
                    results.put(('SAVED',pilot_display(pilot_execute(parent,api,approved=True))))
                elif action.startswith('reassess_'):
                    results.put(reassess_exchange(parent,api,action[len('reassess_'):],approved=True))
                elif action.startswith('revision_'):
                    results.put(revision_exchange(parent,api,action[len('revision_'):],approved=True))
                elif action.startswith('critique_'):
                    results.put(critique_exchange(parent,api,action[len('critique_'):],approved=True))
                elif action.startswith('plan_'):
                    results.put(plan_exchange(parent,api,action[len('plan_'):],approved=True))
                elif action.startswith('followup_'):
                    results.put(followup_exchange(parent,api,action[len('followup_'):],approved=True))
                else:
                    results.put(job_mail_exchange(parent,api,action,approved=True))
            except Exception:
                results.put(None)
        def poll():
            try:
                result=results.get_nowait()
            except queue.Empty:
                self.root.after(150,poll)
                return
            self.parquet_busy=False
            self.busy=False
            self.buttons()
            self.job_manager_btn.configure(state='normal')
            if self.closing:
                return
            if result is None:
                self.log('GitHub AI通信停止：依頼・回答形式・権限・現在の状態を確認。送信結果が不明な場合はPR #47を確認してください。自動再送なし。')
                return
            self.log(result[1])
            if result[0]=='SAVED':
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(result[1])
                except tk.TclError:
                    pass
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def start_auto_job_mail(self):
        if self.closing or self.busy or self.resident or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        token=self.get_token()
        if not token:
            return
        self.parquet_busy=True
        self.busy=True
        self.buttons()
        self.job_manager_btn.configure(state='disabled')
        parent=Path(self.path).parent
        results=queue.Queue()
        cancelled=threading.Event()
        win=tk.Toplevel(self.root)
        self.folder_dialog=win
        win.title('GitHub AI回答 自動受信')
        win.transient(self.root)
        pane=ttk.Frame(win,padding=16)
        pane.pack(fill='both',expand=True)
        label=tk.StringVar(value='回答確認中…')
        ttk.Label(pane,textvariable=label,wraplength=420).pack(pady=8)
        def stop():
            cancelled.set()
            label.set('停止要求済み。進行中の通信の終了待ち。')
        ttk.Button(pane,text='停止',command=stop).pack(pady=8)
        win.protocol('WM_DELETE_WINDOW',stop)
        win.grab_set()
        def run():
            try:
                api=lambda endpoint,method='GET',body=None:dual_api(endpoint,method,body,token=token)
                answer=job_auto_receive(parent,api,cancelled,lambda n,total:results.put(('progress',(n,total))),approved=True)
                results.put(('done',answer))
            except Exception:
                results.put(('done',('ERROR','自動受信停止：通信・権限・依頼・キュー状態を確認。自動再試行なし。')))
        def poll():
            if self.closing:
                cancelled.set()
            while True:
                try:
                    kind,value=results.get_nowait()
                except queue.Empty:
                    self.root.after(150,poll)
                    return
                if kind=='progress':
                    if not cancelled.is_set():
                        label.set('回答待ち：%d/%d回確認済み'%value)
                    continue
                self.folder_dialog=None
                win.destroy()
                self.parquet_busy=False
                self.busy=False
                self.buttons()
                self.job_manager_btn.configure(state='normal')
                self.log(value[1])
                if value[0]=='SAVED' and not self.closing:
                    try:
                        self.root.clipboard_clear()
                        self.root.clipboard_append(value[1])
                    except tk.TclError:
                        pass
                return
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def start_remote_synthetic(self):
        try:
            if auto_remote_read(Path(self.path).parent,int(time.time())) is not None:
                self.log('自動待受を有効にしています。手動待受は不要です。')
                return
        except Exception:
            self.log('自動待受の許可状態を確認してください。')
            return
        if self.closing or self.busy or self.resident or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        token=self.get_token()
        if not token:
            return
        if not messagebox.askyesno('遠隔人工計算の許可','PR #47に待受通知を送り、最大30分・4件×3バッチの人工計算を自動取得・実行・返信します。市場・封印データは開きません。開始しますか？',parent=self.root):
            return
        self.parquet_busy=True
        self.busy=True
        self.buttons()
        self.job_manager_btn.configure(state='disabled')
        parent=Path(self.path).parent
        results=queue.Queue()
        cancelled=threading.Event()
        win=tk.Toplevel(self.root)
        self.folder_dialog=win
        win.title('遠隔人工計算・自動実行')
        win.transient(self.root)
        pane=ttk.Frame(win,padding=16)
        pane.pack(fill='both',expand=True)
        label=tk.StringVar(value='AI指示待受中…')
        ttk.Label(pane,textvariable=label,wraplength=420).pack(pady=8)
        def stop():
            cancelled.set()
            label.set('停止要求済み。進行中の通信の終了待ち。')
        ttk.Button(pane,text='停止',command=stop).pack(pady=8)
        win.protocol('WM_DELETE_WINDOW',stop)
        win.grab_set()
        def run():
            try:
                api=lambda endpoint,method='GET',body=None:dual_api(endpoint,method,body,token=token)
                answer=seq_service_listen(parent,api,cancelled,lambda n,total:results.put(('progress',(n,total))),approved=True)
                results.put(('done',answer))
            except Exception:
                results.put(('done',('ERROR','遠隔実行停止：指示・権限・保存状態・PR #47を確認。自動再送なし。')))
        def poll():
            if self.closing:
                cancelled.set()
            while True:
                try:
                    kind,value=results.get_nowait()
                except queue.Empty:
                    self.root.after(150,poll)
                    return
                if kind=='progress':
                    if not cancelled.is_set():
                        label.set('AI指示待受：%d/%d件返信済み'%value)
                    continue
                self.folder_dialog=None
                win.destroy()
                self.parquet_busy=False
                self.busy=False
                self.buttons()
                self.job_manager_btn.configure(state='normal')
                self.log(value[1])
                if value[0]=='SAVED' and not self.closing:
                    try:
                        self.root.clipboard_clear()
                        self.root.clipboard_append(value[1])
                    except tk.TclError:
                        pass
                return
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def run_control_plane(self):
        if self.closing or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        if self.busy or self.resident:
            self.log('常駐または既存ジョブを停止してから研究実行管理を確認してください。')
            return
        parent=Path(self.path).parent
        lab_owned=os.path.lexists(parent/'research_store.sqlite')
        handoff=not lab_owned and (parent/DUAL_JOURNAL).exists()
        token=self.get_token() if handoff else None
        if handoff and not token:
            return
        self.parquet_busy=True
        self.busy=True
        self.buttons()
        self.control_plane_btn.configure(state='disabled')
        results=queue.Queue()
        def run():
            try:
                if lab_owned:
                    deps=ctl001_dependency_snapshot(parent)
                    routes=ctl001_existing_routes(parent,VERSION)
                    report=lab_execution_readiness(parent,self.hlt_modules['runner_research_store'],deps,routes)
                    results.put(lab_readiness_text(report))
                elif handoff:
                    results.put(handoff_text(handoff_summary(parent,lambda endpoint:dual_api(endpoint,token=token))))
                else:
                    results.put(control_plane_text(control_plane_run(parent)))
            except Exception:
                results.put('研究実行管理：停止（GitHub応答・保存済み証拠・ローカル状態の確認が必要）。研究実行ロック中。')
        def poll():
            try:
                result=results.get_nowait()
            except queue.Empty:
                self.root.after(150,poll)
                return
            self.parquet_busy=False
            self.busy=False
            self.buttons()
            self.control_plane_btn.configure(state='normal')
            self.log(result)
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(result)
            except tk.TclError:
                self.log('研究実行管理報告のコピーに失敗しました。')
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def manage_research_store(self):
        # Fixed private Lab data root; no arbitrary AI path or source writes.
        if (self.closing or self.busy or self.resident or self.parquet_busy or
                self.catalog_busy or self.folder_dialog is not None or
                self.hlt_link.blocks_update()):
            return
        if not self.runner_execution_lock.acquire(blocking=False):
            return
        self.busy=self.parquet_busy=True
        self.buttons()
        self.research_store_btn.configure(state='disabled')
        started=False
        def finish():
            self.runner_execution_lock.release()
            self.busy=self.parquet_busy=False
            self.buttons()
            self.research_store_btn.configure(state='normal' if not self.closing else 'disabled')
        try:
            dest=Path(os.path.abspath(self.path)).parent/'research_store.sqlite'
            existing=os.path.lexists(dest)
            if not existing:
                work=filedialog.askopenfilename(parent=self.root,title='研究管理バックアップ work.zip',filetypes=[('ZIP','*.zip')])
                if not work or self.closing:
                    return
                outputs=filedialog.askopenfilename(parent=self.root,title='研究成果バックアップ outputs.zip',filetypes=[('ZIP','*.zip')])
                if not outputs or self.closing:
                    return
                if not messagebox.askyesno('Lab専用研究DBへの初回取込',
                    '既存の研究履歴・登録成果をLabの非公開データ領域へ保存します。全登録成果を照合します。元ZIPは変更せず、実行権・2026年ロックは変更しません。保存先の非公開性と利用権限を確認してください。',
                    parent=self.root):
                    return
            store=self.hlt_modules['runner_research_store']
            preflight=self.hlt_modules['runner_migration_preflight']
            results=queue.Queue()
            def run():
                try:
                    if existing:
                        report=store.inspect_store(dest,verify_artifacts=True)
                    else:
                        with zipfile.ZipFile(work,'r') as archive:
                            _,_,_,artifacts=preflight._pair_metadata(archive)
                        report=store.import_pair(work,outputs,dest,approved=True,approved_artifacts=tuple(sorted(artifacts)))
                    results.put('研究DB：%s / 成果 %d件 / 内容SHA256 %d/%d件 / 完了履歴 %d件 / 実行権なし'%(
                        '保存済み確認' if existing else '取込完了',report['artifact_count'],
                        report['hash_matches'],report['artifact_count'],report['completion_total']))
                except Exception:
                    results.put('研究DB：停止。保存済みDBまたは取込元の確認が必要。自動上書き・再実行なし。')
            def poll():
                try:
                    result=results.get_nowait()
                except queue.Empty:
                    self.root.after(150,poll)
                    return
                finish()
                if not self.closing:
                    self.log(result+' / 研究・2026ロック中')
            threading.Thread(target=run,daemon=False).start()
            started=True
            self.root.after(150,poll)
        finally:
            if not started:
                finish()

    def prepare_migration_backup(self):
        # Local, explicitly selected backup files only. Never grants execution.
        if (self.closing or self.busy or self.resident or self.parquet_busy or
                self.catalog_busy or self.folder_dialog is not None or
                self.hlt_link.blocks_update()):
            return
        if not self.runner_execution_lock.acquire(blocking=False):
            return
        self.busy=self.parquet_busy=True
        self.buttons()
        self.migration_btn.configure(state='disabled')
        started=False
        def finish():
            self.runner_execution_lock.release()
            self.busy=self.parquet_busy=False
            self.buttons()
            self.migration_btn.configure(state='normal' if not self.closing else 'disabled')
        try:
            work=filedialog.askopenfilename(parent=self.root,title='研究管理バックアップ work.zip',filetypes=[('ZIP','*.zip')])
            if not work or self.closing:
                return
            outputs=filedialog.askopenfilename(parent=self.root,title='研究成果バックアップ outputs.zip',filetypes=[('ZIP','*.zip')])
            if not outputs or self.closing:
                return
            if not messagebox.askyesno('研究資産の取込準備',
                '登録済み研究成果を全件SHA256照合し、新しいローカル移行パッケージに保存します。対象の利用権限と保存先の非公開性を確認してください。旧環境・研究実行権・2026年ロックは変更しません。',
                parent=self.root):
                return
            dest=filedialog.asksaveasfilename(parent=self.root,title='新規の非公開移行パッケージ保存先',
                defaultextension='.ctl-bundle',filetypes=[('移行準備パッケージ','*.ctl-bundle')])
            if not dest or self.closing:
                return
            results=queue.Queue()
            module=self.hlt_modules['runner_migration_preflight']
            def run():
                try:
                    with zipfile.ZipFile(work) as archive:
                        _,_,_,artifacts=module._pair_metadata(archive)
                        scope=tuple(sorted(artifacts))
                    report=module.stage_backup_pair(work,outputs,dest,
                        approved_artifacts=scope,approved=True)
                    results.put('取込準備：保存・再読込一致 %d/%d件 / 完了履歴 %d件 / 実行権なし'%
                        (report['hash_matches'],report['size_matches'],report['completion_total']))
                except Exception:
                    results.put('取込準備：停止。ZIP・登録情報・保存先を確認。上書き・自動再実行なし。')
            def poll():
                try:
                    result=results.get_nowait()
                except queue.Empty:
                    self.root.after(150,poll)
                    return
                finish()
                if not self.closing:
                    self.log(result+' / 研究・2026ロック中')
            threading.Thread(target=run,daemon=False).start()
            started=True
            self.root.after(150,poll)
        finally:
            if not started:
                finish()

    def run_dual_guard(self):
        if self.closing or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        if self.busy or self.resident:
            self.log('常駐または既存ジョブを停止してから排他・再開テストを実行してください。')
            return
        parent=Path(self.path).parent
        if os.path.lexists(parent/'research_store.sqlite'):
            self.log('旧排他試験：Lab専用DB優先のため停止。旧DBを変更しません。')
            return
        stage=None
        selected=None
        if (parent/DUAL_JOURNAL).exists():
            try:
                stage=resume_next(parent)
                if stage==2:
                    selected=resume_checkpoint_read(parent,1)['db']['path']
            except Exception:
                self.log('排他・再開テスト：中断または不整合。自動再取得・解放しません。')
                return
        if stage!=0:
            detail=('人工ジョブ第%d工程だけを実行し保存・解放します。市場データ研究は行いません。'%stage if stage else
                    '既存の共通研究DB run_guard.sqlite とGitHub共有リースを使用し、取得・保存・解放の試験を1回行います。')
            if not messagebox.askyesno('排他・再開テスト',detail,parent=self.root):
                return
            if selected is None:
                selected=filedialog.askopenfilename(parent=self.root,title='既存の共通研究DBを選択',filetypes=[('共通研究DB','run_guard.sqlite')])
            if not selected:
                return
        # Use the exact existing desktop credential API, on the Tk thread.
        # DPAPI retention, edits and clear remain controlled by the main UI.
        token=self.get_token()
        if not token:
            return
        self.parquet_busy=True
        self.busy=True
        self.buttons()
        self.dual_guard_btn.configure(state='disabled')
        results=queue.Queue()
        def run():
            try:
                api=lambda endpoint,method='GET',body=None:dual_api(endpoint,method,body,token=token)
                if stage==0:
                    dual_auth_check(api)
                    result='メイン画面の認証再利用：PASS（読取専用） / 人工2/2工程完了・再実行なし'
                else:
                    dual_run(parent,selected,api,lambda phase:results.put(('progress',phase)),resume_stage=stage)
                    if stage is None:
                        result='排他実行権テスト：PASS / 共有CAS・ローカル取得・保存・解放確認'
                    else:
                        result='排他・再開テスト：PASS / 人工%d/2工程保存・実行権解放 / '%stage+('次回は第2工程のみ' if stage==1 else '第1工程再実行なし・完了')
                results.put(('done',result+' / 研究実行ロック中 / 2026年評価なし'))
            except Exception:
                results.put(('done','排他実行権テスト：停止（認証・DB・共有実行権・中断記録を確認）。研究実行ロック中。'))
        def poll():
            try:
                kind,result=results.get_nowait()
            except queue.Empty:
                self.root.after(150,poll)
                return
            self.log(result)
            if kind=='progress':
                self.root.after(150,poll)
                return
            self.parquet_busy=False
            self.busy=False
            self.buttons()
            self.dual_guard_btn.configure(state='normal')
            self.root.clipboard_clear()
            self.root.clipboard_append(result)
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def auto_diagnostics(self):
        if self.closing:
            return
        if self.folder_dialog is not None or self.parquet_busy or self.catalog_busy:
            self.root.after(1000,self.auto_diagnostics)
            return
        try:
            if diagnostic_read(Path(self.path).parent,VERSION) is not None:
                self.start_ctl001_snapshot()
                return
        except (OSError,ValueError,TypeError,KeyError,RecursionError):
            self.log('旧デバッグ報告を検証できません。今回の検査を実施します。')
        self.start_diagnostics()

    def start_ctl001_snapshot(self):
        if self.closing or self.ctl001_snapshot_done:
            return
        self.ctl001_snapshot_done=True
        if self.busy or self.resident or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            self.log('CTL-001 起動時読取検査：他処理のため未確認 / 研究ロック中')
            return
        parent=Path(self.path).parent
        self.busy=True
        self.parquet_busy=True
        self.buttons()
        results=queue.Queue()
        def run():
            try:
                if os.path.lexists(parent/'research_store.sqlite'):
                    dependencies=ctl001_dependency_snapshot(parent)
                    routes=ctl001_existing_routes(parent,VERSION)
                    report=lab_execution_readiness(parent,self.hlt_modules['runner_research_store'],dependencies,routes)
                    # Do not mark the legacy CTL001 publisher ready using a
                    # new Lab-owned store; no original identity claim.
                    results.put((False,lab_readiness_text(report)))
                else:
                    local=ctl001_startup_text(ctl001_startup_save(parent))
                    deps=ctl001_dependency_text(ctl001_dependency_snapshot(parent))
                    routes=ctl001_route_text(ctl001_existing_routes(parent,VERSION))
                    results.put((True,local+'\n'+deps+'\n'+routes))
            except Exception:
                results.put((False,'CTL-001 起動時読取検査：保存または読取失敗 / 研究ロック中'))
        def poll():
            try:
                ready,report=results.get_nowait()
            except queue.Empty:
                self.root.after(150,poll)
                return
            self.busy=False
            self.parquet_busy=False
            self.ctl001_status_ready=ready
            self.buttons()
            if not self.closing:
                self.log(report)
        threading.Thread(target=run,daemon=False).start()
        self.root.after(150,poll)

    def start_diagnostics(self):
        if self.closing or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        self.parquet_busy=True
        self.diag_btn.configure(state='disabled')
        parent=Path(self.path).parent
        self.log('バージョン '+VERSION+' の自動デバッグ開始。')
        def run():
            try:
                result=diagnostic_run(parent,VERSION,lambda label:self.diag_results.put(('progress',label)))
                self.diag_results.put(('done',result))
            except Exception:
                self.diag_results.put(('failed',None))
        threading.Thread(target=run,daemon=False).start()
        self.root.after(200,self.poll_diagnostics)

    def copy_diagnostics(self,report):
        self.root.clipboard_clear()
        status=update_probe_text(self.last_update_probe) if self.last_update_probe is not None else '更新通信：今回の起動では未確認'
        self.root.clipboard_append(diagnostic_text(report)+'\n'+status)

    def poll_diagnostics(self):
        while True:
            try:
                kind,result=self.diag_results.get_nowait()
            except queue.Empty:
                self.root.after(200,self.poll_diagnostics)
                return
            if kind=='progress':
                self.log('自動デバッグ：'+result)
                continue
            self.parquet_busy=False
            self.diag_btn.configure(state='normal')
            if kind=='done':
                self.log('自動デバッグ終了。報告をPC内に保存しました。')
                try:
                    self.copy_diagnostics(result)
                    self.log('報告をクリップボードにコピーしました。チャットへ貼り付けできます。')
                except tk.TclError:
                    self.log('自動コピーできませんでした。デバッグ報告からコピーできます。')
            else:
                self.log('自動デバッグ報告の保存に失敗しました。')
            self.start_ctl001_snapshot()
            return

    def open_diagnostics(self):
        if self.closing or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        try:
            report=diagnostic_read(Path(self.path).parent,VERSION)
        except (OSError,ValueError,TypeError,KeyError,RecursionError):
            report=None
        if report is None:
            self.start_diagnostics()
            return
        win=tk.Toplevel(self.root)
        self.folder_dialog=win
        win.title('自動デバッグ報告')
        win.transient(self.root)
        pane=ttk.Frame(win,padding=12)
        pane.pack(fill='both',expand=True)
        ttk.Label(pane,text=diagnostic_text(report),justify='left').pack(anchor='w',pady=8)
        def close():
            self.folder_dialog=None
            win.destroy()
        def rerun():
            close()
            self.start_diagnostics()
        ttk.Button(pane,text='コピー',command=lambda:self.copy_diagnostics(report)).pack(side='left')
        ttk.Button(pane,text='再検査',command=rerun).pack(side='left',padx=5)
        ttk.Button(pane,text='閉じる',command=close).pack(side='right')
        win.protocol('WM_DELETE_WINDOW',close)
        win.grab_set()

    def open_market_selection(self):
        if self.closing or self.catalog_busy or self.parquet_busy or self.folder_dialog is not None:
            return
        parent = Path(self.path).parent
        try:
            digest, rows = load_market_candidates(parent)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            self.log('目録が未作成・変更済み、または不正です。市場ZIP目録を再作成してください。')
            return
        dialog = tk.Toplevel(self.root)
        self.folder_dialog = dialog
        dialog.title('銘柄候補（ローカル目録のみ）')
        dialog.geometry('800x570')
        dialog.transient(self.root)
        panel = ttk.Frame(dialog, padding=12)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='Parquet候補名を検索・選択できます。期間未検証のため実データ読み取りは禁止。').pack(anchor='w')
        query = tk.StringVar()
        ttk.Entry(panel, textvariable=query).pack(fill='x', pady=6)
        table = ttk.Treeview(panel, columns=('archive','member','size'), show='headings', selectmode='extended')
        for col, title, width in [('archive','ZIP',55),('member','候補ファイル名',500),('size','バイト数',130)]:
            table.heading(col, text=title)
            table.column(col, width=width)
        scroll = ttk.Scrollbar(panel, command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        table.pack(fill='both', expand=True)
        status = tk.StringVar()
        def refresh(*_):
            table.delete(*table.get_children())
            needle=query.get().casefold()
            matches=[(i,r) for i,r in enumerate(rows) if needle in r['member'].casefold()]
            for i,r in matches[:2000]:
                table.insert('', 'end', iid=str(i), values=(r['archive_index']+1,r['member'],r['size']))
            status.set(f'一致 {len(matches)}件（表示上限2000件）／研究利用ロック中')
        query.trace_add('write',refresh)
        refresh()
        def save():
            try:
                count=save_market_selection(parent,digest,[rows[int(i)] for i in table.selection()])
                status.set(f'{count}件の選択をPC内に保存。読み取りは未許可。')
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                status.set('保存失敗。目録を再作成し、1～128件を選択してください。')
        def close():
            self.folder_dialog=None
            dialog.destroy()
        ttk.Label(panel,textvariable=status).pack(anchor='w',pady=6)
        ttk.Button(panel,text='選択を保存',command=save).pack(side='left')
        ttk.Button(panel,text='自動選択',command=lambda: self.open_auto_selection(dialog,parent,digest)).pack(side='left',padx=6)
        ttk.Button(panel,text='閉じる',command=close).pack(side='left',padx=6)
        dialog.protocol('WM_DELETE_WINDOW',close)
        dialog.grab_set()

    def open_auto_selection(self, owner, parent, digest):
        dialog=tk.Toplevel(owner)
        dialog.title('研究候補の自動選択（本体未読）')
        dialog.transient(owner)
        panel=ttk.Frame(dialog,padding=12)
        panel.pack(fill='both',expand=True)
        mode=tk.StringVar(value='seeded')
        count=tk.StringVar(value='32')
        seed=tk.StringVar(value='20251127')
        batch=tk.StringVar(value='0')
        ttk.Label(panel,text='全目録を対象に候補を選びます。研究実行・売買判断は行いません。',wraplength=420).pack(anchor='w')
        ttk.Radiobutton(panel,text='再現可能な無作為抽出',variable=mode,value='seeded').pack(anchor='w')
        ttk.Radiobutton(panel,text='全候補の順次処理用',variable=mode,value='sequential').pack(anchor='w')
        for label,var in [('1バッチ件数（1～128）',count),('乱数シード（0以上）',seed),('バッチ番号（0開始）',batch)]:
            ttk.Label(panel,text=label).pack(anchor='w')
            ttk.Entry(panel,textvariable=var).pack(fill='x')
        status=tk.StringVar(value='同じ目録・条件なら同じ候補になります。')
        ttk.Label(panel,textvariable=status,wraplength=420).pack(anchor='w',pady=8)
        def run():
            try:
                plan=save_auto_market_batch(parent,digest,mode.get(),int(count.get()),int(seed.get()),int(batch.get()))
                next_text='終了' if plan['next_batch'] is None else str(plan['next_batch'])
                status.set(f"{plan['selected_count']}件保存。次バッチ：{next_text}。研究利用ロック中。")
                if plan['next_batch'] is not None:
                    batch.set(str(plan['next_batch']))
            except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
                status.set('選択失敗または全候補終了。条件・目録を確認してください。')
        def close():
            dialog.destroy()
            owner.grab_set()
        ttk.Button(panel,text='自動選択・保存',command=run).pack(side='left')
        ttk.Button(panel,text='計画を作成・再開',command=lambda: self.open_research_plan(dialog,parent,digest,mode.get(),count.get(),seed.get())).pack(side='left',padx=5)
        ttk.Button(panel,text='閉じる',command=close).pack(side='right')
        dialog.protocol('WM_DELETE_WINDOW',close)
        dialog.grab_set()

    def open_research_plan(self, owner, parent, digest, mode, count, seed):
        try:
            p=plan_read(parent) if (parent / PLAN_FILE).exists() else plan_create(parent,digest,mode,int(count),int(seed))
        except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
            messagebox.showerror('研究準備計画','計画を読み込めません。目録変更または設定不正の可能性があります。既存計画は上書きしません。',parent=owner)
            return
        dialog=tk.Toplevel(owner)
        dialog.title('研究準備計画（本体未読）')
        dialog.transient(owner)
        panel=ttk.Frame(dialog,padding=12)
        panel.pack(fill='both',expand=True)
        status=tk.StringVar()
        ttk.Label(panel,text='保存済み条件で候補を順次準備します。研究実行・データ本体読み取りは行いません。',wraplength=430).pack(anchor='w')
        ttk.Label(panel,textvariable=status,wraplength=430).pack(anchor='w',pady=8)
        def show(state):
            status.set(f"準備済み：{state['prepared_count']}/{state['universe_size']}候補\nバッチ：{state['next_batch']}/{state['total_batches']}\n方式：{state['mode']} / 件数：{state['batch_size']} / seed：{state['seed']}\n研究実行：0件（ロック中）")
            progress.configure(maximum=state['universe_size'],value=state['prepared_count'])
            step_btn.configure(state='disabled' if state['status']=='COMPLETE' else 'normal')
        progress=ttk.Progressbar(panel,length=400)
        progress.pack(fill='x')
        def advance():
            try:
                show(plan_step(parent))
            except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
                status.set('準備失敗。計画を進めず、保存状態を確認してください。')
                step_btn.configure(state='disabled')
        step_btn=ttk.Button(panel,text='次バッチを準備',command=advance)
        step_btn.pack(side='left',pady=8)
        def close():
            dialog.destroy()
            owner.grab_set()
        ttk.Button(panel,text='閉じる',command=close).pack(side='right')
        dialog.protocol('WM_DELETE_WINDOW',close)
        show(p)
        dialog.grab_set()

    def run_synthetic_research(self):
        if self.closing or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        if not messagebox.askyesno('人工研究実行','固定の人工研究3工程を実行・再開します。完了工程は再実行しません。市場ZIPと2026封印データにはアクセスしません。',parent=self.root):
            return
        self.parquet_busy=True
        self.synthetic_run_btn.configure(state='disabled')
        parent=Path(self.path).parent
        self.log('人工研究の実行・再開を開始しました。')
        def run():
            try:
                state=synthetic_run_execute(parent)
                result=f"人工研究実行成功：{len(state['results'])}/3工程完了・結果保存・再開確認。"
            except Exception:
                result='人工研究実行停止。保存済み工程は維持。Parquet専用環境とチェックポイントを確認してください。'
            self.parquet_results.put(result)
        threading.Thread(target=run,daemon=False).start()
        self.root.after(250,self.poll_parquet)

    def run_ohlcv_probe(self):
        if self.closing or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        self.parquet_busy=True
        self.ohlcv_btn.configure(state='disabled')
        parent=Path(self.path).parent
        def run():
            try:
                synthetic_ohlcv_checkpoint(parent)
                result='人工OHLCV検査成功：欠損・重複・時刻・価格整合・期間制限・保存。'
            except Exception:
                result='人工OHLCV検査失敗。Parquet専用環境を確認してください。'
            self.parquet_results.put(result)
        threading.Thread(target=run,daemon=False).start()
        self.root.after(250,self.poll_parquet)

    def run_market_catalog(self):
        if self.closing or self.catalog_busy or self.parquet_busy or self.folder_dialog is not None:
            return
        if not messagebox.askyesno('市場ZIP目録', '登録済みZIPの中央ディレクトリ（名前・サイズ等）のみを読みます。\n中身は展開せず、研究利用はロックのままです。\n目録はPC内だけに保存します。実行しますか？', parent=self.root):
            return
        parent = Path(self.path).parent
        self.catalog_busy = True
        self.catalog_btn.configure(state='disabled')
        self.log('市場ZIP目録の確認開始。メンバー本体は読みません。')
        def run():
            try:
                result = (True, catalog_registered(parent))
            except Exception as exc:
                code = str(exc) if isinstance(exc, ValueError) and re.fullmatch(r'CATALOG_[A-Z0-9_]+', str(exc)) else 'CATALOG_IO_OR_FORMAT'
                result = (False, code)
            self.catalog_results.put(result)
        threading.Thread(target=run, daemon=False).start()
        self.root.after(250, self.poll_catalog)

    def poll_catalog(self):
        try:
            ok, result = self.catalog_results.get_nowait()
        except queue.Empty:
            self.root.after(250, self.poll_catalog)
            return
        self.catalog_busy = False
        self.catalog_btn.configure(state='normal')
        if ok:
            archives, entries, candidates = result
            # Detailed counts and names stay on the local GUI, not in the runner log.
            messagebox.showinfo('市場ZIP目録完了', f'ZIP：{archives}件\n目録：{entries}件\nParquet候補：{candidates}件\n本体読み取り：0件\n研究利用：ロック中\n目録はPC内に保存しました。', parent=self.root)
            self.log('市場ZIP目録の保存再読込成功。本体未読・研究利用ロック中。')
        else:
            self.log('市場ZIP目録失敗：' + result + '。研究利用ロック中。')

    def configure_parquet(self):
        if self.closing or self.parquet_busy or self.catalog_busy or self.folder_dialog is not None:
            return
        parent = Path(self.path).parent
        install = messagebox.askyesnocancel('Parquet専用環境', 'はい：専用環境へPyArrow 26.0.1をインストールして人工テスト\nいいえ：既存の専用環境で人工テストのみ\nキャンセル：何もしない\n実市場ZIPは開きません。', parent=self.root)
        if install is None:
            return
        self.parquet_busy = True
        self.parquet_btn.configure(state='disabled')
        self.log('Parquet専用環境の処理を開始しました。')
        def run():
            try:
                parquet_runtime(parent, install)
                result = 'Parquet人工テスト成功：専用環境・ZIP64メンバー・期間制限・保存再読込。'
            except subprocess.TimeoutExpired:
                result = 'Parquet処理タイムアウト。専用環境から再試行できます。'
            except subprocess.CalledProcessError:
                result = 'Parquet導入または人工テスト失敗。Python環境・通信・空き容量を確認してください。'
            except (OSError, ValueError, RuntimeError, TypeError, UnicodeError):
                result = 'Parquet専用環境または保存確認に失敗しました。'
            self.parquet_results.put(result)
        threading.Thread(target=run, daemon=False).start()
        self.root.after(250, self.poll_parquet)

    def poll_parquet(self):
        try:
            result = self.parquet_results.get_nowait()
        except queue.Empty:
            self.root.after(250, self.poll_parquet)
            return
        self.parquet_busy = False
        self.parquet_btn.configure(state='normal')
        self.ohlcv_btn.configure(state='normal')
        self.synthetic_run_btn.configure(state='normal')
        self.log(result + ' 登録市場ZIPは未読。')

    def run_research_probe(self):
        if self.closing or self.folder_dialog is not None or self.catalog_busy or self.parquet_busy:
            return
        try:
            result = synthetic_probe_checkpoint(Path(self.path).parent / 'synthetic_zip_probe.local.json')
            self.log('人工ZIPテスト成功：選択読取・期間制限・集計・保存再読込。')
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, UnicodeError, TypeError):
            self.log('人工ZIPテスト失敗。実データは開いていません。')
            return
        try:
            found = importlib.util.find_spec('pyarrow') is not None
        except (ImportError, ValueError):
            found = False
        self.log('PyArrow：' + ('候補あり（動作未検証）' if found else '未検出') + '。登録市場ZIPは未読。')

    def update_tick(self):
        if getattr(self,'hlt_v2_queue_pending',False):return False
        link=getattr(self,'hlt_link',None)
        if link is not None and link.blocks_update():
            return False
        if self.folder_dialog is not None or self.parquet_busy or self.catalog_busy:
            return False
        return super().update_tick()

    def configure_folders(self):
        if self.closing or self.folder_dialog is not None or self.catalog_busy or self.parquet_busy:
            return
        config = Path(self.path).parent / 'research_folders.local.json'
        try:
            saved = read_folders(config)
        except (OSError, ValueError, UnicodeError, RecursionError):
            self.log('研究フォルダ設定が読めません。既存設定は変更しません。')
            return
        dialog = tk.Toplevel(self.root)
        self.folder_dialog = dialog
        dialog.title('研究データ設定（PC内のみ）')
        dialog.transient(self.root)
        dialog.geometry('760x620')
        dialog.minsize(620, 540)
        panel = ttk.Frame(dialog, padding=12)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='保存場所を登録：実データの読み込み・研究実行はまだ行いません。', wraplength=680).pack(anchor='w')
        values = {role: tk.StringVar(value=saved.get(role, '')) for role in ROLES}
        output = tk.StringVar(value='未確認。フォルダ直下の名前とZIPの登録状態だけを確認します。')
        def choose(role):
            selected = filedialog.askdirectory(parent=dialog, mustexist=True, title='保存場所を選択')
            if selected:
                values[role].set(selected)
        for role, label in zip(ROLES, ('市場データの保存フォルダ', '既存研究成果の保存フォルダ（任意）')):
            ttk.Label(panel, text=label).pack(anchor='w', pady=(12, 0))
            bar = ttk.Frame(panel)
            bar.pack(fill='x')
            ttk.Entry(bar, textvariable=values[role]).pack(side='left', fill='x', expand=True)
            ttk.Button(bar, text='選択', command=lambda r=role: choose(r)).pack(side='left', padx=5)
        ttk.Label(panel, text='市場データのZIP（複数可・解凍不要）').pack(anchor='w', pady=(12, 0))
        zip_frame = ttk.Frame(panel)
        zip_frame.pack(fill='x')
        zip_list = tk.Listbox(zip_frame, height=5, selectmode='extended', exportselection=False)
        zip_scroll = ttk.Scrollbar(zip_frame, orient='vertical', command=zip_list.yview)
        zip_list.configure(yscrollcommand=zip_scroll.set)
        zip_list.pack(side='left', fill='both', expand=True)
        zip_scroll.pack(side='right', fill='y')
        for value in saved.get('market_zips', []):
            zip_list.insert('end', value)

        def add_zips():
            selected = filedialog.askopenfilenames(parent=dialog, title='市場データのZIPを選択', filetypes=[('ZIP', '*.zip')])
            if not selected:
                return
            try:
                combined = list(zip_list.get(0, 'end'))
                keys = {os.path.normcase(v) for v in combined}
                for value in selected:
                    p = str(local_zip(value))
                    key = os.path.normcase(p)
                    if key not in keys:
                        keys.add(key)
                        combined.append(p)
                if len(combined) > ZIP_LIMIT:
                    raise ValueError('ZIP_LIMIT')
            except (OSError, ValueError) as exc:
                output.set('追加できません：' + registration_error(exc))
                return
            zip_list.delete(0, 'end')
            for value in combined:
                zip_list.insert('end', value)
            output.set('ZIPを選択しました。保存すると登録されます。中身は未読です。')

        def remove_zips():
            for index in reversed(zip_list.curselection()):
                zip_list.delete(index)
            output.set('登録候補から解除しました。元ファイルは削除しません。')

        zip_buttons = ttk.Frame(panel)
        zip_buttons.pack(fill='x', pady=(3, 0))
        ttk.Button(zip_buttons, text='ZIP追加', command=add_zips).pack(side='left')
        ttk.Button(zip_buttons, text='選択したZIPを解除', command=remove_zips).pack(side='left', padx=5)

        def validated():
            result = {}
            for role, var in values.items():
                value = var.get().strip()
                if value:
                    result[role] = str(local_folder(value))
            zips = zip_paths(list(zip_list.get(0, 'end')))
            if zips:
                result['market_zips'] = zips
            return result
        def inspect():
            try:
                folders = validated()
                lines = []
                for role in ROLES:
                    if role not in folders:
                        continue
                    counts, capped = inventory(folders[role])
                    lines.append(role + ': ' + ' / '.join(k + ' ' + str(v) for k, v in counts.items()) + ('（上限到達）' if capped else ''))
                if folders.get('market_zips'):
                    lines.append('登録ZIP: ' + str(len(folders['market_zips'])) + '件（内容未読）')
                output.set('\n'.join(lines) or '保存場所未指定')
            except (OSError, ValueError) as exc:
                output.set('確認できません：' + registration_error(exc))
        def monthly_quality_selection():
            win=tk.Toplevel(dialog)
            win.title('月別索引による研究候補選択（ローカル）')
            win.transient(dialog)
            pane=ttk.Frame(win,padding=12)
            pane.pack(fill='both',expand=True)
            ttk.Label(pane,text='2022年3月～2025年12月の月別索引を論理的に限定して参照します。市場ZIP本体は未読。混在SQLiteの物理分離とデータ由来の独立性は未証明です。',wraplength=480).pack(anchor='w')
            n=tk.StringVar(value='32')
            seed=tk.StringVar(value='20251127')
            months=tk.StringVar(value='12')
            bps=tk.StringVar(value='9000')
            for label,var in [('抽出上限（1～128）',n),('乱数シード',seed),('最少観測月数（1～46）',months),('最少収録率（9000=90%）',bps)]:
                ttk.Label(pane,text=label).pack(anchor='w')
                ttk.Entry(pane,textvariable=var).pack(fill='x')
            status=tk.StringVar(value='条件を固定して候補を選択します。研究実行はロック中。')
            ttk.Label(pane,textvariable=status,wraplength=480).pack(anchor='w',pady=8)
            def run():
                if not messagebox.askyesno('月別索引参照','既存索引の識別用列と2025年以前の月別集計だけを参照し、候補をPC内に保存します。実行しますか？',parent=win):
                    return
                try:
                    result=quality_index_run(Path(self.path).parent,int(n.get()),int(seed.get()),int(months.get()),int(bps.get()))
                    status.set(f"名前候補：{result['candidate_count']}件\n名前・サイズ・CRC一致：{result['metadata_matched_count']}件\n品質条件適合：{result['eligible_count']}件 / 選択：{len(result['selected'])}件\n研究利用ロック中（本体未読）")
                    self.log('月別索引の限定参照・研究候補選択保存成功。本体未読・研究利用ロック中。')
                except (OSError,ValueError,sqlite3.Error,TypeError,KeyError,AttributeError,RecursionError):
                    status.set('選択停止。索引・目録・列構造・入力条件を確認してください。実データ本体は未読。')
            def close():
                win.destroy()
                dialog.grab_set()
            ttk.Button(pane,text='限定参照・自動選択',command=run).pack(side='left')
            ttk.Button(pane,text='閉じる',command=close).pack(side='right')
            win.protocol('WM_DELETE_WINDOW',close)
            win.grab_set()
        def inspect_index_columns():
            if not messagebox.askyesno('既存索引・列構造','保存済み索引の列名とZIP目録上の銘柄名候補を確認します。データ行・市場ZIP本体は読みません。',parent=dialog):
                return
            try:
                result=index_column_map(Path(self.path).parent)
                window=tk.Toplevel(dialog)
                window.title('既存索引・列構造（ローカルのみ）')
                window.geometry('720x540')
                window.transient(dialog)
                panel2=ttk.Frame(window,padding=10)
                panel2.pack(fill='both',expand=True)
                report=tk.Text(panel2,wrap='word')
                scroll2=ttk.Scrollbar(panel2,command=report.yview)
                report.configure(yscrollcommand=scroll2.set)
                scroll2.pack(side='right',fill='y')
                report.pack(fill='both',expand=True)
                lines=[f"ファイル名からの銘柄候補：{len(result['filename_candidates'])}件",
                       f"曖昧：{result['ambiguous_filename_count']}件 / 形式外：{result['unrecognized_filename_count']}件",
                       "実際の索引行との照合：未実施 / 研究利用ロック中",""]
                for table,cols in result['columns'].items():
                    lines.append(table+': '+', '.join(c['name']+' ('+c['type']+')' for c in cols))
                report.insert('1.0','\n\n'.join(lines))
                report.configure(state='disabled')
                self.log('既存索引の列構造・銘柄ファイル名候補確認成功。データ行未照会・研究利用ロック中。')
            except (OSError,ValueError,sqlite3.Error,TypeError,KeyError,AttributeError,RecursionError):
                output.set('列構造を確認できません。既存索引確認と市場ZIP目録を再実行してください。')
        def inspect_existing_index():
            chosen=filedialog.askopenfilename(parent=dialog,title='既存のhf_light_index.sqliteを選択',
                                              filetypes=[('研究索引','hf_light_index.sqlite'),('SQLite','*.sqlite')])
            if not chosen:
                return
            if not messagebox.askyesno('既存研究索引','既存SQLite索引のテーブル・ビュー名だけを読みます。研究データの行、2026年の集計や市場ZIPは読みません。元ファイルは変更しません。',parent=dialog):
                return
            try:
                result=existing_index_probe(Path(self.path).parent,chosen)
                names=' / '.join(obj['name'] for obj in result['objects'])
                output.set('既存索引：参照成功（構造のみ）\nテーブル・ビュー：'+names+'\n研究期間：未証明・利用ロック中')
                self.log('既存研究索引の構造確認・保存再読込成功。データ行未照会・研究利用ロック中。')
            except (OSError,ValueError,sqlite3.Error,TypeError,UnicodeError):
                output.set('既存索引を確認できません。正しいファイル、アクセス権、使用中のアプリを確認してください。')
        def close():
            self.folder_dialog = None
            dialog.destroy()
        def save():
            try:
                folders = validated()
                raw = json.dumps(folders, ensure_ascii=False).encode('utf-8')
                if len(raw) > SETTINGS_LIMIT:
                    raise ValueError('SETTINGS_LIMIT')
                atomic(config, raw)
            except (OSError, ValueError, UnicodeError) as exc:
                output.set('保存できません：' + registration_error(exc))
                return
            self.log('研究データ設定をPC内に保存しました。実データ未読。')
            close()
        ttk.Label(panel, textvariable=output, wraplength=680).pack(anchor='w', pady=16)
        ttk.Label(panel, text='件数は拡張子名の候補数です。中身・対象年・データ品質は未確認。\nパスと確認結果は公開投稿しません。', wraplength=680).pack(anchor='w')
        bar = ttk.Frame(panel)
        bar.pack(side='bottom', fill='x')
        ttk.Button(bar, text='登録状態を確認', command=inspect).pack(side='left')
        ttk.Button(bar, text='既存索引確認', command=inspect_existing_index).pack(side='left',padx=5)
        ttk.Button(bar, text='列構造確認', command=inspect_index_columns).pack(side='left',padx=5)
        ttk.Button(bar, text='月別品質選択', command=monthly_quality_selection).pack(side='left',padx=5)
        ttk.Button(bar, text='保存', command=save).pack(side='right')
        ttk.Button(bar, text='キャンセル', command=close).pack(side='right', padx=5)
        dialog.protocol('WM_DELETE_WINDOW', close)
        dialog.grab_set()


def main():
    if sys.argv[1:2] == ['--offline-lab-json']:
        worker = continuation_modules()['runner_offline_installed']
        raise SystemExit(worker.cli(sys.argv[2:], globals()))
    session = Path(sys.argv[2]) if len(sys.argv) == 3 and sys.argv[1] == '--ctl-session' else None
    root = tk.Tk()
    app = DataDesktop(root, ledger_path(), session=session)
    root.mainloop()
    raise SystemExit(app.exit_code)


if __name__ == '__main__':
    main()
