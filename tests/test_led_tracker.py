import unittest

import cv2
import numpy as np

from parallax.led_tracker import LedTracker
from parallax.sources import Simulator
from tests.helpers import DT, dark_frame, frame_with_led, led_cfg


def run(tracker, sim, cfg, prof, seconds, t0=0.0):
    t = t0
    obs = None
    for i in range(int(seconds / DT)):
        obs, st = tracker.process(frame_with_led(sim, t, cfg, i), t, prof)
        t += DT
    return obs, t


class LedTrackerTests(unittest.TestCase):
    def setUp(self):
        self.cfg = led_cfg()
        self.cfg["mode"] = "color"          # these tests exercise the coloured-LED path
        self.prof = self.cfg["profiles"]["dormant"]
        self.tracker = LedTracker(self.cfg)
        self.sim = Simulator()

    def test_detects_saturated_coloured_led_with_subpixel_centroid(self):
        self.sim.led_on, self.sim.x, self.sim.y = True, 0.3, 0.6
        obs, _ = run(self.tracker, self.sim, self.cfg, self.prof, 0.5)
        self.assertTrue(obs.detected)
        self.assertAlmostEqual(obs.raw_x, 0.3, delta=0.01)
        self.assertAlmostEqual(obs.raw_y, 0.6, delta=0.01)
        self.assertGreater(obs.confidence, 0.5)

    def test_saturated_core_is_white(self):
        self.sim.led_on, self.sim.x, self.sim.y = True, 0.5, 0.5
        f = frame_with_led(self.sim, 0.0, self.cfg)
        hsv = cv2.cvtColor(f, cv2.COLOR_BGR2HSV)
        cy, cx = 240, 320
        self.assertGreater(hsv[cy, cx, 2], 240)
        self.assertLess(hsv[cy, cx, 1], 40, "centre should be saturated white (low S)")

    def test_hot_pixel_noise_rejected(self):
        self.sim.hot_pixels = True
        obs, _ = run(self.tracker, self.sim, self.cfg, self.prof, 1.0)
        self.assertFalse(obs.tracking)

    def test_white_reflection_rejected_in_colour_mode(self):
        f = dark_frame()
        cv2.circle(f, (500, 100), 6, (250, 250, 250), -1)
        for i in range(10):
            obs, st = self.tracker.process(f, i * DT, self.prof)
        self.assertFalse(obs.tracking)
        # bright but colourless: removed already at segmentation (no coloured halo nearby)
        self.assertEqual(int(st["seg"][100, 500]), 0)
        self.assertGreater(int(st["bright"][100, 500]), 0)
        self.assertFalse([c for c in st["cands"] if not c.reject])

    def test_static_reflection_blacklisted_then_real_led_acquired(self):
        self.sim.reflection = True
        obs, t = run(self.tracker, self.sim, self.cfg, self.prof, self.prof["static_reject_s"] + 1.0)
        self.assertFalse(obs.tracking, "perfectly static light must be rejected")
        self.assertGreaterEqual(obs.static_points, 1)
        self.sim.led_on, self.sim.x, self.sim.y = True, 0.3, 0.7
        obs, t = run(self.tracker, self.sim, self.cfg, self.prof, 0.5, t)
        self.assertTrue(obs.detected)
        self.assertAlmostEqual(obs.raw_x, 0.3, delta=0.02)

    def test_jump_to_unrelated_light_is_rejected(self):
        self.sim.led_on, self.sim.x, self.sim.y = True, 0.2, 0.5
        obs, t = run(self.tracker, self.sim, self.cfg, self.prof, 0.5)
        self.assertTrue(obs.detected)
        # second, brighter light far away appears while the first stays
        for i in range(10):
            f = frame_with_led(self.sim, t, self.cfg, i)
            other = Simulator()
            other.led_on, other.x, other.y, other.scale = True, 0.85, 0.2, 1.4
            f = other.draw(f, t, self.cfg)
            obs, _ = self.tracker.process(f, t, self.prof)
            t += DT
        self.assertAlmostEqual(obs.raw_x, 0.2, delta=0.02)

    def test_moving_led_takes_over_from_static_reflection(self):
        # active profile: reflection grabbed first must not hog the track once the real LED moves
        prof = self.cfg["profiles"]["active"]
        self.sim.reflection = True
        obs, t = run(self.tracker, self.sim, self.cfg, prof, 1.5)
        self.assertTrue(obs.tracking)
        self.assertAlmostEqual(obs.raw_x, 0.84, delta=0.02)
        self.sim.led_on, self.sim.x, self.sim.y = True, 0.3, 0.6
        self.sim.start_script("walk", t)               # user moves the torch around
        obs, t = run(self.tracker, self.sim, self.cfg, prof, 1.5, t)
        self.assertLess(obs.raw_x, 0.7, "tracking should have switched to the moving LED")

    def test_white_led_mode(self):
        self.cfg["mode"] = "white"
        self.sim.led_on, self.sim.x, self.sim.y = True, 0.6, 0.4
        obs, _ = run(self.tracker, self.sim, self.cfg, self.prof, 0.5)
        self.assertTrue(obs.detected)
        self.assertAlmostEqual(obs.raw_x, 0.6, delta=0.01)

    def test_brief_occlusion_coasts(self):
        self.sim.led_on, self.sim.x, self.sim.y = True, 0.5, 0.5
        obs, t = run(self.tracker, self.sim, self.cfg, self.prof, 0.5)
        for _ in range(3):
            obs = self.tracker.blank(t)
            t += DT
        self.assertTrue(obs.tracking)
        self.assertFalse(obs.detected)
        obs, t = run(self.tracker, self.sim, self.cfg, self.prof, 0.1, t)
        self.assertTrue(obs.detected)


if __name__ == "__main__":
    unittest.main()
