"""轨道 D · 双星华尔兹：两颗「星」互相绕转，每颗星带几圈倾斜的环。

两套环的倾斜方向相反，像两个舞伴。星本身在屏幕上绕着对方转，环的朝向不跟着转，
所以环始终是斜着的一圈，不会转到侧面把图标挤成一堆。

两颗星的绕转轨道面接近屏幕面（只往前后翻 ORBIT_TURN），两颗星在屏幕上始终隔着
「最外圈环直径 + 一个图标宽」，交会时只是擦肩而过，不会叠在一起；前后翻的那一点
仍然给远近缩放留出层次。
"""
from __future__ import annotations

import math

import numpy as np

from .curve import SAMPLES, CurveSystem

SEPARATION = 1.05  # 旧排法里两颗星到公共中心的距离
RING_STEP = 0.25  # 旧排法里相邻两环的半径差
LEAN = 0.16  # 环面相对星自身的倾斜，两颗星一正一负
WALTZ_PERIOD = 64.0  # 两颗星互相绕一圈要多久
ORBIT_TURN = 0.5  # 绕转轨道面相对屏幕面再翻多少弧度


class WaltzSystem(CurveSystem):
    tilt = 0.55
    yaw = 0.0
    lean = LEAN
    period = WALTZ_PERIOD
    min_layers = 4
    max_layers = 6

    def _poses(self):
        return [(self.tilt, 0.0, self.period * step / 12) for step in range(12)]

    def _center(self, star, t):
        angle = 2 * math.pi * t / self.period + (math.pi if star else 0.0)
        lean = self.tilt + self.turn
        return (self.separation * math.cos(angle),
                self.separation * math.sin(angle) * math.sin(lean),
                self.separation * math.sin(angle) * math.cos(lean))

    def family(self, layers, gap):
        """每颗星 layers 圈环，相邻环差 gap；两星相距够远，环在屏幕上不会互相压到。"""
        phi = np.linspace(0.0, 2 * math.pi, SAMPLES, endpoint=False)
        self.separation = 2.6 * gap * layers
        self.turn = ORBIT_TURN
        self._stars = []
        strands = []
        for star in range(2):
            lean = self.lean if star == 0 else -self.lean
            for index in range(layers):
                radius = gap * (index + 1)
                self._stars.append(star)
                strands.append(np.stack([radius * np.cos(phi),
                                         radius * np.sin(phi) * math.cos(lean),
                                         radius * np.sin(phi) * math.sin(lean)], axis=1))
        return strands

    def legacy_family(self, layers):
        """原来的排法：两星相距太近，交会时环会互相穿插。"""
        phi = np.linspace(0.0, 2 * math.pi, SAMPLES, endpoint=False)
        self.separation = SEPARATION
        self.turn = 1.26
        self._stars = []
        strands = []
        for star in range(2):
            lean = self.lean if star == 0 else -self.lean
            for index in range(layers):
                radius = RING_STEP * (index + 1)
                self._stars.append(star)
                strands.append(np.stack([radius * np.cos(phi),
                                         radius * np.sin(phi) * math.cos(lean),
                                         radius * np.sin(phi) * math.sin(lean)], axis=1))
        return strands

    def offset(self, index, t):
        return self._center(self._stars[index], t)
