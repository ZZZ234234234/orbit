"""浮在桌面上的液体玻璃窗口：分层子窗口，尺寸按动画插值，背景从桌面取景。

轨道按钮和灵动岛都从这里派生：子类只管"展开度对应的尺寸"和"往玻璃上画什么"，取景、
画玻璃、呈现、跟踪鼠标进出都在这里。
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

import win32api
import win32con
import win32gui
from PIL import Image

from . import glass
from .layer import Canvas, ULW_ALPHA, WS_EX_LAYERED, WS_EX_NOACTIVATE, register_class

TME_LEAVE = 0x00000002
RAISE_EVERY = 0.5  # 图标列表随时可能把 Z 序抢回去，隔一会儿提一次就够
RAISE_FLAGS = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE
OPEN_SECONDS = 0.28
CLOSE_SECONDS = 0.22
REFRESH = 0.1  # 玻璃后面的内容变了，最快多久重画一次
# 悬停高亮是在玻璃上叠一层更实的白，深浅两套的 alpha 不同。
HILITE = {False: (255, 255, 255, 92), True: (255, 255, 255, 28)}

user32 = ctypes.WinDLL('user32', use_last_error=True)
user32.TrackMouseEvent.argtypes = [ctypes.c_void_p]
user32.TrackMouseEvent.restype = wintypes.BOOL

_windows = {}


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('dwFlags', wintypes.DWORD),
                ('hwndTrack', wintypes.HWND), ('dwHoverTime', wintypes.DWORD)]


def _dispatch(hwnd, message, wparam, lparam):
    window = _windows.get(hwnd)
    if window is None:
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)
    return window.wndproc(hwnd, message, wparam, lparam)


def fade(layer, alpha):
    """把一整层内容整体调淡，用于展开和收起时的交叉淡入淡出。"""
    if alpha < 1.0:
        layer.putalpha(layer.getchannel('A').point(lambda value: round(value * alpha)))
    return layer


class GlassWindow:
    """一块可以悬停展开的玻璃。channels 是各个动画通道的进度，targets 是它们要去的地方。"""

    def __init__(self, parent, origin, dpi, limit, classname, title):
        register_class(classname, _dispatch)
        self.origin = origin
        self.scale = dpi / 96
        self.limit = limit
        self.canvas = Canvas(limit)
        self.size = (1, 1)
        self.screen = (0, 0)
        self.inside = False
        # 子类要在 super().__init__() 之后覆盖这两个字典，否则动画通道会被这里清空。
        self.channels = {}
        self.targets = {}
        self.dirty = True
        self.placed = None  # 上一次呈现到的屏幕位置；排版挪了位置也得重画
        self.dark = False
        self.opaque = False
        self.rendered_at = 0.0
        self.backdrop = None
        self.raised_at = 0.0
        self._body = None      # 玻璃底：尺寸、圆角、明暗和背后内容都没变就直接复用
        self._body_key = None
        self._provisional = False
        self.hwnd = win32gui.CreateWindowEx(
            WS_EX_LAYERED | WS_EX_NOACTIVATE, classname, title, win32con.WS_CHILD,
            0, 0, limit[0], limit[1], parent, 0, win32api.GetModuleHandle(None), None)
        _windows[self.hwnd] = self
        win32gui.ShowWindow(self.hwnd, win32con.SW_SHOWNOACTIVATE)

    # ---------- 主循环接口 ----------

    def ease(self, name):
        value = self.channels.get(name, 0.0)
        return value * value * (3 - 2 * value)

    def animate(self, dt):
        instant = glass.reduce_motion()
        for name, value in self.channels.items():
            target = 1.0 if self.targets.get(name) else 0.0
            if value == target:
                continue
            if instant:
                self.channels[name] = target
            elif target > value:
                self.channels[name] = min(1.0, value + dt / OPEN_SECONDS)
            else:
                self.channels[name] = max(0.0, value - dt / CLOSE_SECONDS)
            self.dirty = True

    def settled(self):
        return all(value == (1.0 if self.targets.get(name) else 0.0)
                   for name, value in self.channels.items())

    def rect(self):
        return (self.screen[0], self.screen[1],
                self.screen[0] + self.size[0], self.screen[1] + self.size[1])

    def resize(self):
        """按当前展开度更新窗口尺寸；主循环要先拿到尺寸才能排版。"""
        size = self.measure()
        if size != self.size:
            self.size = size
            self.dirty = True

    def render(self):
        self.resize()
        if not self.dirty and self.screen == self.placed:
            if not (self._provisional and self.settled()):
                return  # 动画停下来的那一帧还要进来一趟，把放大出来的玻璃底换掉
        self.dirty = False
        self.placed = self.screen
        self.rendered_at = time.perf_counter()
        self.dark = glass.dark_appearance()
        self.opaque = glass.reduce_transparency()
        rect = self._backdrop_rect(self.size)
        chase = self.backdrop is not None and self.tracks_backdrop()
        key = (self.size, self.radius(), self.dark, self.opaque,
               self.backdrop.stamp(rect) if chase else None)
        recomputed = key != self._body_key or self._provisional
        if key != self._body_key:
            if self._body is not None and self._body_key[0] != self.size:
                # 展开或收起时尺寸每帧都变：玻璃底是模糊过的，把上一帧的底放大到新尺寸，
                # 省掉取景和整条模糊；动画停下来后的下一帧再按最终尺寸重算一遍。
                self._body = glass.refit(self.size, self.radius(), self.dark,
                                         self._body[3], self._body[1])
                self._provisional = True
            else:
                self._body = glass.frame(self.size, self.radius(),
                                         self._backdrop(self.size, chase), self.dark, self.opaque)
                self._provisional = False
            self._body_key = key
        elif self._provisional:
            self._body = glass.frame(self.size, self.radius(),
                                     self._backdrop(self.size, chase), self.dark, self.opaque)
            self._provisional = False
        boxes = self.damage(recomputed)
        if boxes is None:
            frame, ink, body, _ = self._body
            frame = frame.copy()
            self.draw(frame, ink)
            glass.clip(frame, body, self.radius())
            self.canvas.write(frame)
        elif boxes:  # [] 表示这一帧什么都没变，连重画都省了
            frame, ink, body, _ = self._body
            for box in boxes:
                piece = frame.crop(box)
                self.draw_box(piece, box, ink)
                glass.clip(piece, body, self.radius(), box)
                self.canvas.patch(box, piece)
        self._present()

    def raise_to_top(self):
        now = time.perf_counter()
        if now - self.raised_at < RAISE_EVERY or not self.hwnd:
            return
        self.raised_at = now
        win32gui.SetWindowPos(self.hwnd, win32con.HWND_TOP, 0, 0, 0, 0, RAISE_FLAGS)

    def close(self):
        if self.hwnd:
            _windows.pop(self.hwnd, None)
            win32gui.DestroyWindow(self.hwnd)
            self.hwnd = None
        self.canvas.close()

    # ---------- 子类实现 ----------

    def measure(self):
        raise NotImplementedError

    def radius(self):
        raise NotImplementedError

    def draw(self, frame, ink):
        raise NotImplementedError

    def draw_box(self, frame, box, ink):
        """把 box 这一块重画一遍：frame 已经是裁出来的这一块，坐标要减掉 box 的左上角。

        只有 damage() 返回了框才会调到；返回了框就得能按块重画，否则那块会缺东西。
        """
        raise NotImplementedError

    def tracks_backdrop(self):
        """要不要追着正从玻璃后面经过的图标重画玻璃底；太大的一块重画不起，返回假。"""
        return True

    def damage(self, full=False):
        """这一帧要重写 DIB 的哪些块（玻璃坐标 (左, 上, 右, 下)）。

        None 是整块重写，[] 是这一帧什么都没变；full 为真（玻璃底刚重算过）必须整块重写。
        """
        return None

    def on_move(self, x, y):
        pass

    def on_leave(self):
        pass

    def wndproc(self, hwnd, message, wparam, lparam):
        if message == win32con.WM_MOUSEMOVE:
            event = TRACKMOUSEEVENT()
            event.cbSize = ctypes.sizeof(event)
            event.dwFlags = TME_LEAVE
            event.hwndTrack = hwnd
            user32.TrackMouseEvent(ctypes.byref(event))
            self.inside = True
            self.on_move(lparam & 0xFFFF, (lparam >> 16) & 0xFFFF)
        elif message == win32con.WM_MOUSELEAVE:
            self.inside = False
            self.on_leave()
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

    # ---------- 内部 ----------

    def _backdrop_rect(self, size):
        pad = round(glass.BLUR_PT * self.scale * 2)
        left, top = self.screen
        return (left - pad, top - pad, left + size[0] + pad, top + size[1] + pad)

    def _backdrop(self, size, sprites=True):
        rect = self._backdrop_rect(size)
        if self.backdrop is None:
            return Image.new('RGB', (rect[2] - rect[0], rect[3] - rect[1]), (0, 0, 0))
        return self.backdrop.at(rect, sprites)

    def _present(self):
        # UpdateLayeredWindow 的 pptDst 会顺带把窗口挪过去，所以每次都得传自己的位置。
        left, top = self.screen
        win32gui.UpdateLayeredWindow(
            self.hwnd, 0, (left - self.origin[0], top - self.origin[1]), self.size,
            self.canvas.dc, (0, 0), 0, (0, 0, 255, 1), ULW_ALPHA)
