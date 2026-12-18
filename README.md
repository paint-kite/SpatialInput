# SpatialInput

### 探索空间计算的全新交互方式

**让空间交互摆脱持续指向屏幕的限制。**

SpatialInput 是一个探索空间计算交互方式的项目。通过手腕的微小转动，你可以在虚拟空间中移动光标、操作桌面和输入文字，双手自然地放在腿上、扶手上，或任何舒适的位置。

传统 VR 射线需要手柄持续指向目标。SpatialInput 以手腕的相对转动控制光标位置，只需握持手柄并轻转手腕，就能完成点击、拖动和打字。松开握持时光标停在原位，调整手腕姿势后可以继续操作。

项目目前聚焦 **SteamVR 手柄输入**，希望让长时间使用 VR 时的桌面操作与文字输入更自然、舒适。

## 目前可以做什么

- **空间键盘**：双手光标、按键高亮、声音与震动反馈、长按连发，以及可拖动并保存的位置。
- **桌面触控板**：转腕移动鼠标，支持点击、拖动、滚动和摇杆轻触后的惯性翻页。
- **中文输入**：跟随 Windows 输入法显示拼音与候选词，支持微软拼音、搜狗拼音和百度输入法的现有适配。
- **不同输入布局**：标准全键盘与可选的 13 键双字母布局，后者仍在持续改进。
- **VRChat Chatbox**：通过本机 OSC 发送消息，也可切换为草稿确认模式。
- **个人手感设置**：调整滤波、上下方向、滚动方式和手柄快捷键。

此版本包含空间键盘、触控板与共用的手柄输入接口。

## 开始使用

当前版本面向 **Windows 64 位 + SteamVR**，附带 Oculus Touch 与 Valve Index 手柄绑定。

1. 启动 SteamVR，连接头显和手柄。
2. 下载 `SpatialInput-Win64.zip`，完整解压后运行 `SpatialInput.exe`。请保留旁边的 `_internal` 文件夹。
3. 打开 XSOverlay 或 OVR Toolkit 的桌面窗口，射线指向窗口后用同手扳机单击，进入输入模式。
4. 移开射线，将双手放在舒适的位置，握住 Grab 并转动手腕操作鼠标。点击桌面输入框即可唤出空间键盘。
5. 点键盘上的「收起」返回触控板。指向空白处双击扳机返回游戏模式。

第一次启动时默认处于游戏模式，键盘不会立即出现。详细操作、键位与输入法说明见 [使用说明](docs/使用说明.txt)。个人设置保存在 `%LOCALAPPDATA%\SpatialInput`。

## 从源码运行

需要 Windows 64 位和 Python 3.12：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe spatial_keyboard.py --self-test
.\.venv\Scripts\python.exe spatial_keyboard.py
```

发行包由 [打包脚本](tools/package_controller.py)构建；构建环境还需要 PyInstaller。脚本会在临时目录解压发行包并运行离线启动自检。

手柄输入接口位于 [`spatial_input.py`](spatial_input.py)，SteamVR 适配位于 [`steamvr_frames.py`](steamvr_frames.py)。键盘、触控板和焦点路由分别由 `keyboard_input.py`、`desktop_mouse.py` 与 `overlay_routing.py` 实现。`keyboard_overlay.py` 仅负责键盘自身的显示。

## 项目状态与许可

SpatialInput 仍处于试用阶段。不同手柄、桌面应用和 VR 场景的兼容性需要继续验证；13 键布局和输入手感也会继续调整。

项目代码许可证尚未确定，因此此分支目前不应作为公开开源仓库发布。发行包所含第三方组件的许可文本在 `licenses` 目录，源码中的相关文本位于 [`docs`](docs)。
