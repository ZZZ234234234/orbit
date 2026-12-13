"""轨道 A · 开普勒星环：同心圆轨道面斜着悬在屏幕里，近大远小，整个面绕竖直轴缓慢摆动。

轨道面先绕屏幕水平轴倾斜 tilt，再绕竖直轴转 yaw，最后做透视投影。yaw 随时间摆动而不是
整圈转，宽轨道才不会转出屏幕；透视让近侧图标更大更亮、远侧更小更暗，立体感就来自这里。

环半径不是等比缩小，而是按「屏幕上相邻两环至少隔 gap 像素」反推：透视会把远侧压扁，
等比缩小在远侧会挤成一团。放不下时自动放宽 gap 和 spacing。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .clearance import ARC_SAMPLES, capacity, gap_table, share

SAMPLES = 96


@dataclass
class Slot:
    track: int
    arc: float


class Ring:
    """一个圆轨道。"""

    def __init__(self, radius, speed):
        self.radius = radius
        self.speed = speed
        self.length = 2 * math.pi * radius

    def angle(self, arc):
        return 2 * math.pi * (arc % self.length) / self.length


class KeplerSystem:
    """按图标数量和屏幕间距生成若干个倾斜的同心圆轨道，并把图标分配上去。"""

    def __init__(self, bounds, count, clearance=0.0, spacing=70.0, gap=60.0, tilt=0.58,
                 yaw=0.42, yaw_period=160.0, distance=3200.0, base_speed=64.0,
                 speed_exponent=1.0, margin=64.0, icon_margin=44.0, min_radius=110.0):
        left, top, right, bottom = bounds
        self.cx = (left + right) / 2
        self.cy = (top + bottom) / 2
        self.tilt = tilt
        self.yaw = yaw
        self.yaw_period = yaw_period
        self.distance = distance
        self.half_w = (right - left) / 2 - margin
        self.half_h = (bottom - top) / 2 - margin

        radii = capacities = None
        self.safe = False
        if clearance:
            # 环之间至少隔一个图标宽；放不下就把边距收紧一点再试。
            for shrink in (0.0, 20.0, 40.0, 60.0):
                inner = max(8.0, icon_margin - shrink)
                outer = self._fit((right - left) / 2 - inner,
                                  (bottom - top) / 2 - inner, min_radius)
                if outer is None:
                    continue
                found = self._radii(outer, clearance, min_radius)
                # 后面只用到「够放 count 个」的那几圈，够数就停，剩下的环不用量。
                rooms = []
                for radius in found:
                    rooms.append(self._room(radius, clearance))
                    if sum(rooms) >= count:
                        break
                if sum(rooms) >= count:
                    radii, capacities = found[:len(rooms)], rooms
                    self.safe = True
                    break
        if radii is None:
            outer = self._fit((right - left) / 2 - icon_margin,
                              (bottom - top) / 2 - icon_margin, min_radius)
            if outer is None:
                raise ValueError('可用区域太小，放不下任何轨道')
            for _ in range(16):
                radii = self._radii(outer, gap, min_radius)
                capacities = [
                    max(1, int(2 * math.pi * r * self._tangent(r) / spacing)) for r in radii
                ]
                if sum(capacities) >= count:
                    break
                gap *= 0.94
                spacing *= 0.97
            else:
                raise ValueError(f'放不下 {count} 个图标，请减小 tilt 或 yaw')

        used, ring_count = 0, 0
        while ring_count < len(capacities) and used < count:
            used += capacities[ring_count]
            ring_count += 1
        radii, capacities = radii[:ring_count], capacities[:ring_count]

        self.tracks = [Ring(r, base_speed * (r / radii[0]) ** -speed_exponent) for r in radii]
        self.counts = share(capacities, count)
        self.scale_range = self._scale_range()

    def _room(self, radius, clearance):
        """这个环在所有偏航角下都能放下几个互不重叠的图标。"""
        thetas = 2 * math.pi * np.arange(ARC_SAMPLES) / ARC_SAMPLES
        best = None
        for psi in self._yaw_samples():
            x, y, _ = self._ring(radius, thetas, psi)
            found = capacity(gap_table(np.column_stack([x, y]), True), True, clearance)
            best = found if best is None else min(best, found)
            if best < 2:  # 只放得下一个，再问别的偏航角也救不回来
                break
        return best

    def _yaw_samples(self):
        return (-self.yaw, -self.yaw / 2, 0.0, self.yaw / 2, self.yaw)

    def _project(self, radius, theta, psi):
        """圆上一点在屏幕上的偏移和透视缩放；depth 为正表示远侧。

        每帧每个图标都要调一次，单点走纯 math；整圈一起算用 _ring。
        """
        cos_t, sin_t = math.cos(theta), math.sin(theta)
        x = radius * cos_t
        depth = radius * sin_t * math.cos(self.tilt)
        y = radius * sin_t * math.sin(self.tilt)
        cos_p, sin_p = math.cos(psi), math.sin(psi)
        x, depth = x * cos_p + depth * sin_p, depth * cos_p - x * sin_p
        scale = self.distance / (self.distance + depth)
        return x * scale, -y * scale, scale

    def _ring(self, radius, thetas, psi):
        """圆上一整圈点在偏航 psi 下的屏幕偏移和透视缩放；depth 为正表示远侧。"""
        cos_t, sin_t = np.cos(thetas), np.sin(thetas)
        x = radius * cos_t
        depth = radius * sin_t * math.cos(self.tilt)
        y = radius * sin_t * math.sin(self.tilt)
        cos_p, sin_p = math.cos(psi), math.sin(psi)
        x, depth = x * cos_p + depth * sin_p, depth * cos_p - x * sin_p
        scale = self.distance / (self.distance + depth)
        return x * scale, -y * scale, scale

    def _fit(self, limit_w, limit_h, min_radius):
        """找能完整放进可用区域的最大外环半径。"""
        thetas = 2 * math.pi * np.arange(SAMPLES) / SAMPLES
        radius = float(limit_w)
        while radius > min_radius:
            reach_w = reach_h = 0.0
            for psi in self._yaw_samples():
                x, y, _ = self._ring(radius, thetas, psi)
                reach_w, reach_h = max(reach_w, float(np.abs(x).max())), max(reach_h,
                                                                              float(np.abs(y).max()))
            if reach_w <= limit_w and reach_h <= limit_h:
                return radius
            radius *= 0.98
        return None

    def _radii(self, outer, gap, min_radius):
        radii = [outer]
        while True:
            inner = self._inner(radii[-1], gap, min_radius)
            if inner is None:
                return radii
            radii.append(inner)

    def _inner(self, outer, gap, min_radius):
        """二分找内一环的半径，使两环在屏幕上任何位置都至少隔 gap 像素。"""
        if self._radial(outer, min_radius) < gap:
            return None
        low, high = min_radius, outer - 1.0
        for _ in range(20):
            mid = (low + high) / 2
            if self._radial(outer, mid) >= gap:
                low = mid
            else:
                high = mid
        return low

    def _radial(self, outer, inner):
        """两环之间在屏幕上的最小间距。"""
        thetas = 2 * math.pi * np.arange(SAMPLES) / SAMPLES
        best = float('inf')
        for psi in self._yaw_samples():
            x0, y0, _ = self._ring(outer, thetas, psi)
            x1, y1, _ = self._ring(inner, thetas, psi)
            best = min(best, float(np.hypot(x1 - x0, y1 - y0).min()))
        return best

    def _tangent(self, radius):
        """同环单位弧长在屏幕上投影的最小长度，用来保证最挤的地方图标也不重叠。"""
        delta = 1e-3
        thetas = 2 * math.pi * np.arange(SAMPLES) / SAMPLES
        best = float('inf')
        for psi in self._yaw_samples():
            x0, y0, _ = self._ring(radius, thetas, psi)
            x1, y1, _ = self._ring(radius, thetas + delta, psi)
            best = min(best, float((np.hypot(x1 - x0, y1 - y0) / delta).min()))
        return best / radius

    def _scale_range(self):
        thetas = 2 * math.pi * np.arange(SAMPLES) / SAMPLES
        low, high = float('inf'), float('-inf')
        for track in self.tracks:
            for psi in self._yaw_samples():
                _, _, scale = self._ring(track.radius, thetas, psi)
                low, high = min(low, float(scale.min())), max(high, float(scale.max()))
        return low, high

    def yaw_at(self, t):
        """整个轨道面绕竖直轴的转角。"""
        return self.yaw * math.sin(2 * math.pi * t / self.yaw_period)

    def outline(self, index, t, steps=144):
        """返回 ((屏幕坐标), 缩放) 列表，缩放用来画粗细明暗不同的轨道线。"""
        track = self.tracks[index]
        thetas = 2 * math.pi * np.arange(steps + 1) / steps
        x, y, scale = self._ring(track.radius, thetas, self.yaw_at(t))
        return [((self.cx + float(a), self.cy + float(b)), float(s))
                for a, b, s in zip(x, y, scale)]

    def position(self, slot, t):
        """返回 (屏幕坐标, 透视缩放)。缩放越大越靠近镜头。"""
        track = self.tracks[slot.track]
        x, y, scale = self._project(
            track.radius, track.angle(slot.arc + track.speed * t), self.yaw_at(t))
        return self.cx + x, self.cy + y, scale

    def fade(self, slot, t):
        """闭合环上没有端点，不需要淡出。"""
        return 1.0

    def assign(self, homes):
        """把图标分配到环上的槽位，尽量让归位与入轨的路径不交叉。

        ``homes`` 是每个图标归位时的中心点；外圈给离中心远的图标，
        同一环内按方位角顺序配对。
        """
        order = sorted(
            range(len(homes)),
            key=lambda index: math.hypot(homes[index][0] - self.cx, homes[index][1] - self.cy),
            reverse=True,
        )
        slots = [None] * len(homes)
        cursor = 0
        for track_index, track_count in enumerate(self.counts):
            track = self.tracks[track_index]
            members = order[cursor:cursor + track_count]
            cursor += track_count
            members.sort(key=lambda index: self._angle(homes[index]))
            arcs = sorted((track.length * step / track_count for step in range(track_count)),
                          key=track.angle)
            for index, arc in zip(members, arcs):
                slots[index] = Slot(track_index, arc)
        return slots

    def _angle(self, point):
        return math.atan2((point[1] - self.cy) / self.half_h, (point[0] - self.cx) / self.half_w)
