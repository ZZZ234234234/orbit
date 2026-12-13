"""图标精灵：把 Shell 缩略图和标签排成两套同尺寸的帧，归位帧和入轨帧可以直接混合。"""
from __future__ import annotations

import math

from PIL import Image, ImageDraw, ImageFont

PAD = 32  # 留给光晕的边距


def load_font(size):
    try:
        return ImageFont.truetype('C:/Windows/Fonts/msyh.ttc', size)
    except OSError:
        return ImageFont.load_default(size)


def glow_tile(color, radius, strength=0.9):
    """生成一张 (2*radius+1)² 的径向光晕，alpha 向外平滑衰减到 0。"""
    size = 2 * radius + 1
    tile = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    pixels = tile.load()
    for y in range(size):
        for x in range(size):
            distance = math.hypot(x - radius, y - radius) / radius
            if distance >= 1:
                continue
            pixels[x, y] = (*color, int(255 * strength * (1 - distance * distance) ** 2))
    return tile


def paste_centered(frame, tile, cx, cy):
    """把 tile 以 (cx, cy) 为中心贴到 frame 上，超出部分裁掉。"""
    left = round(cx - tile.width / 2)
    top = round(cy - tile.height / 2)
    x0, y0 = max(0, left), max(0, top)
    x1, y1 = min(frame.width, left + tile.width), min(frame.height, top + tile.height)
    if x0 >= x1 or y0 >= y1:
        return
    frame.alpha_composite(tile.crop((x0 - left, y0 - top, x1 - left, y1 - top)), (x0, y0))


def glyph_bounds(image):
    """找字形范围。

    Shell 给的位图外圈常带一圈半透明白边（alpha 不到 70），直接 getbbox 会把它
    算进字形，在深色壁纸上就是一个可见的方块。用高阈值找边界才能把它排除。
    """
    alpha = image.getchannel('A')
    for floor in (96, 48, 16, 1):
        bounds = alpha.point(lambda value: 255 if value > floor else 0).getbbox()
        if bounds:
            return bounds
    return None


class Sprite:
    """一个图标的归位帧与入轨帧，以及字形中心在帧内的位置。"""

    def __init__(self, item, image, glow, font):
        icon, label = item['icon'], item['label']
        bounds = glyph_bounds(image)
        if not bounds:
            raise ValueError('系统返回了空图标')
        glyph = image.crop(bounds)
        glyph.thumbnail((icon[2] - icon[0], icon[3] - icon[1]), Image.Resampling.LANCZOS)
        self.glyph = glyph

        # 字形在图标矩形里水平居中、底边对齐。帧必须完整包住光晕，否则光晕会被裁出硬边。
        glyph_cx = (icon[0] + icon[2]) / 2
        glyph_cy = icon[3] - glyph.height / 2
        reach = glow.width // 2
        left = min(glyph_cx - reach, label[0] - PAD)
        right = max(glyph_cx + reach, label[2] + PAD)
        top = glyph_cy - reach
        bottom = max(glyph_cy + reach, label[3] + PAD)
        self.size = (round(right - left), round(bottom - top))
        # 归位时帧的左上角（屏幕坐标）与字形中心（帧内坐标）。
        self.anchor = (round(left), round(top))
        self.center = (glyph_cx - self.anchor[0], glyph_cy - self.anchor[1])
        self.home_center = (glyph_cx, glyph_cy)

        self.home = self._render(glow, 0.0, item['name'], label, font)
        self.orbit_base = self._render(glow, 1.0, item['name'], label, font)
        self.orbit = self.orbit_base
        self.brightness = 0.5

    def relight(self, glow):
        """换轨道时只重画入轨帧：字形、归位帧和位置都跟轨道无关，只有光晕颜色跟着换。"""
        self.orbit_base = self._render(glow, 1.0, None, None, None)
        self.orbit = self.orbit_base
        self.brightness = 0.5

    def brighten(self, amount):
        """轨道图标的亮度：0 到 1，0.5 是原样。

        往下同时压暗颜色和不透明度；往上只把颜色提亮，不透明度已经到顶。白色字形本来就
        是 255，所以提亮主要作用在彩色图标和光晕上。
        """
        if amount == self.brightness:
            return False
        self.brightness = amount
        gain = 0.5 + amount
        red, green, blue, alpha = self.orbit_base.split()
        self.orbit = Image.merge('RGBA', (
            red.point([min(255, round(value * gain)) for value in range(256)]),
            green.point([min(255, round(value * gain)) for value in range(256)]),
            blue.point([min(255, round(value * gain)) for value in range(256)]),
            alpha.point([min(255, round(value * min(1.0, gain))) for value in range(256)]),
        ))
        return True

    def _render(self, glow, amount, name, label, font):
        frame = Image.new('RGBA', self.size, (0, 0, 0, 0))
        if amount > 0:
            paste_centered(frame, glow, *self.center)
        frame.alpha_composite(
            self.glyph,
            (round(self.center[0] - self.glyph.width / 2),
             round(self.center[1] - self.glyph.height / 2)),
        )
        if amount < 1:
            layer = Image.new('RGBA', self.size, (0, 0, 0, 0))
            self._draw_label(ImageDraw.Draw(layer), name, label, font)
            if amount > 0:
                layer.putalpha(layer.getchannel('A').point(
                    lambda value: int(value * (1 - amount))))
            frame.alpha_composite(layer)
        return frame

    def _draw_label(self, draw, name, label, font):
        width = max(20, label[2] - label[0])
        lines = []
        line = ''
        for char in name:
            if line and draw.textlength(line + char, font=font) > width:
                # 真实桌面优先在空格处断行，没有空格（中文）才按字符断。
                cut = line.rfind(' ')
                if cut > 0:
                    lines.append(line[:cut])
                    line = line[cut + 1:] + char
                else:
                    lines.append(line)
                    line = char
            else:
                line += char
        if line:
            lines.append(line)
        line_count = max(1, min(2, (label[3] - label[1]) // max(1, font.size + 2)))
        for index, text in enumerate(lines[:line_count]):
            if index == line_count - 1 and len(lines) > line_count:
                while text and draw.textlength(text + '…', font=font) > width:
                    text = text[:-1]
                text += '…'
            draw.text(
                ((label[0] + label[2]) / 2 - self.anchor[0],
                 label[1] - self.anchor[1] + index * (font.size + 2)),
                text, font=font, anchor='mt', fill='white',
                stroke_width=1, stroke_fill=(0, 0, 0, 210),
            )
