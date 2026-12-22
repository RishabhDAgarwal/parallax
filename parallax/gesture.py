"""Temporal gesture recognition on the tracked LED trajectory.

A deliberate *raise* is recognised when, looking back from now:

    1. hold      - the light has stayed within `hold_tolerance` of its final
                   position for at least `hold_s` seconds;
    2. rise      - before that hold, within `max_duration`, the trajectory was
                   at least `min_displacement` (fraction of frame height) lower;
    3. duration  - the rise (last moment near the low point -> arrival at the
                   final position) took between min_duration and max_duration;
    4. shape     - the path was direct (net displacement / path length >=
                   min_straightness) and mostly vertical (|dx|/|dy| <=
                   max_lateral_ratio);
    5. tracking  - the light was detected in >= min_tracked_ratio of the samples
                   with adequate mean confidence;
    6. cooldown  - no gesture fired within the last cooldown_s seconds.

Minor hand tremor fails (1)-(2), walking fails (4), detection noise /
unrelated light sources fail (4)-(5) and the tracker's jump gate.
The same detector run with direction=-1 recognises an optional downward
deactivation gesture that must end in the lower part of the frame.
No learning is involved - all thresholds are explicit and tunable.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass
class GestureMetrics:
    direction: int = 1
    displacement: float = 0.0
    duration: float = 0.0
    hold_time: float = 0.0
    straightness: float = 0.0
    lateral: float = 0.0
    tracked_ratio: float = 0.0
    mean_conf: float = 0.0
    speed: float = 0.0
    confidence: float = 0.0
    ok: bool = False
    failed: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        r = lambda v: round(float(v), 3)
        return {"displacement": r(self.displacement), "duration": r(self.duration), "hold": r(self.hold_time),
                "straightness": r(self.straightness), "lateral": r(self.lateral),
                "tracked": r(self.tracked_ratio), "mean_conf": r(self.mean_conf), "speed": r(self.speed),
                "confidence": r(self.confidence), "ok": self.ok, "failed": self.failed}


@dataclass
class GestureResult:
    up: bool = False
    down: bool = False
    up_metrics: GestureMetrics = field(default_factory=GestureMetrics)
    down_metrics: GestureMetrics = field(default_factory=lambda: GestureMetrics(direction=-1))
    cooldown_left: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"up": self.up, "down": self.down, "confidence": self.up_metrics.confidence,
                "metrics": self.up_metrics.to_dict(), "down_metrics": self.down_metrics.to_dict(),
                "cooldown": round(self.cooldown_left, 2)}


class GestureRecognizer:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.buf: deque[tuple[float, float, float, bool, float]] = deque()
        self.last_fire = -1e9

    def reset(self) -> None:
        self.buf.clear()

    def add(self, t: float, x: float, y: float, detected: bool, conf: float) -> None:
        self.buf.append((t, x, y, detected, conf))
        horizon = self.cfg["max_duration"] + self.cfg["hold_s"] + 1.5
        while self.buf and self.buf[0][0] < t - horizon:
            self.buf.popleft()

    def trajectory(self, seconds: float = 4.0) -> list[tuple[float, float, float, bool]]:
        if not self.buf:
            return []
        t_end = self.buf[-1][0]
        return [(t, x, y, d) for (t, x, y, d, _) in self.buf if t >= t_end - seconds]

    # ----------------------------------------------------------------------------
    def analyse(self, t: float, direction: int = 1) -> GestureMetrics:
        """Evaluate the gesture criteria at time t. direction=+1 up, -1 down."""
        cfg = self.cfg
        m = GestureMetrics(direction=direction)
        if len(self.buf) < 4:
            m.failed = ["no data"]
            return m
        arr = np.array(self.buf, dtype=np.float64)          # columns t, x, y, det, conf
        ts, xs, ys, det, conf = arr.T
        # "height" grows upward for direction +1 (image y points down)
        hgt = -ys * direction
        di = np.nonzero(det > 0.5)[0]
        if len(di) < 3 or det[-1] < 0.5:
            m.failed = ["not tracked"]
            return m

        # 1. final hold: walk back while within tolerance of the latest position
        tail = di[ts[di] >= ts[di[-1]] - 0.15]
        ex, ey = xs[tail].mean(), ys[tail].mean()
        tol = cfg["hold_tolerance"]
        stable_start = ts[di[-1]]
        gap_limit = 0.25
        last_t = ts[di[-1]]
        for k in di[::-1]:
            if last_t - ts[k] > gap_limit:      # long tracking gap breaks the hold
                break
            if math.hypot(xs[k] - ex, ys[k] - ey) > tol:
                break
            stable_start = ts[k]
            last_t = ts[k]
        m.hold_time = t - stable_start
        h_end = -ey * direction

        # 2. lowest point (in gesture direction) within max_duration before the hold
        win = di[(ts[di] < stable_start) & (ts[di] >= stable_start - cfg["max_duration"] - 0.3)]
        if len(win) == 0:
            m.failed = ["no rise"]
            m.confidence = 0.0
            return m
        low_idx = win[np.argmin(hgt[win])]
        m.displacement = float(h_end - hgt[low_idx])
        # rise start = last sample still near the low point
        near_low = win[hgt[win] <= hgt[low_idx] + cfg["start_tolerance"]]
        start_idx = int(near_low[-1])
        t_start = ts[start_idx]
        m.duration = float(stable_start - t_start)

        # 4. path shape
        seg = di[(ts[di] >= t_start) & (ts[di] <= stable_start + 1e-6)]
        if len(seg) >= 2:
            steps = np.hypot(np.diff(xs[seg]), np.diff(ys[seg]))
            path = float(steps.sum())
            net = math.hypot(xs[seg[-1]] - xs[seg[0]], ys[seg[-1]] - ys[seg[0]])
            m.straightness = net / path if path > 1e-6 else 0.0
            dy = abs(ys[seg[-1]] - ys[seg[0]])
            m.lateral = abs(xs[seg[-1]] - xs[seg[0]]) / max(dy, 1e-6)
        # 5. tracking consistency over rise + hold
        span = (ts >= t_start) & (ts <= t)
        if span.any():
            m.tracked_ratio = float(det[span].mean())
            m.mean_conf = float(conf[span & (det > 0.5)].mean()) if (span & (det > 0.5)).any() else 0.0
        m.speed = m.displacement / m.duration if m.duration > 1e-3 else 0.0

        min_disp = cfg["min_displacement"] if direction > 0 else cfg["down_min_displacement"]
        fails = []
        if m.displacement < min_disp:
            fails.append("displacement")
        if not (cfg["min_duration"] <= m.duration <= cfg["max_duration"]):
            fails.append("duration")
        if m.hold_time < cfg["hold_s"]:
            fails.append("hold")
        if m.straightness < cfg["min_straightness"]:
            fails.append("straightness")
        if m.lateral > cfg["max_lateral_ratio"]:
            fails.append("lateral")
        if m.tracked_ratio < cfg["min_tracked_ratio"]:
            fails.append("tracking")
        if m.mean_conf < cfg["min_confidence"]:
            fails.append("confidence")
        if direction < 0 and ey < cfg["down_end_min_y"]:
            fails.append("end zone")
        if t - self.last_fire < cfg["cooldown_s"]:
            fails.append("cooldown")
        m.failed = fails
        m.ok = not fails

        # Continuous confidence for the dashboard / armed-state visual feedback.
        c_disp = min(1.0, max(0.0, m.displacement / min_disp))
        if m.duration < cfg["min_duration"]:
            c_dur = m.duration / max(cfg["min_duration"], 1e-3)
        elif m.duration > cfg["max_duration"]:
            c_dur = cfg["max_duration"] / m.duration
        else:
            c_dur = 1.0
        c_str = min(1.0, max(0.0, (m.straightness - 0.3) / max(1e-3, cfg["min_straightness"] - 0.3)))
        c_trk = min(1.0, max(0.0, (m.tracked_ratio - 0.5) / max(1e-3, cfg["min_tracked_ratio"] - 0.5)))
        c_hold = min(1.0, m.hold_time / max(cfg["hold_s"], 1e-3))
        m.confidence = 1.0 if m.ok else c_disp * c_dur * c_str * c_trk * (0.6 + 0.4 * c_hold) * 0.95
        return m

    def update(self, t: float, x: float, y: float, detected: bool, conf: float,
               want_up: bool = True, want_down: bool = False) -> GestureResult:
        self.add(t, x, y, detected, conf)
        res = GestureResult(cooldown_left=max(0.0, self.cfg["cooldown_s"] - (t - self.last_fire)))
        res.up_metrics = self.analyse(t, +1)
        if want_down:
            res.down_metrics = self.analyse(t, -1)
        if want_up and res.up_metrics.ok:
            res.up = True
        elif want_down and res.down_metrics.ok:
            res.down = True
        if res.up or res.down:
            self.last_fire = t
            # keep only the latest sample: prevents the same motion from firing twice
            last = self.buf[-1]
            self.buf.clear()
            self.buf.append(last)
        return res
