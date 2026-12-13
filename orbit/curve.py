"""三维曲线轨道的公共部分：弧长取点、倾斜+偏航+透视投影、拟合、容量估算和图标分配。

轨道 B/C/D 都是一族闭合三维曲线，区别只在曲线形状和姿态怎么随时间变，所以取点、投影、
拟合、容量和分配都放在这里，子类只提供曲线族（``family``）和姿态（``tilt_at`` /
``yaw_at`` / ``offset``）。

坐标约定和开普勒星环一致：局部 x 向右、y 向上、z 朝向镜头；先绕水平轴倾斜，再绕竖直轴
偏航，最后透视投影，缩放越大越靠近镜头。

轨道排布要保证图标永远不会重叠：不同轨道在屏幕上至少隔一个图标宽，同一条轨道上弧长
相隔超过一个图标间距的两点也至少隔这么远。构造时按间距从小到大试，排不出合格的轨道就
退回原来的排法（那时图标会重叠）。
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

import numpy as np

from .clearance import ARC_SAMPLES, apart, capacity, gap_table, share

SAMPLES = 180  # 曲线族每条曲线取多少个点
SPACING = 70.0  # 旧排法里相邻图标至少隔多远
MIN_SPACING = 56.0


@dataclass
class Slot:
    track: int
    arc: float


class Curve:
    """一条闭合三维曲线，按弧长取点。"""

    def __init__(self, points):
        points = np.asarray(points, dtype=np.float64)
        self.points = np.vstack([points, points[:1]])
        segment = np.hypot(*(self.points[1:] - self.points[:-1]).T)
        self._arcs = np.concatenate([[0.0], np.cumsum(segment)])
        self.table = self._arcs.tolist()
        self.length = self.table[-1]
        self._samples = None

    def at(self, arc):
        arc %= self.length
        index = bisect.bisect_right(self.table, arc) - 1
        index = min(max(index, 0), len(self.points) - 2)
        span = self.table[index + 1] - self.table[index]
        ratio = (arc - self.table[index]) / span if span else 0.0
        a, b = self.points[index], self.points[index + 1]
        return (a[0] + (b[0] - a[0]) * ratio,
                a[1] + (b[1] - a[1]) * ratio,
                a[2] + (b[2] - a[2]) * ratio)

    def resample(self, count):
        """按弧长均匀采样的点（首尾不重复）；量间距时反复要同一批，算一次存着。"""
        if self._samples is None:
            arcs = np.linspace(0.0, self.length, count, endpoint=False)
            index = np.clip(np.searchsorted(self._arcs, arcs, side='right') - 1,
                            0, len(self.points) - 2)
            span = self._arcs[index + 1] - self._arcs[index]
            ratio = np.where(span > 0, (arcs - self._arcs[index]) / np.maximum(span, 1e-9), 0.0)
            self._samples = (self.points[index]
                             + (self.points[index + 1] - self.points[index]) * ratio[:, None])
        return self._samples


def normals(points):
    """平面曲线（z 只用来起伏）沿弧长的单位法向，闭合曲线首尾相接。"""
    tangent = np.roll(points, -1, axis=0) - np.roll(points, 1, axis=0)
    length = np.hypot(tangent[:, 0], tangent[:, 1])
    length[length == 0.0] = 1.0
    return np.stack([-tangent[:, 1] / length, tangent[:, 0] / length,
                     np.zeros(len(points))], axis=1)


class CurveSystem:
    """一族闭合三维曲线轨道。子类给出单位尺度的曲线族，基类负责缩放到屏幕、分图标。"""

    tilt = 0.58
    yaw = 0.42
    yaw_period = 160.0
    distance = 3200.0
    margin = 64.0
    min_layers = 1
    max_layers = 8
    gaps = (0.2, 0.26, 0.33, 0.42, 0.52, 0.64, 0.8, 1.0)  # 候选轨道间距，从小到大

    def __init__(self, bounds, count, clearance, speed=64.0):
        left, top, right, bottom = bounds
        self.cx = (left + right) / 2
        self.cy = (top + bottom) / 2
        self.half_w = (right - left) / 2 - self.margin
        self.half_h = (bottom - top) / 2 - self.margin
        self.speed = speed
        self.safe = self._arrange(count, clearance)
        if not self.safe:
            self._arrange_legacy(count)
        self.scale_range = self._scale_range()

    # 子类可覆盖的部分

    def family(self, layers, gap):
        """返回 ``layers`` 条单位尺度的曲线，每条是 (N,3) 数组；gap 是轨道间距。"""
        raise NotImplementedError

    def legacy_family(self, layers):
        """排不出互不干扰的轨道时用的旧曲线族。"""
        return self.family(layers, self.gaps[0])

    def tilt_at(self, t):
        return self.tilt

    def yaw_at(self, t):
        return self.yaw * math.sin(2 * math.pi * t / self.yaw_period)

    def offset(self, index, t):
        """第 index 条轨道整体平移多少（单位尺度），默认不动。"""
        return 0.0, 0.0, 0.0

    def _poses(self):
        """拟合和估算容量时采样的姿态：(倾斜, 偏航, 时刻)。"""
        return [(self.tilt, psi, 0.0)
                for psi in (-self.yaw, -self.yaw / 2, 0.0, self.yaw / 2, self.yaw)]

    # 排布

    def _build(self, layers, gap, legacy=False):
        """按这组参数生成轨道；子类在 family 里设的内部状态（间距、归属）也一并就位。"""
        unit = self.legacy_family(layers) if legacy else self.family(layers, gap)
        scale = self._fit(unit)
        return [Curve(points * scale) for points in unit]

    def _arrange(self, count, clearance):
        """找一组轨道：彼此隔够远、每条都放得下互不重叠的图标。"""
        for layers in range(self.min_layers, self.max_layers + 1):
            for gap in self.gaps:
                tracks = self._build(layers, gap)
                if not self._apart(tracks, clearance):
                    continue
                capacities = [self._room(index, track, clearance)
                              for index, track in enumerate(tracks)]
                if sum(capacities) >= count:
                    self._adopt(tracks, capacities, count)
                    return True
        return False

    def _arrange_legacy(self, count):
        """旧排法：只按轨道在屏幕上的总长度分图标，不保证不重叠。"""
        spacing = SPACING
        for layers in range(self.min_layers, self.max_layers + 1):
            tracks = self._build(layers, None, legacy=True)
            while True:
                capacities = [self._legacy_room(index, track, spacing)
                              for index, track in enumerate(tracks)]
                if sum(capacities) >= count or spacing <= MIN_SPACING:
                    break
                spacing *= 0.96
            if sum(capacities) >= count:
                break
        else:
            raise ValueError(f'放不下 {count} 个图标')
        self._adopt(tracks, capacities, count)

    def _adopt(self, tracks, capacities, count):
        self.tracks = tracks
        self.counts = share(capacities, count)

    def _screen(self, index, track, pose):
        """这条轨道在某个姿态下按弧长均匀采样的屏幕点。"""
        tilt, yaw, t = pose
        screen, _ = self._project(self._shifted(index, track.resample(ARC_SAMPLES), t), tilt, yaw)
        return screen

    def _apart(self, tracks, clearance):
        for pose in self._poses():
            screens = [self._screen(index, track, pose) for index, track in enumerate(tracks)]
            for i in range(len(screens)):
                for j in range(i + 1, len(screens)):
                    if apart(screens[i], screens[j]) < clearance:
                        return False
        return True

    def _room(self, index, track, clearance):
        """这条轨道在所有姿态下都能放下几个互不重叠的图标。"""
        best = None
        for pose in self._poses():
            found = capacity(gap_table(self._screen(index, track, pose), True), True, clearance)
            best = found if best is None else min(best, found)
            if best < 2:  # 只放得下一个，再问别的姿态也救不回来
                break
        return best

    def _legacy_room(self, index, track, spacing):
        """旧容量：轨道在屏幕上最短的时候能放几个图标。"""
        best = float('inf')
        for tilt, yaw, t in self._poses():
            screen, _ = self._project(self._shifted(index, track.points, t), tilt, yaw)
            best = min(best, float(np.hypot(*(screen[1:] - screen[:-1]).T).sum()))
        return max(1, int(best / spacing))

    # 投影

    def _project(self, points, tilt, yaw):
        cos_t, sin_t = math.cos(tilt), math.sin(tilt)
        depth = points[:, 1] * cos_t - points[:, 2] * sin_t
        up = points[:, 1] * sin_t + points[:, 2] * cos_t
        cos_p, sin_p = math.cos(yaw), math.sin(yaw)
        x = points[:, 0] * cos_p + depth * sin_p
        depth = depth * cos_p - points[:, 0] * sin_p
        scale = self.distance / (self.distance + depth)
        return np.stack([self.cx + x * scale, self.cy - up * scale], axis=1), scale

    def _project_point(self, x, y, z, tilt, yaw):
        cos_t, sin_t = math.cos(tilt), math.sin(tilt)
        depth = y * cos_t - z * sin_t
        up = y * sin_t + z * cos_t
        cos_p, sin_p = math.cos(yaw), math.sin(yaw)
        x, depth = x * cos_p + depth * sin_p, depth * cos_p - x * sin_p
        scale = self.distance / (self.distance + depth)
        return self.cx + x * scale, self.cy - up * scale, scale

    def _shifted(self, index, points, t):
        dx, dy, dz = self.offset(index, t)
        if not (dx or dy or dz):
            return points
        return points + np.array([dx, dy, dz]) * self.unit_scale

    # 拟合与容量

    def _fit(self, unit):
        """找能把整族曲线完整放进可用区域的最大缩放。

        整族曲线在每个姿态下叠成一摞一次投影完，二分 24 步只投影 24×姿态数 次。
        """
        poses = self._poses()
        stacked = [np.stack([points + np.array(self.offset(index, t))
                             for index, points in enumerate(unit)]) for _, _, t in poses]
        low, high = 0.0, 8000.0
        for _ in range(24):
            mid = (low + high) / 2
            if all(self._fits(stack * mid, tilt, yaw)
                   for (tilt, yaw, _), stack in zip(poses, stacked)):
                low = mid
            else:
                high = mid
        if low < 1.0:
            raise ValueError('可用区域太小，放不下任何轨道')
        self.unit_scale = low
        return low

    def _fits(self, stack, tilt, yaw):
        screen, _ = self._project(stack.reshape(-1, 3), tilt, yaw)
        return (np.abs(screen[:, 0] - self.cx).max() <= self.half_w
                and np.abs(screen[:, 1] - self.cy).max() <= self.half_h)

    def _scale_range(self):
        low, high = float('inf'), float('-inf')
        for index, track in enumerate(self.tracks):
            for tilt, yaw, t in self._poses():
                _, scale = self._project(self._shifted(index, track.points, t), tilt, yaw)
                low, high = min(low, float(scale.min())), max(high, float(scale.max()))
        return low, high

    # 轨道系统接口

    def position(self, slot, t):
        """返回 (屏幕坐标, 透视缩放)。缩放越大越靠近镜头。"""
        x, y, z = self.tracks[slot.track].at(slot.arc + self.speed * t)
        dx, dy, dz = self.offset(slot.track, t)
        return self._project_point(x + dx * self.unit_scale, y + dy * self.unit_scale,
                                   z + dz * self.unit_scale, self.tilt_at(t), self.yaw_at(t))

    def outline(self, index, t):
        """返回 ((屏幕坐标), 缩放) 列表，缩放用来画粗细明暗不同的轨道线。"""
        screen, scale = self._project(
            self._shifted(index, self.tracks[index].points, t), self.tilt_at(t), self.yaw_at(t))
        return [((float(x), float(y)), float(s)) for (x, y), s in zip(screen, scale)]

    def closed(self, index):
        return True

    def fade(self, slot, t):
        """闭合曲线上没有端点，不需要淡出。"""
        return 1.0

    def assign(self, homes):
        """按归位位置就近分配：每条轨道拿离它最近的图标，轨道内各自挑最近的空位。"""
        tilt, yaw = self.tilt_at(0.0), self.yaw_at(0.0)
        remaining = list(range(len(homes)))
        slots = [None] * len(homes)
        for index, track in enumerate(self.tracks):
            if not remaining:
                break
            dx, dy, dz = self.offset(index, 0.0)
            step = track.length / self.counts[index]
            candidates = []
            for order in range(self.counts[index]):
                x, y, z = track.at(step * order)
                candidates.append(self._project_point(
                    x + dx * self.unit_scale, y + dy * self.unit_scale,
                    z + dz * self.unit_scale, tilt, yaw))
            center = (sum(c[0] for c in candidates) / len(candidates),
                      sum(c[1] for c in candidates) / len(candidates))
            remaining.sort(key=lambda i: math.hypot(homes[i][0] - center[0],
                                                    homes[i][1] - center[1]))
            members, remaining = remaining[:self.counts[index]], remaining[self.counts[index]:]
            free = list(range(len(candidates)))
            for i in members:
                pick = min(free, key=lambda k: math.hypot(
                    candidates[k][0] - homes[i][0], candidates[k][1] - homes[i][1]))
                free.remove(pick)
                slots[i] = Slot(index, step * pick)
        for i in remaining:
            slots[i] = Slot(0, 0.0)
        return slots
