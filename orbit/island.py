"""屏幕正上方的一条液体玻璃：收起是只装轨道按钮的小胶囊，鼠标移上去拉成和屏幕等宽的长条。

长条正中间是轨道按钮，两侧排桌面程序，右端是「全部程序」下拉键和两个亮度滑块。长条正下方
是同一块玻璃里向下展开的轨道五段，点下拉键再往下展开全部程序的网格。

轨道五段和程序网格都画在这块玻璃里，不另起一层：玻璃叠玻璃会把层次糊掉。轨道选项是作用在
同一个视图上的一组互斥项，所以用分段控件；五个程序要按名字找，所以用网格而不是八十项的菜单。

按住胶囊行拖动可以把岛挪到屏幕任何地方：挪离顶部后长条收成一块面板，下面放不下网格时改往上
展开；位置记在本地配置里，双击胶囊回到顶部正中。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import win32api
import win32con
import win32gui
from PIL import Image, ImageDraw

from .glasswin import HILITE, GlassWindow
from .scene import DIM
from .session import atomic_json
from .sprite import load_font

CLASSNAME = 'OrbitIsland'
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
HOTKEY_PAUSE = 1
HOTKEY_QUIT = 2
VK_O = 0x4F
VK_Q = 0x51

TRACKS = (
    ('terrain', '壁纸', '按壁纸的形状走'),
    ('kepler', '星环', '开普勒星环'),
    ('ribbon', '光带', '无限光带'),
    ('trefoil', '三叶', '三叶结'),
    ('waltz', '双星', '双星华尔兹'),
)

TOP_MARGIN = 12
BOTTOM_MARGIN = 12
BAR_INSET = 10        # 长条两端各留一点，圆角才不会被屏幕边切掉
PILL_H = 32
PILL_RADIUS = 16
TRAY_RADIUS = 22
PILL_PAD = 12
CHEVRON = 10
ROW_PAD = 10
ROW_ICON = 24
ROW_GAP = 6
KEY_W = 28
SLIDER_W = 110
SLIDER_GAP = 12
SLIDER_LABEL_W = 52
SLIDER_TRACK = 4
SLIDER_KNOB = 14
TRAY_PAD = 6
SEG_W = 64
SEG_H = 28
SEG_INSET = 2
QUIT_W = 52           # 托盘右端的退出键，和五段同一行
SEG_GAP = 12          # 退出键和最右一段之间留的空
NOTE_GAP = 4
NOTE_H = 18
TRAY_H = 2 * TRAY_PAD + SEG_H + NOTE_GAP + NOTE_H
CELL_W = 84
CELL_H = 76
CELL_ICON = 40
PANEL_PAD = 14
HEADER_H = 32
HEADER_GAP = 8
LABEL_PT = 13
NOTE_PT = 11
NAME_PT = 11
TITLE_PT = 13
FLASH_SECONDS = 4.0
DIM_MAX = 0.7         # 背景亮度拉到最暗时把壁纸压掉多少
PANEL_W = 720         # 拖离顶部后长条收成的面板宽度：装得下按钮和右端那三个滑块
FLOAT_ROWS = 6        # 面板里网格最多露出几行，其余滚动
MIN_ROWS = 2          # 胶囊下面放不下这么多行，网格就往上展开
MOVE_THRESHOLD = 6    # 按住挪过这么多 pt 才算拖动，原地不动仍是点击
DOUBLE_CLICK = 0.4    # 两下间隔小于这么多秒算双击：回到顶部正中
CHASE_AREA = 60000    # 玻璃面积超过这么多就不追着图标重画玻璃底

# 帧率：滑块在 20 到 240 之间走，拖到常用值附近就吸附过去，中间也认整数。
FPS_DEFAULT = 60
FPS_MIN, FPS_MAX = 20, 240
FPS_PRESETS = (30, 60, 90, 120, 144)
FPS_SNAP = 0.06       # 离预设不到它的这个比例就吸附到预设上
SLIDERS = ('icons', 'backdrop', 'fps')
SLIDER_LABELS = {'icons': '图标亮度', 'backdrop': '背景亮度'}

# 选中段和滑块已走过的部分是在玻璃上叠一层更实的白；悬停高亮和灵动岛共用 glasswin.HILITE。
THUMB = {False: (255, 255, 255, 150), True: (255, 255, 255, 52)}
THUMB_DOWN = {False: (255, 255, 255, 205), True: (255, 255, 255, 84)}
KNOB = {False: (255, 255, 255, 235), True: (255, 255, 255, 200)}
TRACK_LINE = {False: (255, 255, 255, 70), True: (255, 255, 255, 46)}


def fit(image, size):
    """把图标位图等比缩到 size 见方并居中。"""
    ratio = min(size / image.width, size / image.height)
    tile = image.resize((max(1, round(image.width * ratio)), max(1, round(image.height * ratio))),
                        Image.LANCZOS)
    canvas = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    canvas.alpha_composite(tile, ((size - tile.width) // 2, (size - tile.height) // 2))
    return canvas


def shorten(text, font, width):
    """名字放不进一格就截断加省略号。"""
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(text + '…') > width:
        text = text[:-1]
    return text + '…'


def _signed(value):
    """lparam 里的 16 位坐标是补码；按住拖出窗口时会是负数。"""
    return value - 0x10000 if value > 0x7FFF else value


def _fps_value(fps):
    """帧率 → 滑块位置（0 到 1）。"""
    return (min(FPS_MAX, max(FPS_MIN, fps)) - FPS_MIN) / (FPS_MAX - FPS_MIN)


def _fps_at(value):
    """滑块位置 → 帧率：拖到常用值附近就吸附过去，其余按整数给。"""
    fps = FPS_MIN + (FPS_MAX - FPS_MIN) * max(0.0, min(1.0, value))
    for preset in FPS_PRESETS:
        if abs(fps - preset) <= preset * FPS_SNAP:
            return preset
    return int(round(fps))


def config_path():
    """岛的摆放位置记在这里：和会话快照不同，这份要跨重启留着。"""
    root = os.environ.get('LOCALAPPDATA') or os.environ.get('TEMP', '.')
    return Path(root) / 'AgentLens' / 'orbit.json'


class Island(GlassWindow):
    """entries 是 [(桌面项, 图标位图)]；launch 是主循环给的打开函数。

    pending 是刚选上、还没生效的轨道名；toggle 是暂停快捷键被按过；quit 是退出键或退出快捷键
    被按过；backdrop_level 和 icon_level 是两个亮度滑块的位置（0 到 1）。
    """

    def __init__(self, parent, origin, bounds, dpi, entries):
        scale = dpi / 96
        self.scale = scale  # 下面算长条容量就要用，基类稍后会再赋同一个值
        self.entries = entries
        self.bounds = bounds
        self.font = load_font(round(LABEL_PT * scale))
        self.note_font = load_font(round(NOTE_PT * scale))
        self.title_font = load_font(round(TITLE_PT * scale))
        self.name_font = load_font(round(NAME_PT * scale))
        self.bar_width = bounds[2] - bounds[0] - 2 * round(BAR_INSET * scale)
        self.panel_width = min(self.bar_width, round(PANEL_W * scale))
        # anchor 是胶囊中线的 x 和胶囊顶边的 y；floating 表示已经拖离顶部、长条收成了面板。
        self.anchor = ((bounds[0] + bounds[2]) / 2, bounds[1] + round(TOP_MARGIN * scale))
        self.floating = False
        self.upward = False
        self.moving = False
        self.grab = None
        self.clicked_at = 0.0

        self.selected = 0
        self.status = ''
        self.note = ''
        self.pending = None
        self.toggle = False
        self.quit = False
        self.hover = None
        self.pressed = None
        self.drag = None
        self.tray_hidden = False
        self.flash_until = 0.0
        self.scroll = 0
        self.launch = None
        self.backdrop_level = 1.0 - DIM / DIM_MAX
        self.icon_level = 0.5
        self._tiles = {}
        self._painted = None  # DIB 里那一帧对应的状态；跟当前状态一比就知道要重画哪几块
        self._config = {}
        self.fps = FPS_DEFAULT

        # 长条里按钮两侧能排多少个图标：按整条宽度算，展开过程中只是被边缘挡住，不增不减。
        pitch = (ROW_ICON + ROW_GAP) * scale
        half = self.bar_width / 2 - self._button_width() / 2 - 2 * ROW_GAP * scale
        self.row_left = max(0, int((half - ROW_PAD * scale) // pitch))
        self.row_right = max(0, int((half - self._cluster_width() - SLIDER_GAP * scale) // pitch))
        self.row_icons = [fit(image, round(ROW_ICON * scale))
                          for _, image in entries[:self.row_left + self.row_right]]
        self.cell_icons = [fit(image, round(CELL_ICON * scale)) for _, image in entries]
        self.names = [shorten(item['name'], self.name_font, round((CELL_W - 8) * scale))
                      for item, _ in entries]

        # 画布和最大尺寸一样大：展开到位时整帧一次写进 DIB，不用逐行拷。两种形态的网格都算一遍，
        # 按最高的那块建。
        tallest = max(self._grid(False, False)[3], self._grid(True, False)[3])
        limit = (self.bar_width, round((PILL_H + TRAY_H + tallest) * scale))
        super().__init__(parent, origin, dpi, limit, CLASSNAME, '桌面程序与轨道')
        self.channels = {'open': 0.0, 'tray': 0.0, 'drop': 0.0, 'float': 0.0}
        self.targets = {'open': False, 'tray': False, 'drop': False, 'float': False}
        try:
            for key, code in ((HOTKEY_PAUSE, VK_O), (HOTKEY_QUIT, VK_Q)):
                win32gui.RegisterHotKey(self.hwnd, key, MOD_CONTROL | MOD_ALT, code)
        except win32gui.error:
            pass  # 热键被别的程序占着，鼠标照常能选
        self._restore()
        self.sync('terrain', 'terrain')

    # ---------- 位置与网格 ----------

    def _grid(self, floating, upward):
        """(列数, 总行数, 露出几行, 网格高)：形态和展开方向给定时网格有多大。"""
        width = self.panel_width if floating else self.bar_width
        columns = max(4, int((width / self.scale - 2 * PANEL_PAD) // CELL_W))
        rows = max(1, -(-len(self.entries) // columns))
        if upward:
            room = (self.anchor[1] - self.bounds[1]) / self.scale - TOP_MARGIN
        else:
            room = (self.bounds[3] - self.anchor[1]) / self.scale - BOTTOM_MARGIN
        room -= PILL_H + TRAY_H + HEADER_H + HEADER_GAP + PANEL_PAD
        shown = max(1, min(FLOAT_ROWS if floating else rows, rows, int(room // CELL_H)))
        return columns, rows, shown, HEADER_H + HEADER_GAP + shown * CELL_H + PANEL_PAD

    def _fit(self):
        """按当前位置定下网格往哪边展开，并重算网格尺寸。"""
        below = ((self.bounds[3] - self.anchor[1]) / self.scale - BOTTOM_MARGIN - PILL_H - TRAY_H
                 - HEADER_H - HEADER_GAP - PANEL_PAD)
        self.upward = below < MIN_ROWS * CELL_H
        (self.columns, self.rows, self.visible_rows,
         self.grid_height) = self._grid(self.floating, self.upward)
        self.max_scroll = round((self.rows - self.visible_rows) * CELL_H * self.scale)
        self.scroll = 0

    def _clamp(self):
        """胶囊位置夹在工作区里：展开的面板不出屏，胶囊上下留边距。"""
        left, top, right, bottom = self.bounds
        scale = self.scale
        inset = round(BAR_INSET * scale)
        low, high = left + inset + self.panel_width / 2, right - inset - self.panel_width / 2
        x = self.anchor[0]
        x = (low + high) / 2 if low > high else min(max(x, low), high)
        y = min(max(self.anchor[1], top + round(TOP_MARGIN * scale)),
                bottom - round((BOTTOM_MARGIN + PILL_H) * scale))
        self.anchor = (x, y)

    def _restore(self):
        """上次拖到哪儿、帧率调到多少，这次就照着来；读不到配置就贴在顶部正中、60 帧。"""
        try:
            self._config = json.loads(config_path().read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self._config = {}
        try:
            saved = self._config['island']
            x, y = float(saved['x']), float(saved['y'])
        except (KeyError, TypeError, ValueError):
            saved = None
        if saved is not None:
            left, top, right, bottom = self.bounds
            self.floating = True
            self.anchor = (left + x * (right - left), top + y * (bottom - top))
            self._clamp()
        self._fit()
        self.channels['float'] = 1.0 if self.floating else 0.0
        self.targets['float'] = self.floating
        try:
            self.fps = min(FPS_MAX, max(FPS_MIN, int(self._config['fps'])))
        except (KeyError, TypeError, ValueError):
            pass

    def _save(self, **changes):
        """位置按工作区的比例记下来，换了分辨率也还在原处；其余设置一起写进同一份配置。"""
        left, top, right, bottom = self.bounds
        spot = None
        if self.floating:
            spot = {'x': (self.anchor[0] - left) / (right - left),
                    'y': (self.anchor[1] - top) / (bottom - top)}
        self._config = dict(self._config, island=spot, **changes)
        try:
            atomic_json(config_path(), self._config)
        except OSError:
            pass  # 写不进去不影响用

    def set_fps(self, fps):
        """帧率改了：主循环下一帧就按新帧率走，并记到配置里。"""
        self.fps = min(FPS_MAX, max(FPS_MIN, int(fps)))
        self.dirty = True
        self._save(fps=self.fps)

    def reset(self):
        """双击胶囊：回到顶部正中，长条重新铺满屏宽。"""
        self.floating = False
        self.anchor = ((self.bounds[0] + self.bounds[2]) / 2,
                       self.bounds[1] + round(TOP_MARGIN * self.scale))
        self._fit()
        self._save()
        self.dirty = True

    def place(self):
        """按胶囊位置算出玻璃左上角：收起时胶囊就在锚点上，展开时以锚点为中心。

        网格往上展开时玻璃朝上长，胶囊仍在锚点上。
        """
        left, _, right, _ = self.bounds
        inset = round(BAR_INSET * self.scale)
        x = round(self.anchor[0] - self.size[0] / 2)
        x = max(left + inset, min(right - inset - self.size[0], x))
        self.screen = (x, round(self.anchor[1]) - self._lift())

    def _lift(self):
        """网格往上展开时胶囊行被顶到玻璃底部多少：收起时是 0。"""
        return self.size[1] - round(PILL_H * self.scale) if self.upward else 0

    def _bands(self):
        """玻璃里三段的 y 范围：网格、托盘、胶囊行。收起时后两段高度为 0。"""
        pill = round(PILL_H * self.scale)
        tray = round(TRAY_H * self.ease('tray') * self.scale)
        grid = self.size[1] - pill - tray
        if self.upward:
            return (0, grid), (grid, grid + tray), (grid + tray, self.size[1])
        return (pill + tray, self.size[1]), (pill, pill + tray), (0, pill)

    # ---------- 主循环用的接口 ----------

    @property
    def dim(self):
        """背景亮度滑块对应的压暗量：拉到最亮不压，拉到最暗压掉七成。"""
        return DIM_MAX * (1.0 - self.backdrop_level)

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
        # 拖着走的时候收成胶囊跟着鼠标，面板和网格都不展开。
        self.targets['open'] = not self.moving and (
            self.inside or time.perf_counter() < self.flash_until)
        self.targets['tray'] = self.targets['open'] and not self.tray_hidden
        self.targets['float'] = self.floating
        if not self.inside or self.moving:
            self.targets['drop'] = False
            self.tray_hidden = False
            if self.hover is not None:
                self.hover = None
                self.dirty = True
        note = TRACKS[self.hover[1]][2] if self.hover and self.hover[0] == 'seg' else self.status
        if note != self.note:
            self.note = note
            self.dirty = True
        super().animate(dt)

    def close(self):
        if self.hwnd:
            for key in (HOTKEY_PAUSE, HOTKEY_QUIT):
                try:
                    win32gui.UnregisterHotKey(self.hwnd, key)
                except win32gui.error:
                    pass
        super().close()

    # ---------- 形状 ----------

    @staticmethod
    def _label(name):
        return next(track[1] for track in TRACKS if track[0] == name)

    def _button_width(self):
        return round(2 * PILL_PAD * self.scale + self.font.getlength(TRACKS[self.selected][1])
                     + (6 + CHEVRON) * self.scale)

    def _cluster_width(self):
        return round((KEY_W + 4 * SLIDER_GAP + 3 * (SLIDER_LABEL_W + SLIDER_W) + ROW_PAD)
                     * self.scale)

    def _button_rect(self):
        """轨道按钮在长条里永远居中；收成面板后靠左，右端让给下拉键和滑块。收起时它就是整块玻璃。"""
        width = self._button_width()
        centered = (self.size[0] - width) // 2
        left = round(centered + (min(round(ROW_PAD * self.scale), centered) - centered)
                     * self.ease('float'))
        return left, left + width

    def _cluster(self):
        """右端那一组：下拉键和三个滑块，按当前宽度从右往左排；长条还没宽到放得下就返回 None。"""
        scale = self.scale
        x = self.size[0] - round(ROW_PAD * scale)
        sliders = []
        for name in SLIDERS:
            x -= round(SLIDER_W * scale)
            sliders.append((name, x, x + round(SLIDER_W * scale)))
            x -= round((SLIDER_LABEL_W + SLIDER_GAP) * scale)
        if x - round(KEY_W * scale) < self._button_rect()[1]:
            return None
        return (x - round(KEY_W * scale), x), sliders

    def _row_x(self, index):
        """长条里第 index 个图标的左缘：前 row_left 个贴着按钮往左排，其余往右排。"""
        scale = self.scale
        pitch = (ROW_ICON + ROW_GAP) * scale
        gap = 2 * ROW_GAP * scale
        left, right = self._button_rect()
        if index < self.row_left:
            return round(left - gap - ROW_ICON * scale - (self.row_left - 1 - index) * pitch)
        return round(right + gap + (index - self.row_left) * pitch)

    def _grid_top(self):
        return self._bands()[0][0]

    def _tray_layout(self):
        """五段和退出键的横坐标：贴顶时五段居中、退出键靠最右；面板里整组居中。"""
        scale = self.scale
        segs = round(SEG_W * scale) * len(TRACKS)
        gap = round(SEG_GAP * scale)
        quit_w = round(QUIT_W * scale)
        edge = round(ROW_PAD * scale)
        ease = self.ease('float')
        first = round((self.size[0] - segs) / 2 * (1 - ease)
                      + (self.size[0] - segs - gap - quit_w) / 2 * ease)
        left = round((self.size[0] - edge - quit_w) * (1 - ease) + (first + segs + gap) * ease)
        return first, (left, left + quit_w)

    def _quit_rect(self):
        """托盘右端的退出键，和五段同一行；长条还没滚开到放得下就返回 None。"""
        scale = self.scale
        first, (left, right) = self._tray_layout()
        top = self._bands()[1][0] + round(TRAY_PAD * scale)
        if left < first + round(SEG_W * scale) * len(TRACKS) + round(SEG_GAP * scale):
            return None
        return left, top, right, top + round(SEG_H * scale)

    def measure(self):
        ease = self.ease('open')
        collapsed = self._button_width()
        full = self.bar_width + (self.panel_width - self.bar_width) * self.ease('float')
        width = collapsed + (full - collapsed) * ease
        height = (PILL_H + TRAY_H * self.ease('tray')
                  + self.grid_height * self.ease('drop')) * self.scale
        return (max(1, min(round(width), self.limit[0])),
                max(1, min(round(height), self.limit[1])))

    def radius(self):
        return round((PILL_RADIUS + (TRAY_RADIUS - PILL_RADIUS) * self.ease('drop')) * self.scale)

    # ---------- 画 ----------

    def draw(self, frame, ink):
        primary, secondary = ink
        draw = ImageDraw.Draw(frame)
        self._draw_icons(frame, draw)
        self._draw_button(frame, draw, primary, secondary)
        self._draw_cluster(frame, draw, primary, secondary)
        if self.ease('tray') > 0:
            self._draw_tray(frame, draw, primary, secondary)
        if self.ease('drop') > 0:
            self._draw_grid(frame, draw, primary, secondary)

    def tracks_backdrop(self):
        """展开成一大块之后重画一次玻璃底要几十毫秒，就不追着图标重画了。"""
        return self.size[0] * self.size[1] <= CHASE_AREA

    def damage(self, full=False):
        """这一帧要重写 DIB 的哪些块；只有网格里的悬停变了才走补丁，别的变化一律整块重写。

        在网格里找程序时每动一格只改两格，整帧重画要八毫秒，补丁不到半毫秒；滚动、拖滑块、
        动画这些改动面大的直接整块写，省得漏掉哪一块。别的控件各自带着字和线，裁出来重画
        不划算，也走整块。
        """
        state = self._paint_state()
        before, self._painted = self._painted, state
        if full or before is None or not self.settled():
            return None
        if before == state:
            return []
        if any(before[key] != state[key] for key in state if key != 'hover'):
            return None
        hits = (before['hover'], state['hover'])
        if any(hit is not None and hit[0] != 'cell' for hit in hits):
            return None
        return [box for box in (self._hover_box(hit) for hit in hits) if box is not None]

    def draw_box(self, frame, box, ink):
        """只重画 box 里的格子：frame 是从玻璃底裁出来的这一块，坐标要减掉 box 的左上角。"""
        scale = self.scale
        cell_w, cell_h = round(CELL_W * scale), round(CELL_H * scale)
        pad = round(PANEL_PAD * scale)
        first = self._bands()[0][0] + round((HEADER_H + HEADER_GAP) * scale) - self.scroll
        for index, tile in enumerate(self._cell_tiles(ink[1])):
            x = pad + (index % self.columns) * cell_w - box[0]
            y = first + (index // self.columns) * cell_h - box[1]
            if (x + cell_w <= 0 or y + cell_h <= 0
                    or x >= box[2] - box[0] or y >= box[3] - box[1]):
                continue  # 不在这一块里
            if self.hover == ('cell', index):
                self._fill(frame, (x + 2, y + 2, x + cell_w - 3, y + cell_h - 3),
                           round(10 * scale), HILITE[self.dark])
            frame.alpha_composite(tile, (x, y))

    def _paint_state(self):
        """画一帧要看的东西；两个状态相等就说明这一帧不用重画。"""
        return {
            'hover': self.hover, 'scroll': self.scroll, 'selected': self.selected,
            'pressed': self.pressed, 'note': self.note, 'status': self.status,
            'levels': (self.backdrop_level, self.icon_level),
            'fps': self.fps,
            'grid': (self.columns, self.rows, self.visible_rows, self.max_scroll),
            'flash': time.perf_counter() < self.flash_until,
        }

    def _hover_box(self, hit):
        """悬停高亮连同它盖住的控件占的那一块（玻璃坐标）；点不到的地方返回 None。"""
        if hit is None:
            return None
        kind, index = hit
        scale = self.scale
        (g0, g1), (t0, _), (p0, p1) = self._bands()
        if kind == 'cell':
            cell_w, cell_h = round(CELL_W * scale), round(CELL_H * scale)
            left = round(PANEL_PAD * scale) + (index % self.columns) * cell_w
            top = g0 + round((HEADER_H + HEADER_GAP) * scale) - self.scroll
            top += (index // self.columns) * cell_h
            if top < g0 + round(HEADER_H * scale) or top + cell_h > g1:
                return None  # 滚出去了，或者玻璃还没长到这一行：这一格里本来就没东西
            box = (left, top, left + cell_w, top + cell_h)
        elif kind == 'seg':
            first, _ = self._tray_layout()
            left = first + index * round(SEG_W * scale)
            top = t0 + round(TRAY_PAD * scale)
            box = (left, top, left + round(SEG_W * scale), top + round(SEG_H * scale))
        elif kind == 'quit':
            box = self._quit_rect()
        elif kind == 'button':
            left, right = self._button_rect()
            box = (left, p0, right, p1)
        elif kind == 'key':
            cluster = self._cluster()
            box = (cluster[0][0], p0, cluster[0][1], p1) if cluster else None
        elif kind == 'icon' and index < len(self.row_icons):
            icon = self.row_icons[index]
            x = self._row_x(index)
            y = p0 + (round(PILL_H * scale) - icon.height) // 2
            box = (x - round(3 * scale), y - round(3 * scale),
                   x + icon.width + round(3 * scale), y + icon.height + round(3 * scale))
        else:
            box = None
        if box is None:
            return None
        left, top = max(0, box[0]), max(0, box[1])
        right, bottom = min(self.size[0], box[2]), min(self.size[1], box[3])
        return (left, top, right, bottom) if right > left and bottom > top else None

    def _fill(self, frame, box, radius, color):
        """在玻璃上叠一块半透明的圆角块。

        ImageDraw 画在 RGBA 上是直接覆盖，会把玻璃底挖穿；所以先画成蒙版，再按蒙版贴上去。
        """
        left, top, right, bottom = (round(value) for value in box)
        width, height = right - left + 1, bottom - top + 1
        if width <= 0 or height <= 0:
            return
        mask = Image.new('L', (width, height), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1),
                                               radius=radius, fill=color[3])
        frame.paste(color[:3], (left, top), mask)

    def _draw_icons(self, frame, draw):
        if not self.row_icons or self.floating:
            return  # 面板里不排程序，全部程序在网格里
        scale = self.scale
        top = self._bands()[2][0]
        edge = round(ROW_PAD * scale)
        cluster = self._cluster()
        room = (cluster[0][0] - round(SLIDER_GAP * scale)) if cluster else self.size[0] - edge
        for index, icon in enumerate(self.row_icons):
            x = self._row_x(index)
            if x < edge or x + icon.width > self.size[0] - edge:
                continue  # 长条还没滚开到这儿
            if index >= self.row_left and x + icon.width > room:
                continue
            y = top + (round(PILL_H * scale) - icon.height) // 2
            if self.hover == ('icon', index):
                self._fill(frame, (x - round(3 * scale), y - round(3 * scale),
                                   x + icon.width + round(2 * scale),
                                   y + icon.height + round(2 * scale)),
                           round(7 * scale), HILITE[self.dark])
            frame.alpha_composite(icon, (x, y))

    def _chevron(self, draw, x, y, up, fill, reach):
        """V 形箭头：up 为真时朝上（下面已经展开），否则朝下。"""
        scale = self.scale
        tip = 1 if up else -1
        draw.line([(x, y + tip * reach), (x + round(CHEVRON * scale / 2), y - tip * reach),
                   (x + round(CHEVRON * scale), y + tip * reach)],
                  fill=fill, width=max(1, round(1.5 * scale)), joint='curve')

    def _draw_button(self, frame, draw, primary, secondary):
        scale = self.scale
        top = self._bands()[2][0]
        pill = round(PILL_H * scale)
        middle = top + pill // 2
        left, right = self._button_rect()
        if self.hover == ('button', 0):
            inset = round(2 * scale)
            self._fill(frame, (left + inset, top + inset, right - inset - 1, top + pill - inset - 1),
                       round((PILL_RADIUS - 2) * scale), HILITE[self.dark])
        label = TRACKS[self.selected][1]
        text = left + round(PILL_PAD * scale)
        draw.text((text, middle), label, font=self.font, fill=primary, anchor='lm')
        self._chevron(draw, text + round(self.font.getlength(label) + 6 * scale), middle,
                      self.ease('tray') > 0.5, secondary, round(3 * scale))

    def _draw_cluster(self, frame, draw, primary, secondary):
        cluster = self._cluster()
        if cluster is None:
            return
        scale = self.scale
        middle = self._bands()[2][0] + round(PILL_H * scale) // 2
        key, sliders = cluster
        center = (key[0] + key[1]) // 2
        reach = round(KEY_W * scale / 2) - round(3 * scale)
        if self.hover == ('key', 0):
            self._fill(frame, (center - reach, middle - reach, center + reach, middle + reach),
                       reach, HILITE[self.dark])
        self._chevron(draw, center - round(CHEVRON * scale / 2), middle,
                      self.ease('drop') > 0.5, primary, round(2 * scale))
        knob = round(SLIDER_KNOB * scale / 2)
        thick = max(1, round(SLIDER_TRACK * scale / 2))
        for name, left, right in sliders:
            if name == 'fps':
                label = f'帧率 {self.fps}'
                value = _fps_value(self.fps)
            else:
                label = SLIDER_LABELS[name]
                value = self.backdrop_level if name == 'backdrop' else self.icon_level
            draw.text((left - round(SLIDER_GAP * scale), middle), label, font=self.note_font,
                      fill=secondary, anchor='rm')
            start, end = left + knob, right - knob
            x = start + round((end - start) * value)
            self._fill(frame, (start, middle - thick, end, middle + thick), thick,
                       TRACK_LINE[self.dark])
            self._fill(frame, (start, middle - thick, x, middle + thick), thick,
                       THUMB[self.dark])
            self._fill(frame, (x - knob, middle - knob, x + knob, middle + knob), knob,
                       KNOB[self.dark])

    def _draw_tray(self, frame, draw, primary, secondary):
        scale = self.scale
        top = self._bands()[1][0] + round(TRAY_PAD * scale)
        seg_w = round(SEG_W * scale)
        seg_h = round(SEG_H * scale)
        inset = round(SEG_INSET * scale)
        first, _ = self._tray_layout()
        radius = round((PILL_RADIUS - SEG_INSET) * scale)
        for index, (_, label, _) in enumerate(TRACKS):
            x0 = first + index * seg_w
            box = (x0 + inset, top, x0 + seg_w - inset - 1, top + seg_h - 1)
            if index == self.selected:
                fill = (THUMB_DOWN if self.pressed == ('seg', index) else THUMB)[self.dark]
                self._fill(frame, box, radius, fill)
            elif self.hover == ('seg', index):
                self._fill(frame, box, radius, HILITE[self.dark])
            draw.text((x0 + seg_w // 2, top + seg_h // 2), label, font=self.font,
                      fill=primary if index == self.selected else secondary, anchor='mm')
        quit_box = self._quit_rect()
        if quit_box:
            left, quit_top, right, quit_bottom = quit_box
            if self.hover == ('quit', 0):
                self._fill(frame, (left + inset, quit_top, right - inset - 1, quit_bottom - 1),
                           radius, HILITE[self.dark])
            draw.text(((left + right) // 2, (quit_top + quit_bottom) // 2), '退出',
                      font=self.font, fill=secondary, anchor='mm')
        if self.note:
            draw.text((first + seg_w * len(TRACKS) // 2,
                       top + seg_h + round((NOTE_GAP + NOTE_H / 2) * scale)),
                      self.note, font=self.note_font, fill=secondary, anchor='mm')

    def _cell_tiles(self, secondary):
        """一格一格的位图（图标加名字），按名字的颜色缓存：展开时尺寸每帧都变，名字不用重画。

        颜色按 4 一档取整再比，展开过程中玻璃底色每帧都在变，这样只有跨档才重建。
        """
        tone = tuple(round(value / 4) * 4 for value in secondary)
        if self._tiles.get('tone') == tone:
            return self._tiles['cells']
        if self._tiles and not self.settled():
            return self._tiles['cells']  # 动画里名字颜色先不动，停下来那一帧再换
        scale = self.scale
        cell_w = round(CELL_W * scale)
        cell_h = round(CELL_H * scale)
        cells = []
        for icon, name in zip(self.cell_icons, self.names):
            tile = Image.new('RGBA', (cell_w, cell_h), (0, 0, 0, 0))
            tile.alpha_composite(icon, ((cell_w - icon.width) // 2, round(4 * scale)))
            ImageDraw.Draw(tile).text((cell_w // 2, round((CELL_ICON + 8) * scale)), name,
                                      font=self.name_font, fill=tone, anchor='ma')
            cells.append(tile)
        self._tiles = {'tone': tone, 'cells': cells}
        return cells

    def _draw_grid(self, frame, draw, primary, secondary):
        scale = self.scale
        width = self.size[0]
        top, bottom = self._bands()[0]
        header = top + round(HEADER_H * scale)
        pad = round(PANEL_PAD * scale)
        draw.text((pad, top + round(HEADER_H * scale / 2)), '全部程序', font=self.title_font,
                  fill=primary, anchor='lm')
        draw.text((width - pad, top + round(HEADER_H * scale / 2)), f'{len(self.entries)} 个',
                  font=self.name_font, fill=secondary, anchor='rm')
        cell_w = round(CELL_W * scale)
        cell_h = round(CELL_H * scale)
        first = header + round(HEADER_GAP * scale) - self.scroll
        for index, tile in enumerate(self._cell_tiles(secondary)):
            x = pad + (index % self.columns) * cell_w
            y = first + (index // self.columns) * cell_h
            if y < header or y + cell_h > bottom:
                continue  # 滚出去了，或者玻璃还没长到这一行
            if self.hover == ('cell', index):
                self._fill(frame, (x + 2, y + 2, x + cell_w - 3, y + cell_h - 3),
                           round(10 * scale), HILITE[self.dark])
            frame.alpha_composite(tile, (x, y))
        if self.max_scroll and self.ease('drop') > 0.5:
            # 网格比屏幕矮、装不下全部程序时，右边给一条滚动条。
            left, top, right, bottom = self._scroll_thumb()
            draw.rounded_rectangle((left, top, right, bottom),
                                   radius=round(1.5 * scale), fill=secondary)

    def _scroll_thumb(self):
        """滚动条滑块的 (左, 上, 右, 下)：从格子区的顶边算起，往下滚滑块才往下走。"""
        scale = self.scale
        span = self.visible_rows * round(CELL_H * scale)
        thumb = max(round(8 * scale), round(span * self.visible_rows / self.rows))
        top = self._bands()[0][0] + round((HEADER_H + HEADER_GAP) * scale)
        y = top + round((span - thumb) * self.scroll / self.max_scroll)
        return (self.size[0] - round(6 * scale), y,
                self.size[0] - round(3 * scale), y + thumb)

    # ---------- 交互 ----------

    def _hit(self, x, y):
        """客户区坐标落在哪个控件上：('key'|'button'|'icon'|'seg'|'quit'|'cell'|'backdrop'|'icons', 序号)。"""
        scale = self.scale
        (g0, g1), (t0, t1), (p0, p1) = self._bands()
        if p0 <= y < p1:
            cluster = self._cluster()
            if cluster:
                key, sliders = cluster
                if key[0] <= x < key[1]:
                    return ('key', 0)
                for name, left, right in sliders:
                    if left <= x < right:
                        return (name, 0)
            left, right = self._button_rect()
            if left <= x < right:
                return ('button', 0)
            icon_px = round(ROW_ICON * scale)
            if not self.floating:
                for index in range(len(self.row_icons)):
                    if self._row_x(index) <= x < self._row_x(index) + icon_px:
                        return ('icon', index)
            return None
        if self.ease('tray') > 0.5 and t0 <= y < t1:
            seg_w = round(SEG_W * scale)
            top = t0 + round(TRAY_PAD * scale)
            first, _ = self._tray_layout()
            index = (x - first) // seg_w
            if top <= y < top + round(SEG_H * scale) and 0 <= index < len(TRACKS):
                return ('seg', index)
            quit_box = self._quit_rect()
            if quit_box and quit_box[0] <= x < quit_box[2] and quit_box[1] <= y < quit_box[3]:
                return ('quit', 0)
            return None
        if self.ease('drop') > 0.5 and g0 <= y < g1:
            header = g0 + round(HEADER_H * scale)
            first = header + round(HEADER_GAP * scale) - self.scroll
            if y < first:
                return None
            column = int((x - round(PANEL_PAD * scale)) // round(CELL_W * scale))
            if not 0 <= column < self.columns:
                return None
            index = int((y - first) // round(CELL_H * scale)) * self.columns + column
            if 0 <= index < len(self.entries):
                return ('cell', index)
        return None

    def _drag_to(self, x):
        """按住滑块拖到 x：值跟着走，主循环下一帧就生效。"""
        cluster = self._cluster()
        if cluster is None:
            return
        knob = round(SLIDER_KNOB * self.scale / 2)
        for name, left, right in cluster[1]:
            if name != self.drag:
                continue
            span = (right - left) - 2 * knob
            value = max(0.0, min(1.0, (x - left - knob) / max(1, span)))
            if name == 'backdrop':
                self.backdrop_level = value
            elif name == 'icons':
                self.icon_level = value
            else:
                self.fps = _fps_at(value)
            self.dirty = True

    def _end_drag(self):
        """松手：帧率滑块要把新值记下来。"""
        if self.drag == 'fps':
            self._save(fps=self.fps)
        self.drag = None
        self.pressed = None
        win32gui.ReleaseCapture()
        self.dirty = True

    def _activate(self, hit):
        kind, index = hit
        if kind == 'key':
            self.targets['drop'] = not self.targets['drop']
            self.scroll = 0
        elif kind == 'button':
            now = time.perf_counter()
            double = now - self.clicked_at < DOUBLE_CLICK
            self.clicked_at = now
            self.tray_hidden = not self.tray_hidden
            if double and self.floating:
                self.reset()  # 两下各切一次托盘，正好抵消
        elif kind == 'seg':
            if index != self.selected:
                self.selected = index
                self.pending = TRACKS[index][0]
        elif kind == 'cell':
            self.targets['drop'] = False
            if self.launch:
                self.launch(self.entries[index][0]['id'])
        elif kind == 'icon' and self.launch:
            self.launch(self.entries[index][0]['id'])
        elif kind == 'quit':
            self.quit = True

    def on_move(self, x, y):
        hit = None if self.drag or self.moving else self._hit(x, y)
        if hit != self.hover:
            self.hover = hit
            self.dirty = True

    def on_leave(self):
        if self.hover is not None:
            self.hover = None
            self.dirty = True

    def poll(self):
        """拖着的时候每帧看一眼真实光标和左键。

        鼠标捕获对桌面子窗口不送消息：光标一出岛的范围，移动和松手都收不到，只能自己跟。
        """
        if not self.grab and not self.drag:
            return
        held = win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000
        cursor = win32gui.GetCursorPos()
        if self.grab:
            dx = cursor[0] - self.grab[0] - self.anchor[0]
            dy = cursor[1] - self.grab[1] - self.anchor[1]
            if held and (self.moving
                         or abs(dx) + abs(dy) > round(MOVE_THRESHOLD * self.scale)):
                if not self.moving:
                    self.moving = True
                    self.floating = True
                    win32gui.SetCapture(self.hwnd)
                self.anchor = (self.anchor[0] + dx, self.anchor[1] + dy)
                self._clamp()
                self.dirty = True
            elif self.moving:
                self.grab = None
                self.pressed = None
                self._release()
            elif not held:
                # 松手的消息没送到：把手作废，免得下次光标路过时把岛带着走。
                self.grab = None
        elif held:
            self._drag_to(cursor[0] - self.screen[0])
        else:
            self._end_drag()

    def _release(self):
        """松手：停下拖动，按新位置定下网格往哪边展开，并把位置记下来。"""
        self.moving = False
        win32gui.ReleaseCapture()
        self._fit()
        self._save()

    def wndproc(self, hwnd, message, wparam, lparam):
        x, y = _signed(lparam & 0xFFFF), _signed((lparam >> 16) & 0xFFFF)
        if message == win32con.WM_LBUTTONDOWN:
            self.pressed = self._hit(x, y)
            self.grab = None
            top, bottom = self._bands()[2]
            if top <= y < bottom and self.pressed in (None, ('button', 0)):
                # 胶囊行是把手：按住不动算点击，挪过阈值才算拖动。
                cursor = win32gui.GetCursorPos()
                self.grab = (cursor[0] - self.anchor[0], cursor[1] - self.anchor[1])
            if self.pressed and self.pressed[0] in SLIDERS:
                # 拖出窗口也跟手，所以把鼠标抓过来；松手再放掉。
                self.drag = self.pressed[0]
                win32gui.SetCapture(hwnd)
                self._drag_to(x)
            self.dirty = True
            return 0
        if message == win32con.WM_LBUTTONUP:
            hit = self._hit(x, y)
            pressed, self.pressed = self.pressed, None
            self.grab = None
            if self.moving:
                self._release()
            elif self.drag:
                self._end_drag()
            elif hit is not None and hit == pressed:
                self._activate(hit)
            self.dirty = True
            return 0
        if message == win32con.WM_MOUSEMOVE and self.grab:
            cursor = win32gui.GetCursorPos()
            dx = cursor[0] - self.grab[0] - self.anchor[0]
            dy = cursor[1] - self.grab[1] - self.anchor[1]
            held = win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000
            if held and (self.moving or abs(dx) + abs(dy) > round(MOVE_THRESHOLD * self.scale)):
                if not self.moving:
                    self.moving = True
                    self.floating = True
                    win32gui.SetCapture(hwnd)
                self.anchor = (self.anchor[0] + dx, self.anchor[1] + dy)
                self._clamp()
                self.dirty = True
        if message == win32con.WM_MOUSEMOVE and self.drag:
            self._drag_to(x)
        if message == win32con.WM_MOUSEWHEEL and self.ease('drop') > 0.5:
            delta = (wparam >> 16) & 0xFFFF
            if delta > 0x7FFF:
                delta -= 0x10000
            self.scroll = max(0, min(self.max_scroll, self.scroll - delta // 120
                                     * round(CELL_H * self.scale)))
            self.dirty = True
            return 0
        if message == win32con.WM_HOTKEY:
            if wparam == HOTKEY_QUIT:
                self.quit = True
            else:
                self.toggle = True
            return 0
        return super().wndproc(hwnd, message, wparam, lparam)
