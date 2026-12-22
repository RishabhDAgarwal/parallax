"""Frame sources and the LED simulator.

* CameraSource    - webcam index (USB webcam / phone-as-webcam apps) or a
                    network stream URL (IP-camera apps).  Runs its own reader
                    thread, always keeps only the newest frame, reconnects
                    automatically and applies exposure / white-balance profiles.
* SyntheticSource - a dark room rendered in software (sensor noise, room
                    light that follows the projected world) so the whole
                    system can be exercised without a camera.
* Simulator       - draws a simulated LED (coloured halo + saturated white
                    core, hand tremor, scripted gestures), static reflections
                    and hot-pixel noise *into* the frames, so simulation still
                    runs the real DIP pipeline - on synthetic or real frames.
"""
from __future__ import annotations

import math
import queue
import sys
import threading
import time
from typing import Any

import cv2
import numpy as np


class FrameSource:
    name = "none"

    def __init__(self):
        self._cond = threading.Condition()
        self._frame: np.ndarray | None = None
        self._seq = 0
        self._t = 0.0
        self.connected = False
        self.fps = 0.0
        self.status = ""
        self.props: dict[str, Any] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name=f"source-{self.name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _publish(self, frame: np.ndarray) -> None:
        now = time.monotonic()
        with self._cond:
            if self._t > 0:
                dt = now - self._t
                if dt > 0:
                    self.fps = 0.9 * self.fps + 0.1 * (1.0 / dt) if self.fps else 1.0 / dt
            self._frame, self._t = frame, now
            self._seq += 1
            self._cond.notify_all()

    def wait_frame(self, last_seq: int, timeout: float):
        with self._cond:
            if self._seq == last_seq:
                self._cond.wait(timeout)
            if self._seq != last_seq and self._frame is not None:
                return self._frame, self._t, self._seq
        return None

    def apply_profile(self, profile: dict) -> None:
        pass

    def _run(self) -> None:
        raise NotImplementedError


# ---------------------------------------------------------------------- camera
_BACKENDS = {"dshow": getattr(cv2, "CAP_DSHOW", 0), "msmf": getattr(cv2, "CAP_MSMF", 0),
             "avfoundation": getattr(cv2, "CAP_AVFOUNDATION", 0), "v4l2": getattr(cv2, "CAP_V4L2", 0), "any": 0}


def camera_backend(name: str | None) -> int:
    """OpenCV capture API for a backend name; 'auto' picks the native one for this OS."""
    name = (name or "auto").lower()
    if name == "auto":
        name = {"win32": "dshow", "darwin": "avfoundation"}.get(sys.platform,
                                                                 "v4l2" if sys.platform.startswith("linux") else "any")
    return _BACKENDS.get(name, 0)


class CameraSource(FrameSource):
    def __init__(self, spec: str, cfg: dict):
        super().__init__()
        self.spec = spec
        self.cfg = cfg
        self.name = f"camera:{spec}"
        self._profile_q: queue.Queue = queue.Queue()
        self._last_profile: dict | None = None

    def apply_profile(self, profile: dict) -> None:
        self._profile_q.put(dict(profile))

    def _open(self):
        spec = self.spec.strip()
        if spec.isdigit():
            cap = cv2.VideoCapture(int(spec), camera_backend(self.cfg.get("backend")))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.cfg["width"])
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.cfg["height"])
            cap.set(cv2.CAP_PROP_FPS, self.cfg["fps"])
        else:
            cap = cv2.VideoCapture(spec)
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except cv2.error:
            pass
        return cap

    def _apply(self, cap, prof: dict) -> None:
        self._last_profile = prof
        res: dict[str, Any] = {"applied": bool(prof.get("apply"))}
        if prof.get("apply"):
            def setp(name: str, value: float) -> None:
                pid = getattr(cv2, name, None)
                if pid is None:
                    res[name] = "unsupported"
                    return
                ok = cap.set(pid, value)
                res[name] = {"ok": bool(ok), "value": round(float(cap.get(pid)), 3)}
            # DirectShow convention: 0.75 = auto, 0.25 = manual (MSMF ignores or uses 1/0)
            setp("CAP_PROP_AUTO_EXPOSURE", 0.75 if prof["auto_exposure"] else 0.25)
            if not prof["auto_exposure"]:
                setp("CAP_PROP_EXPOSURE", prof["exposure"])
            setp("CAP_PROP_GAIN", prof["gain"])
            setp("CAP_PROP_AUTO_WB", 1 if prof["auto_wb"] else 0)
            if not prof["auto_wb"]:
                setp("CAP_PROP_WB_TEMPERATURE", prof["wb_temperature"])
        self.props = res

    def _run(self) -> None:
        cap = None
        fails = 0
        while not self._stop.is_set():
            if cap is None:
                self.status = f"opening {self.spec}"
                cap = self._open()
                if not cap.isOpened():
                    cap.release()
                    cap = None
                    self.connected = False
                    self.status = f"cannot open {self.spec}; retrying"
                    self._stop.wait(self.cfg.get("reconnect_s", 2.0))
                    continue
                fails = 0
                if self._last_profile:
                    self._apply(cap, self._last_profile)
            while not self._profile_q.empty():
                self._apply(cap, self._profile_q.get_nowait())
            ok, frame = cap.read()
            if not ok or frame is None:
                fails += 1
                if fails >= 15:
                    self.connected = False
                    self.status = "camera stopped delivering frames; reconnecting"
                    cap.release()
                    cap = None
                    self._stop.wait(self.cfg.get("reconnect_s", 2.0))
                else:
                    self._stop.wait(0.01)
                continue
            fails = 0
            self.connected = True
            self.status = f"{frame.shape[1]}x{frame.shape[0]}"
            self._publish(frame)
        if cap is not None:
            cap.release()
        self.connected = False


# ---------------------------------------------------------------------- synthetic
class SyntheticSource(FrameSource):
    """Software dark room. `sim.room_light` (0..1) brightens the room as the projected world opens."""

    def __init__(self, cfg: dict, sim: "Simulator"):
        super().__init__()
        self.name = "synthetic"
        self.cfg = cfg
        self.sim = sim
        w, h = int(cfg["width"]), int(cfg["height"])
        rng = np.random.default_rng(1)
        self._noise = [np.clip(rng.normal(9, 3.2, (h, w, 3)), 0, 255).astype(np.uint8) for _ in range(6)]
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        # warm wash from the projection behind the camera + a darker floor
        wash = np.exp(-(((xx - w * 0.5) / (w * 0.6)) ** 2 + ((yy - h * 0.35) / (h * 0.7)) ** 2))
        self._wash = np.dstack([wash * 30, wash * 52, wash * 75]).astype(np.float32)   # BGR warm
        # a person-shaped silhouette slightly lit by the projection (so faces are not trivially absent)
        body = (((xx - w * 0.42) / (w * 0.11)) ** 2 + ((yy - h * 0.38) / (h * 0.17)) ** 2) < 1.0
        torso = (np.abs(xx - w * 0.42) < w * 0.17) & (yy > h * 0.52)
        self._person = (body | torso).astype(np.float32)[..., None]
        self.connected = True
        self.status = f"synthetic {w}x{h}"

    def _render(self, k: int) -> np.ndarray:
        base = self._noise[k % len(self._noise)]
        L = float(self.sim.room_light)
        if L <= 0.01:
            return base.copy()
        f = base.astype(np.float32) + self._wash * L
        f += self._person * (np.float32([22, 30, 40]) * L)
        # flickering warm projected glare (interference that must not be taken for the LED)
        t = time.monotonic()
        h, w = f.shape[:2]
        gx, gy = int(w * (0.5 + 0.3 * math.sin(t * 0.7))), int(h * 0.12)
        cv2.circle(f, (gx, gy), 14, (60 * L, 140 * L, 230 * L), -1)
        return np.clip(f, 0, 255).astype(np.uint8)

    def _run(self) -> None:
        period = 1.0 / max(1, int(self.cfg.get("fps", 30)))
        nxt = time.monotonic()
        k = 0
        while not self._stop.is_set():
            self._publish(self._render(k))
            k += 1
            nxt += period
            delay = nxt - time.monotonic()
            if delay > 0:
                self._stop.wait(delay)          # paces the fake sensor like a real exposure would
            else:
                nxt = time.monotonic()


def make_source(spec: str, cam_cfg: dict, sim: "Simulator") -> FrameSource:
    if spec.strip().lower() in ("synthetic", "sim", "none", ""):
        return SyntheticSource(cam_cfg, sim)
    return CameraSource(spec, cam_cfg)


# ---------------------------------------------------------------------- simulator
def _smooth(a: float) -> float:
    a = min(1.0, max(0.0, a))
    return a * a * (3 - 2 * a)


class Simulator:
    SCRIPTS = ("gesture_up", "gesture_down", "jitter", "walk", "flick")

    def __init__(self):
        self.led_on = False
        self.x, self.y = 0.5, 0.7
        self.scale = 1.0
        self.script: list[tuple[float, float, float]] | None = None
        self.script_name = ""
        self.script_t0 = 0.0
        self.loss_until = -1.0
        self.reflection = False
        self.hot_pixels = False
        self.room_light = 0.0
        self._sprites: dict = {}
        self._rng = np.random.default_rng(7)

    # -------------------------------------------------------------- commands
    def handle(self, msg: dict, t: float) -> None:
        a = msg.get("action")
        if a == "led":
            self.led_on = bool(msg.get("on", not self.led_on))
        elif a == "move":
            self.x = float(np.clip(msg.get("x", self.x), 0, 1))
            self.y = float(np.clip(msg.get("y", self.y), 0, 1))
            self.script = None
            self.led_on = True if msg.get("autoon", True) else self.led_on
        elif a == "script":
            self.start_script(str(msg.get("name")), t)
        elif a == "loss":
            self.loss_until = t + float(msg.get("seconds", 1.0))
        elif a == "reflection":
            self.reflection = bool(msg.get("on", not self.reflection))
        elif a == "hot_pixels":
            self.hot_pixels = bool(msg.get("on", not self.hot_pixels))
        elif a == "size":
            self.scale = float(np.clip(msg.get("scale", 1.0), 0.3, 3.0))

    def start_script(self, name: str, t: float) -> None:
        x0, y0 = self.position(t)
        if name == "gesture_up":
            k = [(0, x0, y0), (0.5, x0, 0.78), (0.9, x0, 0.78), (1.75, x0 + 0.02, 0.36), (3.0, x0 + 0.02, 0.36)]
        elif name == "gesture_down":
            k = [(0, x0, y0), (0.4, x0, 0.3), (0.8, x0, 0.3), (1.6, x0, 0.86), (2.8, x0, 0.86)]
        elif name == "jitter":
            k = [(0, x0, y0)] + [(0.15 * i, x0 + self._rng.uniform(-0.03, 0.03), y0 + self._rng.uniform(-0.03, 0.03))
                                 for i in range(1, 20)]
        elif name == "walk":
            k = [(0, x0, y0), (0.4, 0.15, 0.6)] + [(0.4 + 0.25 * i, 0.15 + 0.045 * i, 0.6 + 0.04 * (i % 2))
                                                    for i in range(1, 15)]
        elif name == "flick":
            k = [(0, x0, y0), (0.4, x0, 0.75), (0.55, x0, 0.4), (0.75, x0, 0.75), (1.5, x0, 0.75)]
        else:
            return
        self.script, self.script_name, self.script_t0 = k, name, t
        self.led_on = True

    def position(self, t: float) -> tuple[float, float]:
        if self.script:
            s = t - self.script_t0
            k = self.script
            if s >= k[-1][0]:
                self.x, self.y = k[-1][1], k[-1][2]
                self.script = None
            else:
                for (ta, xa, ya), (tb, xb, yb) in zip(k, k[1:]):
                    if ta <= s < tb:
                        a = _smooth((s - ta) / max(1e-6, tb - ta))
                        self.x, self.y = xa + (xb - xa) * a, ya + (yb - ya) * a
                        break
        # hand tremor: a held LED is never perfectly still
        tx = 0.0022 * math.sin(2 * math.pi * 3.1 * t) + 0.0014 * math.sin(2 * math.pi * 7.7 * t + 1.3)
        ty = 0.0020 * math.sin(2 * math.pi * 2.3 * t + 0.4) + 0.0013 * math.sin(2 * math.pi * 6.1 * t + 2.1)
        return self.x + tx, self.y + ty

    def occluded(self, t: float) -> bool:
        return t < self.loss_until

    # -------------------------------------------------------------- drawing
    def _get_sprite(self, led_cfg: dict, scale: float) -> np.ndarray:
        key = (led_cfg["mode"], int(led_cfg["hue_center"]), round(scale, 2))
        cache = self._sprites
        if key not in cache:
            if len(cache) > 16:
                cache.clear()
            if led_cfg["mode"] == "white":
                col = np.float32([235, 245, 255])
            else:
                col = cv2.cvtColor(np.uint8([[[int(led_cfg["hue_center"]), 255, 255]]]),
                                   cv2.COLOR_HSV2BGR)[0, 0].astype(np.float32)
            R = int(16 * scale) + 2
            yy, xx = np.mgrid[-R:R + 1, -R:R + 1].astype(np.float32)
            r2 = xx * xx + yy * yy
            sig = 4.8 * scale
            halo = np.minimum(1.0, 1.25 * np.exp(-r2 / (2 * sig * sig)))
            core = np.clip(1.6 - np.sqrt(r2) / (2.4 * scale), 0, 1)[..., None]
            spr = halo[..., None] * col[None, None, :]
            spr = spr * (1 - core) + 255.0 * core          # saturated white centre
            cache[key] = spr.astype(np.float32)
        return cache[key]

    @staticmethod
    def _blit_max(frame: np.ndarray, spr: np.ndarray, cx: float, cy: float) -> None:
        h, w = frame.shape[:2]
        R = spr.shape[0] // 2
        x, y = int(round(cx)), int(round(cy))
        xa, ya, xb, yb = x - R, y - R, x + R + 1, y + R + 1
        sxa, sya = max(0, -xa), max(0, -ya)
        xa, ya = max(0, xa), max(0, ya)
        xb, yb = min(w, xb), min(h, yb)
        if xb <= xa or yb <= ya:
            return
        roi = frame[ya:yb, xa:xb]
        part = spr[sya:sya + (yb - ya), sxa:sxa + (xb - xa)]
        np.maximum(roi, part.astype(np.uint8), out=roi)

    def active(self) -> bool:
        return self.led_on or self.reflection or self.hot_pixels

    def draw(self, frame: np.ndarray, t: float, led_cfg: dict) -> np.ndarray:
        if not self.active():
            return frame
        frame = frame.copy()
        h, w = frame.shape[:2]
        s = w / 640.0
        if self.reflection:      # a static, same-coloured light (e.g. a standby LED / glossy reflection)
            self._blit_max(frame, self._get_sprite(led_cfg, 0.7 * s), 0.84 * w, 0.2 * h)
        if self.led_on and not self.occluded(t):
            x, y = self.position(t)
            self._blit_max(frame, self._get_sprite(led_cfg, self.scale * s), x * w, y * h)
        elif self.script:
            self.position(t)
        if self.hot_pixels:
            n = 60
            ys = self._rng.integers(0, h, n)
            xs = self._rng.integers(0, w, n)
            frame[ys, xs] = self._rng.integers(150, 256, (n, 3), dtype=np.uint8)
        return frame
