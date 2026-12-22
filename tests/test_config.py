import json
import os
import tempfile
import unittest

from parallax.config import ConfigStore


class ConfigSavePathsTest(unittest.TestCase):
    def test_projection_corners_saved_without_other_live_changes(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config", "settings.json")
            os.makedirs(os.path.dirname(path))
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"fsm": {"awaken_duration": 2.5}}, f)

            cfg = ConfigStore(path)
            self.assertIsNone(cfg.get("projector.corners"))
            cfg.set("fsm.close_duration", 9.0)            # live tweak that was not saved
            corners = [[0.1, 0.05], [0.9, 0.1], [0.95, 0.9], [0.05, 0.95]]
            cfg.set("projector.corners", corners)
            cfg.save_paths(["projector.corners"])

            with open(path, encoding="utf-8") as f:
                stored = json.load(f)
            self.assertEqual(stored["projector"]["corners"], corners)
            self.assertEqual(stored["fsm"], {"awaken_duration": 2.5})   # untouched

            reloaded = ConfigStore(path)
            self.assertEqual(reloaded.get("projector.corners"), corners)

            cfg.set("projector.corners", None)               # back to full screen
            cfg.save_paths(["projector.corners"])
            self.assertIsNone(ConfigStore(path).get("projector.corners"))


if __name__ == "__main__":
    unittest.main()
