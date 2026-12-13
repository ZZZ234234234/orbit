"""从壁纸的深度图里提取轨道：认画面里最近的那块形状，沿它的轮廓和内外几圈走。

旧做法拿深度阈值切出天空和云朵再连成线，形状一碎就是一条锯齿折线。现在先把深度抹平
（高斯 σ=10），用 Otsu 取最亮的那块「近处」，再取它的等距轮廓：轮廓本身一圈，往里往外各
两圈，圈与圈之间隔得下一个图标。每一圈都要过门槛（够长、够平滑、装得下图标），整组还要
互不贴靠、装得下全部图标；不过就退回星环——宁可给一圈干净的星环，也不给一条锯齿线。

所有坐标都是屏幕像素。
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

import numpy as np
from contourpy import LineType, contour_generator
from scipy import ndimage

from .clearance import ARC_SAMPLES, apart, need, room, share

SPEED = 58.0           # 图标沿轨道每秒走多少屏幕像素
SIGMA = 10.0           # 深度抹平的力度（分析像素）
LAYERS = 2             # 轮廓往里往外各取几圈
GAP = 140.0            # 圈与圈之间至少隔多少屏幕像素
MARGIN = 40.0          # 轨道离屏幕边缘至少这么远
SOFTEN = 9.0           # 取等距线前再把蒙版抹平一遍，形状的尖角和凹口才圆得过来
QUANTILES = 1024       # 深度分位查找表的档数
OUTLINE_POINTS = 240   # 画轨道线时每条取多少点
EDGE_FADE = 90.0       # 开放轨道两端用多少像素淡出

# 门槛：形状要占画面这么多、轮廓要拐够弯，每条轨道要够长够平滑装得下图标。
MIN_AREA, MAX_AREA = 0.06, 0.94
MIN_BENDS = 360.0      # 轮廓累计转角：一条平带不当轨道
MIN_LENGTH = 600.0
MAX_TURN = 26.0        # 相邻两点夹角的 95 分位：比这更尖的就是毛刺
MIN_RATIO = 0.5        # 容量至少是同长度直线的一半
MIN_ROOM = 4
MAX_TRACKS = 8


@dataclass
class Slot:
    track: int
    arc: float


class Track:
    """一条轨道，按弧长取点。"""

    def __init__(self, points, closed):
        points = np.asarray(points, dtype=np.float64)
        if closed:
            points = np.vstack([points, points[:1]])
        self.closed = closed
        self.points = points
        segment = np.hypot(*(points[1:] - points[:-1]).T)
        self.table = np.concatenate([[0.0], np.cumsum(segment)]).tolist()
        self.length = self.table[-1]

    def point(self, arc):
        if self.closed:
            arc %= self.length
        else:
            arc = min(max(arc, 0.0), self.length)
        index = bisect.bisect_right(self.table, arc) - 1
        index = min(max(index, 0), len(self.points) - 2)
        span = self.table[index + 1] - self.table[index]
        ratio = (arc - self.table[index]) / span if span else 0.0
        (x0, y0), (x1, y1) = self.points[index], self.points[index + 1]
        return x0 + (x1 - x0) * ratio, y0 + (y1 - y0) * ratio

    def outline(self):
        return [tuple(point) for point in self.points]


def _otsu(field):
    """把字段分成亮暗两半的阈值：让两半的类间方差最大的那个值。"""
    histogram, edges = np.histogram(field, bins=256)
    centers = (edges[:-1] + edges[1:]) / 2
    low = np.cumsum(histogram).astype(np.float64)
    high = low[-1] - low
    total = np.cumsum(histogram * centers)
    mean_low = total / np.maximum(low, 1)
    mean_high = (total[-1] - total) / np.maximum(high, 1)
    spread = low[:-1] * high[:-1] * (mean_low[:-1] - mean_high[:-1]) ** 2
    return float(centers[int(np.argmax(spread))])


def _disk(radius):
    radius = max(1, int(round(radius)))
    y, x = np.ogrid[-radius:radius + 1, -radius:radius + 1]
    return x * x + y * y <= radius * radius


def _resample(points, closed, count):
    """按弧长均匀采样的点和轨道总长。"""
    points = np.asarray(points, dtype=np.float64)
    if closed:
        points = np.vstack([points, points[:1]])
    segment = np.hypot(*(points[1:] - points[:-1]).T)
    table = np.concatenate([[0.0], np.cumsum(segment)])
    total = float(table[-1])
    arcs = np.linspace(0.0, total, count, endpoint=not closed)
    index = np.clip(np.searchsorted(table, arcs, side='right') - 1, 0, len(points) - 2)
    span = segment[index]
    ratio = np.where(span > 0, (arcs - table[index]) / np.maximum(span, 1e-9), 0.0)
    return points[index] + (points[index + 1] - points[index]) * ratio[:, None], total


def _turns(sampled, closed):
    """相邻两段之间转了多少度。"""
    vector = np.diff(np.vstack([sampled, sampled[:1]]) if closed else sampled, axis=0)
    angle = np.degrees(np.arctan2(vector[:, 1], vector[:, 0]))
    turn = np.abs(np.diff(np.concatenate([angle, angle[:1]]) if closed else angle))
    return np.minimum(turn, 360.0 - turn)


class Terrain:
    """按壁纸内容生成轨道并把图标分配上去。"""

    def __init__(self, wallpaper, rect, screen, count, clearance=None):
        self.wallpaper = wallpaper
        self.rect = rect
        self.screen = screen
        self.speed = SPEED
        self.scale_range = (0.0, 1.0)  # 深度分位本身就是 0~1
        # 分位查找表：np.searchsorted 在几十万像素上要 1ms，每帧几千次调用撑不住。
        histogram, _ = np.histogram(wallpaper.depth, bins=QUANTILES, range=(0.0, 1.0))
        self._quantiles = np.cumsum(histogram) / wallpaper.depth.size
        clearance = clearance or need(72, 0.96)

        area, candidates = self._shapes(clearance)
        kept, capacities = self._select(candidates, clearance)
        bends = sum(item['bends'] for item in candidates if item['layer'] == '轮廓')
        reasons = []
        if not MIN_AREA <= area <= MAX_AREA:
            reasons.append(f'近处形状占 {area:.0%}，不像个形状')
        if bends < MIN_BENDS:
            reasons.append(f'形状轮廓几乎是直的（累计转角 {bends:.0f}°）')
        if sum(capacities) < count:
            reasons.append(f'轨道只放得下 {sum(capacities)} 个图标')
        self._facts = {
            'area': area,
            'bends': bends,
            'candidates': len(candidates),
            'passed': len(kept),
            'capacities': capacities,
        }
        self._usable = not reasons
        self._reason = ('；'.join(reasons) if reasons else
                        f'认出 {len(kept)} 条轮廓，容量 {capacities}')
        self.tracks = [Track(item['points'], item['closed']) for item in kept] if self._usable else []
        self.counts = share(capacities, count) if self._usable else []
        self.safe = self._usable  # 留下的轨道两两隔得开，图标怎么跑都不会撞上

    def _shapes(self, clearance):
        """近处那块形状的轮廓，加上往里往外的等距圈；返回 (形状占比, 候选轨道)。"""
        depth = self.wallpaper.depth
        rows, columns = depth.shape
        unit_x, unit_y = self.rect[2] / columns, self.rect[3] / rows
        field = ndimage.gaussian_filter(depth, SIGMA)
        mask = field > _otsu(field)
        gap = max(GAP, 1.3 * clearance)
        pad = int(np.ceil(LAYERS * gap / min(unit_x, unit_y))) + 12
        # 往外扩的圈要走到屏幕外头才画得出来：蒙版按边缘值铺开，等距线才不会在边上被截断。
        padded = np.pad(mask, pad, mode='edge')
        structure = _disk(3)
        padded = ndimage.binary_closing(ndimage.binary_opening(padded, structure=structure),
                                        structure=structure)
        labels, count = ndimage.label(padded)
        if count:
            sizes = ndimage.sum(padded, labels, range(1, count + 1))
            keep = [index + 1 for index, size in enumerate(sizes) if size >= MIN_AREA * mask.size]
            padded = np.isin(labels, keep)
        area = float(padded[pad:pad + rows, pad:pad + columns].mean())
        # 带符号的距离场：形状里为正、外面为负，单位是屏幕像素。轮廓和内外几圈都是它的等值线，
        # 先整个抹平一遍，形状的尖角和凹口才圆得过来，也省得每圈各抹一次。
        signed = ndimage.distance_transform_edt(padded, sampling=(unit_y, unit_x))
        signed -= ndimage.distance_transform_edt(~padded, sampling=(unit_y, unit_x))
        signed = ndimage.gaussian_filter(signed.astype(np.float32), SOFTEN)
        generator = contour_generator(z=signed, name='serial', line_type=LineType.Separate)
        candidates = self._contours(generator, 0.0, pad, unit_x, unit_y, '轮廓')
        for layer in range(1, LAYERS + 1):
            candidates += self._contours(generator, layer * gap, pad, unit_x, unit_y, f'内{layer}')
            candidates += self._contours(generator, -layer * gap, pad, unit_x, unit_y, f'外{layer}')
        return area, candidates

    def _contours(self, generator, level, pad, unit_x, unit_y, layer):
        """距离场的一条等值线，裁到屏幕里再按弧长采样。"""
        found = []
        for line in generator.lines(level):
            line = np.asarray(line, dtype=np.float64) - pad
            if len(line) < 8:
                continue
            points = np.column_stack([self.rect[0] + line[:, 0] * unit_x,
                                      self.rect[1] + line[:, 1] * unit_y])
            for run, closed in self._clip(points):
                sampled, length = _resample(run, closed, ARC_SAMPLES)
                turn = _turns(sampled, closed)
                found.append({'closed': closed, 'points': run, 'sampled': sampled,
                              'length': length, 'turn': float(np.percentile(turn, 95)),
                              'bends': float(turn.sum()), 'layer': layer})
        return found

    def _clip(self, points):
        """把一条等值线裁进屏幕（留出边距）：整条都在里面就原样返回，否则拆成几段开放的。"""
        left, top, right, bottom = self.screen
        inside = ((points[:, 0] >= left + MARGIN) & (points[:, 0] <= right - MARGIN)
                  & (points[:, 1] >= top + MARGIN) & (points[:, 1] <= bottom - MARGIN))
        if inside.all():
            closed = bool(np.allclose(points[0], points[-1]))
            return [(points[:-1] if closed else points, closed)]
        runs, run = [], []
        for point, flag in zip(points, inside):
            if flag:
                run.append(point)
            elif run:
                runs.append(np.array(run))
                run = []
        if run:
            runs.append(np.array(run))
        return [(run, False) for run in runs if len(run) >= 8]

    @staticmethod
    def _select(candidates, clearance):
        """过门槛的轨道按长度从长到短留，互相贴靠的后来者不要。"""
        passed = []
        for item in candidates:
            if item['length'] < MIN_LENGTH or item['turn'] > MAX_TURN:
                continue
            item['room'] = room(item['sampled'], item['closed'], clearance)
            if item['room'] < MIN_ROOM or item['room'] < MIN_RATIO * item['length'] / clearance:
                continue
            passed.append(item)
        passed.sort(key=lambda item: -item['length'])
        kept, samples = [], []
        for item in passed:
            if any(apart(item['sampled'], other) < clearance for other in samples):
                continue
            kept.append(item)
            samples.append(item['sampled'])
            if len(kept) >= MAX_TRACKS:
                break
        return kept, [item['room'] for item in kept]

    def facts(self):
        """识别到的东西，给报告图和自动选轨道用。"""
        return dict(self._facts, tracks=len(self.tracks),
                    length=sum(track.length for track in self.tracks))

    def verdict(self):
        """(这壁纸能不能当轨道用, 原因)。"""
        return self._usable, self._reason

    def quantile(self, depth):
        """深度在全图里的分位；比直接用深度稳，不受壁纸整体明暗影响。"""
        return float(self._quantiles[min(QUANTILES - 1, max(0, int(depth * QUANTILES)))])

    def depth_at(self, x, y):
        left, top, width, height = self.rect
        return self.wallpaper.depth_at((x - left) / width, (y - top) / height)

    def position(self, slot, t):
        track = self.tracks[slot.track]
        arc = slot.arc + self.speed * t
        if not track.closed:
            arc %= track.length  # 开放轨道从一头流出去、再从另一头流进来
        x, y = track.point(arc)
        return x, y, self.quantile(self.depth_at(x, y))

    def fade(self, slot, t):
        """开放轨道两端淡出，图标换头时不会凭空跳一下。"""
        track = self.tracks[slot.track]
        if track.closed:
            return 1.0
        arc = (slot.arc + self.speed * t) % track.length
        return min(1.0, min(arc, track.length - arc) / EDGE_FADE)

    def outline(self, index, t):
        """返回 ((屏幕坐标), 深度分位) 列表，分位用来画粗细明暗不同的轨道线。"""
        track = self.tracks[index]
        points = track.points[:-1] if track.closed else track.points
        points = points[::max(1, len(points) // OUTLINE_POINTS)]
        if track.closed:
            points = np.vstack([points, points[:1]])
        return [((x, y), self.quantile(self.depth_at(x, y))) for x, y in points]

    def closed(self, index):
        return self.tracks[index].closed

    def assign(self, homes):
        """把图标分配到轨道上：每条轨道拿离它最近的几个图标，同一轨道内按方位排。"""
        centers = [track.points.mean(axis=0) for track in self.tracks]
        remaining = list(range(len(homes)))
        slots = [None] * len(homes)
        for index, track in enumerate(self.tracks):
            if not remaining:
                break
            cx, cy = centers[index]
            remaining.sort(key=lambda i: math.hypot(homes[i][0] - cx, homes[i][1] - cy))
            members, remaining = remaining[:self.counts[index]], remaining[self.counts[index]:]
            if not members:
                continue
            if track.closed:
                members.sort(key=lambda i: math.atan2(homes[i][1] - cy, homes[i][0] - cx))
                step = track.length / len(members)
                arcs = [step * k for k in range(len(members))]
            else:
                members.sort(key=lambda i: homes[i][0])
                step = track.length / len(members)
                arcs = [step * (k + 0.5) for k in range(len(members))]
            for i, arc in zip(members, arcs):
                slots[i] = Slot(index, arc)
        for i in remaining:
            slots[i] = Slot(0, 0.0)
        return slots
