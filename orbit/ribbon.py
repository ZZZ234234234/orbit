"""轨道 B · 无限光带：一条双叶形的光带，带面由若干股并排而成，整条带缓慢侧倾摆动。

各股是同一条双叶曲线沿法向平移出来的平行车道，股与股在屏幕上始终隔着一个图标宽，
所以图标永远不会叠在一起。带面整体一起起伏（z 方向），远近缩放照样有，但不再让某一股
从另一股头顶穿过去——那样在屏幕上必然重叠。
"""
from __future__ import annotations

import math

import numpy as np

from .curve import SAMPLES, CurveSystem, normals

WAIST = 0.26  # 双叶收腰多少
STRETCH = 1.25  # 横向拉宽，铺满屏幕
LIFT = 0.22  # 整条带一起起伏的幅度，给远近缩放用
BAND_GAP = 0.19  # 旧排法里相邻两股的间距（单位尺度）


class RibbonSystem(CurveSystem):
    tilt = 0.95
    yaw = 0.34
    roll = 0.20  # 带面绕自身长轴来回侧倾的幅度
    roll_period = 110.0
    min_layers = 3
    max_layers = 6

    def tilt_at(self, t):
        return self.tilt + self.roll * math.sin(2 * math.pi * t / self.roll_period)

    def _poses(self):
        return [(tilt, psi, 0.0)
                for tilt in (self.tilt - self.roll, self.tilt, self.tilt + self.roll)
                for psi in (-self.yaw, 0.0, self.yaw)]

    def family(self, layers, gap):
        theta = np.linspace(0.0, 2 * math.pi, SAMPLES, endpoint=False)
        radius = 1.0 + WAIST * np.cos(2 * theta)
        base = np.stack([radius * np.cos(theta) * STRETCH,
                         radius * np.sin(theta),
                         LIFT * np.sin(2 * theta)], axis=1)
        normal = normals(base)
        return [base + normal * (index - (layers - 1) / 2) * gap for index in range(layers)]

    def legacy_family(self, layers):
        """原来的 ∞ 形带面：各股绕带面拧一整圈，投影上会互相压过去。"""
        theta = np.linspace(0.0, 2 * math.pi, SAMPLES, endpoint=False)
        denominator = 1.0 + np.sin(theta) ** 2
        x = np.cos(theta) / denominator
        y = np.sin(theta) * np.cos(theta) / denominator
        strands = []
        for index in range(layers):
            offset = (index - (layers - 1) / 2) * BAND_GAP
            strands.append(np.stack([x, y + offset * np.sin(theta),
                                     offset * np.cos(theta)], axis=1))
        return strands
