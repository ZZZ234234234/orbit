"""壁纸的深度图：启动时算一次，按壁纸文件哈希缓存，换壁纸才重算。

深度图把壁纸分成"远"和"近"，轨道贴着轮廓走、图标按深度缩放都靠它。
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import sys

import numpy as np
from PIL import Image

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 打包成 exe 后权重跟着 exe 走，落在 PyInstaller 解出来的临时目录里。
BUNDLE = getattr(sys, '_MEIPASS', PROJECT)
MODEL = os.path.join(BUNDLE, 'weights', 'depth_anything_v2_small_int8.onnx')
CACHE = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
                     'AgentLens', 'orbit')
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
SIZE = 518
MULTIPLE = 14


def wallpaper_path():
    buffer = ctypes.create_unicode_buffer(260)
    if not ctypes.windll.user32.SystemParametersInfoW(0x0073, len(buffer), buffer, 0):
        return None
    return buffer.value or None


def display_rect(path, screen):
    """壁纸在屏幕上的显示区域 (左, 上, 宽, 高)。

    Windows 的壁纸样式在注册表里：0 居中、2 拉伸、6 适应、10 填充、22 跨屏。
    默认按填充处理——等比放大到盖满屏幕，多出来的部分裁掉。
    """
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Control Panel\Desktop') as key:
            style = str(winreg.QueryValueEx(key, 'WallpaperStyle')[0])
            tile = str(winreg.QueryValueEx(key, 'TileWallpaper')[0])
    except OSError:
        style, tile = '10', '0'
    image_width, image_height = Image.open(path).size
    screen_width, screen_height = screen
    if style == '2':
        return 0.0, 0.0, float(screen_width), float(screen_height)
    if style == '0' and tile == '0':
        return ((screen_width - image_width) / 2, (screen_height - image_height) / 2,
                float(image_width), float(image_height))
    scale = (min if style == '6' else max)(screen_width / image_width,
                                            screen_height / image_height)
    return ((screen_width - image_width * scale) / 2,
            (screen_height - image_height * scale) / 2,
            image_width * scale, image_height * scale)


def _multiple(value):
    return int(round(value / MULTIPLE) * MULTIPLE)


def _infer(image):
    """Depth Anything V2 的预处理：保持长宽比缩到 518，再对齐到 14 的倍数。"""
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    session = ort.InferenceSession(MODEL, options, providers=['CPUExecutionProvider'])
    width, height = image.size
    scale = (SIZE / width if abs(1 - SIZE / width) < abs(1 - SIZE / height)
             else SIZE / height)
    target = (_multiple(height * scale), _multiple(width * scale))
    array = np.asarray(image.resize((target[1], target[0]), Image.BICUBIC),
                       dtype=np.float32) / 255.0
    array = ((array - MEAN) / STD).transpose(2, 0, 1)[None]
    return np.squeeze(session.run(None, {session.get_inputs()[0].name: array})[0])


class Wallpaper:
    """系统壁纸的缩小版 RGB 和深度图；深度 0 是最远、1 是最近。"""

    def __init__(self, longest=960, path=None):
        path = path or wallpaper_path()
        if not path or not os.path.isfile(path):
            raise RuntimeError('读不到系统壁纸')
        self.path = path
        width, height = Image.open(path).size
        scale = longest / max(width, height)
        self.size = (round(width * scale), round(height * scale))

        digest = hashlib.sha1()
        with open(path, 'rb') as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b''):
                digest.update(chunk)
        os.makedirs(CACHE, exist_ok=True)
        cache = os.path.join(CACHE, f'depth-{digest.hexdigest()[:16]}.npy')
        if os.path.isfile(cache):
            depth = np.load(cache)
        else:
            depth = _infer(Image.open(path).convert('RGB'))
            np.save(cache, depth)

        low, high = float(depth.min()), float(depth.max())
        if high > low:
            depth = (depth - low) / (high - low)
        self.depth = np.asarray(
            Image.fromarray((depth * 255).astype(np.uint8)).resize(self.size, Image.BICUBIC),
            dtype=np.float32) / 255.0
        self.rgb = np.asarray(Image.open(path).convert('RGB').resize(self.size, Image.BICUBIC),
                              dtype=np.float32) / 255.0

    def depth_at(self, x, y):
        """屏幕坐标处的深度；坐标超出分析区域时夹到边缘。"""
        width, height = self.size
        column = min(width - 1, max(0, int(x * width)))
        row = min(height - 1, max(0, int(y * height)))
        return float(self.depth[row, column])
