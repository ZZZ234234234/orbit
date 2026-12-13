"""自绘图标层：在 SHELLDLL_DefView 下创建分层子窗口，逐帧呈现图标、轨道线和压暗层。

窗口是 DefView 的子窗口，所以天然夹在壁纸和普通窗口之间；WS_EX_TRANSPARENT 让鼠标穿透，
WS_EX_NOACTIVATE 让它不抢焦点。

三层各用最省的方式更新：
- 图标：全部画进同一个全屏窗口。每帧清屏、83 次 AlphaBlend、再呈现一次，实测 7.6ms；
  换成每个图标一个窗口逐个移动要 33ms，DWM 为每个窗口单独合成太贵。
- 轨道线：一个全屏窗口。线直接画进 DIB 内存，省掉整屏转换和拷贝（实测 18ms 降到 5ms），
  所以只在内容变了才重画，透明度变化只重新呈现。
- 压暗：一个装着不透明黑 DIB 的全屏窗口。透明度变化只重新呈现，同样不碰像素。
  试过 SetLayeredWindowAttributes 加黑色背景刷，抓出来整屏发白，不能用。

图标缩放交给 GDI：Pillow 缩一张 155x171 的帧要 0.4ms，83 个图标就是 33ms，
AlphaBlend 边缩放边混合只要 0.07ms。
"""
from __future__ import annotations

import ctypes
import struct

import win32api
import win32con
import win32gui
from PIL import Image

WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
ULW_ALPHA = 0x02
SRCCOPY = 0x00CC0020
HALFTONE = 3
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01

CLASSNAME = 'OrbitIconLayer'


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [('BlendOp', ctypes.c_ubyte), ('BlendFlags', ctypes.c_ubyte),
                ('SourceConstantAlpha', ctypes.c_ubyte), ('AlphaFormat', ctypes.c_ubyte)]


msimg32 = ctypes.WinDLL('msimg32', use_last_error=True)
msimg32.AlphaBlend.restype = ctypes.c_int
msimg32.AlphaBlend.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, BLENDFUNCTION]

gdi32 = ctypes.WinDLL('gdi32', use_last_error=True)
gdi32.CreateDIBSection.restype = ctypes.c_void_p
gdi32.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                   ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                                   ctypes.c_ulong]
gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
gdi32.SelectObject.restype = ctypes.c_void_p
gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
gdi32.SetStretchBltMode.restype = ctypes.c_int
gdi32.SetStretchBltMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdi32.StretchBlt.restype = ctypes.c_int
gdi32.StretchBlt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
gdi32.DeleteObject.restype = ctypes.c_int
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
gdi32.DeleteDC.restype = ctypes.c_int
gdi32.DeleteDC.argtypes = [ctypes.c_void_p]

_registered = set()


def register_class(name, wndproc=win32gui.DefWindowProc):
    if name in _registered:
        return
    window_class = win32gui.WNDCLASS()
    window_class.hInstance = win32api.GetModuleHandle(None)
    window_class.lpszClassName = name
    window_class.lpfnWndProc = wndproc
    try:
        win32gui.RegisterClass(window_class)
    except win32gui.error as error:
        if error.winerror != 1410:  # 类已注册
            raise
    _registered.add(name)


def create_dib(size):
    """建一块自上而下的 32 位 DIB 段，返回 (dc, bitmap, bits)。"""
    width, height = size
    header = ctypes.create_string_buffer(struct.pack(
        '<IiiHHIIiiII', 40, width, -height, 1, 32, 0, width * height * 4, 0, 0, 0, 0))
    bits = ctypes.c_void_p()
    dc = gdi32.CreateCompatibleDC(None)
    bitmap = gdi32.CreateDIBSection(None, header, 0, ctypes.byref(bits), None, 0)
    if not bitmap:
        raise ctypes.WinError(ctypes.get_last_error())
    gdi32.SelectObject(dc, bitmap)
    gdi32.SetStretchBltMode(dc, HALFTONE)
    return dc, bitmap, bits


class Canvas:
    """一块 DIB 段，可以直接把 Pillow 帧 memcpy 进去，也可以包成可写的 Pillow 图直接画。"""

    def __init__(self, size):
        self.size = size
        self.dc, self.bitmap, self.bits = create_dib(size)
        self.view = None

    def write(self, frame):
        """把 Pillow 帧写进 DIB 左上角。帧比画布小也按行对齐写，不然整块拷贝会让行错位。"""
        data = frame.convert('RGBa').tobytes('raw', 'BGRa')
        width, height = frame.size
        if (width, height) == self.size:
            ctypes.memmove(self.bits, data, len(data))
            return
        source = (ctypes.c_char * len(data)).from_buffer_copy(data)
        stride = self.size[0] * 4
        for row in range(height):
            ctypes.memmove(self.bits.value + row * stride,
                           ctypes.byref(source, row * width * 4), width * 4)

    def image(self):
        """把 DIB 内存包成一张可写的 Pillow 图：画上去就是直接写 DIB，省掉整屏转换和拷贝。

        frombuffer 默认把图标成只读，一画就会自己拷一份，所以要先把 readonly 清掉。
        """
        if self.view is None:
            length = self.size[0] * self.size[1] * 4
            buffer = (ctypes.c_char * length).from_address(self.bits.value)
            self.view = Image.frombuffer('RGBA', self.size, buffer, 'raw', 'RGBA', 0, 1)
            self.view.readonly = 0
        return self.view

    def patch(self, box, frame):
        """把 frame 写进 DIB 的 box 区域（左, 上, 右, 下）：只改这一块，整帧重写要贵得多。"""
        left, top, right, bottom = box
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0:
            return
        data = frame.convert('RGBa').tobytes('raw', 'BGRa')
        source = (ctypes.c_char * len(data)).from_buffer_copy(data)
        stride = self.size[0] * 4
        for row in range(height):
            ctypes.memmove(self.bits.value + (top + row) * stride + left * 4,
                           ctypes.byref(source, row * width * 4), width * 4)

    def clear(self):
        ctypes.memset(self.bits, 0, self.size[0] * self.size[1] * 4)

    def close(self):
        self.view = None
        if self.bitmap:
            gdi32.DeleteObject(self.bitmap)
            self.bitmap = None
        if self.dc:
            gdi32.DeleteDC(self.dc)
            self.dc = None


class IconLayer:
    """三个全屏分层子窗口：压暗、轨道线、图标。

    图标全部画进同一个窗口的 DIB：每帧先清屏，再把每个图标 AlphaBlend 上去，最后整窗呈现一次。
    """

    def __init__(self, parent, sprites, size):
        register_class(CLASSNAME)
        self.parent = parent
        self.size = size
        self.sources = []
        self.blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        self.dim_alpha = None
        self.lines_canvas = None
        self.lines_alpha = None
        self.lines_stale = True
        self.canvas = Canvas(size)
        self.canvas_bytes = size[0] * size[1] * 4
        self.dim_canvas = Canvas(size)
        self.dim_canvas.write(Image.new('RGBA', size, (0, 0, 0, 255)))
        module = win32api.GetModuleHandle(None)
        style = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        for sprite in sprites:
            source = Canvas(sprite.size)
            source.write(sprite.orbit)
            self.sources.append(source)
        self.icons = win32gui.CreateWindowEx(
            style, CLASSNAME, '', win32con.WS_CHILD, 0, 0, size[0], size[1],
            parent, 0, module, None)
        self.lines = win32gui.CreateWindowEx(
            style, CLASSNAME, '', win32con.WS_CHILD, 0, 0, size[0], size[1],
            parent, 0, module, None)
        self.dim = win32gui.CreateWindowEx(
            style, CLASSNAME, '', win32con.WS_CHILD, 0, 0, size[0], size[1],
            parent, 0, module, None)

    def prepare(self, index, frame):
        """过渡期间把混合帧写进源 DIB；完全入轨时不用调，源 DIB 里已经是入轨帧。"""
        self.sources[index].write(frame)

    def begin(self):
        ctypes.memset(self.canvas.bits, 0, self.canvas_bytes)

    def present(self, index, x, y, scale, alpha):
        source = self.sources[index]
        self.blend.SourceConstantAlpha = alpha
        msimg32.AlphaBlend(self.canvas.dc, x, y,
                           max(1, round(source.size[0] * scale)),
                           max(1, round(source.size[1] * scale)),
                           source.dc, 0, 0, source.size[0], source.size[1], self.blend)

    def flush(self):
        win32gui.UpdateLayeredWindow(self.icons, 0, (0, 0), self.size,
                                     self.canvas.dc, (0, 0), 0, (0, 0, 255, 1), ULW_ALPHA)

    def lines_image(self):
        """清空轨道线层并返回它的 DIB 图，场景直接把线画上去。"""
        if self.lines_canvas is None:
            self.lines_canvas = Canvas(self.size)
        self.lines_canvas.clear()
        self.lines_stale = True
        return self.lines_canvas.image()

    def present_lines(self, x, y, alpha):
        if self.lines_canvas is None:
            return
        if not self.lines_stale and alpha == self.lines_alpha:
            return  # 线没重画、透明度也没变，整屏呈现一次就够
        self.lines_stale = False
        self.lines_alpha = alpha
        win32gui.UpdateLayeredWindow(self.lines, 0, (x, y), self.lines_canvas.size,
                                     self.lines_canvas.dc, (0, 0), 0, (0, 0, alpha, 1),
                                     ULW_ALPHA)

    def present_dim(self, x, y, alpha):
        if alpha == self.dim_alpha:
            return
        self.dim_alpha = alpha
        win32gui.UpdateLayeredWindow(self.dim, 0, (x, y), self.size,
                                     self.dim_canvas.dc, (0, 0), 0, (0, 0, alpha, 1),
                                     ULW_ALPHA)

    def show(self):
        win32gui.ShowWindow(self.dim, win32con.SW_SHOWNOACTIVATE)
        win32gui.SetWindowPos(self.dim, win32con.HWND_BOTTOM, 0, 0, 0, 0,
                              win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
                              | win32con.SWP_NOACTIVATE)
        win32gui.ShowWindow(self.lines, win32con.SW_SHOWNOACTIVATE)
        win32gui.ShowWindow(self.icons, win32con.SW_SHOWNOACTIVATE)

    def close(self):
        for canvas in (*self.sources, self.canvas, self.dim_canvas, self.lines_canvas):
            if canvas is not None:
                canvas.close()
        self.sources = []
        self.canvas = None
        self.lines_canvas = None
        for hwnd in (self.dim, self.lines, self.icons):
            if hwnd and win32gui.IsWindow(hwnd):
                win32gui.DestroyWindow(hwnd)
        self.dim = self.lines = self.icons = None
