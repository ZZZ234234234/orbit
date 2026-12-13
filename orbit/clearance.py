"""轨道在屏幕上要隔多远图标才不会重叠，以及怎么量。

图标沿轨道等距排开，所以会不会重叠只看两件事：不同轨道在屏幕上隔多远，
同一条轨道上弧长相隔超过一个图标间距的两点在屏幕上隔多远。两者都只跟屏幕距离有关，
和速度、相位无关——轨道本身排开了，图标怎么跑都不会撞上。
"""
from __future__ import annotations

import math

import numpy as np
from scipy.spatial import cKDTree

PAD = 6.0  # 两个图标之间至少留的缝
ARC_SAMPLES = 720  # 量间距时每条轨道按弧长均匀采多少点


def need(icon, scale=1.0):
    """图标边长 icon、缩放 scale 时，两个图标中心至少要隔多远。"""
    return icon * scale + PAD


def gap_table(points, closed):
    """按弧长均匀采样的屏幕点 → table[Δ]：弧长差 Δ 个采样的两点在屏幕上最近的距离。

    闭合轨道上 Δ 和 n-Δ 是同一批点对，只算到半圈再镜像回去；开放轨道只算上三角。
    """
    points = np.asarray(points, dtype=np.float32)
    count = len(points)
    deltas = np.arange(count // 2 + 1 if closed else count)
    cols = np.arange(count)[:, None] + deltas[None, :]
    other = points[cols % count]
    distance = np.hypot(other[..., 0] - points[:, None, 0],
                        other[..., 1] - points[:, None, 1])
    if not closed:
        return np.where(cols < count, distance, np.inf).min(axis=0)
    half = distance.min(axis=0)
    every = np.arange(count)
    return half[np.minimum(every, count - every)]


def capacity(table, closed, clearance, limit=96):
    """相邻图标在屏幕上始终隔 clearance 以上时，这条轨道最多能放几个图标。

    放 n 个图标，间距就是轨道长的 1/n；弧长差超过这个间距的任意两点都不能靠近，
    所以要求 table 里从间距往后一直到半圈（闭合，含半圈）或末尾（开放）都够远。
    """
    span = len(table) // 2 + 1 if closed else len(table)
    best = 1
    for count in range(2, limit + 1):
        first = max(1, math.floor(len(table) / count))
        if first >= len(table) or table[first:span].min() < clearance:
            break
        best = count
    return best


def room(points, closed, clearance):
    """一条轨道的屏幕采样点能放下几个互不重叠的图标。"""
    return capacity(gap_table(points, closed), closed, clearance)


def apart(a, b):
    """两条轨道的屏幕采样点之间最近的距离。"""
    return float(cKDTree(np.asarray(a, dtype=np.float32)).query(b, k=1)[0].min())


def share(capacities, count):
    """把 count 个图标按容量分到各条轨道上，谁也不超过自己的容量。"""
    total = sum(capacities)
    counts = [min(capacity, max(1, round(count * capacity / total)))
              for capacity in capacities]
    while sum(counts) < count:
        spare = [index for index, capacity in enumerate(capacities)
                 if counts[index] < capacity]
        if not spare:
            break
        counts[max(spare, key=lambda index: capacities[index] - counts[index])] += 1
    while sum(counts) > count:
        counts[counts.index(max(counts))] -= 1
    return counts
