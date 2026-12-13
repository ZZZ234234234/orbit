"""布局快照与崩溃恢复。轨道从不移动真图标，所以恢复只需把桌面图标层重新显示出来。"""
from __future__ import annotations

import ctypes
import json
import os
import time
import uuid
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.WinDLL('user32', use_last_error=True)
user32.ShowWindow.restype = ctypes.c_bool
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.IsWindow.restype = ctypes.c_bool
user32.IsWindow.argtypes = [wintypes.HWND]

SW_SHOWNA = 8


def default_path():
    return Path(os.environ.get('TEMP', '.')) / 'OrbitDesktop' / 'layout.json'


def atomic_json(path, data):
    """原子写盘，崩溃不会留下半截快照。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp-' + uuid.uuid4().hex)
    with tmp.open('w', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


class Session:
    """记录「真图标当前是隐藏的」，以便主程序或看门狗把它显示回来。"""

    def __init__(self, path=None):
        self.path = Path(path) if path else default_path()
        self.snapshot = None

    def begin(self, listview, geometry):
        self.snapshot = {
            'version': 1,
            'active': True,
            'session_id': uuid.uuid4().hex,
            'owner_pid': os.getpid(),
            'created': time.time(),
            'listview': int(listview),
            'geometry': list(geometry),
        }
        atomic_json(self.path, self.snapshot)
        return self.snapshot

    def end(self):
        if self.snapshot is None:
            return
        self.snapshot.update(active=False, ended=time.time())
        atomic_json(self.path, self.snapshot)

    @staticmethod
    def recover(path=None):
        """快照仍是 active 就把桌面图标层显示回来；返回是否做了恢复。"""
        path = Path(path) if path else default_path()
        try:
            snapshot = json.loads(path.read_text(encoding='utf-8'))
        except (FileNotFoundError, json.JSONDecodeError):
            return False
        if not snapshot.get('active'):
            return False
        listview = snapshot.get('listview')
        # Explorer 重启后旧句柄已失效，此时新桌面本来就是显示状态。
        if listview and user32.IsWindow(listview):
            user32.ShowWindow(listview, SW_SHOWNA)
        snapshot.update(active=False, recovered=time.time())
        atomic_json(path, snapshot)
        return True
