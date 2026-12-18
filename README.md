# SpatialInput

[English](README.en.md) | 简体中文

### 探索空间计算的全新交互方式

**让空间交互摆脱持续指向屏幕的限制。**

SpatialInput 是一个探索空间计算交互方式的项目。通过手腕的微小转动，你可以在虚拟空间中移动光标、操作桌面和输入文字，双手自然地放在腿上、扶手上，或任何舒适的位置。

传统 VR 射线需要手柄持续指向目标。SpatialInput 以手腕的相对转动控制光标位置，只需握持手柄并轻转手腕，就能完成点击、拖动和打字。松开握持时光标停在原位，调整手腕姿势后可以继续操作。

项目目前聚焦 SteamVR 手柄输入，希望让长时间使用 VR 时的桌面操作与文字输入更自然、舒适。

> [!IMPORTANT]
> **Windows 管理员权限窗口：优先让目标应用以普通权限运行。** SpatialInput 以普通权限启动时，Windows 会阻止它向管理员权限窗口发送键鼠输入。建议先关闭目标应用，再正常打开（不要选「以管理员身份运行」）。只有目标应用确实必须保留管理员权限时，才关闭 SpatialInput，右键 `SpatialInput.exe` 选择「以管理员身份运行」。用完退出，下次按普通权限启动。

## 正在开发

- **滑行输入**：正在完善在键盘上连续划过字母的输入方式，重点是识别准确性和低帧率下的手感。
- **手追专有操作**：计划在后续版本支持无需手柄的光学手部追踪交互，优先打磨掌心触控，让玩家能在 VR 里不拿起手柄就回复消息。

当前预览版仍是手柄版，以上功能尚未随本版发布。

## 主要功能

- **空间键盘**：双手独立光标、按键高亮、声音与震动反馈、长按连发，以及可拖动并保存的空间位置。
- **桌面触控板**：转腕移动鼠标，支持点击、拖动、滚动和轻触摇杆后的惯性翻页。
- **Windows 输入法**：同步输入预览与系统候选词，已适配微软拼音、搜狗拼音和百度输入法。
- **两种键盘布局**：标准 QWERTY 与可选的 13 键双字母布局，支持拼写推断与主动纠错。
- **VRChat Chatbox**：通过本机 OSC 发送消息，支持草稿模式与正在输入提示。
- **手感个性化**：通过无级滑块调节转腕灵敏度，支持滤波、上下方向、按键预测、滚动方式与手柄键位设置。

## 系统要求与兼容性

| 项目 | 当前支持 |
| --- | --- |
| 操作系统 | Windows 64 位 |
| VR 运行时 | SteamVR（OpenVR） |
| 默认手柄绑定 | Oculus Touch、Valve Index（Knuckles） |
| 第三方桌面 | XSOverlay、OVR Toolkit |
| 源码运行 | Python 3.12，Windows x64 |
| VRChat Chatbox | 在 VRChat 中开启 OSC |

其他手柄可能需要在 SteamVR 控制器绑定中调整。电容轻触功能需要手柄及其绑定提供相应的触摸信号。当前主要以 Touch 系列手柄为实机开发环境，设备与应用兼容性仍在验证。当前界面根据系统中是否安装微软雅黑字体选择中文或英文标签。

## 开始使用

1. 启动 SteamVR，连接头显和手柄。
2. 下载发行包 `SpatialInput-Win64.zip`，完整解压后运行 `SpatialInput.exe`。请保留同目录的 `_internal`。
3. 打开 XSOverlay 或 OVR Toolkit 的桌面。射线指向窗口后用同手扳机单击，进入输入模式。
4. 将射线移开，双手放在舒适的位置。握住 Grab 并转动手腕操作鼠标，点击桌面输入框即可唤出空间键盘。
5. 指向空白处双击扳机，回到游戏模式。

初次启动默认处于游戏模式，键盘会在进入输入模式后唤出。

### 默认操作

| 动作 | 功能 |
| --- | --- |
| 握住任意手的 Grab 并转腕 | 移动光标 |
| 同手 Grab + 扳机 | 左键或键盘输入 |
| 右手 Grab + B | 鼠标右键 |
| 轻触右摇杆并上下转腕 | 页面滚动，松开后惯性翻页 |
| 推动右摇杆 | 摇杆滚轮 |
| 短按右摇杆 | 唤出或收起键盘，视当前输入状态而定 |
| 同时长按两个摇杆约 0.55 秒 | VRChat Chatbox |
| 松开 Grab，指向空白处双击扳机 | 返回游戏模式 |

可以在键盘的设置中修改绑定。在 13 键布局中，每颗双字母键点一次，选择系统推荐的拼写后继续输入。VRChat 中开启 OSC 后，Chatbox 默认按回车发送，也可在设置中切换到草稿确认模式。

完整操作说明见 [使用指南](docs/使用说明.txt)。

## 技术架构

SpatialInput 将设备采样、运动计算、键盘逻辑、Windows 输出和 SteamVR 渲染分别放在独立模块中，以便调整输入算法或接入新的手柄适配器。

```mermaid
flowchart TD
    A[SteamVR 控制器与动作绑定] --> B[InputFrame / InputProvider]
    B --> C[转腕运动与滤波]
    C --> D[输入焦点与手势路由]
    D --> E[空间键盘]
    D --> F[桌面触控板]
    E --> G[Windows UI Automation / SendInput]
    F --> G
    E --> H[VRChat OSC]
    E --> I[SteamVR 键盘图层与 D3D11 纹理]
```

| 模块 | 职责 |
| --- | --- |
| [spatial_input.py](spatial_input.py) | 设备无关的手柄输入帧与 `InputProvider` 接口 |
| [steamvr_input.py](steamvr_input.py)、[steamvr_frames.py](steamvr_frames.py) | SteamVR 动作、位姿、按键状态与采样适配 |
| [wrist_motion.py](wrist_motion.py)、[cursor_motion.py](cursor_motion.py) | 相对转腕位移、速度增益、滤波与点击防偏 |
| [controller_bindings.py](controller_bindings.py)、[overlay_routing.py](overlay_routing.py) | 控制器改绑、桌面与游戏输入状态、焦点仲裁 |
| [keyboard_input.py](keyboard_input.py)、[keyboard_model.py](keyboard_model.py)、[paired_keys.py](paired_keys.py) | 键盘命中、文本状态和 13 键拼写推断 |
| [desktop_input.py](desktop_input.py)、[desktop_mouse.py](desktop_mouse.py) | Windows UI Automation 同步及键鼠输出 |
| [keyboard_overlay.py](keyboard_overlay.py)、[overlay_d3d11.py](overlay_d3d11.py) | 键盘图层与持久 D3D11 纹理 |
| [vrchat_input.py](vrchat_input.py) | 本机 OSC Chatbox 消息与输入状态 |

### 输入模型

握持时记录手柄朝向，后续用相对旋转增量更新光标。设转腕跨度为 θ，面板或主屏宽度为 W，基础增益为 `W / radians(θ)`。键盘设置中的灵敏度无级滑块可在 12°–90° 范围内调节，支持小数角度，默认 36°。角度越小，光标越灵敏。键盘与触控板共用跨度，拖动预览，松手应用并保存。实际运动还应用动态速度增益与时间相关滤波，并在扳机点击时利用近期轨迹减少按压偏移。

输入采样使用单调时间戳，处理追踪丢失、焦点切换和重定位。键盘与触控板共用运动计算。系统输入通过 Windows UI Automation 确认可写目标，并使用 Win32 SendInput 发出键鼠事件。13 键拼写排序使用本地词表和紧凑的拼音 N-gram 数据。

主要依赖为 pyopenvr、Pillow、comtypes 和 websocket-client，版本见 [requirements.txt](requirements.txt)。

## 从源码运行

使用 Windows x64 的 Python 3.12。在仓库根目录运行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe spatial_keyboard.py --self-test
.\.venv\Scripts\python.exe spatial_keyboard.py
```

也可以在安装依赖后双击 `start-keyboard.cmd`。常用启动参数如下。

| 参数 | 用途 |
| --- | --- |
| `--target practice` | 本地键盘练习 |
| `--layout paired` | 13 键布局 |
| `--wrist-span 36` | 临时指定转腕跨度 |
| `--filter-level 3` | 临时调整滤波（0–5） |
| `--independent` | 无第三方桌面时使用 Windows 输入框唤出键盘 |
| `--shared` | 保持普通 SteamVR 输入优先级 |
| `--input-timing` | 每约 5 秒报告活跃输入循环的频率及耗时 |
| `--self-test` | 离线检查依赖、绑定、界面渲染与 Windows UI Automation |

完整参数可通过 `spatial_keyboard.py --help` 查看。

### 构建 Windows 发行包

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
.\.venv\Scripts\python.exe tools/package_controller.py
```

构建结果位于 `dist/SpatialInput-Win64.zip`。脚本调用 PyInstaller 生成独立运行目录，附带必要资源与第三方许可证，并在临时目录解压执行启动自检。自检不需要启动 SteamVR。

### 本地数据

发行版设置存储于 `%LOCALAPPDATA%\SpatialInput`，源码运行时存储于仓库目录。可自定义键盘主题位于 [themes/default/keyboard.json](themes/default/keyboard.json)。13 键的拼写记忆默认关闭，开启后保存于本机并可从设置清除。VRChat OSC 消息仅发送至本机 `127.0.0.1:9000`。

## 项目状态与贡献

SpatialInput 目前处于早期试用阶段。不同设备、Windows 应用及输入法的兼容性仍需实际验证。特别欢迎手感、误触、操作疲劳、低帧率体验和输入速度方面的反馈。

提交问题时，建议附上：

- SpatialInput 版本、Windows 与 SteamVR 版本。
- 头显、手柄型号及使用的第三方桌面。
- 可复现步骤、预期行为与实际结果。
- 若涉及手感，附当前转腕跨度、滤波档位及键位设置。

贡献代码或主题时，请说明改动的行为、测试方法与影响范围。

## 许可证

SpatialInput 公开源码采用 [MIT 许可证](LICENSE)，允许使用、修改及商业分发，需保留版权及许可声明。

第三方软件与数据仍遵循其各自的许可证。完整依赖、拼音数据来源及归属信息见 [第三方声明](THIRD_PARTY_NOTICES.md)。Windows 发行包随附项目许可证及第三方许可文本。

## 致谢

感谢 OpenVR、pyopenvr、Pillow、comtypes、websocket-client、jieba 和 pypinyin 的开发者及贡献者，以及参与测试和反馈的 VR 社区。
