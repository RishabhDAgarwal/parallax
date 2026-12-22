"""Viewer head tracking for the off-axis (head-coupled) perspective.

Uses OpenCV's YuNet face detector (models/face_detection_yunet_2023mar.onnx).
The eye midpoint and inter-ocular distance give a 3-D eye position with a
pinhole model:

    f   = (W/2) / tan(hfov/2)                 focal length in pixels
    Z   = f * IOD_m / IOD_px                  distance from the camera (m)
    X   = (u - W/2) * Z / f                   (image is mirrored: +u == screen +x)
    Y   = -(v - H/2) * Z / f

The camera sits at `cam_offset_m` relative to the projected image centre, so
eye_screen = (X, Y, Z) + cam_offset, followed by a gain/offset calibration.

Tracking-quality diagnostics (face brightness / contrast, detection rate) are
reported because the projector may not light the viewer's face sufficiently.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

from .config import ROOT
from .filters import OneEuro

MODEL_PATH = os.path.join(ROOT, "models", "face_detection_yunet_2023mar.onnx")


@dataclass
class HeadObservation:
    valid: bool = False
    eye: tuple[float, float, float] = (0.0, 0.0, 2.2)
    raw_eye: tuple[float, float, float] = (0.0, 0.0, 2.2)
    confidence: float = 0.0
    score: float = 0.0
    faces: int = 0
    box: tuple[int, int, int, int] | None = None     # in processing-frame pixels
    eyes_px: tuple[tuple[float, float], tuple[float, float]] | None = None
    face_brightness: float = 0.0
    face_contrast: float = 0.0
    frame_brightness: float = 0.0
    rate: float = 0.0
    warnings: list[str] = field(default_factory=list)
    simulated: bool = False
    available: bool = True

    def to_dict(self) -> dict[str, Any]:
        r = lambda v: round(float(v), 3)
        return {"valid": self.valid, "eye": [r(v) for v in self.eye], "raw_eye": [r(v) for v in self.raw_eye],
                "confidence": r(self.confidence), "score": r(self.score), "faces": self.faces,
                "face_brightness": r(self.face_brightness), "face_contrast": r(self.face_contrast),
                "frame_brightness": r(self.frame_brightness), "rate": r(self.rate),
                "warnings": self.warnings, "simulated": self.simulated, "available": self.available}


class HeadTracker:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.detector = None
        self.error = ""
        if hasattr(cv2, "FaceDetectorYN") and os.path.exists(MODEL_PATH):
            try:
                cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
            except AttributeError:
                pass
            try:
                self.detector = cv2.FaceDetectorYN.create(MODEL_PATH, "", (320, 240), 0.5, 0.3, 20)
            except cv2.error as exc:
                self.error = f"YuNet failed to load: {exc}"
        else:
            self.error = "YuNet model missing (models/face_detection_yunet_2023mar.onnx)"
        self.filters = [OneEuro(cfg["smoothing_min_cutoff"], cfg["smoothing_beta"]) for _ in range(3)]
        self.rate = 0.0
        self.last = HeadObservation()
        self._last_center: tuple[float, float] | None = None
        self._input_size: tuple[int, int] | None = None

    def simulated(self, t: float) -> HeadObservation:
        eye = tuple(float(v) for v in self.cfg["sim_eye"])
        obs = HeadObservation(valid=True, eye=eye, raw_eye=eye, confidence=1.0, score=1.0, faces=1,
                              simulated=True, rate=1.0)
        self.last = obs
        return obs

    def idle(self) -> HeadObservation:
        obs = HeadObservation(valid=False, eye=self.last.eye, raw_eye=self.last.raw_eye,
                              available=self.detector is not None)
        if self.detector is None:
            obs.warnings = [self.error]
        return obs

    def process(self, bgr: np.ndarray, t: float) -> HeadObservation:
        cfg = self.cfg
        if self.detector is None:
            return self.idle()
        h0, w0 = bgr.shape[:2]
        dw = int(cfg["detect_width"])
        scale = dw / w0
        dh = int(round(h0 * scale))
        small = cv2.resize(bgr, (dw, dh), interpolation=cv2.INTER_AREA) if dw != w0 else bgr
        if self._input_size != (dw, dh):
            self.detector.setInputSize((dw, dh))
            self._input_size = (dw, dh)
        self.detector.setScoreThreshold(float(cfg["min_score"]))
        _, faces = self.detector.detect(small)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        obs = HeadObservation(frame_brightness=float(gray.mean()))
        n = 0 if faces is None else len(faces)
        obs.faces = n
        found = n > 0
        self.rate = 0.85 * self.rate + 0.15 * (1.0 if found else 0.0)
        obs.rate = self.rate
        if found:
            # prefer the face closest to the previous one, else the largest (nearest viewer)
            if self._last_center is not None:
                lc = self._last_center
                f = min(faces, key=lambda r: math.hypot(r[0] + r[2] / 2 - lc[0], r[1] + r[3] / 2 - lc[1]) - r[2])
            else:
                f = max(faces, key=lambda r: r[2] * r[3])
            x, y, w, h = (float(v) for v in f[:4])
            re, le = (f[4], f[5]), (f[6], f[7])
            score = float(f[14])
            self._last_center = (x + w / 2, y + h / 2)
            xa, ya = max(0, int(x)), max(0, int(y))
            roi = gray[ya:int(y + h), xa:int(x + w)]
            if roi.size:
                obs.face_brightness = float(roi.mean())
                obs.face_contrast = float(roi.std())
            u, v = (re[0] + le[0]) / 2, (re[1] + le[1]) / 2
            iod = math.hypot(re[0] - le[0], re[1] - le[1])
            fpx = (dw / 2) / math.tan(math.radians(cfg["hfov_deg"]) / 2)
            z_iod = fpx * cfg["iod_m"] / max(iod, 1.0)
            z_face = fpx * 0.16 / max(w, 1.0)          # average face width ~16 cm
            z = 0.75 * z_iod + 0.25 * z_face           # face width is robust to head yaw
            z = min(8.0, max(0.3, z))
            X = (u - dw / 2) * z / fpx
            Y = -(v - dh / 2) * z / fpx
            off = cfg["cam_offset_m"]
            raw = (X + off[0], Y + off[1], z + off[2])
            g, o = cfg["gain"], cfg["offset"]
            cal = tuple(raw[i] * g[i] + o[i] for i in range(3))
            for fl in self.filters:
                fl.min_cutoff, fl.beta = cfg["smoothing_min_cutoff"], cfg["smoothing_beta"]
            eye = tuple(self.filters[i](cal[i], t) for i in range(3))
            obs.valid = True
            obs.score = score
            obs.raw_eye = raw
            obs.eye = eye
            obs.confidence = score * self.rate
            obs.box = (int(x / scale), int(y / scale), int(w / scale), int(h / scale))
            obs.eyes_px = ((re[0] / scale, re[1] / scale), (le[0] / scale, le[1] / scale))
        else:
            obs.eye, obs.raw_eye = self.last.eye, self.last.raw_eye
            self._last_center = None if self.rate < 0.1 else self._last_center

        w_ = obs.warnings
        if not found:
            w_.append("no face")
            if obs.frame_brightness < 25:
                w_.append("scene too dark for face tracking - add low ambient light")
        else:
            if obs.face_brightness < 45:
                w_.append("face under-exposed")
            if obs.face_contrast < 12:
                w_.append("low face contrast")
            if n > 1:
                w_.append(f"{n} faces - tracking nearest")
        if found or self.rate < 0.05:
            self.last = obs
        return obs

    def calibrate_center(self, cfg_set) -> None:
        """Make the current eye position map to the horizontal/vertical portal centre."""
        if not self.last.valid:
            return
        raw = self.last.raw_eye
        g = self.cfg["gain"]
        cfg_set("head.offset", [-raw[0] * g[0], -raw[1] * g[1], self.cfg["offset"][2]])
