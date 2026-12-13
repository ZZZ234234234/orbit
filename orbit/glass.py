"""液体玻璃材质：把控件后面那块桌面模糊后垫在控件底下，再叠色调、高光和发丝边。

Apple 的 Liquid Glass 只用在浮在内容之上的功能层（liquid-glass.md › The two layers），
轨道按钮和灵动岛正属于这一层，所以按 regular 变体取值：模糊 20–40px、填充 60–80%、
饱和度 1.2–1.5、发丝高光。Windows 没有系统级玻璃材质，只能自己画：背景从桌面取景
（壁纸 + 入轨压暗 + 正从后面经过的轨道图标），不抓屏——抓屏得先把自己的窗口藏起来，会闪。

文字按规范取单色（底下亮用深字、底下暗用浅字），并且每次重算玻璃底都核对对比度：正文不够
7:1 就把填充调厚直到达标；系统关掉透明效果时直接退回不透明底色。
"""
from __future__ import annotations

import ctypes
import os
import winreg
from functools import lru_cache

from PIL import (Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps)

from .wallpaper import display_rect, wallpaper_path

BLUR_PT = 26.0          # regular 变体的模糊半径，取 20–40 的中间
FILL_LIGHT = 0.66
FILL_DARK = 0.62
SATURATION = 1.3
SUPERSAMPLE = 4         # 圆角和发丝边都按四倍分辨率画完再缩小，否则是锯齿
TEXT_RATIO = 7.0        # 正文目标对比度（HIG 的底线是小字 4.5:1）
SUB_RATIO = 4.5         # 辅助文字
MAX_FILL = 0.94
PERSONALIZE = r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
# 发丝边：上缘提亮、下缘压暗，深浅两套的强度不同。
RIM_LIGHT = {False: (255, 255, 255, 150), True: (255, 255, 255, 70)}
RIM_SHADE = {False: (0, 0, 0, 40), True: (0, 0, 0, 90)}


def _personalize(name, default):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return default


def dark_appearance():
    """跟随系统外观，控件自己不另设明暗开关。"""
    return not _personalize('AppsUseLightTheme', 1)


def reduce_transparency():
    """系统关掉透明效果时不画玻璃，改用不透明底色。"""
    return not _personalize('EnableTransparency', 1)


def reduce_motion():
    """系统关掉动画效果时，展开和收起直接到位，不做过渡。"""
    flag = ctypes.c_int()
    if not ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(flag), 0):
        return False
    return not flag.value


def _linear(value):
    value /= 255.0
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def luminance(color):
    red, green, blue = (_linear(channel) for channel in color[:3])
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first, second):
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _orient(patch):
    """左上角那一块翻出另外三个角：左上、右上、左下、右下。"""
    return (patch, ImageOps.mirror(patch), ImageOps.flip(patch),
            ImageOps.flip(ImageOps.mirror(patch)))


@lru_cache(maxsize=64)
def _corners(radius):
    """圆角矩形四个角的外形蒙版和发丝边蒙版，各 radius 见方，四倍超采样。

    超采样只做角上这一小块：展开和收起时尺寸每帧都变，整屏重算一次要几十毫秒。
    """
    big = 2 * radius * SUPERSAMPLE
    outer = Image.new('L', (big, big), 0)
    ImageDraw.Draw(outer).rounded_rectangle(
        (0, 0, big - 1, big - 1), radius=radius * SUPERSAMPLE, fill=255)
    inner = Image.new('L', (big, big), 0)
    ImageDraw.Draw(inner).rounded_rectangle(
        (SUPERSAMPLE, SUPERSAMPLE, big - 1 - SUPERSAMPLE, big - 1 - SUPERSAMPLE),
        radius=max(0, radius * SUPERSAMPLE - SUPERSAMPLE), fill=255)
    half = big // 2
    body = outer.crop((0, 0, half, half)).resize((radius, radius), Image.LANCZOS)
    ring = ImageChops.subtract(outer, inner).crop((0, 0, half, half)).resize(
        (radius, radius), Image.LANCZOS)
    return _orient(body), _orient(ring)


@lru_cache(maxsize=128)
def shapes(size, radius):
    """返回 (外形蒙版, 最外一圈的蒙版)：整块是实的，四角贴上超采样出来的角块。"""
    width, height = size
    radius = max(0, min(radius, width // 2, height // 2))
    body = Image.new('L', size, 255)
    edge = Image.new('L', size, 0)
    draw = ImageDraw.Draw(edge)
    for box in ((0, 0, width - 1, 0), (0, height - 1, width - 1, height - 1),
                (0, 0, 0, height - 1), (width - 1, 0, width - 1, height - 1)):
        draw.rectangle(box, fill=255)
    if radius:
        boxes = ((0, 0), (width - radius, 0), (0, height - radius), (width - radius, height - radius))
        bodies, rings = _corners(radius)
        for patch, box in zip(bodies, boxes):
            body.paste(patch, box)
        for patch, box in zip(rings, boxes):
            edge.paste(patch, box)
    return body, edge


@lru_cache(maxsize=64)
def _rim_corners(radius, dark):
    """四个角的发丝边块：上面两个角提亮，下面两个角压暗。"""
    _, rings = _corners(radius)
    light, shade = RIM_LIGHT[dark], RIM_SHADE[dark]
    patches = []
    for index, ring in enumerate(rings):
        tone = light if index < 2 else shade
        patch = Image.new('RGBA', (radius, radius), tone[:3])
        patch.putalpha(ring.point(lambda value, alpha=tone[3]: value * alpha // 255))
        patches.append(patch)
    return tuple(patches)


def rim(layer, size, radius, dark):
    """发丝边只画最外一圈：四角用现成的小块，四条直边各是一像素细条，比整屏合成省得多。"""
    width, height = size
    light, shade = RIM_LIGHT[dark], RIM_SHADE[dark]
    span = width - 2 * radius
    if span > 0:
        layer.alpha_composite(Image.new('RGBA', (span, 1), light), (radius, 0))
        layer.alpha_composite(Image.new('RGBA', (span, 1), shade), (radius, height - 1))
    span = height - 2 * radius
    if span > 0:
        steps = max(1, span - 1)
        side = Image.new('RGBA', (1, span))
        side.putdata([tuple(round(a + (b - a) * row / steps) for a, b in zip(light, shade))
                      for row in range(span)])
        layer.alpha_composite(side, (0, radius))
        layer.alpha_composite(side, (width - 1, radius))
    if radius:
        boxes = ((0, 0), (width - radius, 0), (0, height - radius), (width - radius, height - radius))
        for patch, box in zip(_rim_corners(radius, dark), boxes):
            layer.alpha_composite(patch, box)


def dress(body, size, radius, dark, ink):
    """给模糊好的底色贴上圆角外形和发丝边。"""
    body_mask, _ = shapes(size, radius)
    layer = body.convert('RGBA')
    layer.putalpha(body_mask)
    rim(layer, size, radius, dark)
    return layer, ink, body_mask, body


def clip(layer, body_mask, radius, box=None):
    """把画上去的内容裁回圆角外形里。

    外形蒙版只在四个角上不是实的，所以只修四角：整屏乘一遍蒙版要多花几毫秒。layer 是从整块
    玻璃里裁出来的一小块时，要传它在玻璃里的位置 box，四个角按交集算。
    """
    width, height = body_mask.size
    radius = max(0, min(radius, width // 2, height // 2))
    if not radius:
        return
    left, top, right, bottom = box or (0, 0, width, height)
    for x, y in ((0, 0), (width - radius, 0), (0, height - radius),
                 (width - radius, height - radius)):
        x0, y0 = max(left, x), max(top, y)
        x1, y1 = min(right, x + radius), min(bottom, y + radius)
        if x1 <= x0 or y1 <= y0:
            continue
        piece = (x0 - left, y0 - top, x1 - left, y1 - top)
        patch = layer.crop(piece)
        patch.putalpha(ImageChops.multiply(patch.getchannel('A'), body_mask.crop((x0, y0, x1, y1))))
        layer.paste(patch, piece)


def refit(size, radius, dark, body, ink):
    """尺寸变了、背后内容没变：把上一帧的底色放大到新尺寸再贴圆角，不重取景也不重模糊。"""
    if body.size != size:
        body = body.resize(size, Image.BILINEAR)
    return dress(body, size, radius, dark, ink)


def frame(size, radius, backdrop, dark, opaque=False):
    """返回 (玻璃帧 RGBA, (主文字色, 辅助文字色), 外形蒙版, 模糊好的底色 RGB)。

    backdrop 是控件那块屏幕区域向外多取了一圈的桌面内容：模糊会把边缘拉黑，多取的那一圈
    在模糊后裁掉。模糊、提饱和、叠色调都在四分之一分辨率上做完，最后才放大到控件尺寸。
    """
    width, height = size
    small = (max(1, width // 4), max(1, height // 4))
    if opaque:
        small = Image.new('RGB', small, (38, 38, 42) if dark else (242, 242, 246))
    else:
        small = backdrop.resize((max(1, backdrop.size[0] // 4), max(1, backdrop.size[1] // 4)),
                                Image.BILINEAR)
        small = small.filter(ImageFilter.GaussianBlur(max(0.5, BLUR_PT / 4)))
        left = (small.size[0] - width / 4) / 2
        top = (small.size[1] - height / 4) / 2
        small = small.crop((round(left), round(top), round(left + width / 4), round(top + height / 4)))
        small = ImageEnhance.Color(small).enhance(SATURATION)
    tint = Image.new('RGB', small.size, (0, 0, 0) if dark else (255, 255, 255))
    fill = 1.0 if opaque else (FILL_DARK if dark else FILL_LIGHT)
    while True:
        body = Image.blend(small, tint, fill)
        mean = body.resize((1, 1), Image.BOX).getpixel((0, 0))
        primary = max(((0, 0, 0), (255, 255, 255)), key=lambda ink: contrast(ink, mean))
        if fill >= MAX_FILL or contrast(primary, mean) >= TEXT_RATIO:
            break
        fill = min(MAX_FILL, fill + 0.06)
    secondary = tuple(round(ink + (tone - ink) * 0.36) for ink, tone in zip(primary, mean))
    if contrast(secondary, mean) < SUB_RATIO:
        secondary = primary
    body = body.resize((width, height), Image.BILINEAR)
    return dress(body, size, radius, dark, (primary, secondary))


class Backdrop:
    """控件后面那块桌面：壁纸 + 入轨时的压暗 + 正从后面经过的轨道图标。

    不抓屏：抓屏得先把自己的窗口藏起来，会闪一下。这里按已知内容合成，轨道图标从玻璃
    后面经过时照样被模糊进去。
    """

    def __init__(self, screen, dim):
        self.dim = dim
        self.progress = 0.0
        self.sprites = []
        self.image = self._wallpaper(screen)

    @staticmethod
    def _wallpaper(screen):
        canvas = Image.new('RGB', screen, (0, 0, 0))
        path = wallpaper_path()
        if not path or not os.path.isfile(path):
            return canvas
        try:
            left, top, width, height = display_rect(path, screen)
            box = (round(left), round(top), round(left + width), round(top + height))
            image = Image.open(path).convert('RGB')
            canvas.paste(image.resize((box[2] - box[0], box[3] - box[1]), Image.BILINEAR),
                         (box[0], box[1]))
        except Exception as error:  # 壁纸文件千奇百怪，读不到就当纯黑底
            print(f'读不到壁纸，玻璃后面用纯色：{error}')
        return canvas

    def at(self, rect, sprites=True):
        """rect 是屏幕坐标 (左, 上, 右, 下)，返回这块区域此刻的桌面内容。

        sprites 为假时不画轨道图标：玻璃展开成一大块时追着图标重画太贵，图标从它后面经过
        时就不透出来，也不留旧图标的残影。
        """
        left, top, right, bottom = rect
        crop = self.image.crop(rect)
        shade = 1.0 - self.dim * self.progress
        if shade < 0.995:
            crop = crop.point(lambda value: round(value * shade))
        if not sprites:
            return crop
        for image, x, y, width, height, alpha in self.sprites:
            if x >= right or y >= bottom or x + width <= left or y + height <= top:
                continue
            tile = image.resize((max(1, width), max(1, height)), Image.BILINEAR)
            if alpha < 255:
                tile.putalpha(tile.getchannel('A').point(
                    lambda value: round(value * alpha / 255)))
            crop.paste(tile, (x - left, y - top), tile)
        return crop

    def stamp(self, rect):
        """这块区域此刻的内容指纹：压暗、入轨进度和正落在区域里的图标。"""
        left, top, right, bottom = rect
        inside = tuple((id(image), x, y, width, height, alpha)
                       for image, x, y, width, height, alpha in self.sprites
                       if x < right and x + width > left and y < bottom and y + height > top)
        return (round(self.dim, 4), round(self.progress, 4), inside)
