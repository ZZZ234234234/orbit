"""桌面图标层：定位桌面 ListView、读取图标几何与名称、取 Shell 解析名与缩略图、隐藏/显示真图标。

真图标只被隐藏，从不被移动；轨道上的图标全部由 layer.py 自绘。
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import struct
from ctypes import wintypes

from PIL import Image

ARTWORK_CACHE = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
                             'AgentLens', 'orbit', 'icons')

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
gdi32 = ctypes.WinDLL('gdi32', use_last_error=True)
shell32 = ctypes.WinDLL('shell32', use_last_error=True)
comctl32 = ctypes.WinDLL('comctl32', use_last_error=True)

LVM_GETITEMCOUNT = 0x1004
LVM_GETITEMRECT = 0x100E
LVM_GETITEMPOSITION = 0x1010
LVM_GETITEMTEXTW = 0x1073
LVIF_TEXT = 0x0001
LVIR_ICON = 1
LVIR_LABEL = 2

PROCESS_ACCESS = 0x0008 | 0x0010 | 0x0020 | 0x0400
MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
MEM_RELEASE = 0x8000
PAGE_READWRITE = 0x04

SW_HIDE = 0
SW_SHOWNA = 8

IMAGE_FACTORY_IID = '{bcc18b79-ba16-442f-80c4-8a59c30c463b}'
SHELL_BROWSER_SID = '{4C96BE40-915C-11CF-99D3-00AA004AE837}'
IMAGELIST_IID = '{46EB5926-582E-4017-9FDF-E8998DAA0950}'

SHGFI_ICON = 0x000000100
SHGFI_OVERLAYINDEX = 0x000000040
SHGFI_SYSICONINDEX = 0x000004000
SHIL_JUMBO = 0x4
ILD_TRANSPARENT = 0x00000001

# 桌面自己和我们画在桌面上的图层；点到这些窗口说明桌面还露着。
DESKTOP_CLASSES = {'Progman', 'WorkerW', 'SHELLDLL_DefView', 'SysListView32',
                   'OrbitIconLayer', 'OrbitTrackControl', 'OrbitIsland'}


class POINT(ctypes.Structure):
    _fields_ = [('x', ctypes.c_long), ('y', ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                ('right', ctypes.c_long), ('bottom', ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [('cx', ctypes.c_long), ('cy', ctypes.c_long)]


class GUID(ctypes.Structure):
    _fields_ = [('Data1', ctypes.c_uint32), ('Data2', ctypes.c_uint16),
                ('Data3', ctypes.c_uint16), ('Data4', ctypes.c_ubyte * 8)]


class LVITEMW(ctypes.Structure):
    _fields_ = [
        ('mask', ctypes.c_uint), ('iItem', ctypes.c_int), ('iSubItem', ctypes.c_int),
        ('state', ctypes.c_uint), ('stateMask', ctypes.c_uint), ('pszText', ctypes.c_void_p),
        ('cchTextMax', ctypes.c_int), ('iImage', ctypes.c_int), ('lParam', ctypes.c_ssize_t),
        ('iIndent', ctypes.c_int), ('iGroupId', ctypes.c_int), ('iColumnId', ctypes.c_uint),
    ]


class SHFILEINFOW(ctypes.Structure):
    _fields_ = [
        ('hIcon', wintypes.HICON), ('iIcon', ctypes.c_int),
        ('dwAttributes', wintypes.DWORD), ('szDisplayName', wintypes.WCHAR * 260),
        ('szTypeName', wintypes.WCHAR * 80),
    ]


user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowExW.restype = wintypes.HWND
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.SendMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.ShowWindow.restype = ctypes.c_bool
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.IsWindowVisible.restype = ctypes.c_bool
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindow.restype = ctypes.c_bool
user32.IsWindow.argtypes = [wintypes.HWND]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]

kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.VirtualAllocEx.restype = ctypes.c_void_p
kernel32.VirtualAllocEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                   wintypes.DWORD, wintypes.DWORD]
kernel32.VirtualFreeEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
kernel32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
kernel32.WriteProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

shell32.SHCreateItemFromParsingName.restype = ctypes.c_long
shell32.SHCreateItemFromParsingName.argtypes = [
    wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]

shell32.SHGetFileInfoW.restype = ctypes.c_void_p
shell32.SHGetFileInfoW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(SHFILEINFOW), wintypes.UINT,
    wintypes.UINT]
shell32.SHGetImageList.restype = ctypes.c_long
shell32.SHGetImageList.argtypes = [ctypes.c_int, ctypes.c_void_p,
                                   ctypes.POINTER(ctypes.c_void_p)]

comctl32.ImageList_GetIcon.restype = wintypes.HICON
comctl32.ImageList_GetIcon.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.UINT]

user32.DestroyIcon.argtypes = [wintypes.HICON]

gdi32.GetDIBits.restype = ctypes.c_int
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, ctypes.c_uint, ctypes.c_uint,
                            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]


def set_dpi_aware():
    """声明 Per-Monitor V2 感知，让屏幕度量与图标坐标同处物理像素空间。"""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        user32.SetProcessDPIAware()


_com_ready = False


def ensure_com():
    """Shell COM 与 SHCreateItemFromParsingName 都要求当前线程已初始化 COM。"""
    global _com_ready
    if not _com_ready:
        import pythoncom
        pythoncom.CoInitialize()
        _com_ready = True


def parse_guid(text):
    """把 '{xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx}' 转成 GUID 结构。

    前三段是数值，按大端读成整数后由 ctypes 以小端落盘；后一段是原始字节。
    """
    raw = bytes.fromhex(text.strip('{}').replace('-', ''))
    data1, data2, data3 = struct.unpack('>IHH', raw[:8])
    return GUID(data1, data2, data3, (ctypes.c_ubyte * 8)(*raw[8:]))


def _vtable_call(pointer, index, restype, argtypes, *args):
    """按 vtable 槽位直接调用 COM 方法，HRESULT 为负时抛 OSError。"""
    vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    function = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])
    result = function(pointer, *args)
    if restype is ctypes.c_long and result < 0:
        raise OSError(f'Shell COM HRESULT {result & 0xffffffff:08x}')
    return result


def find_desktop():
    """返回 (SHELLDLL_DefView, SysListView32)，找不到抛 RuntimeError。"""
    def listview_of(parent):
        defview = user32.FindWindowExW(parent, 0, 'SHELLDLL_DefView', None)
        if not defview:
            return None
        listview = user32.FindWindowExW(defview, 0, 'SysListView32', None)
        return (defview, listview) if listview else None

    progman = user32.FindWindowW('Progman', None)
    if progman:
        found = listview_of(progman)
        if found:
            return found
    worker = 0
    while True:
        worker = user32.FindWindowExW(0, worker, 'WorkerW', None)
        if not worker:
            break
        found = listview_of(worker)
        if found:
            return found
    raise RuntimeError('找不到 Windows 桌面图标窗口，请等待桌面加载完成后重试。')


def shell_identities():
    """按 ListView 索引顺序返回每个桌面项的 Shell 解析名。"""
    import pythoncom
    import pywintypes
    import win32com.client
    from win32com.shell import shell, shellcon

    ensure_com()
    windows = win32com.client.Dispatch('Shell.Application').Windows()
    hwnd = win32com.client.VARIANT(pythoncom.VT_I4 | pythoncom.VT_BYREF, 0)
    dispatch = windows.FindWindowSW(0, 0, shellcon.SWC_DESKTOP, hwnd, shellcon.SWFO_NEEDDISPATCH)
    if dispatch is None:
        raise RuntimeError('Shell 未返回桌面视图。')
    provider = dispatch._oleobj_.QueryInterface(pythoncom.IID_IServiceProvider)
    browser = provider.QueryService(pywintypes.IID(SHELL_BROWSER_SID), shell.IID_IShellBrowser)
    view = browser.QueryActiveShellView().QueryInterface(shell.IID_IFolderView)
    folder = view.GetFolder(shell.IID_IShellFolder)
    identities = []
    for index in range(view.ItemCount(shellcon.SVGIO_ALLVIEW)):
        child = view.Item(index)
        identities.append(folder.GetDisplayNameOf([child], shellcon.SHGDN_FORPARSING))
    return identities


def _unpremultiply(image):
    """Shell 位图是预乘 BGRA，Pillow 需要直通 alpha。"""
    data = bytearray(image.tobytes())
    for index in range(3, len(data), 4):
        alpha = data[index]
        if 0 < alpha < 255:
            scale = 255 / alpha
            data[index - 3] = min(255, round(data[index - 3] * scale))
            data[index - 2] = min(255, round(data[index - 2] * scale))
            data[index - 1] = min(255, round(data[index - 1] * scale))
    return Image.frombytes('RGBA', image.size, bytes(data))


def _bitmap_image(bitmap):
    """把未选中的 Shell 位图拷成自上而下的 32 位 BGRA 缓冲。"""
    header_format = '<IiiHHIIiiII'
    header = ctypes.create_string_buffer(struct.calcsize(header_format))
    struct.pack_into('<I', header, 0, struct.calcsize(header_format))
    dc = gdi32.CreateCompatibleDC(None)
    try:
        if not gdi32.GetDIBits(dc, bitmap, 0, 0, None, header, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        _, width, height, *_ = struct.unpack(header_format, header)
        height = abs(height)
        if width <= 0 or height <= 0:
            raise ValueError('Shell 位图尺寸无效')
        pixels = ctypes.create_string_buffer(width * height * 4)
        struct.pack_into(header_format, header, 0, struct.calcsize(header_format),
                         width, -height, 1, 32, 0, ctypes.sizeof(pixels), 0, 0, 0, 0)
        if gdi32.GetDIBits(dc, bitmap, 0, height, pixels, header, 0) != height:
            raise ctypes.WinError(ctypes.get_last_error())
        return Image.frombytes('RGBA', (width, height), pixels.raw, 'raw', 'BGRA')
    finally:
        gdi32.DeleteDC(dc)


def _icon_image(hicon):
    """把图标句柄的彩色位图拷成 RGBA；图标位图是直通 alpha，不能反预乘。"""
    import win32gui

    info = win32gui.GetIconInfo(hicon)
    try:
        return _bitmap_image(int(info[-1]))
    finally:
        for handle in info[-2:]:
            if handle:
                win32gui.DeleteObject(int(handle))


def shortcut_icon(identity, size):
    """带覆盖层（快捷方式箭头）的图标；没有覆盖层或取不到时返回 None。

    IShellItemImageFactory 给的缩略图不带覆盖层，只有系统图像列表能把箭头画上去，
    所以快捷方式走这里；代价是指向图片的快捷方式在轨道上显示通用图标而不是缩略图。
    """
    ensure_com()
    info = SHFILEINFOW()
    flags = SHGFI_ICON | SHGFI_SYSICONINDEX | SHGFI_OVERLAYINDEX
    if not shell32.SHGetFileInfoW(identity, 0, ctypes.byref(info),
                                  ctypes.sizeof(info), flags):
        return None
    if info.hIcon:
        user32.DestroyIcon(info.hIcon)
    overlay = (info.iIcon >> 24) & 0xFF
    if not overlay:
        return None
    # 图像列表按进程懒加载，上面那次 SHGetFileInfo 才把这个图标装进来。
    pointer = ctypes.c_void_p()
    iid = parse_guid(IMAGELIST_IID)
    if shell32.SHGetImageList(SHIL_JUMBO, ctypes.byref(iid),
                              ctypes.byref(pointer)) < 0 or not pointer:
        return None
    hicon = comctl32.ImageList_GetIcon(pointer, info.iIcon & 0x00FFFFFF,
                                       ILD_TRANSPARENT | (overlay << 8))
    if not hicon:
        return None
    try:
        image = _icon_image(hicon)
    finally:
        user32.DestroyIcon(hicon)
    return image.resize((size, size), Image.LANCZOS)


def artwork(identity, size):
    """取某个桌面项的图标，返回直通 alpha 的 RGBA。

    向 Shell 要 81 个图标要一秒多，而图标很少变：按（解析名、修改时间、尺寸）缓存到磁盘，
    第二次打开直接读图。快捷方式指向的程序换了图标而快捷方式本身没动时，会一直显示旧图标，
    删掉缓存目录即可。
    """
    path = os.path.join(ARTWORK_CACHE, _artwork_key(identity, size) + '.png')
    try:
        with Image.open(path) as cached:
            return cached.convert('RGBA')
    except OSError:
        pass
    image = _artwork(identity, size)
    try:
        os.makedirs(ARTWORK_CACHE, exist_ok=True)
        image.save(path, 'PNG', compress_level=1)
    except OSError:
        pass
    return image


def _artwork_key(identity, size):
    try:
        info = os.stat(identity)
        stamp = f'{info.st_mtime_ns}:{info.st_size}'
    except OSError:  # 回收站、此电脑这类没有文件路径的项
        stamp = 'shell'
    return hashlib.sha1(f'{identity}\0{size}\0{stamp}'.encode('utf-8')).hexdigest()[:20]


def _artwork(identity, size):
    import win32gui

    icon = shortcut_icon(identity, size)
    if icon is not None:
        return icon
    ensure_com()
    factory = ctypes.c_void_p()
    iid = parse_guid(IMAGE_FACTORY_IID)
    hresult = shell32.SHCreateItemFromParsingName(
        identity, None, ctypes.byref(iid), ctypes.byref(factory))
    if hresult < 0 or not factory:
        raise OSError(f'SHCreateItemFromParsingName 失败: {hresult & 0xffffffff:08x}')
    bitmap = wintypes.HBITMAP()
    try:
        _vtable_call(factory, 3, ctypes.c_long,
                     [SIZE, ctypes.c_uint, ctypes.POINTER(wintypes.HBITMAP)],
                     SIZE(size, size), 0, ctypes.byref(bitmap))
        return _unpremultiply(_bitmap_image(bitmap.value))
    finally:
        if bitmap.value:
            win32gui.DeleteObject(bitmap.value)


class Desktop:
    """桌面图标的几何、名称与可见性。坐标一律是屏幕物理像素。"""

    def __init__(self):
        self.parent, self.listview = find_desktop()
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(self.listview, ctypes.byref(pid))
        self.pid = pid.value
        self.handle = kernel32.OpenProcess(PROCESS_ACCESS, False, self.pid)
        if not self.handle:
            raise RuntimeError(f'打开桌面进程失败: {ctypes.get_last_error()}')
        self.remote = kernel32.VirtualAllocEx(
            self.handle, None, 4096, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE)
        if not self.remote:
            raise RuntimeError(f'分配远程内存失败: {ctypes.get_last_error()}')
        self.remote_text = self.remote + 256
        self.list_origin = self.client_origin(self.listview)
        self.parent_origin = self.client_origin(self.parent)

    def close(self):
        if self.remote:
            kernel32.VirtualFreeEx(self.handle, self.remote, 0, MEM_RELEASE)
            self.remote = None
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @staticmethod
    def client_origin(hwnd):
        point = POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(point))
        return point.x, point.y

    def _read(self, address, obj):
        done = ctypes.c_size_t()
        if not kernel32.ReadProcessMemory(self.handle, ctypes.c_void_p(address),
                                          ctypes.byref(obj), ctypes.sizeof(obj),
                                          ctypes.byref(done)):
            raise RuntimeError(f'读取桌面进程内存失败: {ctypes.get_last_error()}')

    def _write(self, address, obj):
        done = ctypes.c_size_t()
        if not kernel32.WriteProcessMemory(self.handle, ctypes.c_void_p(address),
                                           ctypes.byref(obj), ctypes.sizeof(obj),
                                           ctypes.byref(done)):
            raise RuntimeError(f'写入桌面进程内存失败: {ctypes.get_last_error()}')

    @property
    def count(self):
        return int(user32.SendMessageW(self.listview, LVM_GETITEMCOUNT, 0, 0))

    @property
    def visible(self):
        return bool(user32.IsWindowVisible(self.listview))

    def position(self, index):
        user32.SendMessageW(self.listview, LVM_GETITEMPOSITION, index, self.remote)
        point = POINT()
        self._read(self.remote, point)
        return point.x + self.list_origin[0], point.y + self.list_origin[1]

    def rect(self, index, kind):
        rect = RECT(kind, 0, 0, 0)
        self._write(self.remote, rect)
        if not user32.SendMessageW(self.listview, LVM_GETITEMRECT, index, self.remote):
            return None
        self._read(self.remote, rect)
        ox, oy = self.list_origin
        return (rect.left + ox, rect.top + oy, rect.right + ox, rect.bottom + oy)

    def text(self, index, max_chars=260):
        item = LVITEMW()
        item.mask = LVIF_TEXT
        item.iItem = index
        item.pszText = self.remote_text
        item.cchTextMax = max_chars
        self._write(self.remote, item)
        user32.SendMessageW(self.listview, LVM_GETITEMTEXTW, index, self.remote)
        buffer = (ctypes.c_wchar * max_chars)()
        self._read(self.remote_text, buffer)
        return buffer.value

    def items(self):
        """返回每个桌面图标的 index/id/name/位置/图标矩形/标签矩形（屏幕坐标）。"""
        identities = shell_identities()
        result = []
        for index in range(self.count):
            icon = self.rect(index, LVIR_ICON)
            if icon is None or icon[2] <= icon[0] or icon[3] <= icon[1]:
                continue
            identity = identities[index] if index < len(identities) else None
            if identity is None:
                continue
            result.append({
                'index': index,
                'id': identity,
                'name': self.text(index),
                'pos': self.position(index),
                'icon': icon,
                'label': self.rect(index, LVIR_LABEL) or icon,
            })
        return result

    def geometry(self):
        """虚拟屏幕矩形加显示器数量；布局变化时用来中止轨道。"""
        return tuple(user32.GetSystemMetrics(index) for index in (76, 77, 78, 79, 80))

    @staticmethod
    def work_area():
        """主显示器去掉任务栏后的可用矩形。"""
        rect = RECT()
        if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return rect.left, rect.top, rect.right, rect.bottom

    @staticmethod
    def screen():
        """主显示器的完整矩形，含任务栏。"""
        return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)

    @staticmethod
    def window_dpi(hwnd):
        user32.GetDpiForWindow.restype = ctypes.c_uint
        user32.GetDpiForWindow.argtypes = [wintypes.HWND]
        return user32.GetDpiForWindow(hwnd) or 96

    def hide(self):
        user32.ShowWindow(self.listview, SW_HIDE)

    def show(self):
        if user32.IsWindow(self.listview):
            user32.ShowWindow(self.listview, SW_SHOWNA)

    def covered(self, bounds):
        """桌面是不是被别的窗口完全盖住了。盖住时轨道画面看不见，主循环可以停帧。"""
        import win32gui

        width, height = bounds[2] - bounds[0], bounds[3] - bounds[1]
        for row in range(3):
            for column in range(4):
                x = bounds[0] + width * (column + 1) / 5
                y = bounds[1] + height * (row + 1) / 4
                hwnd = win32gui.WindowFromPoint((int(x), int(y)))
                if not hwnd or win32gui.GetClassName(hwnd) in DESKTOP_CLASSES:
                    return False  # 还有一块桌面露着，轨道画面看得见
        return True


def launch(identity):
    """打开一个桌面项：文件和快捷方式交给 Shell，虚拟项（::{GUID}）交给资源管理器。"""
    import os
    import subprocess

    try:
        os.startfile(identity)
    except OSError:
        subprocess.Popen(['explorer.exe', identity], creationflags=subprocess.CREATE_NO_WINDOW)
