"""Build and test the Windows keyboard ZIP in a clean, temporary directory."""

import argparse
from importlib.metadata import distribution
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
APP = "SpatialInput"
GUIDE = "使用说明.txt"
DATA = ("spatial_input.vrmanifest", "actions.json", "binding_touch.json", "binding_index.json",
        "pinyin_ngram.bin",
        "themes/default/keyboard.json")
# Panels only draw in memory. XSOverlay uses a local ws:// connection, with
# Python's built-in SHA-1 for the WebSocket handshake.
UNUSED = ("tkinter", "PIL.ImageTk", "PIL._imagingtk", "PIL.ImageCms", "PIL._imagingcms",
          "PIL.AvifImagePlugin", "PIL._avif", "PIL.WebPImagePlugin", "PIL._webp",
          "ssl", "_ssl", "_hashlib")


def freeze(work):
    import comtypes.client

    # Generate the UIA wrappers before the dependency scan, not on the user's PC.
    comtypes.client.GetModule("UIAutomationCore.dll")
    dll = distribution("openvr").locate_file("openvr/libopenvr_api_64.dll")
    args = [sys.executable, "-m", "PyInstaller", "--onedir", "--console", "--noupx",
            "--name", APP, "--specpath", str(work), "--workpath", str(work / "build"),
            "--distpath", str(work / "out"), "--icon", str(ROOT / "tools" / "keyboard.ico"),
            "--add-binary", f"{dll}:openvr", "--hidden-import", "comtypes.gen.UIAutomationClient",
            "--hidden-import", "comtypes.gen.stdole"]
    for name in UNUSED:
        args.extend(("--exclude-module", name))
    for item in DATA:
        args.extend(("--add-data", f"{ROOT / item}:{Path(item).parent}"))
    subprocess.run([*args, str(ROOT / "spatial_keyboard.py")], cwd=ROOT, check=True)
    return work / "out" / APP


def include_docs(app):
    guide = (ROOT / "docs" / GUIDE).read_text(encoding="utf-8-sig")
    (app / GUIDE).write_text(guide, encoding="utf-8-sig", newline="\r\n")
    for document in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copyfile(ROOT / document, app / document)
    licenses = app / "licenses"
    licenses.mkdir()
    for library in ("OpenVR", "libffi", "expat", "jieba", "pypinyin", "mpdecimal", "zlib"):
        shutil.copyfile(ROOT / "docs" / f"{library}-LICENSE.txt", licenses / f"{library}.txt")
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", licenses / "Python.txt")
    for name in ("openvr", "Pillow", "comtypes", "websocket-client", "pyinstaller"):
        package = distribution(name)
        license_file = next(p for p in package.files if ".dist-info/" in str(p)
                            and p.name in ("LICENSE", "LICENSE.txt", "COPYING.txt"))
        shutil.copyfile(license_file.locate(), licenses / f"{name}-{package.version}.txt")


def check_zip(archive, work):
    from PyInstaller.archive.readers import pkg_archive_contents

    test = work / "解压测试 with spaces"
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        if [p for p in names if p.lower().endswith(".exe")] != [f"{APP}/{APP}.exe"]:
            raise ValueError("Expected one keyboard executable")
        if any(p.endswith(("-settings.json", "keyboard-position.json", ".py", ".cmd", ".log"))
               or "/captures/" in p for p in names):
            raise ValueError("Unexpected local files in package")
        required_notices = {f"{APP}/LICENSE", f"{APP}/THIRD_PARTY_NOTICES.md"}
        if not required_notices <= set(names):
            raise ValueError(f"Missing project notices: {required_notices - set(names)}")
        bundle.extractall(test)
    # Isolate the user's settings, COM cache and DLL search path during the smoke test.
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        env.pop(key, None)
    for key in ("LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
        (test / key).mkdir()
        env[key] = str(test / key)
    windows = Path(os.environ["SystemRoot"])
    env["PATH"] = os.pathsep.join(map(str, (windows / "System32", windows)))
    exe = test / APP / f"{APP}.exe"
    modules = set(pkg_archive_contents(exe))
    required = {"desktop_input", "desktop_mouse", "vrchat_input", "keyboard_panel",
                "comtypes.gen.UIAutomationClient", "xso_window", "steamvr_frames"}
    extra = {"probe", "gestures", "cursor_demo", "cursor_panel", "preview_keyboard",
             "wheel_demo", "wheel_layout", "wheel_overlay", "wheel_panel",
             "steamvr_skeleton", "pinch_motion", "keyboard_touch", "wrist_overlay"}
    if not required <= modules or extra & modules:
        raise ValueError(f"Missing modules {required - modules}, unexpected modules {extra & modules}")
    subprocess.run([exe, "--self-test"], cwd=test, env=env, timeout=45, check=True)
    if not (test / "LOCALAPPDATA" / APP).is_dir():
        raise ValueError("Missing per-user settings directory")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        parser.error("Use 64-bit Windows Python")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="keyboard-") as directory:
        work = Path(directory)
        app = freeze(work)
        include_docs(app)
        archive = work / f"{APP}-Win64.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
            for path in sorted(app.rglob("*")):
                if path.is_file():
                    bundle.write(path, path.relative_to(app.parent))
        check_zip(archive, work)
        destination = output / archive.name
        shutil.copyfile(archive, destination)
        print(f"Verified {destination} ({destination.stat().st_size / 1024**2:.2f} MiB)")


if __name__ == "__main__":
    main()
