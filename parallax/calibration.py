"""Camera -> portal mapping for the LED torch.

The LED is treated as a calibrated 2-D controller: its normalised camera
centroid (x, y) is mapped to normalised portal coordinates (u, v)
(u right, v down, 0..1 across the projected image).

* Without calibration a rectangle of the camera image (`torch.input_rect`) is
  stretched linearly onto the portal.
* The 4-point wizard (dashboard) records the LED centroid while the user holds
  the light over four targets shown by the projector, and fits a homography
  with cv2.getPerspectiveTransform.

A single centroid does not determine torch orientation or 3-D position; the
projector casts the virtual beam from the viewer's hand towards the mapped
portal point.
"""
from __future__ import annotations

from typing import Any

import cv2
import numpy as np

TARGETS = [(0.15, 0.15), (0.85, 0.15), (0.85, 0.85), (0.15, 0.85)]


def map_to_portal(x: float, y: float, torch_cfg: dict) -> tuple[float, float]:
    H = torch_cfg.get("homography")
    if H:
        p = np.array([x, y, 1.0])
        q = np.asarray(H, dtype=np.float64) @ p
        if abs(q[2]) > 1e-9:
            u, v = q[0] / q[2], q[1] / q[2]
        else:
            u, v = 0.5, 0.5
    else:
        x0, y0, x1, y1 = torch_cfg["input_rect"]
        u = (x - x0) / max(1e-6, x1 - x0)
        v = (y - y0) / max(1e-6, y1 - y0)
    return float(np.clip(u, -0.25, 1.25)), float(np.clip(v, -0.25, 1.25))


class TorchCalibration:
    def __init__(self):
        self.active = False
        self.step = 0
        self.points: list[tuple[float, float]] = []
        self._still_since: float | None = None
        self._anchor: tuple[float, float] | None = None
        self.message = ""

    def start(self) -> None:
        self.active, self.step, self.points = True, 0, []
        self._still_since = None
        self.message = "Hold the LED over target 1 (top-left)"

    def cancel(self) -> None:
        self.active = False
        self.message = "calibration cancelled"

    def state(self) -> dict[str, Any]:
        tgt = TARGETS[self.step] if self.active and self.step < 4 else None
        return {"active": self.active, "step": self.step, "target": tgt, "message": self.message,
                "points": self.points}

    def capture(self, x: float, y: float) -> list[list[float]] | None:
        """Record the LED for the current target; returns the homography when complete."""
        if not self.active:
            return None
        self.points.append((x, y))
        self.step += 1
        self._still_since = None
        names = ["top-left", "top-right", "bottom-right", "bottom-left"]
        if self.step < 4:
            self.message = f"Hold the LED over target {self.step + 1} ({names[self.step]})"
            return None
        self.active = False
        src = np.array(self.points, dtype=np.float32)
        dst = np.array(TARGETS, dtype=np.float32)
        try:
            H = cv2.getPerspectiveTransform(src, dst)
        except cv2.error as exc:
            self.message = f"calibration failed: {exc}"
            return None
        self.message = "torch calibrated"
        return H.tolist()

    def auto_capture(self, t: float, detected: bool, x: float, y: float, hold_s: float = 1.2):
        """Capture automatically once the LED has been held still for hold_s seconds."""
        if not self.active or not detected:
            self._still_since = None
            return None
        if self._anchor is None or self._still_since is None or \
                abs(x - self._anchor[0]) > 0.015 or abs(y - self._anchor[1]) > 0.015:
            self._anchor = (x, y)
            self._still_since = t
            return None
        if t - self._still_since >= hold_s:
            if self.points and abs(self.points[-1][0] - x) < 0.05 and abs(self.points[-1][1] - y) < 0.05:
                return None          # still on the previous target - wait for the user to move
            return self.capture(x, y)
        return None
