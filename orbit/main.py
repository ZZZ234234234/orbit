"""轨道主循环：图标常驻轨道运行，真图标只隐藏不移动；屏幕正上方是灵动岛和轨道按钮。

轨道不再等空闲才入轨：鼠标和键盘照常使用时轨道一直在跑，图标层带 WS_EX_TRANSPARENT，
不抢点击。按 Ctrl+Alt+O 随时暂停轨道让真图标回原位，再按一次继续。桌面被别的窗口完全
盖住时停帧，省下的时间还给正在用的软件。
"""
from __future__ import annotations

import argparse
import ctypes
import os
import subprocess
import sys
import time
from contextlib import contextmanager

import win32gui

from .desktop import Desktop, launch, set_dpi_aware
from .glass import Backdrop
from .island import CHASE_AREA, FPS_DEFAULT, FPS_MAX, FPS_MIN, Island
from .layer import IconLayer
from .scene import DIM, Scene
from .session import Session

ENTER_SECONDS = 2.6
LEAVE_SECONDS = 1.3
MORPH_SECONDS = 1.4  # 换轨道时图标从旧轨道滑到新轨道的时间
BACKDROP_EVERY = 4  # 轨道线全屏重绘比图标慢，隔几帧画一次
LINES_BUDGET = 0.002  # 轨道线重画平摊到每帧最多占这么多秒
COVER_CHECK = 0.2  # 隔多久看一眼桌面有没有被窗口盖住
REFRESH = 0.1  # 轨道图标从玻璃后面经过时，玻璃最快多久重画一次
BRIGHTEN_EVERY = 0.1  # 拖亮度滑块时图标帧重建有成本，隔这么久才跟一次

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
APP_NAME = 'AgentLens Orbit'
FROZEN = getattr(sys, 'frozen', False)  # 打包成 exe 后没有 pythonw、run.pyw 和 -m 可用


def set_autostart(enable):
    """登记或取消开机自启；用 pythonw 启动，免得开机弹一个黑窗口。"""
    import winreg

    if FROZEN:
        command = f'"{sys.executable}"'
    else:
        pythonw = sys.executable.replace('python.exe', 'pythonw.exe')
        command = f'"{pythonw}" "{os.path.join(PROJECT_ROOT, "run.pyw")}"'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enable:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass


def spawn_watchdog(session):
    """看门狗必须是独立进程，主程序崩了它才有机会恢复桌面。"""
    arguments = [str(session.path), session.snapshot['session_id'],
                 str(session.snapshot['owner_pid'])]
    if FROZEN:
        command = [sys.executable, '--watchdog', *arguments]
    else:
        command = [sys.executable, '-m', 'orbit.watchdog', *arguments]
    return subprocess.Popen(
        command, cwd=None if FROZEN else PROJECT_ROOT, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW)


@contextmanager
def fine_timer():
    """默认 15.6ms 的定时器粒度会把 time.sleep 向上取整，帧率卡在 43fps。"""
    winmm = ctypes.windll.winmm
    winmm.timeBeginPeriod(1)
    try:
        yield
    finally:
        winmm.timeEndPeriod(1)


def open_item(identity):
    try:
        launch(identity)
    except Exception as error:  # 打不开不该拖垮主循环
        print(f'打不开 {identity}：{error}')


def run(duration, dim=DIM, track='auto', fps=None):
    set_dpi_aware()
    Session.recover()
    with fine_timer(), Desktop() as desktop:
        geometry = desktop.geometry()
        bounds = Desktop.work_area()
        origin = desktop.parent_origin
        dpi = Desktop.window_dpi(desktop.listview)
        layer_size = (bounds[2] - bounds[0], bounds[3] - bounds[1])
        scene = Scene(desktop, bounds, dim, track)
        print(f'图标 {len(scene.sprites)} 个，轨道 {scene.kind} '
              f'{len(scene.system.tracks)} 条，每条 {scene.system.counts}，bounds={bounds}')
        screen = Desktop.screen()
        backdrop = Backdrop((screen[2] - screen[0], screen[3] - screen[1]), dim)
        island = Island(desktop.parent, origin, bounds, dpi,
                        [(item, scene.icon(item)) for item in scene.items])
        island.sync(track, scene.kind)
        island.backdrop = backdrop
        island.launch = open_item
        if fps is not None:
            island.set_fps(fps)

        session = Session()
        icon_layer = None
        watchdog = None
        progress = 0.0
        paused = False
        stopping = False
        morph = None
        lines_wait = 0
        hidden = False
        checked = 0.0
        brightened_at = 0.0
        started = time.perf_counter()
        last = started
        frames = 0
        try:
            while True:
                now = time.perf_counter()
                dt = now - last
                last = now

                if island.toggle:
                    island.toggle = False
                    paused = not paused
                    print(f'[{now - started:6.2f}s] {"暂停轨道" if paused else "继续轨道"}')
                if island.quit and not stopping:
                    stopping = True
                    island.quit = False
                    print(f'[{now - started:6.2f}s] 退出键：图标归位后结束')
                target = 0.0 if (paused or stopping) else 1.0

                if island.pending:
                    # 轨道常驻，换轨不等图标归位：直接换场景，图标从旧轨道滑到新轨道。
                    track = island.pending
                    island.pending = None
                    rebuilt = time.perf_counter()
                    old = scene
                    scene = Scene(desktop, bounds, dim, track, reuse=old)
                    island.sync(track, scene.kind)
                    if icon_layer is not None:
                        icon_layer.close()
                        icon_layer = IconLayer(desktop.parent, scene.sprites, layer_size)
                        icon_layer.show()
                        morph = (old, now)
                    print(f'轨道换成 {scene.kind}：{len(scene.system.tracks)} 条，'
                          f'每条 {scene.system.counts}，'
                          f'重建用了 {time.perf_counter() - rebuilt:.2f}s')

                if target > 0 and icon_layer is None:
                    if desktop.geometry() != geometry:
                        raise RuntimeError('显示器布局已变化，已停止。')
                    session.begin(desktop.listview, geometry)
                    desktop.hide()
                    icon_layer = IconLayer(desktop.parent, scene.sprites, layer_size)
                    icon_layer.show()
                    watchdog = spawn_watchdog(session)
                    print(f'[{now - started:6.2f}s] 入轨：真图标已隐藏')

                if now - checked >= COVER_CHECK:
                    checked = now
                    covered = desktop.covered(bounds)
                    if covered != hidden:
                        hidden = covered
                        island.dirty = True

                if icon_layer is not None:
                    if target > progress:
                        progress = min(1.0, progress + dt / ENTER_SECONDS)
                    elif target < progress:
                        progress = max(0.0, progress - dt / LEAVE_SECONDS)
                    if progress <= 0 and target == 0:
                        icon_layer.close()
                        icon_layer = None
                        morph = None
                        desktop.show()
                        session.end()
                        watchdog.terminate()
                        watchdog = None
                        print(f'[{now - started:6.2f}s] 归位：真图标已恢复')
                    elif not hidden:
                        t = now - started
                        if now - brightened_at >= BRIGHTEN_EVERY and scene.brighten(island.icon_level):
                            brightened_at = now
                            for index, sprite in enumerate(scene.sprites):
                                icon_layer.prepare(index, sprite.orbit)
                        if icon_layer.lines_canvas is None or (
                                not scene.lines_static and lines_wait <= 0):
                            redraw = time.perf_counter()
                            scene.draw_lines(icon_layer.lines_image(), t, dib=True)
                            cost = time.perf_counter() - redraw
                            # 重画轨道线的成本随分辨率涨，间隔按实测成本拉开，别把帧率拖下去。
                            lines_wait = max(BACKDROP_EVERY, int(cost / LINES_BUDGET))
                        lines_wait -= 1
                        icon_layer.present_lines(bounds[0] - origin[0], bounds[1] - origin[1],
                                                 round(255 * progress))
                        icon_layer.present_dim(bounds[0] - origin[0], bounds[1] - origin[1],
                                               round(255 * island.dim * progress))
                        icon_layer.begin()
                        blend = None
                        if morph is not None:
                            amount = min(1.0, (now - morph[1]) / MORPH_SECONDS)
                            blend = (morph[0], amount * amount * (3 - 2 * amount))
                            if amount >= 1.0:
                                morph = None
                        placed = [scene.place(index, progress, t, blend)
                                  for index in range(len(scene.sprites))]
                        # 远的先画，近的后画：轨道交错时近处的图标压在远处上面。
                        for index in sorted(range(len(placed)), key=lambda i: placed[i][2]):
                            frame, (x, y), sprite_scale, alpha = placed[index]
                            if frame is not None:
                                icon_layer.prepare(index, frame)
                            icon_layer.present(index, x - origin[0], y - origin[1],
                                               sprite_scale, alpha)
                        icon_layer.flush()
                        frames += 1
                        backdrop.progress = progress
                        backdrop.dim = island.dim
                        backdrop.sprites = [
                            (scene.sprites[index].orbit, x, y,
                             round(scene.sprites[index].size[0] * sprite_scale),
                             round(scene.sprites[index].size[1] * sprite_scale), alpha)
                            for index, (_, (x, y), sprite_scale, alpha) in enumerate(placed)]

                island.poll()
                island.animate(dt)
                island.resize()
                island.place()
                if not hidden:
                    # 轨道图标从玻璃后面经过时把玻璃重画一遍，图标才会模糊着透出来；玻璃展开成
                    # 一整条时重画一次要几十毫秒，就不追了，图标从它后面经过时不透出来。
                    left, top, right, bottom = island.rect()
                    if ((right - left) * (bottom - top) <= CHASE_AREA
                            and now - island.rendered_at > REFRESH and any(
                                x < right and x + width > left
                                and y < bottom and y + height > top
                                for _, x, y, width, height, _ in backdrop.sprites)):
                        island.dirty = True
                    island.render()
                    island.raise_to_top()  # 被图标列表压住就收不到点击

                if duration and not stopping and now - started >= duration:
                    stopping = True
                    print(f'[{now - started:6.2f}s] 到时，开始归位')
                if stopping and icon_layer is None:
                    break

                # 图层窗口属于本进程线程，别的进程给它们发消息（比如 PrintWindow、Explorer 调整
                # 子窗口位置）会一直等我们处理；不泵消息就会把对方卡死。
                win32gui.PumpWaitingMessages()
                time.sleep(max(0.0, 1.0 / island.fps - (time.perf_counter() - now)))
        finally:
            if icon_layer is not None:
                icon_layer.close()
                desktop.show()
                session.end()
            if watchdog is not None:
                watchdog.terminate()
            island.close()
        print(f'共渲染 {frames} 帧')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--duration', type=float, default=0.0, help='运行多少秒后自动归位退出')
    parser.add_argument('--dim', type=float, default=DIM, help='入轨时把壁纸压暗多少，0 到 1')
    parser.add_argument('--track',
                        choices=('auto', 'kepler', 'terrain', 'ribbon', 'trefoil', 'waltz'),
                        default='auto',
                        help='auto 认出壁纸里的形状就沿它的轮廓走，认不出就用开普勒星环；'
                             'kepler 开普勒星环；terrain 强制沿壁纸轮廓走；'
                             'ribbon 无限光带；trefoil 三叶结；waltz 双星华尔兹')
    parser.add_argument('--fps', type=int, default=None,
                        help=f'每秒渲染多少帧，{FPS_MIN} 到 {FPS_MAX}，默认 {FPS_DEFAULT}；'
                             '也可以在岛的右端拖「帧率」滑块')
    parser.add_argument('--autostart', dest='autostart', action='store_true',
                        help='登记开机自启后退出')
    parser.add_argument('--no-autostart', dest='autostart', action='store_false',
                        help='取消开机自启后退出')
    parser.add_argument('--watchdog', nargs=3, help=argparse.SUPPRESS)
    parser.set_defaults(autostart=None)
    args = parser.parse_args()
    if args.watchdog:
        from .watchdog import main as watchdog_main

        watchdog_main(args.watchdog)
        return
    if args.autostart is not None:
        set_autostart(args.autostart)
        print('已登记开机自启' if args.autostart else '已取消开机自启')
        return
    run(args.duration, args.dim, args.track, args.fps)


if __name__ == '__main__':
    main()
