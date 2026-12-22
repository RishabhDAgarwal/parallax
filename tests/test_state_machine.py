import copy
import unittest

from parallax.config import DEFAULTS
from parallax.events import EventBus
from parallax.state_machine import (ACTIVE, ARMED, AWAKENING, CLOSING, DORMANT, FsmInput,
                                    PortalStateMachine)

DT = 1 / 30


class FsmTests(unittest.TestCase):
    def setUp(self):
        self.cfg = copy.deepcopy(DEFAULTS["fsm"])
        self.gcfg = copy.deepcopy(DEFAULTS["gesture"])
        self.bus = EventBus()
        self.events = []
        self.bus.subscribe("*", lambda e: self.events.append(e.name))
        self.f = PortalStateMachine(self.cfg, self.gcfg, self.bus, t0=0.0)
        self.t = 0.0

    def run_for(self, seconds, **inp):
        for _ in range(int(round(seconds / DT))):
            self.t += DT
            self.f.update(self.t, FsmInput(**inp))

    def open_portal(self):
        self.run_for(1.0, led_detected=True, led_confidence=0.9)
        self.assertEqual(self.f.state, ARMED)
        self.t += DT
        self.f.update(self.t, FsmInput(led_detected=True, led_confidence=0.9, gesture_up=True))
        self.assertEqual(self.f.state, AWAKENING)
        self.run_for(self.cfg["awaken_duration"] + 0.1, led_detected=True, led_confidence=0.9)
        self.assertEqual(self.f.state, ACTIVE)

    def test_dormant_stays_dormant_without_light(self):
        self.run_for(3.0)
        self.assertEqual(self.f.state, DORMANT)

    def test_light_alone_arms_but_does_not_open(self):
        self.run_for(5.0, led_detected=True, led_confidence=0.9)
        self.assertEqual(self.f.state, ARMED)
        self.assertIn("light_detected", self.events)

    def test_full_cycle_and_events(self):
        self.open_portal()
        self.run_for(self.cfg["exposure_settle_s"] + self.cfg["close_loss_s"] - 0.3)
        self.assertEqual(self.f.state, ACTIVE)
        self.run_for(0.6)
        self.assertEqual(self.f.state, CLOSING)
        self.run_for(self.cfg["close_duration"] + 0.1)
        self.assertEqual(self.f.state, DORMANT)
        for name in ("light_detected", "activation_gesture_detected", "portal_opening", "portal_opened",
                     "torch_tracking_lost", "portal_closing", "portal_closed"):
            self.assertIn(name, self.events)

    def test_brief_loss_does_not_close(self):
        self.open_portal()
        self.run_for(self.cfg["exposure_settle_s"] + 0.1, led_detected=True, led_confidence=0.9)
        self.run_for(1.0)                                   # occlusion shorter than close_loss_s
        self.assertEqual(self.f.state, ACTIVE)
        self.assertTrue(self.f.torch_lost)
        self.run_for(0.2, led_detected=True, led_confidence=0.9)
        self.assertEqual(self.f.state, ACTIVE)
        self.assertIn("torch_tracking_regained", self.events)

    def test_duplicate_gesture_during_awakening_ignored(self):
        self.run_for(1.0, led_detected=True, led_confidence=0.9)
        self.f.update(self.t + DT, FsmInput(led_detected=True, gesture_up=True))
        entered = self.f.entered
        self.f.update(self.t + 2 * DT, FsmInput(led_detected=True, gesture_up=True))
        self.assertEqual(self.f.state, AWAKENING)
        self.assertEqual(self.f.entered, entered)
        self.assertEqual(self.events.count("portal_opening"), 1)

    def test_loss_during_awakening_ignored(self):
        self.run_for(1.0, led_detected=True, led_confidence=0.9)
        self.t += DT
        self.f.update(self.t, FsmInput(led_detected=True, gesture_up=True))
        self.run_for(self.cfg["awaken_duration"] + 0.05)    # LED gone the whole animation
        self.assertEqual(self.f.state, ACTIVE)

    def test_camera_loss_uses_longer_grace(self):
        self.open_portal()
        self.run_for(self.cfg["close_loss_s"] + 1.0, camera_ok=False)
        self.assertEqual(self.f.state, ACTIVE)
        self.run_for(self.cfg["camera_loss_close_s"], camera_ok=False)
        self.assertEqual(self.f.state, CLOSING)

    def test_down_gesture_mode(self):
        self.gcfg["deactivation"] = "down_gesture"
        self.open_portal()
        self.run_for(self.cfg["close_loss_s"] + 1.0)        # LED off does not close in this mode
        self.assertEqual(self.f.state, ACTIVE)
        self.t += DT
        self.f.update(self.t, FsmInput(led_detected=True, gesture_down=True))
        self.assertEqual(self.f.state, CLOSING)

    def test_manual_commands_and_reset(self):
        self.f.command("force_open")
        self.run_for(DT)
        self.assertEqual(self.f.state, AWAKENING)
        self.f.command("force_open")
        self.run_for(DT)
        self.assertEqual(self.events.count("portal_opening"), 1)
        self.f.command("reset")
        self.run_for(DT)
        self.assertEqual(self.f.state, DORMANT)

    def test_disallowed_transition_refused(self):
        self.assertFalse(self.f._go(ACTIVE, 1.0, "illegal"))
        self.assertEqual(self.f.state, DORMANT)

    def test_rearm_delay_after_close(self):
        self.open_portal()
        self.f.command("force_close")
        self.run_for(self.cfg["close_duration"] + 0.05, led_detected=True, led_confidence=0.9)
        self.assertEqual(self.f.state, DORMANT)
        self.run_for(self.cfg["rearm_delay_s"] * 0.5, led_detected=True, led_confidence=0.9)
        self.assertEqual(self.f.state, DORMANT)
        self.run_for(self.cfg["rearm_delay_s"] + 0.5, led_detected=True, led_confidence=0.9)
        self.assertEqual(self.f.state, ARMED)


if __name__ == "__main__":
    unittest.main()
