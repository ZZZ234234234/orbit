"""把桌面图标变成一套可渲染的轨道场景。

轨道系统可以是开普勒星环（kepler.py）、从壁纸里提取的轮廓（terrain.py），或者
无限光带 / 三叶结 / 双星华尔兹（ribbon.py / trefoil.py / waltz.py）；接口相同：
tracks / counts / scale_range / position / outline / fade / closed / assign。
"""
from __future__ import annotations

from PIL import Image, ImageDraw

from .clearance import need
from .desktop import Desktop, artwork
from .kepler import KeplerSystem
from .ribbon import RibbonSystem
from .sprite import Sprite, glow_tile, load_font
from .terrain import Terrain
from .trefoil import TrefoilSystem
from .waltz import WaltzSystem
from .wallpaper import Wallpaper, display_rect, wallpaper_path

STAGGER = 0.35  # 入轨/归位时相邻图标的最大延迟占比
TRACK_GLOW = [(70, 120, 255), (110, 170, 255), (160, 205, 255), (205, 228, 255)]
DIM = 0.28  # 入轨时把壁纸压暗多少，亮壁纸上光晕才看得见
CELL_PAD = 4  # LVIR_ICON 矩形比实际字形每边多出的留白
GLOW_RATIO = 0.8
FAR_ALPHA = 0.6  # 轨道最远侧图标的不透明度，近侧是 1.0
FAR_SCALE = 0.66  # 轨道最远侧图标的缩放
NEAR_SCALE = 0.96  # 轨道最近侧图标的缩放
BANDS = 5  # 轨道线按远近分几段来画


def _ink(color, dib):
    """dib 目标要的是 BGR 顺序的预乘 alpha；普通 Pillow 帧直接用原色。"""
    if not dib:
        return color
    red, green, blue, alpha = color
    return ((blue * alpha + 127) // 255, (green * alpha + 127) // 255,
            (red * alpha + 127) // 255, alpha)


def build_terrain(count, clearance):
    """按壁纸内容生成轨道；读不到壁纸或提取不出轮廓时返回 None。"""
    try:
        path = wallpaper_path()
        if not path:
            return None
        screen = Desktop.screen()
        rect = display_rect(path, (screen[2] - screen[0], screen[3] - screen[1]))
        return Terrain(Wallpaper(), rect, screen, count, clearance)
    except Exception as error:  # 壁纸千奇百怪，提取失败就退回星环
        print(f'壁纸轨道不可用：{error}')
        return None


_SYSTEMS = {}


def build_system(track, bounds, count, clearance):
    """返回 (轨道系统, 实际用的轨道名)；壁纸认不出风景时退回星环。

    轨道只跟屏幕大小和图标数量有关、和时间无关：算过的直接拿来用，换回同一轨道不用重排。
    """
    key = (track, tuple(bounds), count, round(clearance, 3))
    if key not in _SYSTEMS:
        _SYSTEMS[key] = _build_system(track, bounds, count, clearance)
    return _SYSTEMS[key]


def _build_system(track, bounds, count, clearance):
    if track in ('terrain', 'auto'):
        system = build_terrain(count, clearance)
        usable, reason = ((False, '读不到壁纸或提取失败') if system is None
                          else system.verdict())
        print(f'壁纸识别：{reason}')
        if usable:
            return system, 'terrain'
        track = 'kepler'
    if track == 'kepler':
        system = KeplerSystem(bounds, count, clearance)
    elif track == 'ribbon':
        system = RibbonSystem(bounds, count, clearance)
    elif track == 'trefoil':
        system = TrefoilSystem(bounds, count, clearance)
    else:
        system = WaltzSystem(bounds, count, clearance)
    return system, track


class Scene:
    """图标精灵、轨道槽位和轨道系统；progress 0 是归位，1 是完全入轨。"""

    def __init__(self, desktop, bounds, dim=DIM, track='auto', reuse=None):
        """reuse 是上一个场景：桌面项和图标位图跟轨道无关，换轨道时直接接着用。"""
        items = reuse.items if reuse is not None else desktop.items()
        if not items:
            raise RuntimeError('桌面上没有可用的图标。')
        self.items = items
        self.bounds = bounds
        self.dim = dim
        homes = [((item['icon'][0] + item['icon'][2]) / 2,
                  (item['icon'][1] + item['icon'][3]) / 2) for item in items]
        icon = max(min(item['icon'][2] - item['icon'][0],
                       item['icon'][3] - item['icon'][1]) - CELL_PAD for item in items)
        self.system, self.kind = build_system(track, bounds, len(items), need(icon, NEAR_SCALE))
        if not self.system.safe:
            print('排不出互不干扰的轨道，退回旧排法，图标会重叠')
        self.slots = self.system.assign(homes)
        self.max_scale = NEAR_SCALE
        # 壁纸轨道是静止的，轨道线画一次就够；星环随偏航摆动，得隔几帧重画。
        self.lines_static = self.kind == 'terrain'

        font = load_font(max(12, round(12 * Desktop.window_dpi(desktop.listview) / 96)))
        glows = {}
        self.artwork = dict(reuse.artwork) if reuse is not None else {}
        # 换轨道时精灵照旧接着用：归位帧和标签不用重画，只有光晕颜色跟着轨道换。
        previous = ({reuse.items[index]['id']: reuse.sprites[index]
                     for index in range(len(reuse.items))} if reuse is not None else {})
        self.sprites = []
        for item, slot in zip(items, self.slots):
            size = min(item['icon'][2] - item['icon'][0],
                       item['icon'][3] - item['icon'][1]) - CELL_PAD
            key = (item['id'], size)
            if key not in self.artwork:
                self.artwork[key] = artwork(item['id'], size)
            if slot.track not in glows:
                color = TRACK_GLOW[min(slot.track, len(TRACK_GLOW) - 1)]
                glows[slot.track] = glow_tile(color, round(size * GLOW_RATIO))
            sprite = previous.get(item['id'])
            if sprite is None:
                sprite = Sprite(item, self.artwork[key], glows[slot.track], font)
            else:
                sprite.relight(glows[slot.track])
            self.sprites.append(sprite)

    @staticmethod
    def _eased(index, progress, count):
        delay = STAGGER * index / max(1, count - 1)
        local = min(1.0, max(0.0, (progress - delay) / (1 - STAGGER)))
        return local * local * (3 - 2 * local)

    def icon(self, item):
        """桌面项的图标位图，取自场景已经缓存的那份。"""
        size = min(item['icon'][2] - item['icon'][0],
                   item['icon'][3] - item['icon'][1]) - CELL_PAD
        return self.artwork[(item['id'], size)]

    def brighten(self, amount):
        """把所有图标的入轨帧按 amount 调亮或调暗；返回是否真的变了。"""
        changed = False
        for sprite in self.sprites:
            changed |= sprite.brighten(amount)
        return changed

    def place(self, index, progress, t, morph=None):
        """返回 (帧或 None, 帧左上角屏幕坐标, 缩放, 不透明度)。

        完全入轨时帧是 None：图标层里已经存着入轨帧，不用再 memcpy 一遍。
        morph 是 (上一个场景, 进度 0 到 1)：换轨道时图标从旧轨道的位置滑到新轨道的位置，
        不用先飞回原位。
        """
        sprite = self.sprites[index]
        eased = self._eased(index, progress, len(self.sprites))
        low, high = self.system.scale_range
        slot = self.slots[index]
        ox, oy, depth = self.system.position(slot, t)
        near = (depth - low) / (high - low) if high > low else 1.0
        if morph is not None:
            other, amount = morph
            px, py, pdepth = other.system.position(other.slots[index], t)
            plow, phigh = other.system.scale_range
            pnear = (pdepth - plow) / (phigh - plow) if phigh > plow else 1.0
            ox, oy = px + (ox - px) * amount, py + (oy - py) * amount
            near = pnear + (near - pnear) * amount
        scale = 1.0 + (FAR_SCALE + (NEAR_SCALE - FAR_SCALE) * near - 1.0) * eased
        alpha = round(255 * (1.0 - (1.0 - FAR_ALPHA) * (1.0 - near) * eased)
                      * self.system.fade(slot, t))
        if eased <= 0:
            frame, center = sprite.home, sprite.home_center
        elif eased >= 1:
            frame, center = None, (ox, oy)
        else:
            frame = Image.blend(sprite.home, sprite.orbit, eased)
            hx, hy = sprite.home_center
            center = (hx + (ox - hx) * eased, hy + (oy - hy) * eased)
        return (frame,
                (round(center[0] - sprite.center[0] * scale),
                 round(center[1] - sprite.center[1] * scale)),
                scale, alpha)

    def lines(self, t):
        """只画轨道线的透明全屏帧，坐标相对 bounds 左上角；压暗由图层单独负责。"""
        left, top, right, bottom = self.bounds
        frame = Image.new('RGBA', (right - left, bottom - top), (0, 0, 0, 0))
        self.draw_lines(frame, t)
        return frame

    def draw_lines(self, frame, t, dib=False):
        """把轨道线画进 frame。

        dib=True 表示 frame 是分层窗口 DIB 的内存：字节顺序是 BGR，alpha 要预乘，
        直接按 DIB 的字节写，UpdateLayeredWindow 才认。
        """
        draw = ImageDraw.Draw(frame)
        left, top = self.bounds[0], self.bounds[1]
        low, high = self.system.scale_range
        for index in range(len(self.system.tracks)):
            color = TRACK_GLOW[min(index, len(TRACK_GLOW) - 1)]
            closed = self.kind != 'terrain' or self.system.closed(index)
            points = [((x - left, y - top), scale)
                      for (x, y), scale in self.system.outline(index, t)]
            for band in range(BANDS):
                near = (band + 0.5) / BANDS
                runs = self._band_runs(points, low, high, band, closed)
                # 先画深色宽线再画浅色细线，深色壁纸上靠亮线、亮壁纸上靠暗边，两种壁纸都看得见。
                for run in runs:
                    draw.line(run, fill=_ink((6, 10, 28, 96), dib),
                              width=round(4 + 4 * near))
                for run in runs:
                    draw.line(run, fill=_ink((*color, int(150 + 95 * near)), dib),
                              width=round(1.4 + 1.8 * near))

    def backdrop(self, progress, t):
        """压暗层和轨道线合成一帧，给不拆窗口的预览用。"""
        frame = self.lines(t)
        dim = Image.new('RGBA', frame.size, (0, 0, 0, int(255 * self.dim * progress)))
        return Image.alpha_composite(dim, frame)

    @staticmethod
    def _band_runs(points, low, high, band, closed=True):
        """把一条轨道按远近切成连续折线段，段与段之间不留断口。"""
        floor = low + (high - low) * band / BANDS
        ceiling = low + (high - low) * (band + 1) / BANDS
        inside = [floor <= scale < ceiling or (band == BANDS - 1 and scale >= ceiling)
                  for _, scale in points]
        if not any(inside):
            return []
        if all(inside):
            return [[point for point, _ in points]]
        # 闭合轨道从第一个不属于本段的点开始扫，首尾才不会裂开。
        start = inside.index(False) if closed else 0
        order = list(zip(points[start:] + points[:start],
                         inside[start:] + inside[:start]))
        runs, run = [], []
        for (point, _), flag in order:
            if flag:
                run.append(point)
            elif run:
                run.append(point)
                if len(run) > 1:
                    runs.append(run)
                run = []
        if len(run) > 1:
            runs.append(run)
        return runs
