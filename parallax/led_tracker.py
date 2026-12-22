"""Classical DIP pipeline for a small self-illuminated LED in a dark room.

Per frame:

    BGR --> HSV (+ grayscale)
        --> brightness mask         V >= v_min  (and gray >= gray_min)
        --> colour mask             hue within hue_center +- tol, S >= s_min, V >= color_v_min
        --> LED segmentation        colour  OR  (bright AND near-colour)
                                    A bright LED saturates the sensor, so its centre is
                                    white (low S).  Bright pixels are kept only if coloured
                                    pixels exist within `halo_px` (the LED's coloured halo):
                                    white reflections / projected white are rejected.
                                    White-LED mode: bright AND low saturation.
        --> morphological opening (remove isolated hot pixels / sparkle noise)
        --> morphological closing (merge core + halo, fill holes)
        --> connected component analysis (area filter)
        --> external contour per component (circularity filter)
        --> intensity-weighted image moments -> sub-pixel centroid
        --> appearance score (peak brightness, colour support, circularity)
        --> temporal association: gated nearest-neighbour with constant-velocity prediction,
            N-frame confirmation, coasting, static-reflection blacklist, challenger switching
        --> One-Euro smoothing, velocity estimate, tracking confidence

All positions are normalised to [0,1] (x by frame width, y by frame height,
y pointing down) so thresholds are resolution independent.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

from .filters import OneEuro2D


@dataclass
class Candidate:
    x: float                 # normalised centroid
    y: float
    px: float                # pixel centroid
    py: float
    area: int
    bbox: tuple[int, int, int, int]
    contour: np.ndarray | None
    peak_v: int
    mean_v: float
    support: float           # fraction of coloured pixels (colour mode)
    circularity: float
    score: float = 0.0
    static: bool = False
    reject: str = ""         # non-empty -> rejected (reason shown on the dashboard)


@dataclass
class LedObservation:
    detected: bool = False   # confirmed track updated by a measurement this frame
    tracking: bool = False   # confirmed track alive (possibly coasting)
    x: float = 0.5           # smoothed normalised position
    y: float = 0.5
    raw_x: float = 0.5
    raw_y: float = 0.5
    vx: float = 0.0          # normalised units / s
    vy: float = 0.0
    confidence: float = 0.0
    area: int = 0
    circularity: float = 0.0
    support: float = 0.0
    n_components: int = 0
    n_candidates: int = 0
    track_age: float = 0.0
    static_points: int = 0

    def to_dict(self) -> dict[str, Any]:
        r = lambda v: round(float(v), 4)
        return {
            "detected": self.detected, "tracking": self.tracking,
            "x": r(self.x), "y": r(self.y), "raw_x": r(self.raw_x), "raw_y": r(self.raw_y),
            "vx": r(self.vx), "vy": r(self.vy), "confidence": r(self.confidence),
            "area": int(self.area), "circularity": r(self.circularity), "support": r(self.support),
            "components": self.n_components, "candidates": self.n_candidates,
            "track_age": r(self.track_age), "static_points": self.static_points,
        }


@dataclass
class _Track:
    x: float
    y: float
    t: float
    t0: float
    score: float
    vx: float = 0.0
    vy: float = 0.0
    hits: int = 1
    misses: int = 0
    confirmed: bool = False
    sx: float = 0.0
    sy: float = 0.0
    area: int = 0
    circularity: float = 0.0
    support: float = 0.0
    hist: deque = field(default_factory=deque)


def _ellipse(k: int) -> np.ndarray:
    k = max(1, int(k))
    if k % 2 == 0:
        k += 1
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))


class LedTracker:
    def __init__(self, led_cfg: dict):
        self.cfg = led_cfg
        self.track: _Track | None = None
        self.filter = OneEuro2D(led_cfg["smoothing_min_cutoff"], led_cfg["smoothing_beta"])
        self.static_points: list[dict[str, float]] = []
        self._challenger: tuple[float, float, int] | None = None
        self.last_obs = LedObservation()
        self.last_gate: tuple[float, float, float] | None = None

    def reset(self) -> None:
        self.track = None
        self.filter.reset()
        self.static_points.clear()
        self._challenger = None

    # ------------------------------------------------------------------ segmentation
    def segment(self, bgr: np.ndarray, prof: dict) -> dict[str, Any]:
        cfg = self.cfg
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        _, S, V = cv2.split(hsv)

        # Brightness threshold (+ optional grayscale intensity threshold).
        v_min = int(prof["v_min"])
        bright = cv2.threshold(V, v_min - 1, 255, cv2.THRESH_BINARY)[1]
        gray = None
        if prof.get("gray_min", 0) > 0:
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            bright = cv2.bitwise_and(bright, cv2.threshold(gray, int(prof["gray_min"]) - 1, 255,
                                                          cv2.THRESH_BINARY)[1])

        color = None
        if cfg["mode"] == "color":
            hc, tol = int(cfg["hue_center"]), int(cfg["hue_tolerance"])
            s_min, cv_min = int(prof["s_min"]), int(prof["color_v_min"])
            lo, hi = hc - tol, hc + tol
            if lo < 0:      # hue is circular (0..179 in OpenCV)
                color = cv2.inRange(hsv, (0, s_min, cv_min), (hi, 255, 255)) | \
                        cv2.inRange(hsv, (lo + 180, s_min, cv_min), (179, 255, 255))
            elif hi > 179:
                color = cv2.inRange(hsv, (lo, s_min, cv_min), (179, 255, 255)) | \
                        cv2.inRange(hsv, (0, s_min, cv_min), (hi - 180, 255, 255))
            else:
                color = cv2.inRange(hsv, (lo, s_min, cv_min), (hi, 255, 255))
            # Saturated white core: keep bright pixels only when the coloured halo is nearby.
            near = cv2.dilate(color, _ellipse(2 * int(prof["halo_px"]) + 1))
            seg = cv2.bitwise_or(color, cv2.bitwise_and(bright, near))
        else:
            low_sat = cv2.threshold(S, int(prof["white_s_max"]), 255, cv2.THRESH_BINARY_INV)[1]
            seg = cv2.bitwise_and(bright, low_sat)

        morph = seg
        if cfg["open_kernel"] > 1:
            morph = cv2.morphologyEx(morph, cv2.MORPH_OPEN, _ellipse(cfg["open_kernel"]))
        if cfg["close_kernel"] > 1:
            morph = cv2.morphologyEx(morph, cv2.MORPH_CLOSE, _ellipse(cfg["close_kernel"]))
        return {"hsv": hsv, "V": V, "gray": gray, "bright": bright, "color": color,
                "seg": seg, "morph": morph}

    # ------------------------------------------------------------------ components
    def components(self, st: dict[str, Any], prof: dict, shape: tuple[int, int]) -> tuple[list[Candidate], int]:
        h, w = shape
        morph, V, color = st["morph"], st["V"], st["color"]
        n, labels, stats, _ = cv2.connectedComponentsWithStats(morph, connectivity=8)
        a_min, a_max = int(prof["area_min"]), int(prof["area_max"])
        circ_min, sup_min, v_min = float(prof["circularity_min"]), float(prof["color_support_min"]), int(prof["v_min"])
        cands: list[Candidate] = []
        order = sorted(range(1, n), key=lambda i: -stats[i, cv2.CC_STAT_AREA])[:40]
        for i in order:
            x0, y0, bw, bh, area = (int(v) for v in stats[i])
            if area < a_min or area > a_max:
                if area >= max(2, a_min // 2) and len(cands) < 40:   # report near-misses for debugging
                    cands.append(Candidate(x=(x0 + bw / 2) / w, y=(y0 + bh / 2) / h, px=x0 + bw / 2, py=y0 + bh / 2,
                                           area=area, bbox=(x0, y0, bw, bh), contour=None, peak_v=0, mean_v=0,
                                           support=0, circularity=0, reject="area"))
                continue
            xa, ya = max(0, x0 - 1), max(0, y0 - 1)
            xb, yb = min(w, x0 + bw + 1), min(h, y0 + bh + 1)
            comp = (labels[ya:yb, xa:xb] == i).astype(np.uint8)
            contours, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if not contours:
                continue
            c = max(contours, key=cv2.contourArea)
            c_area = cv2.contourArea(c)
            perim = cv2.arcLength(c, True)
            circ = min(1.0, 4.0 * math.pi * c_area / (perim * perim)) if perim > 0 else 0.0
            if area < 16:       # contour shape is meaningless for a handful of pixels
                circ = max(circ, circ_min, 0.6)
            # Intensity-weighted moments: sub-pixel centroid robust to an asymmetric halo.
            v_roi = V[ya:yb, xa:xb].astype(np.float32) * comp
            m = cv2.moments(v_roi, binaryImage=False)
            if m["m00"] <= 0:
                continue
            cx = m["m10"] / m["m00"] + xa
            cy = m["m01"] / m["m00"] + ya
            vals = V[ya:yb, xa:xb][comp > 0]
            peak_v = int(vals.max())
            mean_v = float(vals.mean())
            support = 1.0
            if color is not None:
                support = cv2.countNonZero(cv2.bitwise_and(color[ya:yb, xa:xb], color[ya:yb, xa:xb], mask=comp)) / area
            cand = Candidate(x=cx / w, y=cy / h, px=cx, py=cy, area=area, bbox=(x0, y0, bw, bh),
                             contour=c + np.array([[xa, ya]]), peak_v=peak_v, mean_v=mean_v,
                             support=support, circularity=circ)
            if peak_v < v_min:
                cand.reject = "dim"
            elif color is not None and support < sup_min:
                cand.reject = "no colour"
            elif circ < circ_min:
                cand.reject = "shape"
            else:
                b = 0.5 + 0.5 * min(1.0, (peak_v - v_min) / max(1.0, 255.0 - v_min))
                s = 1.0 if color is None else min(1.0, support / max(1e-3, 2.0 * sup_min))
                cand.score = b * s * (0.5 + 0.5 * circ)
            cands.append(cand)
        return cands, n - 1

    # ------------------------------------------------------------------ static reflections
    def _static_at(self, c: Candidate, t: float) -> bool:
        hit = False
        for sp in self.static_points:
            if sp["until"] > t and math.hypot(c.x - sp["x"], c.y - sp["y"]) < 0.025:
                sp["until"] = t + self.cfg["static_memory_s"]     # still there: keep blacklisted
                hit = True
        return hit

    def _is_still(self, tr: _Track, t: float, window: float) -> bool:
        pts = [(x, y) for (ts, x, y) in tr.hist if ts >= t - window]
        if len(pts) < 5 or tr.hist[0][0] > t - window * 0.98:
            return False
        xs, ys = zip(*pts)
        return max(max(xs) - min(xs), max(ys) - min(ys)) < self.cfg["still_eps"]

    # ------------------------------------------------------------------ tracking
    def _start_track(self, c: Candidate, t: float) -> None:
        self.filter.reset()
        self.track = _Track(x=c.x, y=c.y, t=t, t0=t, score=c.score)
        self.track.sx, self.track.sy = self.filter(c.x, c.y, t)
        self.track.hist.append((t, c.x, c.y))
        self._set_shape(self.track, c)
        self._challenger = None

    @staticmethod
    def _set_shape(tr: _Track, c: Candidate) -> None:
        tr.area, tr.circularity, tr.support = c.area, c.circularity, c.support

    def _update_track(self, tr: _Track, c: Candidate, t: float, hist_window: float) -> None:
        dt = t - tr.t
        if dt > 1e-4:
            tr.vx = 0.6 * tr.vx + 0.4 * (c.x - tr.x) / dt
            tr.vy = 0.6 * tr.vy + 0.4 * (c.y - tr.y) / dt
        tr.x, tr.y, tr.t = c.x, c.y, t
        tr.hits += 1
        tr.misses = 0
        tr.score = 0.7 * tr.score + 0.3 * c.score
        if tr.hits >= self.cfg["confirm_frames"]:
            tr.confirmed = True
        self.filter.configure(self.cfg["smoothing_min_cutoff"], self.cfg["smoothing_beta"])
        tr.sx, tr.sy = self.filter(c.x, c.y, t)
        tr.hist.append((t, c.x, c.y))
        while tr.hist and tr.hist[0][0] < t - hist_window:
            tr.hist.popleft()
        self._set_shape(tr, c)

    def process(self, bgr: np.ndarray, t: float, prof: dict) -> tuple[LedObservation, dict[str, Any]]:
        cfg = self.cfg
        h, w = bgr.shape[:2]
        st = self.segment(bgr, prof)
        cands, n_comp = self.components(st, prof, (h, w))
        self.static_points = [sp for sp in self.static_points if sp["until"] > t]
        static_s = float(prof.get("static_reject_s", 0.0))
        for c in cands:
            if not c.reject and static_s > 0 and self._static_at(c, t):
                c.static = True
        valid = [c for c in cands if not c.reject]
        hist_window = max(static_s, 1.0) + 0.5

        tr = self.track
        chosen: Candidate | None = None
        self.last_gate = None
        if tr is not None:
            dt = max(1e-3, t - tr.t)
            px, py = tr.x + tr.vx * dt, tr.y + tr.vy * dt
            gate = cfg["gate_base"] + cfg["max_speed"] * dt
            self.last_gate = (px, py, gate)
            best, best_val = None, -1e9
            for c in valid:
                d = math.hypot(c.x - px, c.y - py)
                if d <= gate:
                    val = c.score - 0.5 * d / gate
                    if val > best_val:
                        best, best_val = c, val
            if best is not None:
                self._update_track(tr, best, t, hist_window)
                chosen = best
                # Challenger: while the tracked light sits perfectly still (typical of a
                # reflection grabbed first), another comparable light that persists AND moves
                # (a hand-held LED) takes over. Requiring motion prevents ping-pong between
                # two static lights.
                others = [c for c in valid if c is not best and not c.static
                          and math.hypot(c.x - px, c.y - py) > gate and c.score > 0.7 * tr.score]
                if others and self._is_still(tr, t, 1.0):
                    ch_prev = self._challenger
                    if ch_prev is not None:
                        ch = min(others, key=lambda c: math.hypot(c.x - ch_prev["x"], c.y - ch_prev["y"]))
                        if math.hypot(ch.x - ch_prev["x"], ch.y - ch_prev["y"]) > cfg["gate_base"]:
                            ch_prev = None
                    if ch_prev is None:
                        ch = max(others, key=lambda c: c.score)
                        self._challenger = {"x": ch.x, "y": ch.y, "n": 1, "x0": ch.x, "x1": ch.x, "y0": ch.y, "y1": ch.y}
                    else:
                        c_ = self._challenger
                        c_.update(x=ch.x, y=ch.y, n=c_["n"] + 1, x0=min(c_["x0"], ch.x), x1=max(c_["x1"], ch.x),
                                  y0=min(c_["y0"], ch.y), y1=max(c_["y1"], ch.y))
                    c_ = self._challenger
                    moved = max(c_["x1"] - c_["x0"], c_["y1"] - c_["y0"]) > 2 * cfg["still_eps"]
                    if c_["n"] >= 2 * cfg["confirm_frames"] and moved:
                        self._start_track(ch, t)
                        chosen = ch
                else:
                    self._challenger = None
            else:
                tr.misses += 1
                if tr.misses > cfg["max_coast_frames"] or (not tr.confirmed and tr.misses > 1):
                    self.track = None

        if self.track is None and chosen is None:
            eligible = [c for c in valid if not c.static]
            if eligible:
                chosen = max(eligible, key=lambda c: c.score)
                self._start_track(chosen, t)

        tr = self.track
        # Static reflection rejection (dormant profile): a light that has not moved at
        # all for `static_reject_s` seconds is not a hand-held LED.
        if tr is not None and static_s > 0 and self._is_still(tr, t, static_s):
            self.static_points.append({"x": tr.x, "y": tr.y, "until": t + cfg["static_memory_s"]})
            self.track = None
            tr = None
            chosen = None

        obs = LedObservation(n_components=n_comp, n_candidates=len(valid), static_points=len(self.static_points))
        if tr is not None:
            conf = tr.score * min(1.0, tr.hits / max(1, cfg["confirm_frames"])) * (0.6 ** tr.misses)
            obs.tracking = tr.confirmed
            obs.detected = tr.confirmed and tr.misses == 0
            obs.x, obs.y = tr.sx, tr.sy
            obs.raw_x, obs.raw_y = tr.x, tr.y
            obs.vx, obs.vy = tr.vx, tr.vy
            obs.confidence = conf if tr.confirmed else conf * 0.5
            obs.area, obs.circularity, obs.support = tr.area, tr.circularity, tr.support
            obs.track_age = t - tr.t0
        else:
            prev = self.last_obs
            obs.x, obs.y, obs.raw_x, obs.raw_y = prev.x, prev.y, prev.raw_x, prev.raw_y
        self.last_obs = obs
        st["cands"] = cands
        st["chosen"] = chosen
        st["gate"] = self.last_gate
        st["static_points"] = list(self.static_points)
        return obs, st

    def blank(self, t: float) -> LedObservation:
        """Observation for a frame with no camera data (or a simulated occlusion)."""
        tr = self.track
        if tr is not None:
            tr.misses += 1
            if tr.misses > self.cfg["max_coast_frames"]:
                self.track = None
        prev = self.last_obs
        obs = LedObservation(x=prev.x, y=prev.y, raw_x=prev.raw_x, raw_y=prev.raw_y,
                             tracking=self.track is not None and self.track.confirmed,
                             static_points=len(self.static_points))
        self.last_obs = obs
        return obs
