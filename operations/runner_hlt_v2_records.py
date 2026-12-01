"""Fixed local record adapter for the HLT v2 synthetic kernel.

Caller owns the trusted private root and transition lock. No migration,
authority creation, arbitrary paths or automatic research execution.
"""
import json
import os
import stat
from pathlib import Path

from runner_job_controller import _directory
import runner_hlt_v2_wire as wire
from runner_hlt_v2_plan import FILES

FOLDERS=frozenset(("synthetic_cycle_01","synthetic_cycle_02"))

class RecordIO:
    def __init__(self,root):
        self.root=_directory(root)

    def _relative(self,path,allowed):
        path=Path(path)
        try:name=path.relative_to(self.root).as_posix()
        except ValueError:raise ValueError("MALFORMED:RECORD_PATH") from None
        if name not in allowed:raise ValueError("MALFORMED:RECORD_PATH")
        _directory(self.root)
        if path.parent!=self.root and os.path.lexists(path.parent):
            _directory(path.parent)
        return path

    def directory(self,path):
        path=Path(path)
        if path==self.root:return _directory(path)
        return _directory(self._relative(path,FOLDERS))

    def mkdir(self,path):
        path=self._relative(path,FOLDERS)
        path.mkdir(exist_ok=True)
        _directory(path)

    def _raw(self,path):
        path=self._relative(path,FILES)
        _directory(path.parent)
        info=path.lstat()
        if not stat.S_ISREG(info.st_mode) or path.is_symlink() or getattr(info,"st_file_attributes",0)&0x400:
            raise ValueError("MALFORMED:RECORD_FILE")
        with path.open("rb") as stream:raw=stream.read(wire.LIMIT+1)
        wire.decode(raw)
        return raw

    def exists(self,path):
        path=self._relative(path,FILES)
        if not os.path.lexists(path):return False
        self._raw(path)
        return True

    def read(self,path):
        return wire.decode(self._raw(path))

    def once(self,path,value):
        path=self._relative(path,FILES)
        _directory(path.parent)
        raw=wire.canonical(value)
        wire.decode(raw)
        with path.open("xb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())

    def snapshot(self):
        result={}
        for name in sorted(FILES):
            path=self.root/name
            self._relative(path,FILES)
            if os.path.lexists(path):result[name]=self._raw(path)
        return result

    @staticmethod
    def encode_decision(value):
        return json.dumps(value,ensure_ascii=False)
