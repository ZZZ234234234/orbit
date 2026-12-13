"""轨道 C · 三叶环：图标沿着一条三瓣的环流动，几股并排成一条粗带。

各股是同一条三瓣曲线沿法向平移出来的平行车道，股与股在屏幕上始终隔着一个图标宽。
原来的 (2,3) 纽结会在屏幕上自交，自交处两条支路必然叠在一起，所以改用不自交的三瓣环，
靠整体起伏（z 方向）保留远近层次。
"""
from __future__ import annotations

import math

import numpy as np

from .curve import SAMPLES, CurveSystem, normals

LOBE = 0.2  # 三瓣起伏多少
STRETCH = 1.3  # 横向拉宽，铺满屏幕
LIFT = 0.22  # 整条带一起起伏的幅度

MAJOR = 1.0
MINOR = 0.34
STRAND_GAP = 0.16


class TrefoilSystem(CurveSystem):
    tilt = 0.52
    yaw = 0.38
    min_layers = 3
    max_layers = 6

    def family(self, layers, gap):
        theta = np.linspace(0.0, 2 * math.pi, SAMPLES, endpoint=False)
        radius = 1.0 + LOBE * np.cos(3 * theta)
        base = np.stack([radius * np.cos(theta) * STRETCH,
                         radius * np.sin(theta),
                         LIFT * np.sin(3 * theta)], axis=1)
        normal = normals(base)
        return [base + normal * (index - (layers - 1) / 2) * gap for index in range(layers)]

    def legacy_family(self, layers):
        """原来的 (2,3) 环面纽结：屏幕上自交，各股是一根绳。"""
        theta = np.linspace(0.0, 2 * math.pi, SAMPLES, endpoint=False)
        outer = np.cos(2 * theta)
        inner = np.sin(2 * theta)
        strands = []
        for index in range(layers):
            minor = MINOR + index * STRAND_GAP
            radius = MAJOR + minor * np.cos(3 * theta)
            strands.append(np.stack([radius * outer * 1.55,
                                     radius * inner,
                                     minor * np.sin(3 * theta)], axis=1))
        return strands
