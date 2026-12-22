"""Live configuration store.

All tunable parameters live in one nested dict.  Defaults are defined here,
``config/settings.json`` (written by the dashboard "Save" button) is deep-merged
on top at start-up, and the dashboard can change any value at run time through
``ConfigStore.set``.  ``SCHEMA`` describes which values the dashboard exposes
as sliders / toggles.
"""
from __future__ import annotations

import copy
import json
import os
import threading
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS_PATH = os.path.join(ROOT, "config", "settings.json")

DEFAULTS: dict[str, Any] = {
    "camera": {
        # "synthetic", a webcam index ("0", "1" ...) or a stream URL
        # (e.g. "http://192.168.1.20:8080/video" from an IP-camera phone app)
        "source": "synthetic",
        # auto = DirectShow on Windows, AVFoundation on macOS, V4L2 on Linux
        "backend": "auto",           # auto | dshow | msmf | avfoundation | v4l2 | any   (webcam indices only)
        "width": 640,
        "height": 480,
        "fps": 30,
        "process_width": 640,        # frames are resized to this width before processing
        "mirror": True,              # selfie view: image right == viewer's right == screen +x
        "reconnect_s": 2.0,
        # Exposure / white balance per lighting regime. "apply" must be enabled
        # explicitly because not every camera driver accepts these properties.
        "profiles": {
            "dormant": {"apply": False, "auto_exposure": False, "exposure": -8.0, "gain": 0.0,
                        "auto_wb": False, "wb_temperature": 4600},
            "active": {"apply": False, "auto_exposure": True, "exposure": -5.0, "gain": 0.0,
                       "auto_wb": True, "wb_temperature": 4600},
        },
    },
    "led": {
        "mode": "white",             # white (phone flashlight / white torch) | color (coloured LED)
        "hue_center": 105,           # OpenCV hue 0..179  (~105 blue, ~60 green, ~0 red, ~150 magenta)
        "hue_tolerance": 18,
        "profiles": {
            # Dark room before activation: prioritise any bright compact light.
            "dormant": {"v_min": 170, "color_v_min": 80, "s_min": 70, "white_s_max": 70, "gray_min": 0,
                        "halo_px": 7, "color_support_min": 0.12, "area_min": 6, "area_max": 20000,
                        "circularity_min": 0.15, "static_reject_s": 6.0},
            # Projected world lights the room: stricter colour + brightness, and a much longer
            # static window (a hand-held torch is never perfectly still for 12 s).
            "active": {"v_min": 200, "color_v_min": 120, "s_min": 100, "white_s_max": 70, "gray_min": 0,
                       "halo_px": 7, "color_support_min": 0.2, "area_min": 6, "area_max": 20000,
                       "circularity_min": 0.15, "static_reject_s": 12.0},
        },
        "open_kernel": 3,
        "close_kernel": 5,
        "confirm_frames": 4,         # consecutive gated detections before a track is trusted
        "max_coast_frames": 10,      # frames a track survives without a detection
        "gate_base": 0.06,           # association gate (normalised units) + max_speed * dt
        "max_speed": 6.0,            # normalised frame units per second
        "still_eps": 0.004,          # motion range below which a blob counts as static
        "static_memory_s": 30.0,     # how long a rejected static light stays blacklisted
        "smoothing_min_cutoff": 1.2, # One-Euro filter
        "smoothing_beta": 2.0,
    },
    "gesture": {
        "min_displacement": 0.15,    # fraction of frame height
        "min_duration": 0.25,
        "max_duration": 2.5,
        "hold_s": 0.4,
        "hold_tolerance": 0.06,
        "start_tolerance": 0.04,
        "min_straightness": 0.5,     # net displacement / path length
        "max_lateral_ratio": 1.0,    # |dx| / |dy|
        "min_tracked_ratio": 0.6,     # flashlights dim/blur while being raised
        "min_confidence": 0.15,      # mean LED tracking confidence during the gesture
        "cooldown_s": 3.0,
        "deactivation": "led_off",   # led_off | down_gesture | both
        "down_min_displacement": 0.35,
        "down_end_min_y": 0.7,
    },
    "fsm": {
        "arm_s": 0.4,
        "arm_min_confidence": 0.3,
        "disarm_s": 1.0,
        "awaken_duration": 3.2,
        "close_duration": 3.0,
        "loss_debounce_s": 0.2,
        "close_loss_s": 2.5,         # sustained LED absence that closes the portal
        "camera_loss_close_s": 15.0, # grace period when the camera itself disconnects
        "exposure_settle_s": 1.5,
        "rearm_delay_s": 1.5,
        "armed_hint": True,          # faint embers on the wall while armed (False = pure black)
    },
    "torch": {
        "homography": None,          # 3x3 camera->portal mapping from the calibration wizard
        "input_rect": [0.1, 0.1, 0.9, 0.9],  # used when no homography: camera region mapped to the portal
        "intensity": 32.0,
        "angle_deg": 17.0,
        "penumbra": 0.5,
        "distance": 22.0,
        "decay": 1.35,
        "color": "#ffae5c",
        "flicker": 0.12,
        "response": 14.0,            # smoothing rate (1/s) of the spotlight target on the projector
        "hand_offset": [0.2, -0.35, 0.0],
        "lost_dim": 0.35,
        "beam": 0.3,
    },
    "head": {
        "enabled": False,            # only needed for world.pov_mode == "head"
        "always_on": False,          # also track faces before activation (not required for the dormant state)
        "simulate": False,
        "sim_eye": [0.0, 0.0, 2.2],
        "detect_width": 320,
        "min_score": 0.6,
        "hfov_deg": 62.0,
        "iod_m": 0.063,
        "cam_offset_m": [0.0, -0.7, 0.0],   # camera position relative to the projected image centre
        "gain": [1.0, 1.0, 1.0],
        "offset": [0.0, 0.0, 0.0],
        "min_confidence": 0.35,
        "smoothing_min_cutoff": 0.8,
        "smoothing_beta": 0.8,
    },
    "world": {
        "screen_width_m": 2.0,       # physical width of the projected image
        "default_eye": [0.0, 0.0, 2.2],
        "ambient": 0.05,
        "ambient_boost": 0.0,        # optional extra room light for face tracking
        "exposure": 1.1,
        "dust": 1.0,
        "rim": 0.55,
        "head_response": 9.0,
        # Viewpoint control:  "torch" = the LED also steers the viewpoint (peek where you point),
        #                     "head"  = face tracking (head-coupled perspective), "fixed" = static.
        "pov_mode": "fixed",
        "pov_range_x": 0.9,          # max sideways eye shift (m) when the torch is at the image edge
        "pov_range_y": 0.45,         # max vertical eye shift (m)
        "pov_response": 3.0,         # viewpoint smoothing (1/s): slower than the beam for a calm camera
    },
    "projector": {
        # Projection area (corner pin), set on the projector page with M or from the dashboard:
        # [[x, y] x4] as fractions of the projector screen, order TL, TR, BR, BL; None = full screen.
        "corners": None,
    },
    "debug": {
        "stream_fps": 12,
        "jpeg_quality": 70,
    },
}

# Dashboard parameter schema: (group, path, label, min, max, step) or bool/select entries.
SCHEMA: list[dict[str, Any]] = []


def _num(group, path, label, lo, hi, step):
    SCHEMA.append({"group": group, "path": path, "label": label, "type": "number",
                   "min": lo, "max": hi, "step": step})


def _bool(group, path, label):
    SCHEMA.append({"group": group, "path": path, "label": label, "type": "bool"})


def _select(group, path, label, options):
    SCHEMA.append({"group": group, "path": path, "label": label, "type": "select", "options": options})


_select("LED detection", "led.mode", "LED mode", ["color", "white"])
_num("LED detection", "led.hue_center", "Hue centre (0-179)", 0, 179, 1)
_num("LED detection", "led.hue_tolerance", "Hue tolerance", 2, 60, 1)
_num("LED detection", "led.open_kernel", "Opening kernel (px)", 1, 15, 2)
_num("LED detection", "led.close_kernel", "Closing kernel (px)", 1, 21, 2)
for _p, _title in (("dormant", "Dormant profile"), ("active", "Active profile")):
    _g = f"LED {_title}"
    _num(_g, f"led.profiles.{_p}.v_min", "Brightness V min", 50, 255, 1)
    _num(_g, f"led.profiles.{_p}.color_v_min", "Colour V min", 0, 255, 1)
    _num(_g, f"led.profiles.{_p}.s_min", "Saturation min", 0, 255, 1)
    _num(_g, f"led.profiles.{_p}.white_s_max", "White mode S max", 0, 255, 1)
    _num(_g, f"led.profiles.{_p}.gray_min", "Gray min (0=off)", 0, 255, 1)
    _num(_g, f"led.profiles.{_p}.halo_px", "Halo search radius", 1, 25, 1)
    _num(_g, f"led.profiles.{_p}.color_support_min", "Colour support min", 0, 1, 0.01)
    _num(_g, f"led.profiles.{_p}.area_min", "Area min (px)", 1, 500, 1)
    _num(_g, f"led.profiles.{_p}.area_max", "Area max (px)", 50, 20000, 10)
    _num(_g, f"led.profiles.{_p}.circularity_min", "Circularity min", 0, 1, 0.01)
    _num(_g, f"led.profiles.{_p}.static_reject_s", "Static reject after (s, 0=off)", 0, 30, 0.5)
_num("LED tracking", "led.confirm_frames", "Confirm frames", 1, 20, 1)
_num("LED tracking", "led.max_coast_frames", "Max coast frames", 0, 30, 1)
_num("LED tracking", "led.gate_base", "Gate base", 0.01, 0.5, 0.01)
_num("LED tracking", "led.max_speed", "Max speed (frames/s)", 0.5, 15, 0.1)
_num("LED tracking", "led.still_eps", "Static motion eps", 0.0005, 0.03, 0.0005)
_num("LED tracking", "led.smoothing_min_cutoff", "One-Euro min cutoff", 0.05, 10, 0.05)
_num("LED tracking", "led.smoothing_beta", "One-Euro beta", 0, 20, 0.1)
_num("Gesture", "gesture.min_displacement", "Min upward displacement", 0.05, 0.8, 0.01)
_num("Gesture", "gesture.min_duration", "Min duration (s)", 0.05, 3, 0.05)
_num("Gesture", "gesture.max_duration", "Max duration (s)", 0.2, 5, 0.05)
_num("Gesture", "gesture.hold_s", "Final hold (s)", 0, 3, 0.05)
_num("Gesture", "gesture.hold_tolerance", "Hold tolerance", 0.005, 0.15, 0.005)
_num("Gesture", "gesture.min_straightness", "Min straightness", 0, 1, 0.01)
_num("Gesture", "gesture.max_lateral_ratio", "Max lateral ratio", 0.05, 3, 0.05)
_num("Gesture", "gesture.min_tracked_ratio", "Min tracked ratio", 0, 1, 0.01)
_num("Gesture", "gesture.cooldown_s", "Cooldown (s)", 0, 15, 0.1)
_select("Gesture", "gesture.deactivation", "Deactivation", ["led_off", "down_gesture", "both"])
_num("Gesture", "gesture.down_min_displacement", "Down gesture displacement", 0.05, 0.9, 0.01)
_num("Gesture", "gesture.down_end_min_y", "Down gesture end zone (y)", 0, 1, 0.01)
_num("State machine", "fsm.arm_s", "Arm after LED seen (s)", 0, 3, 0.05)
_num("State machine", "fsm.arm_min_confidence", "Arm min confidence", 0, 1, 0.01)
_num("State machine", "fsm.disarm_s", "Disarm after loss (s)", 0.1, 5, 0.05)
_num("State machine", "fsm.awaken_duration", "Awakening duration (s)", 0.5, 10, 0.1)
_num("State machine", "fsm.close_duration", "Closing duration (s)", 0.5, 10, 0.1)
_num("State machine", "fsm.loss_debounce_s", "Loss debounce (s)", 0, 2, 0.05)
_num("State machine", "fsm.close_loss_s", "Close after sustained loss (s)", 0.3, 15, 0.1)
_num("State machine", "fsm.camera_loss_close_s", "Close after camera loss (s)", 1, 120, 1)
_num("State machine", "fsm.exposure_settle_s", "Exposure settle (s)", 0, 5, 0.1)
_num("State machine", "fsm.rearm_delay_s", "Re-arm delay (s)", 0, 10, 0.1)
_bool("State machine", "fsm.armed_hint", "Faint embers while armed")
_num("Torch", "torch.intensity", "Intensity", 0, 300, 1)
_num("Torch", "torch.angle_deg", "Beam half-angle (deg)", 4, 60, 0.5)
_num("Torch", "torch.penumbra", "Penumbra", 0, 1, 0.01)
_num("Torch", "torch.distance", "Range (m)", 2, 60, 0.5)
_num("Torch", "torch.flicker", "Flame flicker", 0, 0.6, 0.01)
_num("Torch", "torch.response", "Response (1/s)", 1, 40, 0.5)
_num("Torch", "torch.lost_dim", "Dim while lost", 0, 1, 0.01)
_num("Torch", "torch.beam", "Visible beam", 0, 1, 0.01)
_bool("Head tracking", "head.enabled", "Head tracking enabled")
_bool("Head tracking", "head.always_on", "Track faces in dormant/armed too")
_bool("Head tracking", "head.simulate", "Simulate head (dashboard pad)")
_num("Head tracking", "head.min_score", "Face score min", 0.1, 1, 0.01)
_num("Head tracking", "head.hfov_deg", "Camera horizontal FOV", 30, 120, 0.5)
_num("Head tracking", "head.min_confidence", "Use head above confidence", 0, 1, 0.01)
_num("Head tracking", "head.smoothing_min_cutoff", "One-Euro min cutoff", 0.05, 10, 0.05)
_num("Head tracking", "head.smoothing_beta", "One-Euro beta", 0, 10, 0.05)
_num("World", "world.screen_width_m", "Projected width (m)", 0.3, 8, 0.05)
_num("World", "world.ambient", "Cave ambient", 0, 0.5, 0.005)
_num("World", "world.ambient_boost", "Room light boost", 0, 1, 0.01)
_num("World", "world.exposure", "Exposure", 0.2, 3, 0.05)
_num("World", "world.dust", "Dust", 0, 2, 0.05)
_num("World", "world.rim", "Portal rim glow", 0, 2, 0.05)
_num("World", "world.head_response", "Head response (1/s)", 1, 30, 0.5)
_select("Viewpoint", "world.pov_mode", "Viewpoint follows", ["torch", "head", "fixed"])
_num("Viewpoint", "world.pov_range_x", "Torch POV sideways range (m)", 0, 2.5, 0.05)
_num("Viewpoint", "world.pov_range_y", "Torch POV vertical range (m)", 0, 1.5, 0.05)
_num("Viewpoint", "world.pov_response", "Torch POV response (1/s)", 0.5, 20, 0.5)
_bool("Camera", "camera.mirror", "Mirror image")
for _p in ("dormant", "active"):
    _g = f"Camera {_p} exposure"
    _bool(_g, f"camera.profiles.{_p}.apply", "Apply this profile")
    _bool(_g, f"camera.profiles.{_p}.auto_exposure", "Auto exposure")
    _num(_g, f"camera.profiles.{_p}.exposure", "Exposure (driver units)", -13, 0, 0.5)
    _num(_g, f"camera.profiles.{_p}.gain", "Gain", 0, 255, 1)
    _bool(_g, f"camera.profiles.{_p}.auto_wb", "Auto white balance")
    _num(_g, f"camera.profiles.{_p}.wb_temperature", "WB temperature (K)", 2000, 9000, 50)
_num("Debug", "debug.stream_fps", "Debug stream FPS", 1, 30, 1)


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class ConfigStore:
    """Thread-safe nested configuration with dotted-path access."""

    def __init__(self, path: str | None = SETTINGS_PATH, overrides: dict | None = None):
        self.path = path
        self._lock = threading.RLock()
        data = copy.deepcopy(DEFAULTS)
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = deep_merge(data, json.load(f))
            except (OSError, ValueError) as exc:
                print(f"[config] could not read {path}: {exc} - using defaults")
        if overrides:
            data = deep_merge(data, overrides)
        self.data = data
        self.version = 0

    # -- access ------------------------------------------------------------
    def get(self, path: str, default: Any = None) -> Any:
        node: Any = self.data
        for key in path.split("."):
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return node

    def section(self, name: str) -> dict:
        return self.data[name]

    def set(self, path: str, value: Any) -> Any:
        """Set a value, coercing it to the type of the existing value."""
        with self._lock:
            keys = path.split(".")
            node = self.data
            for key in keys[:-1]:
                node = node.setdefault(key, {})
            old = node.get(keys[-1])
            value = _coerce(value, old)
            node[keys[-1]] = value
            self.version += 1
            return value

    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self.data)

    def save(self) -> str:
        if not self.path:
            raise RuntimeError("config store has no path")
        with self._lock:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
            os.replace(tmp, self.path)
        return self.path

    def save_paths(self, paths: list[str]) -> str:
        """Write only these settings into the settings file, leaving its other values as they are."""
        if not self.path:
            raise RuntimeError("config store has no path")
        with self._lock:
            try:
                with open(self.path, encoding="utf-8") as f:
                    stored = json.load(f)
            except (OSError, ValueError):
                stored = {}
            for path in paths:
                keys = path.split(".")
                src, dst = self.data, stored
                for key in keys[:-1]:
                    src = src[key]
                    dst = dst.setdefault(key, {})
                dst[keys[-1]] = copy.deepcopy(src[keys[-1]])
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(stored, f, indent=2)
            os.replace(tmp, self.path)
        return self.path


def _coerce(value: Any, like: Any) -> Any:
    if like is None or value is None:
        return value
    if isinstance(like, bool):
        if isinstance(value, str):
            return value.lower() in ("1", "true", "yes", "on")
        return bool(value)
    if isinstance(like, int) and not isinstance(like, bool):
        return int(round(float(value)))
    if isinstance(like, float):
        return float(value)
    if isinstance(like, list) and isinstance(value, list):
        return [_coerce(v, like[i]) if i < len(like) else v for i, v in enumerate(value)]
    return value
