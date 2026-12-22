import copy
import math
import unittest

from parallax.config import DEFAULTS
from parallax.gesture import GestureRecognizer
from tests.helpers import DT


def smooth(a):
    a = min(1.0, max(0.0, a))
    return a * a * (3 - 2 * a)


def feed(g, path, seconds, t0=0.0, det=lambda t: True, want_down=False):
    """path(t) -> (x, y). Returns (fired_up, fired_down, t_end, last_result)."""
    t, up, down, res = t0, False, False, None
    for _ in range(int(seconds / DT)):
        x, y = path(t - t0)
        d = det(t - t0)
        res = g.update(t, x, y, d, 0.9 if d else 0.0, want_up=True, want_down=want_down)
        up |= res.up
        down |= res.down
        t += DT
    return up, down, t, res


def raise_path(rise_s=0.8, dy=0.4, y0=0.75, hold_start=0.6, lateral=0.0):
    def p(t):
        a = smooth((t - hold_start) / rise_s)
        return 0.5 + lateral * a + 0.002 * math.sin(t * 19), y0 - dy * a + 0.002 * math.sin(t * 13)
    return p


class GestureTests(unittest.TestCase):
    def setUp(self):
        self.cfg = copy.deepcopy(DEFAULTS["gesture"])
        self.g = GestureRecognizer(self.cfg)

    def test_deliberate_raise_detected(self):
        up, _, _, _ = feed(self.g, raise_path(), 3.0)
        self.assertTrue(up)

    def test_raise_without_hold_not_detected(self):
        # rises and immediately falls back down
        def p(t):
            a = smooth((t - 0.5) / 0.7) - smooth((t - 1.25) / 0.4)
            return 0.5, 0.75 - 0.4 * a
        up, _, _, _ = feed(self.g, p, 3.0)
        self.assertFalse(up)

    def test_small_raise_not_detected(self):
        up, _, _, res = feed(self.g, raise_path(dy=0.1), 3.0)
        self.assertFalse(up)
        self.assertIn("displacement", res.up_metrics.failed)

    def test_too_fast_flick_not_detected(self):
        up, _, _, _ = feed(self.g, raise_path(rise_s=0.15), 3.0)
        self.assertFalse(up)

    def test_hand_tremor_not_detected(self):
        p = lambda t: (0.5 + 0.02 * math.sin(t * 7), 0.6 + 0.02 * math.sin(t * 5.3))
        up, _, _, _ = feed(self.g, p, 5.0)
        self.assertFalse(up)

    def test_walking_sideways_not_detected(self):
        p = lambda t: (0.1 + 0.25 * t, 0.6 - 0.05 * t + 0.03 * math.sin(t * 9))
        up, _, _, _ = feed(self.g, p, 3.2)
        self.assertFalse(up)

    def test_diagonal_sweep_rejected_by_lateral_ratio(self):
        up, _, _, _ = feed(self.g, raise_path(lateral=0.45), 3.0)
        self.assertFalse(up)

    def test_tracking_gaps_rejected(self):
        det = lambda t: int(t * 30) % 2 == 0 and int(t * 30) % 5 != 0   # ~60 % of frames missing
        up, _, _, _ = feed(self.g, raise_path(), 3.0, det=det)
        self.assertFalse(up)

    def test_cooldown_prevents_double_trigger(self):
        self.cfg["cooldown_s"] = 6.0
        up1, _, t, _ = feed(self.g, raise_path(), 3.0)
        up2, _, t, _ = feed(self.g, raise_path(), 3.0, t0=t)
        self.cfg["cooldown_s"] = 0.0
        up3, _, _, _ = feed(self.g, raise_path(), 3.0, t0=t)
        self.assertTrue(up1)
        self.assertFalse(up2, "second raise inside cooldown must not fire")
        self.assertTrue(up3, "after the cooldown the gesture works again")

    def test_downward_deactivation_gesture(self):
        def p(t):
            a = smooth((t - 0.5) / 0.8)
            return 0.5, 0.35 + 0.5 * a
        _, down, _, _ = feed(self.g, p, 3.0, want_down=True)
        self.assertTrue(down)

    def test_confidence_rises_during_gesture(self):
        up, _, _, res = feed(self.g, raise_path(hold_start=0.6, rise_s=0.8), 1.35)   # top reached, still holding
        self.assertFalse(up)
        mid = res.up_metrics.confidence
        self.assertGreater(mid, 0.3)


if __name__ == "__main__":
    unittest.main()
