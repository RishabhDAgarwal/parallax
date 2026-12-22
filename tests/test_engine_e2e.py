"""End-to-end: synthetic frames -> DIP -> gesture -> FSM with a simulated clock.

This is the minimum demonstration in software: a light appears, is raised
deliberately, the portal awakens, the torch is tracked, a short occlusion does
not close it, switching the light off returns the installation to darkness.
"""
import unittest

from parallax.engine import Engine
from parallax.events import EventBus
from parallax.sources import SyntheticSource
from parallax.state_machine import ACTIVE, ARMED, AWAKENING, CLOSING, DORMANT
from tests.helpers import DT, store


class EngineE2E(unittest.TestCase):
    def setUp(self):
        self.cfg = store(camera__source="synthetic")
        self.bus = EventBus()
        self.events = []
        self.bus.subscribe("*", lambda e: self.events.append(e.name))
        self.t = 100.0
        self.eng = Engine(self.cfg, self.bus, clock=lambda: self.t)
        self.room = SyntheticSource(self.cfg.section("camera"), self.eng.sim)
        self.k = 0

    def run_for(self, seconds):
        tel = None
        for _ in range(int(round(seconds / DT))):
            self.t += DT
            self.k += 1
            tel = self.eng.step(self.room._render(self.k), self.t)
        return tel

    def sim(self, **msg):
        self.eng.post({"cmd": "sim", **msg})

    def test_awakening_cycle(self):
        tel = self.run_for(1.0)
        self.assertEqual(tel["state"], DORMANT)

        self.sim(action="move", x=0.5, y=0.75)
        tel = self.run_for(1.0)
        self.assertEqual(tel["state"], ARMED)
        self.assertTrue(tel["led"]["detected"])

        self.sim(action="script", name="jitter")             # nervous hand: must not open
        tel = self.run_for(3.5)
        self.assertEqual(tel["state"], ARMED)

        self.sim(action="script", name="gesture_up")
        tel = self.run_for(3.0)
        self.assertIn(tel["state"], (AWAKENING, ACTIVE))
        tel = self.run_for(self.cfg.get("fsm.awaken_duration") + 0.2)
        self.assertEqual(tel["state"], ACTIVE)

        # torch follows the LED in portal coordinates
        self.sim(action="move", x=0.8, y=0.3)
        tel = self.run_for(0.6)
        self.assertGreater(tel["torch"]["u"], 0.75)
        self.assertLess(tel["torch"]["v"], 0.35)

        self.sim(action="loss", seconds=1.0)                 # temporary occlusion
        tel = self.run_for(1.5)
        self.assertEqual(tel["state"], ACTIVE)

        self.sim(action="led", on=False)                     # user switches the LED off
        tel = self.run_for(self.cfg.get("fsm.close_loss_s") + 0.3)
        self.assertEqual(tel["state"], CLOSING)
        tel = self.run_for(self.cfg.get("fsm.close_duration") + 0.2)
        self.assertEqual(tel["state"], DORMANT)

        expected = ["light_detected", "activation_gesture_detected", "portal_opening", "portal_opened",
                    "torch_tracking_lost", "portal_closing", "portal_closed"]
        # every milestone event fired, in order (torch_tracking_lost fires for the occlusion too)
        it = iter(self.events)
        for name in expected:
            self.assertIn(name, it, f"{name} missing or out of order")

    def test_flick_and_walk_do_not_open(self):
        self.sim(action="move", x=0.5, y=0.7)
        self.run_for(1.0)
        self.sim(action="script", name="flick")
        tel = self.run_for(2.0)
        self.assertEqual(tel["state"], ARMED)
        self.sim(action="script", name="walk")
        tel = self.run_for(4.5)
        self.assertNotIn(tel["state"], (AWAKENING, ACTIVE))

    def test_no_camera_frames_is_safe(self):
        for _ in range(30):
            self.t += DT
            tel = self.eng.step(None, self.t)
        self.assertEqual(tel["state"], DORMANT)


if __name__ == "__main__":
    unittest.main()
