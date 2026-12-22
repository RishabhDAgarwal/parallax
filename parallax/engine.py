"""Vision engine: camera -> LED DIP -> gesture -> state machine -> telemetry.

One dedicated thread runs `Engine.step(frame, t)` for every new camera frame.
Nothing in here sleeps: the loop blocks only while waiting for the next frame
(with a short timeout) and every timing decision uses timestamps, so state
transitions stay correct even when the camera stalls or disconnects.

`step` is a plain function of (frame, t) and is used directly by the tests
with a simulated clock.
"""
from __future__ import annotations

import json
import queue
import threading
import time
from typing import Any, Callable

import cv2
import numpy as np

from . import events as E
from .calibration import TorchCalibration, map_to_portal
from .config import ConfigStore
from .events import EventBus
from .gesture import GestureRecognizer, GestureResult
from .head_tracker import HeadObservation, HeadTracker
from .led_tracker import LedObservation, LedTracker
from .sources import FrameSource, Simulator, make_source
from .state_machine import ACTIVE, ARMED, AWAKENING, CLOSING, DORMANT, FsmInput, PortalStateMachine

ACTIVE_PROFILE_STATES = (AWAKENING, ACTIVE, CLOSING)


class Engine:
    STALL_S = 0.3   # no frame for this long -> treat as "no measurement" ticks

    def __init__(self, cfg: ConfigStore, bus: EventBus | None = None,
                 on_telemetry: Callable[[str], None] | None = None,
                 on_config: Callable[[], None] | None = None, clock: Callable[[], float] = time.monotonic):
        self.cfg = cfg
        self.bus = bus or EventBus()
        self.clock = clock
        self.on_telemetry = on_telemetry
        self.on_config = on_config
        self.sim = Simulator()
        self.led = LedTracker(cfg.section("led"))
        self.gesture = GestureRecognizer(cfg.section("gesture"))
        self.fsm = PortalStateMachine(cfg.section("fsm"), cfg.section("gesture"), self.bus, t0=clock())
        self.head = HeadTracker(cfg.section("head"))
        self.calib = TorchCalibration()
        self.source: FrameSource | None = None
        self.cmds: queue.Queue = queue.Queue()
        self.scheduled: list[tuple[float, str]] = []
        self.debug_bundle: dict[str, Any] = {}
        self.camera_ok = False
        self.render_stats: dict[str, Any] = {}
        self.last_telemetry: dict[str, Any] = {}
        self.proc_ms = 0.0
        self.loop_fps = 0.0
        self._last_step_t = 0.0
        self._last_frame_t = 0.0
        self._running = False
        self._thread: threading.Thread | None = None
        self.bus.subscribe("*", self._on_event)

    # ------------------------------------------------------------------ lifecycle
    def set_source(self, spec: str) -> None:
        old = self.source
        if old is not None:
            old.stop()
        self.cfg.set("camera.source", spec)
        self.source = make_source(spec, self.cfg.section("camera"), self.sim)
        self.source.start()
        self._apply_camera_profile("active" if self.fsm.state in ACTIVE_PROFILE_STATES else "dormant")

    def start(self) -> None:
        if self.source is None:
            self.set_source(str(self.cfg.get("camera.source")))
        self._running = True
        self._thread = threading.Thread(target=self._run, name="engine", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=2.0)
        if self.source:
            self.source.stop()

    def post(self, msg: dict) -> None:
        """Thread-safe command entry point (used by the web server)."""
        self.cmds.put(msg)

    def _run(self) -> None:
        last_seq, prev_src = -1, None
        while self._running:
            src = self.source
            if src is not prev_src:          # source switched from the dashboard
                last_seq, prev_src = -1, src
            got = src.wait_frame(last_seq, 0.05) if src is not None else None
            t = self.clock()
            if got is not None:
                frame, _, seq = got
                last_seq = seq
                self._last_frame_t = t
                self._safe_step(frame, t)
            else:
                if t - self._last_frame_t > self.STALL_S:
                    self._safe_step(None, t)
                else:
                    self._drain_commands(t)

    def _safe_step(self, frame, t) -> None:
        try:
            self.step(frame, t)
        except Exception as exc:   # keep the installation alive; report on the dashboard
            import traceback
            traceback.print_exc()
            self.last_telemetry["error"] = repr(exc)

    # ------------------------------------------------------------------ commands
    def _drain_commands(self, t: float) -> None:
        while True:
            try:
                msg = self.cmds.get_nowait()
            except queue.Empty:
                break
            self._handle(msg, t)
        due = [c for c in self.scheduled if c[0] <= t]
        if due:
            self.scheduled = [c for c in self.scheduled if c[0] > t]
            for _, cmd in due:
                self.fsm.command(cmd)

    def _handle(self, msg: dict, t: float) -> None:
        cmd = msg.get("cmd")
        if cmd in ("force_open", "force_close", "arm"):
            self.fsm.command(cmd)
        elif cmd == "reset":
            self.scheduled.clear()
            self.fsm.command("reset")
            self.gesture.reset()
        elif cmd == "reset_tracker":
            self.led.reset()
            self.gesture.reset()
        elif cmd == "test_cycle":
            hold = float(msg.get("hold", 4.0))
            self.fsm.command("force_open")
            self.scheduled.append((t + self.cfg.get("fsm.awaken_duration") + hold, "force_close"))
        elif cmd == "sim":
            self.sim.handle(msg, t)
        elif cmd == "set_source":
            self.set_source(str(msg.get("source", "synthetic")))
        elif cmd == "calib_start":
            self.calib.start()
        elif cmd == "calib_cancel":
            self.calib.cancel()
        elif cmd == "calib_capture":
            obs = self.led.last_obs
            if obs.tracking:
                self._calib_result(self.calib.capture(obs.x, obs.y))
            else:
                self.calib.message = "no LED tracked - cannot capture"
        elif cmd == "calib_clear":
            self.cfg.set("torch.homography", None)
            self.calib.message = "torch calibration cleared (using input rectangle)"
            self._config_changed()
        elif cmd == "head_center":
            self.head.calibrate_center(self.cfg.set)
            self._config_changed()
        elif cmd == "render_stats":
            self.render_stats = {k: msg.get(k) for k in ("fps", "width", "height", "clients")}

    def _calib_result(self, H) -> None:
        if H is not None:
            self.cfg.set("torch.homography", H)
            self._config_changed()

    def _config_changed(self) -> None:
        if self.on_config:
            self.on_config()

    # ------------------------------------------------------------------ events
    def _on_event(self, ev: E.Event) -> None:
        if ev.name == E.PORTAL_OPENING:
            self._apply_camera_profile("active")
        elif ev.name in (E.PORTAL_CLOSED, E.RESET):
            self._apply_camera_profile("dormant")
            self.gesture.reset()

    def _apply_camera_profile(self, name: str) -> None:
        if self.source is not None:
            self.source.apply_profile(self.cfg.get(f"camera.profiles.{name}"))

    # ------------------------------------------------------------------ per-frame
    def _prepare(self, frame: np.ndarray) -> np.ndarray:
        pw = int(self.cfg.get("camera.process_width", 640))
        h, w = frame.shape[:2]
        if w != pw:
            frame = cv2.resize(frame, (pw, int(round(h * pw / w))), interpolation=cv2.INTER_AREA)
        if self.cfg.get("camera.mirror"):
            frame = cv2.flip(frame, 1)
        return frame

    def _room_light(self, t: float) -> float:
        s, el = self.fsm.state, self.fsm.elapsed(t)
        if s == AWAKENING:
            return min(1.0, el / max(0.1, self.cfg.get("fsm.awaken_duration")))
        if s == ACTIVE:
            return 1.0
        if s == CLOSING:
            return max(0.0, 1.0 - el / max(0.1, self.cfg.get("fsm.close_duration")))
        return 0.0

    def step(self, frame: np.ndarray | None, t: float) -> dict[str, Any]:
        t_start = time.perf_counter()
        self._drain_commands(t)
        state = self.fsm.state
        prof_name = "active" if state in ACTIVE_PROFILE_STATES else "dormant"
        prof = self.cfg.get(f"led.profiles.{prof_name}")
        hcfg = self.cfg.section("head")
        src_ok = self.source.connected if self.source is not None else frame is not None

        if src_ok != self.camera_ok:
            self.camera_ok = src_ok
            self.bus.publish(E.CAMERA_CONNECTED if src_ok else E.CAMERA_DISCONNECTED, t,
                             source=str(self.cfg.get("camera.source")))

        self.sim.room_light = self._room_light(t)
        stages: dict[str, Any] | None = None
        img = None
        head: HeadObservation
        head_on = hcfg["enabled"] or self.cfg.get("world.pov_mode") == "head"
        head_wanted = head_on and (state in ACTIVE_PROFILE_STATES or hcfg["always_on"])
        if frame is not None:
            img = self._prepare(frame)
            img = self.sim.draw(img, t, self.cfg.section("led"))
            if self.sim.occluded(t):                 # simulated occlusion hides real + simulated LED
                stages = self.led.segment(img, prof)
                stages.update(cands=[], chosen=None, gate=None, static_points=self.led.static_points)
                obs = self.led.blank(t)
            else:
                obs, stages = self.led.process(img, t, prof)
            if hcfg["simulate"]:
                head = self.head.simulated(t)
            elif head_wanted:
                head = self.head.process(img, t)
            else:
                head = self.head.idle()
        else:
            obs = self.led.blank(t)
            head = self.head.simulated(t) if hcfg["simulate"] else self.head.idle()

        gcfg = self.cfg.section("gesture")
        want_down = state == ACTIVE and gcfg["deactivation"] in ("down_gesture", "both")
        g = self.gesture.update(t, obs.x, obs.y, obs.detected, obs.confidence,
                                want_up=state == ARMED, want_down=want_down)
        self._report_near_miss(t, state, g)
        self.fsm.update(t, FsmInput(led_detected=obs.detected, led_confidence=obs.confidence,
                                    gesture_up=g.up, gesture_down=g.down, camera_ok=self.camera_ok))

        u, v = map_to_portal(obs.x, obs.y, self.cfg.section("torch"))
        if self.calib.active:
            self._calib_result(self.calib.auto_capture(t, obs.detected, obs.x, obs.y))

        self.proc_ms = 0.9 * self.proc_ms + 0.1 * (time.perf_counter() - t_start) * 1000
        if self._last_step_t:
            dt = t - self._last_step_t
            if dt > 0:
                self.loop_fps = 0.9 * self.loop_fps + 0.1 / dt if self.loop_fps else 1 / dt
        self._last_step_t = t

        tel = self._telemetry(t, obs, g, head, u, v, prof_name)
        self.last_telemetry = tel
        self.debug_bundle = {"frame": img, "stages": stages, "led": obs, "gesture": g, "head": head,
                             "state": self.fsm.state, "trajectory": self.gesture.trajectory(3.0)}
        if self.on_telemetry:
            self.on_telemetry(json.dumps(tel, separators=(",", ":")))
        return tel

    def _report_near_miss(self, t: float, state: str, g: GestureResult) -> None:
        """Publish why an attempted raise did not open the portal (shown in the event log / console)."""
        if state != ARMED or g.up:
            return
        m = g.up_metrics
        gcfg = self.cfg.section("gesture")
        attempt = m.displacement >= 0.6 * gcfg["min_displacement"] and m.hold_time >= 0.25
        if attempt and m.failed and m.failed != ["cooldown"] and t - getattr(self, "_last_reject", -1e9) > 2.0:
            self._last_reject = t
            self.bus.publish(E.GESTURE_REJECTED, t, failed=m.failed, displacement=round(m.displacement, 3),
                             duration=round(m.duration, 2), straightness=round(m.straightness, 2),
                             lateral=round(m.lateral, 2), tracked=round(m.tracked_ratio, 2))

    def _telemetry(self, t: float, obs: LedObservation, g: GestureResult, head: HeadObservation,
                   u: float, v: float, prof_name: str) -> dict[str, Any]:
        f = self.fsm
        src = self.source
        return {
            "type": "frame",
            "t": round(t, 4),
            "state": f.state,
            "elapsed": round(f.elapsed(t), 4),
            "duration": f.duration(),
            "torch_lost": f.torch_lost,
            "profile": prof_name,
            "led": obs.to_dict(),
            "torch": {"u": round(u, 4), "v": round(v, 4), "valid": obs.tracking},
            "gesture": g.to_dict(),
            "head": head.to_dict(),
            "camera": {"ok": self.camera_ok, "fps": round(src.fps if src else 0.0, 1),
                       "source": str(self.cfg.get("camera.source")),
                       "status": src.status if src else "", "props": src.props if src else {}},
            "perf": {"proc_ms": round(self.proc_ms, 2), "loop_fps": round(self.loop_fps, 1),
                     "render": self.render_stats},
            "sim": {"led": self.sim.led_on, "x": round(self.sim.x, 3), "y": round(self.sim.y, 3),
                    "script": self.sim.script_name if self.sim.script else "",
                    "reflection": self.sim.reflection, "hot_pixels": self.sim.hot_pixels,
                    "occluded": self.sim.occluded(t)},
            "calib": self.calib.state(),
        }

    def history(self) -> list[dict[str, Any]]:
        return list(self.fsm.history)
