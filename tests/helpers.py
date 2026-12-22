import copy

import numpy as np

from parallax.config import DEFAULTS, ConfigStore
from parallax.sources import Simulator

FPS = 30.0
DT = 1.0 / FPS


def store(**over):
    s = ConfigStore(path=None)
    for k, v in over.items():
        s.set(k.replace("__", "."), v)
    return s


def dark_frame(seed=0, w=640, h=480):
    rng = np.random.default_rng(seed)
    return np.clip(rng.normal(9, 3.2, (h, w, 3)), 0, 255).astype(np.uint8)


def led_cfg():
    return copy.deepcopy(DEFAULTS["led"])


def frame_with_led(sim: Simulator, t: float, cfg: dict, seed: int = 0):
    return sim.draw(dark_frame(seed % 5), t, cfg)
