# Third-party notices / 第三方声明

SpatialInput's original source code is licensed under the MIT License. Third-party software, bundled libraries and derived data retain their applicable upstream terms and copyright notices.

SpatialInput 自有源码采用 MIT 许可证。第三方软件、随包发布的库及衍生数据保留各自适用的上游许可证和版权声明。

## Runtime dependencies / 运行依赖

| Component / 组件 | Version / 版本 | License / 许可 | Use and upstream / 用途及上游 |
| --- | --- | --- | --- |
| Valve OpenVR SDK | DLL distributed with pyopenvr 2.12.1401 | BSD-3-Clause | [Valve OpenVR](https://github.com/ValveSoftware/openvr) — SteamVR runtime API / SteamVR 运行时接口 |
| pyopenvr | 2.12.1401 | BSD-3-Clause | [pyopenvr](https://github.com/cmbruns/pyopenvr) — Python bindings / Python 绑定 |
| Pillow | 13.0.0 (Python 3.12), 12.2.0 (optional Python 3.10 environment) | MIT-CMU, with additional bundled-library notices | [Pillow](https://github.com/python-pillow/Pillow) — keyboard rendering / 键盘渲染 |
| comtypes | 1.5.0 | MIT | [comtypes](https://github.com/enthought/comtypes) — Windows COM and UI Automation |
| websocket-client | 1.8.0 | Apache-2.0 | [websocket-client](https://github.com/websocket-client/websocket-client) — local XSOverlay integration / 本机 XSOverlay 通信 |

Versions are pinned in the source requirements. The Windows package copies the full license text from each installed distribution, including Pillow's bundled-library notices. In the source checkout the OpenVR SDK notice is in the docs directory.

依赖版本见源码 requirements.txt。Windows 发行包复制各安装包的完整许可文本，包括 Pillow 随附的底层库声明。源码中的 OpenVR SDK 许可位于 docs 目录。

## Bundled Python runtime / 随包 Python 运行环境

The current Windows x64 build uses CPython 3.12.14. The release includes Python's own license and notices, together with supplemental upstream notices for native libraries used by that runtime.

当前 Windows x64 构建使用 CPython 3.12.14，发行包附带 Python 自身的许可证与声明以及运行时依赖库的补充通知。

| Component / 组件 | License and upstream / 许可及上游 |
| --- | --- |
| CPython 3.12.14 | [Python Software Foundation license and bundled notices](https://docs.python.org/3.12/license.html) |
| libffi | [MIT](https://github.com/libffi/libffi), notice included / 已附许可 |
| Expat | [MIT](https://github.com/libexpat/libexpat), notice included / 已附许可 |
| bzip2 | [bzip2 license](https://sourceware.org/bzip2/), included in CPython's license / CPython 许可中已包含 |
| libmpdec 2.5.1 | [BSD-2-Clause in CPython's vendored source](https://github.com/python/cpython/blob/v3.12.14/Modules/_decimal/libmpdec/mpdecimal.h), notice included / 已附许可 |
| zlib 1.3.2 | [zlib license](https://zlib.net/zlib_license.html), notice included / 已附许可 |
| liblzma | [XZ Utils licensing](https://tukaani.org/xz/#licensing), core code released as public domain in older releases and 0BSD in recent releases. The bundled Python extension does not expose its exact library version. / 上游旧版核心为公有领域，新版为 0BSD，当前 Python 扩展没有公开其精确版本。 |

Microsoft Windows runtime redistributable DLLs may also be present. These components remain subject to their original Microsoft terms. Windows, SteamVR, and third-party desktop applications used through their interfaces are separate products.

Microsoft Windows 运行时 DLL 可能随包提供，仍适用 Microsoft 原有条款。Windows、SteamVR 及通过接口交互的第三方桌面软件为独立产品。

## Build tools / 构建工具

| Component / 组件 | Version / 版本 | License / 许可 | Upstream / 上游 |
| --- | --- | --- | --- |
| PyInstaller | 6.22.3 | GPL-2.0-or-later with its special bundling exception; certain files Apache-2.0 | [PyInstaller licensing](https://pyinstaller.org/en/stable/license.html) |

PyInstaller is used to create the standalone Windows application. Its bundling exception permits the generated application to use SpatialInput's MIT license, subject to the licenses of the application's dependencies. The build includes the installed PyInstaller licensing text.

PyInstaller 用于生成独立 Windows 应用，其打包例外允许生成的应用采用 SpatialInput 的 MIT 许可证，同时遵守应用依赖的各自许可。发布包附带安装版本的 PyInstaller 许可文本。

## Pinyin data / 拼音数据

The bundled `pinyin_ngram.bin` is a generated statistical resource used for paired-key spelling inference. It is derived from the following upstream components.

随包提供的 `pinyin_ngram.bin` 是用于双字母按键拼写推断的生成统计资源，其数据来源如下。

| Component / 组件 | Version / 版本 | License / 许可 |
| --- | --- | --- |
| [jieba](https://github.com/fxsjy/jieba) dictionary (`dict.txt`) | 0.42.1 | MIT — Copyright (c) 2013 Sun Junyi |
| [pypinyin](https://github.com/mozillazg/python-pinyin) | 0.55.0 | MIT — Copyright (c) 2016 mozillazg, 闲耘 |

The generator reads word frequencies from jieba, converts words to Mandarin syllables with pypinyin, accumulates word-internal bigram and trigram frequencies, then quantizes and encodes the resulting scores. The generation-only dependencies are optional for development and the runtime uses the resulting binary data.

生成器读取 jieba 词频，经 pypinyin 转换为普通话拼音，统计词内二元及三元音节频次，再量化并编码为分数数据。生成所需依赖仅用于开发，日常运行读取生成后的二进制文件。

To reproduce the data from the repository root / 可在仓库根目录通过以下方式重新生成数据：

```powershell
.\.venv\Scripts\python.exe -m pip install jieba==0.42.1 pypinyin==0.55.0
.\.venv\Scripts\python.exe tools/build_pinyin_ngram.py
```

Original notices accompany the source and Windows archives. The additional third-party notices are not superseded by SpatialInput's MIT license.

原始许可随源码及 Windows 发行包提供。SpatialInput 的 MIT 许可不会取代上述第三方声明。

## Acknowledgements / 致谢

Thanks to Valve and the pyopenvr contributors for the OpenVR interface, the Pillow and comtypes teams for Windows rendering and accessibility tooling, the websocket-client project for local integration, and the jieba and pypinyin contributors for the Chinese language resources.

感谢 Valve、pyopenvr、Pillow、comtypes、websocket-client、jieba 和 pypinyin 的开发者及贡献者。

XSOverlay, OVR Toolkit and VRChat are supported through their respective interfaces. Their application names are used to identify compatibility integrations. The products themselves are distributed separately by their respective developers.

SpatialInput 通过各自接口与 XSOverlay、OVR Toolkit 和 VRChat 配合运行。相关名称用于标识兼容对象，这些产品由各自开发者独立发行。
