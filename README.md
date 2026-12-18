# Spatial Input · 手柄空间键盘与触控板

Windows 上的 SteamVR 手柄输入原型。使用两只手柄转腕移动键盘光标或桌面鼠标，支持 Windows 输入法、13 键布局、VRChat Chatbox 和自定义按键。当前公开范围是手柄键盘、触控板及控制器输入接口。

## 使用

1. 安装 SteamVR，连接受支持的手柄。
2. 下载 `SpatialInput-Win64.zip`，完整解压，运行 `SpatialInput.exe`。
3. 在 XSOverlay 或 OVR Toolkit 的桌面窗口上，用同手扳机单击进入输入模式。移开射线后，握住 Grab 转腕移动鼠标，再点桌面输入框唤出键盘。
4. 点键盘「收起」返回触控板。指向空白处双击扳机返回游戏。

默认提供 Oculus Touch 与 Valve Index 绑定。其他手柄可在 SteamVR 控制器绑定中自行配置。详细操作见 [使用说明](docs/使用说明.txt)。运行时设置保存在 `%LOCALAPPDATA%\SpatialInput`。

## 源码运行与构建

Windows x64、Python 3.12：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe spatial_keyboard.py --self-test
.\.venv\Scripts\python.exe spatial_keyboard.py
```

源码入口为 `spatial_keyboard.py`。发布 ZIP 使用 `tools/package_controller.py`，构建环境另需 PyInstaller。打包脚本在隔离的临时目录解压并执行自检。

## 模块边界

- `spatial_input.py` 定义手柄输入帧和输入提供者接口。`steamvr_frames.py` 将 SteamVR 手柄采样映射为该接口。
- `keyboard_input.py`、`keyboard_model.py`、`keyboard_panel.py` 处理键盘命中、文本状态和显示。
- `desktop_mouse.py`、`desktop_input.py` 负责 Windows 鼠标与文本输出。
- `overlay_routing.py` 处理桌面输入焦点。`keyboard_overlay.py` 只绘制键盘本身。

这是手柄版源码。手追、手套实验和独立桌面／腕带 Overlay 不在此分支。当前版本仍需头显中的设备与应用兼容性复核。

## 许可与第三方声明

项目代码许可证尚待确定。第三方发行声明随 ZIP 的 `licenses` 目录提供；源码中的上游许可文本位于 `docs`。确定项目许可证前请勿把本分支设为公开仓库。
