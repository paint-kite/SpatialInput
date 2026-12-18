"""Daily VR keyboard and desktop mouse entry point."""

import argparse
from contextlib import ExitStack
from dataclasses import replace
from time import perf_counter, sleep

import openvr
from openvr.error_code import OpenVRError, OverlayError_KeyInUse

from cursor_motion import Cursor
from overlay_runtime import ControllerReader
from desktop_input import DesktopInput
from desktop_mouse import DesktopMouse
from keyboard_actions import KeyboardActions
from keyboard_feedback import KeyFeedback
from keyboard_layout import DEFAULT, HANDS, LAYOUTS, SIZE, WIDTH, SCALE, load_theme
from keyboard_model import Preferences
from keyboard_input import DualInput
from keyboard_instance import keyboard_instance
from keyboard_overlay import KeyboardOverlay
from keyboard_sound import KeyboardSound
from motion_profile import MotionSettings, add_motion_options
from native_rays import DesktopPointer
from overlay_routing import ACTIVE_PRIORITY, InputRouter, StickHandoff, set_priority
from panel_rays import PanelRays, panel_outline
from spatial_input import InputProvider, motion_samples
from steamvr_frames import SteamVRFrames
from steamvr_input import SteamVRInput
from typing_session import VRCHAT_SCENE_APP
from vrchat_input import VrchatDraft
from windows_mouse import WindowsMouse
from xso_window import XsoWindow


class _InputTiming:
    """Aggregate active loop intervals and host work, excluding the sleep."""

    def __init__(self):
        self.mode = None

    def record(self, mode, start):
        if mode != self.mode or start - self.last > .25:
            self.mode = mode
            self.last = self.begin = start
            self.intervals = []
            self.work = []
            return
        self.intervals.append(start - self.last)
        self.last = start
        self.work.append(perf_counter() - start)
        elapsed = start - self.begin
        if elapsed >= 5:
            count = len(self.intervals)
            index = (95 * count - 1) // 100
            print(f"Input {mode}: {count/elapsed:.1f} Hz, "
                  f"interval p95 {1000*sorted(self.intervals)[index]:.1f} ms, "
                  f"work p95 {1000*sorted(self.work)[index]:.1f} ms, "
                  f"gaps >65 ms {sum(dt > .065 for dt in self.intervals)}", flush=True)
            self.begin = start
            self.intervals.clear()
            self.work.clear()


def _desktop_tools(stack):
    desktop = stack.enter_context(DesktopInput())
    chat = VrchatDraft()
    stack.callback(chat.close)
    return desktop, chat


def _cursor_key(value):
    hand, _, key = value.partition("=")
    if hand not in HANDS or not key.strip():
        raise argparse.ArgumentTypeError("expected left=OVERLAY_KEY or right=OVERLAY_KEY")
    return hand, key.strip()


def self_test():
    """Exercise the runtime dependencies without starting a VR or input session."""
    from hashlib import sha1
    import json
    import comtypes.client
    from keyboard_panel import extension, panel, top_bar
    from keyboard_model import KeyboardModel
    from motion_profile import MotionProfile
    from steamvr_input import APP_KEY, ROOT

    app = json.loads((ROOT / "spatial_input.vrmanifest").read_text(encoding="utf-8"))["applications"][0]
    actions = json.loads((ROOT / app["action_manifest_path"]).read_text(encoding="utf-8"))
    controllers = set()
    for item in actions["default_bindings"]:
        binding = json.loads((ROOT / item["binding_url"]).read_text(encoding="utf-8"))
        if (app["app_key"] != APP_KEY or binding["app_key"] != APP_KEY
                or binding["controller_type"] != item["controller_type"]
                or not all(group["name"] in binding["bindings"] for group in actions["action_sets"])):
            raise ValueError(f"Invalid SteamVR binding: {item['binding_url']}")
        controllers.add(item["controller_type"])
    if not {"oculus_touch", "knuckles"} <= controllers:
        raise ValueError("Missing SteamVR controller bindings")
    print("OK  OpenVR library, actions and controller bindings")

    for layout in LAYOUTS:
        panel(False, layout=layout)
        model = KeyboardModel(Preferences(layout=layout))
        for side in (None, "settings", "keys", "bind_keys", "bind_scroll", "bind_shortcuts"):
            for inverted in (False, True):
                extension(DEFAULT, model, MotionProfile(invert_y=inverted), side=side)
    for mode in ("send", "draft"):
        model = KeyboardModel(Preferences(vrchat_mode=mode))
        top_bar("vrchat", "abc", model, "settings")
        extension(DEFAULT, model, MotionProfile(), "vrchat", side="settings")
    print("OK  Keyboard layouts, theme, fonts and Chatbox panels")

    # XSOverlay uses SHA-1 during the local WebSocket handshake.
    sha1(b"offline").digest()
    window = XsoWindow(None)
    window._receive({"command": "UpdateLayoutModeState", "rawData": True})
    if not window.layout_open():
        raise ValueError("XSOverlay layout event failed")
    print("OK  XSOverlay layout event (offline)")

    uia = comtypes.client.GetModule("UIAutomationCore.dll")
    automation = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
    if not automation.ControlViewWalker:
        raise OSError("Windows UI Automation unavailable")
    print("OK  Windows UI Automation")


def run(args, *, provider: InputProvider | None = None):
    saved = Preferences.load()
    overrides = {key: getattr(args, key) for key in ("layout", "scroll", "steps_per_turn", "invert_scroll")
                 if getattr(args, key, None) is not None}
    prefs = replace(saved, **overrides)
    theme = DEFAULT
    if getattr(args, "theme", None):
        try:
            theme = load_theme(args.theme)
        except (OSError, ValueError) as exc:
            print(f"Using default keyboard theme: {exc}", flush=True)
    motion = MotionSettings(args)
    settings = Cursor(motion=motion.active)
    controls = DualInput(settings, prefs, theme)
    method = "controller"
    target = None
    mode = args.target
    with ExitStack() as stack:
        desktop, chat = _desktop_tools(stack) if mode == "auto" else (None, None)
        source = SteamVRInput("both", overlay=True, chatbox=True, pointer=True, touchpad=True)
        stack.callback(source.close)
        sound = KeyboardSound()
        stack.callback(sound.close)
        controls.feedback = KeyFeedback(source.pulse, sound.play)
        if provider is None:
            provider = SteamVRFrames(source, method, reader=ControllerReader(source))
        last_tracking = None
        last_epoch = None
        board = KeyboardOverlay(stack, source.overlay, theme, source.system)
        pointer = DesktopPointer(source.overlay, getattr(args, "native_cursor", ()))
        panels = PanelRays(source.overlay, getattr(args, "panel_key", ()))
        window = (stack.enter_context(XsoWindow(source.overlay))
                  if mode == "auto" and not args.independent else None)
        practice_window = None
        practice_source = None
        last_status = None
        bindings = prefs.bindings
        mouse = DesktopMouse(WindowsMouse(), scroll_mode=prefs.scroll, steps_per_turn=prefs.steps_per_turn,
                             invert_scroll=prefs.invert_scroll, motion=motion.active, bindings=bindings)
        actions = KeyboardActions(controls, saved, mouse, desktop, chat, source.scene_app_key)
        stack.callback(actions.close)
        stack.callback(mouse.release)
        router = InputRouter(mode, HANDS, desktop, mouse, bindings)
        configure = getattr(source, "configure_controls", None)

        def prepare_controls(pad, keyboard):
            requested = bindings.requested(pad, keyboard and method == "controller")
            if configure:
                configure(requested)
            return pad and ("right", "b") in requested

        def desktop_panels():
            # Only query geometry when pinning. A paused keyboard stays world-fixed.
            if not target or target.kind != "desktop" or router.owner in (None, "independent"):
                return None
            handles = ()
            if router.owner == "xso" and window:
                handles = (window.active_handle,)
            elif router.owner == "panel":
                handles = panels.visible.values()
            return tuple(points for h in handles if h and (points := panel_outline(source.overlay, h)))

        controls.placement.desktop_panels = desktop_panels
        sticks = StickHandoff()
        paused = False
        unavailable = False
        start = perf_counter()
        timing = _InputTiming() if getattr(args, "input_timing", False) else None
        event = openvr.VREvent_t()
        scene = None
        next_scene = 0
        hint = ("Local practice only. Settings > Switch to desktop enables real input after confirmation."
                if mode == "practice" else f"Overlay focus: {bindings.focus_button}; "
                f"{bindings.label('BIND_FOCUS', chinese=False)} to game. "
                f"VRChat hold: {bindings.label('BIND_CHAT', chinese=False)} ({prefs.vrchat_mode}).")
        print(f"Dual keyboard ready. Input {method}. Motion {motion.active.mode.upper()}. {hint} Ctrl+C exits.", flush=True)
        while True:
            now = perf_counter()
            t = now - start
            if args.seconds and t >= args.seconds:
                break
            while source.system.pollNextEvent(event):
                if event.eventType == openvr.VREvent_Quit:
                    source.system.acknowledgeQuit_Exiting()
                    return
                if event.eventType in (openvr.VREvent_StandingZeroPoseReset,
                                       openvr.VREvent_ChaperoneUniverseHasChanged):
                    provider.reset_origin()
            if t >= next_scene:
                current = source.scene_app_key()
                if current != scene:
                    actions.close()
                    router.stop_mouse()
                    controls.reset()
                    board.anchor = None
                    scene = current
                next_scene = t + 0.2
            dashboard = source.dashboard_open()
            layout = window is None or window.layout_open()
            native = pointer.sample(t, xso=layout)
            if mode == "practice" and controls.desktop_switch and practice_window is not None:
                # Remember a live Toolkit hit so the user can move off it to confirm.
                previous = practice_source
                if native.ovrt or (previous == "ovrt" and native.ovrt_connected):
                    practice_source = "ovrt"
                else:
                    practice_source = "xso" if practice_window.active() else None
                state = "ready" if practice_source else "waiting"
                if controls.desktop_switch != state or previous != practice_source:
                    controls.placement.cancel()
                    controls.desktop_switch = state
            panels.refresh(t)
            xso = window is None or window.active(ray=bool(native.xso), engaged=router.owner == "xso")
            # Toolkit retains invisible cursors even without a desktop. They keep
            # a clicked session alive, but must not block the VRChat chord by themselves.
            ovrt = bool(native.ovrt) or (router.owner == "ovrt" and native.ovrt_connected)
            available = {"xso": xso, "ovrt": ovrt, "other": native.other_available,
                         "panel": bool(panels.visible), "independent": args.independent}
            # During a surface swap retain only the intent to use the desktop.
            # Drop input immediately and never resume a previous edit or drag.
            suspended = (router.owner == "xso" and not xso and not router.sessions.chat_open
                         and window is not None and window.recovering())
            if suspended:
                router.sessions.close_desktop()
            elif router.owner and not available[router.owner]:
                print(f"Desktop input released ({router.owner} unavailable).", flush=True)
                router.stop_mouse()
                if not router.sessions.chat_open:
                    target = None
                    board.hide()
                    controls.reset()
                    board.anchor = None
                    paused = False
            # Idle outside VRChat without an interactive source. Keep listening
            # for layout changes, including the first ray before ActiveOverlay.
            if (not layout and not native.ovrt_connected and not any(available.values()) and not target
                    and scene != VRCHAT_SCENE_APP and not router.sessions.chat_open):
                if source.touchpad_active or any(item.nPriority for item in source.action_sets):
                    set_priority(source, keyboard=False, shortcuts=False, commit=True)
                router.reset_rays()
                sleep(.025)
                continue
            # A visible desktop alone must never take the game's stick clicks.
            pointing = native.paused
            exclusive = not (args.shared or dashboard or unavailable or suspended)
            # Only keep or lower existing priorities before sampling. Acquiring
            # them here could hide the game's final neutral sample for a frame.
            reserve = exclusive and router.mouse_enabled and bool(source.action_sets[1].nPriority)
            pad_actions = (router.mouse_enabled and target is None
                           and (bool(mouse.pressed) or not router.sessions.desktop_open())
                           and not (dashboard or unavailable or paused or pointing or suspended))
            capture = (exclusive and bool(source.action_sets[0].nPriority)
                       and bool((target and method == "controller") or pad_actions)
                       and not paused and not pointing)
            pad_actions = pad_actions and (args.shared or capture)
            pad_button = prepare_controls(pad_actions, target is not None)
            set_priority(source, keyboard=capture, shortcuts=reserve or capture, touchpad=pad_button)
            frame = provider.read(t)
            if last_epoch is not None and frame.epoch != last_epoch:
                actions.pause()
                mouse.release()
                router.disarm()
                router.reset_rays()
                controls.pause_input()
                board.anchor = None
                if desktop:
                    desktop.discard_pending(cancel_click=True, reset_pointer=True)
            last_epoch = frame.epoch
            typing = frame.for_method(method)
            # Physical navigation and shortcuts keep working. They cannot also type in hand mode.
            heading = frame.heading
            hands = motion_samples(typing if method == "controller" else frame.for_method("controller"))
            buttons = frame.buttons()
            for side, sample in hands.items():
                sample["stick_click"] = buttons.get(side)
            sticks_ready = sticks.ready(t, hands, captured=capture)
            unavailable = suspended or dashboard or heading is None or not (hands or typing.hands)
            ray_keyboard = board.keyboard_visible and method == "controller"
            rays = bindings.rays(hands)
            panel_hits = panels.hits(rays, controls.placement if ray_keyboard else None)
            xso_handle = window.active_handle if window and xso and not unavailable else None
            if xso_handle:
                native = pointer.with_xso_surface(t, native, xso_handle, hands, panel_hits)
                pointing = native.paused
            pointing = pointing or any(hit.key is not None for hit in panel_hits.values())
            blocked = unavailable or pointing
            action = None
            if mode == "auto":
                action = router.ray_action(t, rays, native=native, panels=panel_hits,
                                           unavailable=unavailable,
                                           busy=bool(controls.placement.holds or controls.space.hand or controls.filter_drag
                                                     or board.refresh_pending))
                if action == "game":
                    actions.close()
                    router.stop_mouse()
                    router.sessions.close_chat()
                    controls.reset()
                    board.hide()
                    board.anchor = target = None
                    desktop.watch(None)
                    paused = False
                    set_priority(source, keyboard=False, shortcuts=False, commit=True)
                    print("Game mode. Desktop input released.", flush=True)
                    continue
                if action:
                    if not router.mouse_enabled:
                        router.enter_mouse(action)
                        print(f"Input mode ({action}).", flush=True)
                    else:
                        router.owner = action
            access = mode == "practice" or router.mouse_enabled or args.independent
            desktop_source = ("independent" if args.independent else
                              next((name for name in ("xso", "ovrt", "other", "panel") if available[name]), None)
                              if mode == "auto" else None)
            # Leave the VRChat chord available when there is no desktop.
            game_with_desktop = not access and not router.sessions.chat_open and any(available.values())
            active, use_mouse = router.update(t, target, scene, buttons, hands,
                                              unavailable, blocked or game_with_desktop,
                                              ray_press=action in ("xso", "ovrt", "other"),
                                              desktop_available=access, desktop_source=desktop_source)
            # Keep the user's requested target, but don't focus the native chat
            # editor, type, scroll or tune the wrist span during the handoff.
            waiting = (not args.shared and not sticks_ready and
                       (router.mouse_enabled or (active is not None and method == "controller")))
            if waiting:
                blocked = True
                use_mouse = False
                mouse.release()
            # The native cursor owns input while pointing. Keep an existing keyboard live,
            # but don't reveal a newly focused editor until the ray leaves.
            read_only = ((pointing or waiting) and not unavailable and active is not None and active == target
                         and board.anchor is not None and board.keyboard_visible)
            if (pointing and not unavailable and not waiting and active is not None
                    and active.kind == "manual"):
                read_only = True
            if desktop and target != active and target and target.kind == "desktop":
                desktop.discard_pending()
            if active != target:
                if not active or not target or active.kind != target.kind:
                    board.anchor = None
                target = active
                controls.reset()
                board.hide()
            if desktop:
                watched = actions.watch(target, blocked=blocked)
                desktop.watch(watched if not blocked or read_only else None)
            if dashboard:
                status = "paused by SteamVR Dashboard"
            elif suspended:
                status = "waiting for XSOverlay desktop"
            elif not access and not target:
                status = ("game - click an overlay for input" if game_with_desktop else
                          "game - Chatbox shortcut ready" if scene == VRCHAT_SCENE_APP else "game")
            elif pointing:
                status = "overlay pointer - move rays off the desktop"
            elif waiting:
                status = "waiting for thumbsticks to return to centre"
            elif blocked:
                status = "waiting for headset or controller tracking"
            elif target:
                status = target.kind
            elif use_mouse:
                status = "touchpad"
            elif mode == "practice" or router.has_focus:
                status = "hidden - tap " + bindings.label("BIND_SHOW", chinese=False) + " to reopen"
            else:
                status = "waiting for a writable editor"
            if status != last_status:
                print(f"[{t:.1f}s] Keyboard: {status}", flush=True)
                last_status = status
            # Commit transitions immediately, including the first lost tracking
            # frame. Keep all priorities normal for the whole interruption.
            capture_now = not (args.shared or blocked) and bool((target and method == "controller") or use_mouse)
            reserve_now = not (args.shared or unavailable or waiting) and router.mouse_enabled
            if (capture, reserve or capture, pad_actions) != (capture_now, reserve_now or capture_now, use_mouse):
                set_priority(source, keyboard=capture_now, shortcuts=reserve_now or capture_now,
                             touchpad=prepare_controls(use_mouse, target is not None), commit=True)
            if not target:
                paused = blocked
                if use_mouse:
                    try:
                        mouse.update(t, heading, hands)
                    except OSError as error:
                        mouse.release()
                        mouse.report_error(error)
                    if timing:
                        timing.record("touchpad", now)
                sleep(max(0, now + (1 / 90 if use_mouse else 0.025) - perf_counter()))
                continue

            if blocked and not read_only:
                if not paused or board.keyboard_visible:
                    controls.reset()
                    if desktop:
                        desktop.discard_pending()
                board.hide()
                paused = True
                sleep(0.012)
                continue
            if read_only and not paused:
                controls.pause_input()
                actions.pause()
                if desktop:
                    desktop.discard_pending(keep_preview=True)
            paused = read_only

            if read_only and board.anchor is None:
                controls.placement.pin(frame.head)
                board.pin(controls.placement.pose)

            actions.observe(target)
            if board.refresh_pending:
                actions.typing.tick()
                # Never accept a tap against a layout or candidate page that
                # SteamVR has not presented yet. Retry only the newest state.
                controls.pause_input()
            if read_only or board.refresh_pending:
                board.draw(t, controls, target.kind, controls.model.caps, actions.preview(target.kind), {})
                sleep(0.012)
                continue

            if method == "controller":
                hands = bindings.motion(hands, pad=False)
            tokens = controls.consume(typing, board, mode=target.kind,
                                      controller_samples=hands if method == "controller" else None)
            if board.anchor is None:
                # A controller can still navigate when the selected hand source is missing.
                controls.placement.pin(frame.head)
                board.pin(controls.placement.pose)
            if target.kind == "practice" and "MODE_ACTION" in tokens and "HIDE" not in tokens:
                tokens = []
                controls.set_menu(None)
                if controls.desktop_switch is None:
                    if not args.independent and practice_window is None:
                        practice_window = stack.enter_context(XsoWindow(source.overlay))
                    practice_source = "independent" if args.independent else None
                    controls.desktop_switch = "ready" if args.independent else "waiting"
                    controls.placement.cancel()
                elif controls.desktop_switch == "ready":
                    mode = "auto"
                    window = practice_window
                    desktop, chat = _desktop_tools(stack)
                    # Start with a fresh draft. Practice text must never reach an app.
                    actions = KeyboardActions(controls, actions.saved, mouse, desktop, chat, source.scene_app_key)
                    stack.callback(actions.close)
                    router = InputRouter(mode, HANDS, desktop, mouse, bindings)
                    print("Desktop input enabled.", flush=True)
                    router.enter_mouse(practice_source)
                    controls.reset()
                    board.hide()
                    board.anchor = target = None
                    continue
            close = actions.process(tokens, target)
            if bindings != controls.model.prefs.bindings:
                bindings = controls.model.prefs.bindings
                mouse.set_bindings(bindings)
                router.set_bindings(bindings)
            if settings.motion != motion.active:
                mouse.set_motion(settings.motion)
                motion.update(settings.motion)
            if close:
                router.close(target)
                if capture_now:
                    set_priority(source, keyboard=False, shortcuts=reserve_now, commit=True)
                controls.reset()
                board.hide()
                board.anchor = None
                target = None
                continue
            board.draw(t, controls, target.kind, controls.model.caps, actions.preview(target.kind),
                       hands if method == "controller" else {})
            if timing:
                timing.record("keyboard", now)
            sleep(max(0, now + 1 / 90 - perf_counter()))


def launch(args):
    if args.self_test:
        return self_test()
    with keyboard_instance() as acquired:
        if acquired:
            try:
                return run(args)
            except OverlayError_KeyInUse:
                # Older builds can own the keyboard layers without a mutex.
                pass
        print("Spatial Keyboard is already running. Use the existing keyboard or close it before switching versions.",
              flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true",
                        help="Check dependencies offline without starting SteamVR or sending input")
    add_motion_options(parser)
    parser.add_argument("--target", choices=("auto", "practice"), default="auto")
    parser.add_argument("--seconds", type=float)
    parser.add_argument("--input-timing", action="store_true", help="Report active input loop timing every 5 seconds")
    parser.add_argument("--theme", metavar="FILE", help="Keyboard JSON theme override")
    parser.add_argument("--layout", choices=LAYOUTS)
    parser.add_argument("--scroll-mode", "--scroll", dest="scroll", choices=("vertical", "circular"))
    parser.add_argument("--steps-per-turn", type=int, choices=range(1, 121), metavar="1-120")
    parser.add_argument("--invert-scroll", action=argparse.BooleanOptionalAction, default=None,
                        help="Reverse the circular scroll direction")
    parser.add_argument("--shared", action="store_true", help="Keep normal SteamVR input priority")
    parser.add_argument("--independent", action="store_true", help="Allow desktop input without an overlay click")
    parser.add_argument("--native-cursor", type=_cursor_key, action="append", default=[],
                        metavar="HAND=KEY", help="Use a third-party per-hand SteamVR cursor overlay")
    parser.add_argument("--panel-key", action="append", default=[], metavar="KEY",
                        help="Register an interactive local SteamVR panel for tip-ray hit testing")
    try:
        launch(parser.parse_args())
    except KeyboardInterrupt:
        print("Stopped.")
    except (OpenVRError, OSError, ValueError) as exc:
        detail = str(exc).strip()
        parser.exit(1, f"Keyboard error: {type(exc).__name__}" + (f" - {detail}" if detail else "") + "\n")
