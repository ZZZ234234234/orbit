"""轨道切换控件：收起是一个小胶囊，鼠标移上去横向滚开成五条轨道。

壁纸和四条设定轨道是同一组互斥选项，作用在同一个视图上，所以展开后是分段控件：开关只
表达开和关，弹出按钮会把当前选项藏起来。五段都在宽界面允许的段数内，只放文字、不混
图标，段宽一致，标签都是两个字。

控件是 DefView 的子窗口，和图标层一样夹在壁纸和普通窗口之间，不抢焦点。轨道常驻运行，
它一直可见，所以不再随入轨淡出；暂停轨道时真图标回原位，控件照样能选。
"""
from __future__ import annotations

import time

import win32con
import win32gui
from PIL import Image, ImageDraw

from .glasswin import HILITE, GlassWindow, fade
from .sprite import load_font

CLASSNAME = 'OrbitTrackControl'
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
HOTKEY_PAUSE = 1
VK_O = 0x4F

TRACKS = (
    ('terrain', '壁纸', '壁纸轮廓：沿山脊和云朵走'),
    ('kepler', '星环', '开普勒星环'),
    ('ribbon', '光带', '无限光带'),
    ('trefoil', '三叶', '三叶结'),
    ('waltz', '双星', '双星华尔兹'),
)

PILL_H = 32
PILL_RADIUS = 16
PILL_PAD = 12
CHEVRON = 10
SEG_W = 64
SEG_H = 28
SEG_INSET = 2
NOTE_H = 20
NOTE_GAP = 6
LABEL_PT = 13
NOTE_PT = 11
FLASH_SECONDS = 4.0

# 选中段是在玻璃上叠一层更实的白；悬停高亮和灵动岛共用 glasswin.HILITE。
THUMB = {False: (255, 255, 255, 150), True: (255, 255, 255, 52)}
THUMB_DOWN = {False: (255, 255, 255, 205), True: (255, 255, 255, 84)}


class TrackControl(GlassWindow):
    """pending 是刚选上、还没生效的轨道名；toggle 是暂停快捷键被按过。"""

    def __init__(self, parent, origin, bounds, dpi=96):
        scale = dpi / 96
        self.font = load_font(round(LABEL_PT * scale))
        self.note_font = load_font(round(NOTE_PT * scale))
        self.selected = 0
        self.status = ''
        self.note = ''
        self.pending = None
        self.toggle = False
        self.hover = None
        self.pressed = None
        self.flash_until = 0.0
        limit = (round((len(TRACKS) * SEG_W + 2 * SEG_INSET) * scale) + 2,
                 round((PILL_H + NOTE_GAP + NOTE_H) * scale) + 2)
        super().__init__(parent, origin, dpi, limit, CLASSNAME, '图标沿什么运行')
        self.channels = {'open': 0.0}
        self.targets = {'open': False}
        try:
            win32gui.RegisterHotKey(self.hwnd, HOTKEY_PAUSE, MOD_CONTROL | MOD_ALT, VK_O)
        except win32gui.error:
            pass  # 热键被别的程序占着，鼠标照常能选
        self.sync('terrain', 'terrain')

    # ---------- 主循环用的接口 ----------

    def sync(self, requested, actual):
        """对齐到实际状态：requested 是选的轨道，actual 是真正跑起来的轨道。"""
        if requested == 'auto':
            requested = 'terrain'
        self.selected = next(index for index, track in enumerate(TRACKS)
                             if track[0] == requested)
        self.status = '' if actual == requested else f'这张壁纸用不了，已改用{self._label(actual)}'
        if self.status:
            self.flash_until = time.perf_counter() + FLASH_SECONDS
        self.dirty = True

    def animate(self, dt):
        note = TRACKS[self.hover][2] if self.hover is not None else self.status
        if note != self.note:
            self.note = note
            self.dirty = True
        self.targets['open'] = self.inside or time.perf_counter() < self.flash_until
        super().animate(dt)

    def close(self):
        if self.hwnd:
            try:
                win32gui.UnregisterHotKey(self.hwnd, HOTKEY_PAUSE)
            except win32gui.error:
                pass
        super().close()

    # ---------- 形状 ----------

    @staticmethod
    def _label(name):
        return next(track[1] for track in TRACKS if track[0] == name)

    def _collapsed_width(self):
        label = TRACKS[self.selected][1]
        return round(2 * PILL_PAD * self.scale + self.font.getlength(label)
                     + (6 + CHEVRON) * self.scale)

    def _expanded_width(self):
        return round((len(TRACKS) * SEG_W + 2 * SEG_INSET) * self.scale)

    def measure(self):
        ease = self.ease('open')
        collapsed, expanded = self._collapsed_width(), self._expanded_width()
        width = collapsed + (expanded - collapsed) * ease
        height = (PILL_H + ((NOTE_GAP + NOTE_H) if self.note else 0) * ease) * self.scale
        return (max(1, min(round(width), self.limit[0])),
                max(1, min(round(height), self.limit[1])))

    def radius(self):
        return round(PILL_RADIUS * self.scale)

    # ---------- 画 ----------

    def draw(self, frame, ink):
        primary, secondary = ink
        scale = self.scale
        width, _ = self.size
        ease = self.ease('open')
        pill = PILL_H * scale
        if ease < 1.0:
            layer = Image.new('RGBA', self.size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(layer)
            label = TRACKS[self.selected][1]
            left = PILL_PAD * scale
            draw.text((left, pill / 2), label, font=self.font, fill=primary, anchor='lm')
            x = left + self.font.getlength(label) + 6 * scale
            draw.line([(x, pill / 2 - 3 * scale), (x + CHEVRON * scale / 2, pill / 2 + 3 * scale),
                       (x + CHEVRON * scale, pill / 2 - 3 * scale)],
                      fill=secondary, width=max(1, round(1.5 * scale)), joint='curve')
            frame.alpha_composite(fade(layer, 1.0 - ease))
        if ease > 0.0:
            layer = Image.new('RGBA', self.size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(layer, 'RGBA')
            inset = SEG_INSET * scale
            seg_w = (width - 2 * inset) / len(TRACKS)
            seg_h = SEG_H * scale
            top = (pill - seg_h) / 2
            radius = round((PILL_RADIUS - SEG_INSET) * scale)
            for index, (_, label, _) in enumerate(TRACKS):
                x0 = inset + index * seg_w
                box = (x0, top, x0 + seg_w - 1, top + seg_h - 1)
                if index == self.selected:
                    fill = (THUMB_DOWN if index == self.pressed else THUMB)[self.dark]
                    draw.rounded_rectangle(box, radius=radius, fill=fill)
                elif index == self.hover:
                    draw.rounded_rectangle(box, radius=radius, fill=HILITE[self.dark])
                draw.text((x0 + seg_w / 2, top + seg_h / 2), label, font=self.font,
                          fill=primary if index == self.selected else secondary, anchor='mm')
            if self.note and ease > 0.4:
                draw.text((width / 2, pill + (NOTE_GAP + NOTE_H / 2) * scale), self.note,
                          font=self.note_font, fill=secondary, anchor='mm')
            frame.alpha_composite(fade(layer, ease))

    # ---------- 交互 ----------

    def _index_at(self, x, y):
        if self.ease('open') < 0.5 or y >= PILL_H * self.scale:
            return None
        inset = SEG_INSET * self.scale
        seg_w = (self.size[0] - 2 * inset) / len(TRACKS)
        if x < inset:
            return None
        index = int((x - inset) // seg_w)
        return index if index < len(TRACKS) else None

    def _choose(self, index):
        if index is None or index == self.selected:
            return
        self.selected = index
        self.pending = TRACKS[index][0]
        self.dirty = True

    def _set_hover(self, index):
        if index != self.hover:
            self.hover = index
            self.dirty = True

    def on_move(self, x, y):
        self._set_hover(self._index_at(x, y))

    def on_leave(self):
        self._set_hover(None)

    def wndproc(self, hwnd, message, wparam, lparam):
        x, y = lparam & 0xFFFF, (lparam >> 16) & 0xFFFF
        if message == win32con.WM_LBUTTONDOWN:
            self.pressed = self._index_at(x, y)
            self.dirty = True
            return 0
        if message == win32con.WM_LBUTTONUP:
            index = self._index_at(x, y)
            pressed, self.pressed = self.pressed, None
            self.dirty = True
            if index is not None and index == pressed:
                self._choose(index)
            return 0
        if message == win32con.WM_HOTKEY:
            self.toggle = True
            return 0
        return super().wndproc(hwnd, message, wparam, lparam)
