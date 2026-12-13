"""独立进程：主程序异常退出时把桌面图标层显示回来。"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from pathlib import Path

from .session import Session, atomic_json

SYNCHRONIZE = 0x00100000


def main(args):
    """盯住主进程；它消失且快照仍然 active 就恢复桌面。"""
    path = Path(args[0])
    nonce = args[1]
    parent = int(args[2])
    ready = path.with_name(path.stem + '.watchdog.json')
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.WaitForSingleObject.restype = ctypes.c_uint32
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, parent)
    if not handle:
        atomic_json(ready, {'session_id': nonce, 'ready': False})
        raise SystemExit(2)
    atomic_json(ready, {'session_id': nonce, 'ready': True, 'pid': os.getpid()})
    try:
        while True:
            try:
                snapshot = json.loads(path.read_text(encoding='utf-8'))
            except (FileNotFoundError, json.JSONDecodeError):
                time.sleep(0.3)
                continue
            if snapshot.get('session_id') != nonce or not snapshot.get('active'):
                break
            if kernel32.WaitForSingleObject(handle, 400) == 0:
                Session.recover(path)
                break
    finally:
        kernel32.CloseHandle(handle)


if __name__ == '__main__':
    main(sys.argv[1:])
