"""Yaw-invariant 3D wrist pitch + forearm roll recognition with ray fallback."""

from dataclasses import dataclass
from math import acos, atan2, cos, degrees, hypot, isfinite, pi, sin, sqrt

from tilt_motion import MotionTilt


Vector = tuple[float, float, float]
Columns = tuple[Vector, Vector, Vector]


def _dot(a: Vector, b: Vector) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vector, b: Vector) -> Vector:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _unit(v) -> Vector | None:
    try:
        v = tuple(float(x) for x in v)
    except (TypeError, ValueError):
        return None
    if len(v) != 3 or not all(isfinite(x) for x in v):
        return None
    length = sqrt(_dot(v, v))
    if length < 1e-8:
        return None
    return tuple(x / length for x in v)


def _dist(a: Vector, b: Vector) -> float:
    return sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _angle(a: Vector, b: Vector) -> float:
    return degrees(acos(max(-1.0, min(1.0, _dot(a, b)))))


def _wrap_rad(angle: float) -> float:
    return (angle + pi) % (2.0 * pi) - pi


def _wrap_deg(angle: float) -> float:
    return (angle + 180.0) % 360.0 - 180.0


def _extract_pose(pose) -> tuple[Columns, Vector | None] | None:
    try:
        if len(pose) != 3 or any(len(row) < 3 for row in pose):
            return None
        c0 = _unit((pose[0][0], pose[1][0], pose[2][0]))
        raw_c1 = (float(pose[0][1]), float(pose[1][1]), float(pose[2][1]))
        raw_c2 = (float(pose[0][2]), float(pose[1][2]), float(pose[2][2]))
    except (TypeError, ValueError):
        return None
    if c0 is None or not all(isfinite(x) for x in raw_c1 + raw_c2):
        return None
    c1 = _unit(tuple(raw_c1[i] - _dot(raw_c1, c0) * c0[i] for i in range(3)))
    if c1 is None:
        return None
    c2 = _unit(_cross(c0, c1))
    if c2 is None or _dot(c2, raw_c2) < 0.5:
        return None
    pos = None
    if all(len(row) >= 4 for row in pose):
        try:
            raw_pos = (float(pose[0][3]), float(pose[1][3]), float(pose[2][3]))
        except (TypeError, ValueError):
            return None
        if all(isfinite(x) for x in raw_pos):
            pos = raw_pos
    return (c0, c1, c2), pos


def _rotation_angle(a: Columns, b: Columns) -> float:
    trace = _dot(a[0], b[0]) + _dot(a[1], b[1]) + _dot(a[2], b[2])
    return degrees(acos(max(-1.0, min(1.0, (trace - 1.0) * 0.5))))


def _apply_cols(cols: Columns, local: Vector) -> Vector:
    c0, c1, c2 = cols
    return tuple(
        c0[i] * local[0] + c1[i] * local[1] + c2[i] * local[2] for i in range(3)
    )


@dataclass
class PointerMotion:
    """Recognize four-way wrist tilt from 3D controller attitude (or a unit ray).

    When ``pose`` is supplied, forward/back measures elevation pitch of the
    ergonomic pointer/forearm axis and left/right measures forearm roll around
    that axis.  Both angles are invariant to horizontal yaw around the vertical
    reference, so turning in a chair or aiming across a wide virtual desktop
    does not disturb the wheel groups.
    """

    threshold_deg: float

    def __post_init__(self):
        if self.threshold_deg <= 0:
            raise ValueError("threshold_deg must be positive")
        self._mode = None
        # 3D pose state
        self._r_local = None
        self._u_local = None
        self._f_local = None
        self._up_ref = None
        self._elev_0 = 0.0
        self._anchor_pos = None
        self._last_cols = None
        self._last_pos = None
        self._last_roll_rad = 0.0
        self._last_pitch_deg = 0.0
        self._omega_dps = 0.0
        self._lin_mps = 0.0
        self._relocate_since = None
        # Ray-only fallback state
        self._neutral = None
        self._up = None
        self._left = None
        self._last_aim = None
        # Shared timing/gesture state
        self._last_t = None
        self._acquiring = None
        self._motion = MotionTilt(self.threshold_deg)
        self._large_since = None

    def _reset(self):
        self.__post_init__()

    def update(
        self,
        timestamp: float,
        aim: tuple[float, float, float] | None = None,
        *,
        allow_rebase: bool = True,
        pose=None,
        head_up: tuple[float, float, float] | None = None,
    ) -> tuple[str, float, float] | None:
        now = float(timestamp)
        if not isfinite(now):
            self._reset()
            return None
        if pose is not None:
            if self._mode == "ray":
                self._reset()
            self._mode = "pose"
            return self._update_pose(now, pose, aim, allow_rebase=allow_rebase, head_up=head_up)
        if self._mode == "pose":
            self._reset()
        self._mode = "ray"
        return self._update_ray(now, aim, allow_rebase=allow_rebase, head_up=head_up)

    def _set_pose_neutral(
        self,
        cols: Columns,
        aim_vec: Vector | None,
        pos: Vector | None,
        head_up_vec: Vector | None,
        timestamp: float,
    ):
        c0, c1, c2 = cols
        neg_c2 = (-c2[0], -c2[1], -c2[2])
        world_up = (0.0, 1.0, 0.0)
        base_up = (
            head_up_vec
            if (head_up_vec is not None and _dot(head_up_vec, world_up) < 0.70)
            else world_up
        )

        if aim_vec is not None and _dot(aim_vec, neg_c2) > -0.5:
            f_0 = aim_vec
        else:
            horiz_f = _unit(_cross(base_up, c0))
            if horiz_f is not None and abs(_dot(c0, base_up)) <= 0.85:
                f_0 = horiz_f
            else:
                f_0 = neg_c2

        up_ref = None
        if abs(_dot(f_0, base_up)) <= 0.88:
            up_ref = base_up
        else:
            candidates = (
                head_up_vec,
                self._up_ref,
                c1,
                neg_c2,
                world_up,
                (0.0, 0.0, -1.0),
                (1.0, 0.0, 0.0),
            )
            for candidate in candidates:
                if candidate is None:
                    continue
                projected = tuple(
                    candidate[i] - _dot(candidate, f_0) * f_0[i] for i in range(3)
                )
                up_ref = _unit(projected)
                if up_ref is not None:
                    break

        u_0 = _unit(tuple(up_ref[i] - _dot(up_ref, f_0) * f_0[i] for i in range(3)))
        r_0 = _unit(_cross(f_0, u_0))
        u_0 = _unit(_cross(r_0, f_0))

        self._r_local = (_dot(c0, r_0), _dot(c1, r_0), _dot(c2, r_0))
        self._u_local = (_dot(c0, u_0), _dot(c1, u_0), _dot(c2, u_0))
        self._f_local = (_dot(c0, f_0), _dot(c1, f_0), _dot(c2, f_0))
        self._up_ref = up_ref
        self._elev_0 = atan2(_dot(f_0, up_ref), _dot(u_0, up_ref))
        self._anchor_pos = pos
        self._last_roll_rad = 0.0
        self._last_pitch_deg = 0.0
        self._motion = MotionTilt(self.threshold_deg)
        self._motion.update(timestamp, 0.0, 0.0)
        self._large_since = None
        self._relocate_since = None

    def _pose_angles(self, cols: Columns) -> tuple[float, float, float, float]:
        r = _apply_cols(cols, self._r_local)
        u = _apply_cols(cols, self._u_local)
        f = _apply_cols(cols, self._f_local)
        up_ref = self._up_ref

        gx = _dot(r, up_ref)
        gy = _dot(u, up_ref)
        sf = _dot(f, up_ref)
        planar = hypot(gx, gy)

        if planar >= 0.18:
            if abs(self._last_pitch_deg + degrees(self._elev_0)) < 75.0:
                roll_rad = atan2(gx, gy)
            else:
                cand = atan2(gx, gy)
                alt = atan2(-gx, -gy)
                roll_rad = (
                    cand
                    if abs(_wrap_rad(cand - self._last_roll_rad)) <= pi * 0.5
                    else alt
                )
        else:
            roll_rad = self._last_roll_rad

        cf = gx * sin(roll_rad) + gy * cos(roll_rad)
        elev = atan2(sf, cf)
        pitch_deg = _wrap_deg(degrees(elev - self._elev_0))
        left_deg = degrees(roll_rad)
        self._last_roll_rad = roll_rad
        self._last_pitch_deg = pitch_deg
        return pitch_deg, left_deg, elev, roll_rad

    def _update_pose(
        self,
        now: float,
        pose,
        aim,
        *,
        allow_rebase: bool,
        head_up,
    ) -> tuple[str, float, float] | None:
        extracted = _extract_pose(pose)
        if extracted is None:
            self._reset()
            return None
        cols, pos = extracted
        aim_vec = _unit(aim) if aim is not None else None
        head_up_vec = _unit(head_up) if head_up is not None else None

        if self._f_local is None:
            if not allow_rebase:
                self._acquiring = None
                return None
            if self._acquiring is None:
                self._acquiring = (now, cols, pos)
                return None
            start_t, start_cols, start_pos = self._acquiring
            moved_rot = _rotation_angle(cols, start_cols) > 3.0
            moved_pos = (
                pos is not None
                and start_pos is not None
                and _dist(pos, start_pos) > 0.025
            )
            if moved_rot or moved_pos or now < start_t:
                self._acquiring = (now, cols, pos)
                return None
            if now - start_t < 0.24:
                return None
            self._set_pose_neutral(cols, aim_vec, pos, head_up_vec, now)
            self._acquiring = None
            self._last_cols, self._last_pos, self._last_t = cols, pos, now
            self._omega_dps = self._lin_mps = 0.0
            return "neutral", 0.0, 0.0

        dt_step = 0.0
        if self._last_t is not None:
            dt = now - self._last_t
            if dt < 0.0 or dt > 0.25:
                self._omega_dps = self._lin_mps = 0.0
                self._last_cols, self._last_pos, self._last_t = cols, pos, now
            elif dt > 1e-5:
                dt_step = dt
                inst_omega = _rotation_angle(cols, self._last_cols) / dt
                alpha_v = dt / (0.04 + dt)
                self._omega_dps += alpha_v * (inst_omega - self._omega_dps)
                if pos is not None and self._last_pos is not None:
                    inst_lin = _dist(pos, self._last_pos) / dt
                    self._lin_mps += alpha_v * (inst_lin - self._lin_mps)
                else:
                    self._lin_mps = 0.0
                self._last_cols, self._last_pos, self._last_t = cols, pos, now
        else:
            self._last_cols, self._last_pos, self._last_t = cols, pos, now

        pitch, left, elev, roll_rad = self._pose_angles(cols)
        group = self._motion.update(now, pitch, left)
        radial = hypot(pitch, left)
        still = self._omega_dps <= 4.5 and self._lin_mps <= 0.05
        drift_zone = min(4.0, self.threshold_deg * 0.4)

        # Re-center if the user moved their arm to a new physical resting spot
        # (e.g. lowering the hand to the lap after clicking an XSOverlay field).
        moved_arm = (
            pos is not None
            and self._anchor_pos is not None
            and _dist(pos, self._anchor_pos) >= 0.12
        )
        if allow_rebase and moved_arm and radial > drift_zone:
            if self._relocate_since is None:
                self._relocate_since = (now, cols, pos)
            else:
                r_t, r_cols, r_pos = self._relocate_since
                if (
                    _rotation_angle(cols, r_cols) > 2.5
                    or (pos is not None and r_pos is not None and _dist(pos, r_pos) > 0.02)
                ):
                    self._relocate_since = (now, cols, pos)
                elif now - r_t >= 0.26:
                    self._set_pose_neutral(cols, aim_vec, pos, head_up_vec, now)
                    return "neutral", 0.0, 0.0
        else:
            self._relocate_since = None

        # Re-center after a deliberate, large change of resting posture (e.g. reclining).
        if allow_rebase and radial >= 48.0:
            if self._large_since is None:
                self._large_since = (now, cols, pos)
            else:
                l_t, l_cols, l_pos = self._large_since
                if (
                    _rotation_angle(cols, l_cols) > 3.0
                    or (pos is not None and l_pos is not None and _dist(pos, l_pos) > 0.025)
                ):
                    self._large_since = (now, cols, pos)
                elif now - l_t >= 1.1:
                    self._set_pose_neutral(cols, aim_vec, pos, head_up_vec, now)
                    return "neutral", 0.0, 0.0
        else:
            self._large_since = None

        # Smoothly follow tiny resting drift without resetting MotionTilt velocity state.
        if (
            allow_rebase
            and group == "neutral"
            and radial <= drift_zone
            and self._omega_dps <= 4.0
            and 0.0 < dt_step <= 0.25
        ):
            blend = min(0.08, dt_step / 3.5)
            self._elev_0 = atan2(
                sin(self._elev_0) * (1.0 - blend) + sin(elev) * blend,
                cos(self._elev_0) * (1.0 - blend) + cos(elev) * blend,
            )
            d_phi = blend * roll_rad
            c_p, s_p = cos(d_phi), sin(d_phi)
            r_new = _unit(
                tuple(
                    c_p * self._r_local[i] - s_p * self._u_local[i]
                    for i in range(3)
                )
            )
            if r_new is not None:
                u_new = _unit(_cross(r_new, self._f_local))
                if u_new is not None:
                    self._r_local, self._u_local = r_new, u_new
            if pos is not None and self._anchor_pos is not None:
                pos_blend = min(0.15, dt_step / 1.5)
                self._anchor_pos = tuple(
                    (1.0 - pos_blend) * self._anchor_pos[i] + pos_blend * pos[i]
                    for i in range(3)
                )
        elif (
            allow_rebase
            and group == "neutral"
            and radial <= drift_zone
            and still
            and pos is not None
            and self._anchor_pos is not None
            and 0.0 < dt_step <= 0.25
        ):
            pos_blend = min(0.15, dt_step / 1.5)
            self._anchor_pos = tuple(
                (1.0 - pos_blend) * self._anchor_pos[i] + pos_blend * pos[i]
                for i in range(3)
            )

        return group, pitch, left

    # --- Ray-only fallback (when full 3D pose is not provided) ---

    def _set_ray_neutral(self, aim: Vector, head_up_vec: Vector | None, timestamp: float):
        world_up = (0.0, 1.0, 0.0)
        first = head_up_vec or (world_up if abs(aim[1]) < 0.97 else self._up)
        candidates = (first, self._up, world_up, (0.0, 0.0, -1.0), (1.0, 0.0, 0.0))
        up = None
        for candidate in candidates:
            if candidate is None:
                continue
            projected = tuple(candidate[i] - _dot(candidate, aim) * aim[i] for i in range(3))
            up = _unit(projected)
            if up is not None:
                break
        self._neutral = aim
        self._up = up
        self._left = _unit(_cross(up, aim))
        self._motion = MotionTilt(self.threshold_deg)
        self._motion.update(timestamp, 0.0, 0.0)
        self._large_since = None

    def _ray_angles(self, aim: Vector) -> tuple[float, float]:
        forward = _dot(aim, self._neutral)
        pitch = degrees(atan2(_dot(aim, self._up), forward))
        left = degrees(atan2(_dot(aim, self._left), forward))
        return pitch, left

    def _update_ray(
        self,
        now: float,
        aim,
        *,
        allow_rebase: bool,
        head_up=None,
    ) -> tuple[str, float, float] | None:
        direction = _unit(aim)
        if direction is None:
            self._reset()
            return None
        head_up_vec = _unit(head_up) if head_up is not None else None
        if self._neutral is None:
            if not allow_rebase:
                self._acquiring = None
                return None
            if self._acquiring is None or _angle(direction, self._acquiring[1]) > 3.0 or now < self._acquiring[0]:
                self._acquiring = (now, direction)
                return None
            if now - self._acquiring[0] < 0.24:
                return None
            self._set_ray_neutral(direction, head_up_vec, now)
            self._acquiring = None
            self._last_aim, self._last_t = direction, now
            self._omega_dps = 0.0
            return "neutral", 0.0, 0.0

        dt_step = 0.0
        if self._last_t is not None:
            dt = now - self._last_t
            if dt < 0.0 or dt > 0.25:
                self._omega_dps = 0.0
                self._last_aim, self._last_t = direction, now
            elif dt > 1e-5:
                dt_step = dt
                inst_speed = _angle(direction, self._last_aim) / dt
                alpha_v = dt / (0.04 + dt)
                self._omega_dps += alpha_v * (inst_speed - self._omega_dps)
                self._last_aim, self._last_t = direction, now
        else:
            self._last_aim, self._last_t = direction, now

        pitch, left = self._ray_angles(direction)
        group = self._motion.update(now, pitch, left)
        radial = hypot(pitch, left)

        if allow_rebase and radial >= 48.0 and self._omega_dps <= 4.5:
            if self._large_since is None:
                self._large_since = now
            elif now - self._large_since >= 1.2:
                self._set_ray_neutral(direction, head_up_vec, now)
                return "neutral", 0.0, 0.0
        else:
            self._large_since = None

        drift_zone = min(4.0, self.threshold_deg * 0.4)
        if (
            allow_rebase
            and group == "neutral"
            and radial <= drift_zone
            and self._omega_dps <= 4.0
            and 0.0 < dt_step <= 0.25
        ):
            blend = min(0.08, dt_step / 3.5)
            blended = _unit(
                tuple(
                    (1.0 - blend) * self._neutral[i] + blend * direction[i]
                    for i in range(3)
                )
            )
            if blended is not None:
                up_proj = tuple(
                    self._up[i] - _dot(self._up, blended) * blended[i]
                    for i in range(3)
                )
                up_new = _unit(up_proj)
                if up_new is not None:
                    self._neutral = blended
                    self._up = up_new
                    self._left = _unit(_cross(up_new, blended))

        return group, pitch, left

