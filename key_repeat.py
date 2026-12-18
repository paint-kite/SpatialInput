"""Timing for stable held keyboard keys from controller or touch leases."""

class KeyRepeat:
    DELAY = 0.42
    INTERVAL = 0.07

    def __init__(self):
        self.holds = {}

    def cancel(self, identity=None):
        if identity is None:
            self.holds.clear()
        else:
            self.holds.pop(identity, None)

    @staticmethod
    def eligible(token, *, system_active):
        if token in ("SPACE", " "):
            return False
        if token in ("BACKSPACE", "LEFT", "RIGHT", "UP", "DOWN"):
            return True
        if isinstance(token, str) and len(token) == 1 and token.isascii() and token.isprintable():
            return not (system_active and token.isdigit())
        return False

    def update(self, t, held, *, system_active):
        """Return (identity, token) repeats. held maps identity to (device, token, down_edge)."""
        repeated = []
        for identity in self.holds.keys() - held.keys():
            del self.holds[identity]
        for identity, (device, token, down_edge) in held.items():
            if not self.eligible(token, system_active=system_active):
                self.cancel(identity)
                continue
            state = self.holds.get(identity)
            if state is not None and (state[0] != device or state[1] != token):
                self.cancel(identity)
                continue
            if state is None:
                if down_edge:
                    self.holds[identity] = [device, token, t + self.DELAY]
                continue
            if t >= state[2]:
                repeated.append((identity, token))
                state[2] = t + self.INTERVAL
        return repeated
