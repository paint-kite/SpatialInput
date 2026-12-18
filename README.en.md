# SpatialInput

English | [简体中文](README.md)

### Exploring new ways to interact with spatial computing

**Use your VR controllers without having to keep pointing them at the screen.**

SpatialInput is an experimental input system for SteamVR. Small wrist movements let you move a cursor, interact with your desktop, and type on a spatial keyboard while resting your hands on your lap, on an armrest, or wherever feels comfortable.

Traditional VR ray interaction requires you to aim your controller at a target. SpatialInput uses relative wrist rotation to move a cursor. Hold a grip button, turn your wrist slightly, and use the trigger to click or type. Release the grip to keep the cursor in place, reposition your hand, and resume movement whenever you like.

Our goal is to make everyday desktop interaction and text input in VR feel more natural and comfortable during extended sessions.

> [!IMPORTANT]
> **Windows administrator windows: prefer running the target app without elevation.** Windows blocks a non-elevated SpatialInput process from sending keyboard and mouse input to elevated windows. Close the target app and reopen it normally if possible. Only if the target must run as administrator, exit SpatialInput, then right-click `SpatialInput.exe` and select **Run as administrator**. Close it when finished and launch it normally next time.

## In development

- **Glide typing:** We’re refining how the keyboard recognizes a continuous swipe across letters, with a focus on accuracy and responsiveness at low frame rates.
- **Hand-tracking controls:** A future update is planned to add interactions designed for optical hand tracking, starting with palm touch controls so players can reply in VR without picking up a controller.

The current preview is controller-only. These features are not included in this build.

## Features

- **Spatial keyboard** — independent cursors for both hands, key highlighting, haptic and audio feedback, key repeat, and a movable keyboard with persistent positioning.
- **Desktop touchpad** — wrist-controlled mouse movement, clicking, dragging, scrolling, and inertial scrolling using thumbstick touch.
- **Windows input methods** — text preview and system candidate suggestions, with existing support for Microsoft Pinyin, Sogou Pinyin, and Baidu IME.
- **Two keyboard layouts** — standard QWERTY and an experimental 13-key layout with paired letters, spelling suggestions, and manual correction.
- **VRChat Chatbox** — message sending through local OSC, draft mode, and a typing indicator.
- **Customizable controls** — continuous wrist sensitivity slider, smoothing, vertical direction, predictive key targeting, scroll behavior, and controller bindings.

## Requirements and compatibility

| Component | Current support |
| --- | --- |
| Operating system | 64-bit Windows |
| VR runtime | SteamVR (OpenVR) |
| Bundled controller bindings | Oculus Touch and Valve Index (Knuckles) |
| Third-party desktops | XSOverlay and OVR Toolkit |
| Running from source | Python 3.12 on Windows x64 |
| VRChat Chatbox | OSC enabled in VRChat |

Other controllers may require custom bindings in SteamVR. Capacitive touch features require the controller and its bindings to expose touch events. Development has primarily used Touch-series controllers. Broader hardware and application compatibility is still being evaluated. The interface currently selects Chinese labels when the Microsoft YaHei font is available and English labels otherwise.

## Getting started

1. Start SteamVR and connect your headset and controllers.
2. Download the `SpatialInput-Win64.zip` release archive, extract the entire folder, and launch `SpatialInput.exe`. Keep the adjacent `_internal` folder.
3. Open a desktop in XSOverlay or OVR Toolkit. Point at its window and press the trigger on the same controller to enter input mode.
4. Move the ray away and rest your hands comfortably. Hold Grab and rotate your wrist to move the mouse. Click a desktop text field to bring up the keyboard.
5. Point at empty space and double-press the trigger to return to game mode.

SpatialInput starts in game mode. The keyboard appears after you enter input mode and request text input.

### Default controls

| Action | Function |
| --- | --- |
| Hold Grab on either controller and rotate your wrist | Move the cursor |
| Grab + trigger on the same controller | Left-click or type |
| Right Grab + B | Right-click |
| Touch the right thumbstick and rotate your wrist vertically | Scroll with inertia on release |
| Move the right thumbstick | Scroll wheel |
| Briefly press the right thumbstick | Show or hide the keyboard, depending on the input state |
| Hold both thumbsticks for about 0.55 seconds | VRChat Chatbox |
| Release Grab, point at empty space, and double-press trigger | Return to game mode |

Bindings can be changed in the keyboard settings. With the 13-key layout, press each paired-letter key once and select a suggested spelling to continue typing. For VRChat, enable OSC in the game. Enter sends a message by default, and you can switch to draft mode in the settings if you prefer to confirm messages in-game.

A more detailed [usage guide](docs/使用说明.txt) is available in Chinese.

## Technical architecture

SpatialInput separates device sampling, motion processing, keyboard logic, Windows input, and SteamVR rendering. This makes it easier to refine input algorithms or integrate new controller adapters.

```mermaid
flowchart TD
    A[SteamVR controllers and action bindings] --> B[InputFrame / InputProvider]
    B --> C[Wrist motion and filtering]
    C --> D[Focus and gesture routing]
    D --> E[Spatial keyboard]
    D --> F[Desktop touchpad]
    E --> G[Windows UI Automation / SendInput]
    F --> G
    E --> H[VRChat OSC]
    E --> I[SteamVR keyboard layers and D3D11 textures]
```

| Module | Responsibility |
| --- | --- |
| [spatial_input.py](spatial_input.py) | Device-independent controller input frames and the `InputProvider` interface |
| [steamvr_input.py](steamvr_input.py), [steamvr_frames.py](steamvr_frames.py) | SteamVR actions, poses, button states, and sampling adapter |
| [wrist_motion.py](wrist_motion.py), [cursor_motion.py](cursor_motion.py) | Relative wrist motion, dynamic gain, filtering, and trigger-click stabilization |
| [controller_bindings.py](controller_bindings.py), [overlay_routing.py](overlay_routing.py) | Controller remapping, desktop and game input states, and focus arbitration |
| [keyboard_input.py](keyboard_input.py), [keyboard_model.py](keyboard_model.py), [paired_keys.py](paired_keys.py) | Keyboard hit testing, text state, and paired-key spelling inference |
| [desktop_input.py](desktop_input.py), [desktop_mouse.py](desktop_mouse.py) | Windows UI Automation synchronization and keyboard/mouse output |
| [keyboard_overlay.py](keyboard_overlay.py), [overlay_d3d11.py](overlay_d3d11.py) | Keyboard layers and persistent Direct3D 11 textures |
| [vrchat_input.py](vrchat_input.py) | Local OSC Chatbox transport and typing state |

### Motion and input model

When the move button is held, the controller's orientation establishes a reference for subsequent relative rotation. Given a wrist span θ and a panel or primary display width W, the base cursor gain is `W / radians(θ)`. The sensitivity slider in the keyboard settings supports fractional angles from 12° to 90°, with a default of 36°. Smaller angles produce more sensitive cursor motion. The keyboard and touchpad share this setting, previewing changes while dragging and applying and saving them on release. Dynamic velocity gain and time-based smoothing further shape the motion, while recent movement history helps compensate for unintended controller movement during trigger presses.

Input frames carry monotonic timestamps. The runtime handles tracking loss, focus changes, and tracking-origin resets. The keyboard and touchpad share the motion calculation. Windows UI Automation is used to identify editable fields and read text state, while Win32 SendInput performs keyboard and mouse output. Paired-key spelling inference uses a local lexicon and compact Pinyin N-gram data.

The main dependencies are pyopenvr, Pillow, comtypes, and websocket-client. Pinned runtime versions are listed in [requirements.txt](requirements.txt).

## Running from source

Use 64-bit Python 3.12 on Windows. Run these commands from the repository root.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe spatial_keyboard.py --self-test
.\.venv\Scripts\python.exe spatial_keyboard.py
```

After installing dependencies, you can also launch SpatialInput with `start-keyboard.cmd`.

### Command-line options

| Option | Description |
| --- | --- |
| `--target practice` | Open the local keyboard practice mode |
| `--layout paired` | Use the 13-key layout |
| `--wrist-span 36` | Temporarily set the wrist span in degrees |
| `--filter-level 3` | Temporarily set smoothing (0–5) |
| `--independent` | Allow a Windows text field to open the keyboard without a third-party desktop |
| `--shared` | Keep normal SteamVR input priority |
| `--input-timing` | Report active input-loop rates and timing approximately every five seconds |
| `--self-test` | Check dependencies, bindings, UI rendering, and Windows UI Automation offline |

Run `spatial_keyboard.py --help` for the full list.

### Building the Windows release

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
.\.venv\Scripts\python.exe tools/package_controller.py
```

The output archive is `dist/SpatialInput-Win64.zip`. The packaging script uses PyInstaller to build a standalone directory, includes required resources and third-party licenses, extracts the archive into an isolated temporary directory, and runs the startup self-test. SteamVR does not need to be running for the self-test.

### Local data

Packaged builds store settings in `%LOCALAPPDATA%\SpatialInput`. Source runs store settings in the repository directory. The default keyboard theme is defined in [themes/default/keyboard.json](themes/default/keyboard.json). Optional spelling history for the 13-key layout is off by default, stored locally when enabled, and can be cleared from the settings. VRChat OSC messages are sent to `127.0.0.1:9000`.

## Project status and contributing

SpatialInput is in early testing. Compatibility across controllers, Windows applications, and input methods still needs real-world verification. Feedback on input feel, missed clicks, fatigue, low-frame-rate behavior, and typing speed is especially welcome.

When reporting an issue, please include:

- Your SpatialInput version, Windows version, and SteamVR version.
- Your headset, controller model, and third-party desktop application.
- Steps to reproduce the issue, the expected behavior, and what actually happened.
- For motion-related feedback, your wrist span, smoothing level, and controller bindings.

For code or theme contributions, describe the behavior you changed, how you tested it, and which features it affects.

## License

SpatialInput's published source code is licensed under the [MIT License](LICENSE). It allows use, modification, and commercial distribution with the original copyright and license notice preserved.

Third-party software and data retain their respective licenses. See [Third-party notices](THIRD_PARTY_NOTICES.md) for component attribution and Pinyin data provenance. Windows releases include the project license and third-party license texts.

## Acknowledgements

Thanks to the developers and contributors of OpenVR, pyopenvr, Pillow, comtypes, websocket-client, jieba, and pypinyin, and to the VR community for testing and feedback.
