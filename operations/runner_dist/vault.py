"""Current-user Windows DPAPI only. Never save a plaintext fallback."""
import ctypes as C
from ctypes import wintypes as W
import os
from pathlib import Path
import tempfile

class VaultError(Exception): pass

class Blob(C.Structure):
    _fields_ = [('cbData', W.DWORD), ('pbData', C.POINTER(C.c_ubyte))]

def dpapi(data, protect):
    if os.name != 'nt': raise VaultError('WINDOWS_DPAPI_REQUIRED')
    if not isinstance(data, bytes) or not 1 <= len(data) <= 16384: raise VaultError('INVALID_BLOB')
    crypt = C.WinDLL('crypt32', use_last_error=True)
    kernel = C.WinDLL('kernel32', use_last_error=True)
    src = (C.c_ubyte * len(data)).from_buffer_copy(data)
    inp, out = Blob(len(data), src), Blob()
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes = [C.POINTER(Blob), W.LPCWSTR if protect else C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p, W.DWORD, C.POINTER(Blob)]
    fn.restype = W.BOOL
    kernel.LocalFree.argtypes = [C.c_void_p]; kernel.LocalFree.restype = C.c_void_p
    try:
        if not fn(C.byref(inp), 'CTL Runner GitHub token' if protect else None, None, None, None, 1, C.byref(out)):
            raise VaultError('DPAPI_FAILED')
        if not 1 <= out.cbData <= 16384 or not out.pbData: raise VaultError('INVALID_BLOB')
        return C.string_at(out.pbData, out.cbData)
    finally:
        C.memset(src,0,len(data))
        if out.pbData:
            C.memset(out.pbData,0,out.cbData); kernel.LocalFree(C.cast(out.pbData,C.c_void_p))

def atomic(path, data):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.ctl-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        try: os.unlink(name)
        except FileNotFoundError: pass

class Vault:
    def __init__(self,path,crypto=dpapi): self.path=Path(path); self.crypto=crypto
    def save(self,token):
        import api_bridge as b
        if not b.valid_token(token): raise VaultError('TOKEN_FORMAT')
        data=self.crypto(token.encode('utf-8'),True)
        if not data or len(data)>16384: raise VaultError('INVALID_BLOB')
        atomic(self.path,data)
    def load(self):
        import api_bridge as b
        try:
            with self.path.open('rb') as f: data=f.read(16385)
        except FileNotFoundError: return ''
        if not 1<=len(data)<=16384: raise VaultError('INVALID_BLOB')
        token=self.crypto(data,False).decode('utf-8')
        if not b.valid_token(token): raise VaultError('TOKEN_FORMAT')
        return token
    def clear(self): self.path.unlink(missing_ok=True)
