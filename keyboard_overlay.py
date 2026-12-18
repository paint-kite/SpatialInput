"""SteamVR texture lifetime, placement and presentation of keyboard layers."""

from contextlib import suppress
from math import hypot
from ctypes import create_string_buffer
from time import monotonic

import openvr
from openvr.error_code import (OverlayError, OverlayError_InvalidTexture, OverlayError_RequestFailed,
                               OverlayError_TextureAlreadyLocked, OverlayError_TimedOut)

from overlay_d3d11 import D3D11Textures
from keyboard_feedback import available
from keyboard_layout import (BIND_PAGES, DEFAULT, HANDS, HEADER, MENU_SIZE, MENU_X, PANEL_TOP, SCALE, SIDE_RECT,
                             SIDE_SIZE, SIDE_X, SIZE, TOOL_HEIGHT, WIDTH)
from keyboard_panel import panel, top_bar, extension, option_panel, reticle, ray_dot, outline_shape, outline_sheet


class KeyboardOverlay:
    def __init__(self, stack, api, theme=DEFAULT, system=None):
        self.stack = stack
        self.api = api
        self.theme = theme
        self.gpu = None
        self.retry_at = {}
        self.refresh_pending = False
        if system is not None:
            try:
                self.gpu = D3D11Textures(system.getDXGIOutputInfo())
                # Register first so all overlays are destroyed before the device.
                stack.callback(self.gpu.close)
            except OSError as exc:
                print(f"Keyboard using raw textures: {exc}", flush=True)
        self.visible = set()
        self.positions = {}
        self.colors = {}
        self.anchor = None
        self.heading = None
        self.surface = self.create(stack, "board", WIDTH, 0)
        self.strip = self.create(stack, "choices", WIDTH, 1)
        self.last_strip = None
        self.side = self.create(stack, "extension", SIDE_SIZE[0]*SCALE, 1)
        self.last_side = None
        self.menu_handle = self.last_menu = None
        self.pointers = {}
        self.outlines = {}
        self.outline_states = {}
        self.sprites = {}
        for i, hand in enumerate(HANDS, 1):
            sprite = reticle(hand)
            handle = self.create(stack, hand, sprite.width * SCALE, i + 1)
            self.sprites[handle] = sprite
            self.pointers[hand] = handle
        self.last_board = None
        self.buffers = {}
        self.dots = {}
        for hand in HANDS:
            dot = ray_dot()
            handle = self.create(stack, hand + "_ray", 0.015, 4)
            self.sprites[handle] = dot
            self.dots[hand] = handle

    def _submit(self, handle, pixels, width, height):
        try:
            if self.gpu is not None:
                try:
                    self.gpu.submit(self.api, handle, pixels, width, height)
                except (OSError, OverlayError_InvalidTexture) as exc:
                    print(f"Keyboard falling back to raw textures: {type(exc).__name__}", flush=True)
                    self.gpu = None
            if self.gpu is None:
                self.api.setOverlayRaw(handle, pixels, width, height, 4)
        except (OverlayError_RequestFailed, OverlayError_TextureAlreadyLocked,
                OverlayError_TimedOut) as exc:
            # Do not sleep on the input thread or cache a failed frame as sent.
            if handle not in self.retry_at:
                print(f"Keyboard texture delayed: {type(exc).__name__}", flush=True)
            self.retry_at[handle] = monotonic() + 0.1
            return False
        self.retry_at.pop(handle, None)
        return True

    def _ready(self, handle):
        return handle not in self.retry_at or monotonic() >= self.retry_at[handle]

    def _image(self, handle, image):
        return self._submit(handle, create_string_buffer(image.tobytes()), *image.size)

    def pin(self, pose):
        self.anchor = pose
        heading = (-pose[0][2], -pose[2][2])
        if hypot(*heading) < 0.15:
            # Facing straight down, use the horizontal right axis to recover yaw.
            heading = (self.anchor[2][0], -self.anchor[0][0])
        self.heading = heading
        self.positions.clear()
        self.outline_states.clear()
        self.place(self.surface, 0, 0, 0)
        self.place(self.strip, 0, (SIZE[1] + HEADER - TOOL_HEIGHT) * SCALE / 2, 0.0003)
        self._place_side(self.side, SIDE_X, SIDE_SIZE[0])
        if self.menu_handle is not None:
            self._place_side(self.menu_handle, MENU_X, MENU_SIZE[0])

    def _place_side(self, handle, left, width):
        x = (left + width/2 - SIZE[0]/2) * SCALE
        self.place(handle, x, -PANEL_TOP * SCALE/2, 0)

    def _draw_menu(self, menu):
        if menu is None:
            if self.menu_handle is not None:
                self.show(self.menu_handle, False)
            return True
        if self.menu_handle is None:
            self.menu_handle = self.create(self.stack, "options", MENU_SIZE[0]*SCALE, 1)
            self._place_side(self.menu_handle, MENU_X, MENU_SIZE[0])
        if self.last_menu != menu and self._ready(self.menu_handle):
            image = option_panel(self.theme, menu)
            self.last_menu = menu if self._image(self.menu_handle, image) else None
        ready = self.last_menu == menu
        self.show(self.menu_handle, ready and self.last_side is not None)
        return ready

    def place(self, handle, x, y, z):
        pose = openvr.HmdMatrix34_t()
        for i, (a, b, c, origin) in enumerate(self.anchor):
            pose.m[i][:] = (a, b, c, origin + a * x + b * y + c * z)
        self.api.setOverlayTransformAbsolute(handle, openvr.TrackingUniverseStanding, pose)

    def create(self, stack, name, width, order):
        handle = self.api.createOverlay("spatial.input.controller.keys." + name,
                                        "Dual keyboard " + name)
        stack.callback(self.api.destroyOverlay, handle)
        self.api.setOverlayInputMethod(handle, openvr.VROverlayInputMethod_None)
        self.api.setOverlayWidthInMeters(handle, width)
        self.api.setOverlaySortOrder(handle, order)
        return handle

    def show(self, handle, enabled):
        if enabled and handle not in self.visible:
            self.api.showOverlay(handle)
            self.visible.add(handle)
        elif not enabled and handle in self.visible:
            self.api.hideOverlay(handle)
            self.visible.remove(handle)

    @property
    def keyboard_visible(self):
        return self.surface in self.visible

    def hide(self):
        self.last_strip = None
        self.refresh_pending = False
        for hand in self.outlines:
            self._highlight(hand, None, False)
        for handle in tuple(self.visible):
            self.show(handle, False)

    def _highlight(self, hand, key, pressed):
        handle = self.outlines.get(hand)
        if hand in self.outlines and handle is None:
            return
        try:
            if key is None or self.refresh_pending:
                if handle is not None:
                    self.show(handle, False)
                return
            state = key, pressed
            previous = self.outline_states.get(hand)
            if previous != state:
                sheet, bounds = outline_sheet(self.theme)
                if handle is None or handle in self.retry_at:
                    if handle is None:
                        handle = self.create(self.stack, hand + "_outline", WIDTH, 2)
                        self.outlines[hand] = handle
                    if not self._ready(handle) or not self._image(handle, sheet):
                        return
                if previous is None or previous[0] != key:
                    shape = outline_shape(key, self.theme)
                    w, h, _ = shape
                    self.api.setOverlayTextureBounds(handle, openvr.VRTextureBounds_t(*bounds[shape]))
                    self.api.setOverlayWidthInMeters(handle, w*SCALE)
                    self.api.setOverlayTexelAspect(handle, w*sheet.height/(h*sheet.width))
                    x, y = key.center
                    self.place(handle, (x-SIZE[0]/2)*SCALE, (SIZE[1]/2-y)*SCALE, .0004)
                color = (1., 1., 1.) if pressed else tuple(v/255 for v in self.theme.colors[hand][:3])
                self.api.setOverlayColor(handle, *color)
                self.outline_states[hand] = state
            self.show(handle, True)
        except OverlayError as exc:
            # An optional outline must not take down keyboard input.
            if handle in self.visible:
                with suppress(OverlayError):
                    self.api.hideOverlay(handle)
                self.visible.remove(handle)
            self.outlines[hand] = None
            print(f"Keyboard outline disabled ({hand}): {type(exc).__name__}", flush=True)

    def draw(self, t, controls, mode, uppercase, draft, hands):
        if self.sprites:
            for handle, image in tuple(self.sprites.items()):
                if self._ready(handle) and self._image(handle, image):
                    del self.sprites[handle]
        model, theme = controls.model, controls.theme
        prefs = model.prefs
        style = (prefs.layout, uppercase, model.shift, model.ime_badge, model.follow_windows, mode)
        if style != self.last_board and self._ready(self.surface):
            if style not in self.buffers:
                if len(self.buffers) >= 4:
                    del self.buffers[next(iter(self.buffers))]
                im = panel(uppercase, shift=model.shift, layout=prefs.layout,
                           ime_badge=model.ime_badge, follow_windows=model.follow_windows,
                           mode=mode, theme=theme)
                self.buffers[style] = create_string_buffer(im.tobytes())
            self.last_board = style if self._submit(self.surface, self.buffers[style], *SIZE) else None
        hint = model.caret_hint() if mode == "desktop" else None
        scrubbing = controls.space.active
        chat_mode = prefs.vrchat_mode if mode == "vrchat" else None
        side = controls.side
        choices = (mode, draft, style, model.compose, model.popup_spelling, model.spelling_caret,
                   side in ("settings", *BIND_PAGES), hint, scrubbing, chat_mode)
        if mode == "vrchat":
            choices += (model.chat_reading, model.chat_status)
        if choices != self.last_strip and self._ready(self.strip):
            image = top_bar(mode, draft, model, side, theme, scrubbing=scrubbing)
            self.last_strip = choices if self._image(self.strip, image) else None
        # The tab and both pages share one fixed-size GPU texture.
        menu = controls.menu
        settings = (side, menu.row if menu else None)
        motion = controls.panel_motion
        if side == "settings":
            settings += (prefs.layout, prefs.scroll, prefs.prediction, prefs.history, motion,
                         mode, controls.desktop_switch, chat_mode)
        elif side in BIND_PAGES:
            settings += (prefs.bindings,)
        elif side == "keys":
            settings += style
        if settings != self.last_side and self._ready(self.side):
            image = extension(theme, model, motion, mode, controls.desktop_switch,
                              side=side, menu=menu)
            self.last_side = settings if self._image(self.side, image) else None
        self.show(self.side, self.last_side is not None)
        self.show(self.surface, self.last_board is not None)
        self.show(self.strip, self.last_strip is not None)
        menu_ready = self._draw_menu(menu)
        self.refresh_pending = (self.last_board is None or self.last_strip is None
                                or self.last_side is None or not menu_ready)
        for hand, cursor in controls.cursors.items():
            key = controls.feedback.hovered.get(hand)
            if key and ((key.rect[0] >= SIDE_RECT[0] and
                         key not in controls.layout.side_keys(side, mode).values()
                         and not (menu and key in menu.keys))
                        or not available(key.token, model.compose, mode, controls.settings.motion)):
                key = None
            pressed = t < controls.feedback.pressed_until.get(hand, 0)
            self._highlight(hand, key, pressed)
            hit = controls.placement.hit(hands.get(hand, {}))
            if hit:
                self.place(self.dots[hand], hit[0], hit[1], 0.0008)
            self.show(self.dots[hand], bool(hit) and self.dots[hand] not in self.sprites)
            handle = self.pointers[hand]
            if cursor.status == "Tracking lost" or handle in self.sprites:
                self.show(handle, False)
                continue
            position = cursor.x, cursor.y
            if self.positions.get(hand) != position:
                x = (cursor.x - SIZE[0] / 2) * SCALE
                y = (SIZE[1] / 2 - cursor.y) * SCALE
                self.place(handle, x, y, 0.0005)
                self.positions[hand] = position
            color = (1, 1, 1) if pressed else tuple(v / 255 for v in theme.colors[hand][:3])
            if self.colors.get(hand) != color:
                self.api.setOverlayColor(handle, *color)
                self.colors[hand] = color
            self.show(handle, True)
