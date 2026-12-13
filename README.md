# Orbit

[![Release](https://img.shields.io/github/v/release/ZZZ234234234/orbit)](https://github.com/ZZZ234234234/orbit/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/ZZZ234234234/orbit/total)](https://github.com/ZZZ234234234/orbit/releases)
[![License](https://img.shields.io/github/license/ZZZ234234234/orbit)](LICENSE)

让 Windows 桌面图标沿着轨道跑起来。图标画在自己的透明图层里，不抢点击；真正的桌面图标只是被隐藏，位置从不改动，退出时原样恢复。

**[下载 Orbit.exe](https://github.com/ZZZ234234234/orbit/releases/latest/download/Orbit.exe)**（约 98 MB，免安装，双击即用） · [全部版本](https://github.com/ZZZ234234234/orbit/releases)

![Orbit 沿壁纸轮廓运行](docs/orbit.jpg)

> 首次运行时 Windows 会提示「未知发布者」——这个 exe 没有签名，点「更多信息」→「仍要运行」。

English: Orbit makes your Windows desktop icons travel along orbits — along the shape of your wallpaper, a Kepler ring, a ribbon, a trefoil knot, or a binary waltz. Icons are drawn on a click-through layer; the real desktop icons are only hidden, never moved.

## 五条轨道

| 轨道 | 走法 |
| --- | --- |
| 壁纸 | 用深度模型认出壁纸里最近的那块形状，沿它的轮廓和内外各两圈走 |
| 星环 | 开普勒星环 |
| 光带 | 无限光带 |
| 三叶 | 三叶结 |
| 双星 | 双星华尔兹 |

默认的 `auto` 先试壁纸轨道，壁纸里认不出形状时自动退回星环。

## 灵动岛

屏幕正上方那块玻璃就是控制条。

![长条：程序图标、轨道五段和三个滑块](docs/bar.png)

- 鼠标移上去，胶囊拉成整条，五条轨道在正下方展开，点一下就换轨
- 点右端的展开键，往下拉出「全部程序」网格，图标多的时候可以滚动，点格子直接打开程序
- 右端三个滑块：图标亮度、背景亮度、帧率（20 到 240，靠近 30 / 60 / 90 / 120 / 144 会吸附过去）
- 按住胶囊能拖到任意位置，双击回到顶部正中；拖到屏幕底部时网格改成往上展开
- 位置和帧率会记住，下次启动照旧

![拖走后的面板和全部程序网格](docs/panel.png)

桌面被别的窗口完全盖住时会自动停帧，省下的时间还给正在用的软件。

## 快捷键

| 键 | 作用 |
| --- | --- |
| Ctrl+Alt+O | 暂停 / 继续轨道（暂停时真图标回到原位） |
| Ctrl+Alt+Q | 退出，真图标恢复 |

## 命令行

```
python run.pyw                      # 直接运行
python run.pyw --track terrain      # auto / kepler / terrain / ribbon / trefoil / waltz
python run.pyw --fps 30             # 帧率 20 到 240，默认 60
python run.pyw --dim 0.3            # 入轨时把壁纸压暗多少，0 到 1
python run.pyw --duration 30        # 运行多少秒后自动归位退出
python run.pyw --autostart          # 登记开机自启后退出
python run.pyw --no-autostart       # 取消开机自启后退出
```

## 从源码运行

需要 Windows 11 和 Python 3.12。

```
pip install -r requirements.txt
python run.pyw
```

## 打包

```
pip install pyinstaller
pyinstaller Orbit.spec
```

产物是 `dist/Orbit.exe`，单文件，深度模型已经打在里面。

## 实现要点

- 真图标只隐藏、不移动：直接给桌面图标发移动消息会让 Explorer 崩溃
- 图标层是夹在壁纸和普通窗口之间的分层窗口，带 `WS_EX_TRANSPARENT`，鼠标点得穿
- 玻璃用壁纸做底，轨道图标从它后面经过时重画一遍，图标才会模糊着透出来
- 壁纸轨道：深度图高斯抹平 → Otsu 取形状 → 带符号距离场 → 取轮廓和内外等距环
- 在网格里找程序时只重画变动的两格，不整帧重写

## 致谢

- 深度模型 [Depth Anything V2](https://github.com/DepthAnything/Depth-Anything-V2) Small（Apache-2.0），量化成 int8 后放在 `weights/`
- contourpy、scipy、onnxruntime、Pillow、pywin32

## 许可证

MIT，见 [LICENSE](LICENSE)。

觉得有用的话欢迎点个 Star，有问题直接开 Issue。
