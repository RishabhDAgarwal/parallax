"""Explicit finite state machine for the installation.

    DORMANT  --(LED seen steadily for arm_s)------------------>  ARMED
    ARMED    --(LED absent for disarm_s)----------------------->  DORMANT
    ARMED    --(activation gesture)---------------------------->  AWAKENING
    AWAKENING--(awaken_duration elapsed)----------------------->  ACTIVE
    ACTIVE   --(LED absent >= close_loss_s | down gesture)----->  CLOSING
    CLOSING  --(close_duration elapsed)------------------------>  DORMANT

    manual:  force_open  DORMANT/ARMED -> AWAKENING
             force_close AWAKENING/ACTIVE -> CLOSING
             reset       any -> DORMANT

Every decision is timestamp based (no sleeps): `update(t, ...)` is called once
per engine tick and compares t with the stored entry / presence timestamps.
Transitions outside `ALLOWED` are refused, so an animation can never be
triggered twice (e.g. a second gesture during AWAKENING is ignored).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

from . import events as E
from .events import EventBus

DORMANT, ARMED, AWAKENING, ACTIVE, CLOSING = "DORMANT", "ARMED", "AWAKENING", "ACTIVE", "CLOSING"
STATES = (DORMANT, ARMED, AWAKENING, ACTIVE, CLOSING)

ALLOWED: dict[str, set[str]] = {
    DORMANT: {ARMED, AWAKENING},
    ARMED: {DORMANT, AWAKENING},
    AWAKENING: {ACTIVE, CLOSING, DORMANT},
    ACTIVE: {CLOSING, DORMANT},
    CLOSING: {DORMANT},
}


@dataclass
class FsmInput:
    led_detected: bool = False
    led_confidence: float = 0.0
    gesture_up: bool = False
    gesture_down: bool = False
    camera_ok: bool = True


class PortalStateMachine:
    def __init__(self, cfg: dict, gesture_cfg: dict, bus: EventBus, t0: float = 0.0):
        self.cfg = cfg
        self.gcfg = gesture_cfg
        self.bus = bus
        self.state = DORMANT
        self.entered = t0
        self.present_since: float | None = None
        self.absent_since: float | None = t0
        self.torch_lost = False
        self.settle_until = -1e9
        self.rearm_until = -1e9
        self.history: deque[dict[str, Any]] = deque(maxlen=60)
        self.rejected: deque[dict[str, Any]] = deque(maxlen=20)
        self._pending: list[str] = []

    # ------------------------------------------------------------------ helpers
    def duration(self) -> float:
        if self.state == AWAKENING:
            return float(self.cfg["awaken_duration"])
        if self.state == CLOSING:
            return float(self.cfg["close_duration"])
        return 0.0

    def elapsed(self, t: float) -> float:
        return t - self.entered

    def _go(self, to: str, t: float, reason: str) -> bool:
        frm = self.state
        if to == frm:
            return False
        if to not in ALLOWED[frm]:
            self.rejected.append({"t": t, "from": frm, "to": to, "reason": reason})
            return False
        self.state = to
        self.entered = t
        self.history.append({"t": round(t, 3), "from": frm, "to": to, "reason": reason})
        self.bus.publish(E.STATE_CHANGED, t, frm=frm, to=to, reason=reason, duration=self.duration())
        return True

    def command(self, cmd: str) -> None:
        """Queue a manual command; executed on the next update (engine thread)."""
        self._pending.append(cmd)

    # ------------------------------------------------------------------ main update
    def update(self, t: float, inp: FsmInput) -> str:
        cfg = self.cfg
        # presence bookkeeping
        if inp.led_detected:
            self.absent_since = None
            if self.present_since is None:
                self.present_since = t
        else:
            self.present_since = None
            if self.absent_since is None:
                self.absent_since = t

        for cmd in self._pending:
            self._manual(cmd, t)
        self._pending.clear()

        s = self.state
        if s == DORMANT:
            if (t >= self.rearm_until and self.present_since is not None
                    and t - self.present_since >= cfg["arm_s"]
                    and inp.led_confidence >= cfg["arm_min_confidence"]):
                if self._go(ARMED, t, "light detected"):
                    self.bus.publish(E.LIGHT_DETECTED, t, confidence=round(inp.led_confidence, 3))

        elif s == ARMED:
            if inp.gesture_up:
                self.bus.publish(E.ACTIVATION_GESTURE, t)
                self._open(t, "gesture")
            elif self.absent_since is not None and t - self.absent_since >= cfg["disarm_s"]:
                if self._go(DORMANT, t, "light lost"):
                    self.bus.publish(E.LIGHT_LOST, t)

        elif s == AWAKENING:
            # Tracking loss is ignored while the opening animation plays.
            if t - self.entered >= cfg["awaken_duration"]:
                if self._go(ACTIVE, t, "animation complete"):
                    self.settle_until = t + cfg["exposure_settle_s"]
                    self.torch_lost = False
                    self.bus.publish(E.PORTAL_OPENED, t)

        elif s == ACTIVE:
            mode = self.gcfg["deactivation"]
            if inp.gesture_down and mode in ("down_gesture", "both"):
                self.bus.publish(E.DEACTIVATION_GESTURE, t)
                self._close(t, "deactivation gesture")
            elif inp.led_detected:
                if self.torch_lost:
                    self.torch_lost = False
                    self.bus.publish(E.TORCH_REGAINED, t)
            elif self.absent_since is not None:
                # exposure changes after opening may briefly hide the LED: start counting after settling
                loss = t - max(self.absent_since, self.settle_until)
                if loss >= cfg["loss_debounce_s"] and not self.torch_lost:
                    self.torch_lost = True
                    self.bus.publish(E.TORCH_LOST, t, camera_ok=inp.camera_ok)
                limit = cfg["close_loss_s"] if inp.camera_ok else cfg["camera_loss_close_s"]
                led_off_closes = mode in ("led_off", "both") or not inp.camera_ok
                if led_off_closes and loss >= limit:
                    self._close(t, "light switched off" if inp.camera_ok else "camera lost")

        elif s == CLOSING:
            if t - self.entered >= cfg["close_duration"]:
                if self._go(DORMANT, t, "closing complete"):
                    self.rearm_until = t + cfg["rearm_delay_s"]
                    self.bus.publish(E.PORTAL_CLOSED, t)
        return self.state

    def _open(self, t: float, reason: str) -> None:
        if self._go(AWAKENING, t, reason):
            self.bus.publish(E.PORTAL_OPENING, t, duration=cfg_float(self.cfg, "awaken_duration"), reason=reason)

    def _close(self, t: float, reason: str) -> None:
        if self._go(CLOSING, t, reason):
            self.bus.publish(E.PORTAL_CLOSING, t, duration=cfg_float(self.cfg, "close_duration"), reason=reason)

    def _manual(self, cmd: str, t: float) -> None:
        if cmd == "force_open":
            self._open(t, "manual")
        elif cmd == "force_close":
            self._close(t, "manual")
        elif cmd == "reset":
            was = self.state
            if was != DORMANT:                # reset bypasses ALLOWED: valid from any state
                self.state, self.entered = DORMANT, t
                self.history.append({"t": round(t, 3), "from": was, "to": DORMANT, "reason": "manual reset"})
                self.bus.publish(E.STATE_CHANGED, t, frm=was, to=DORMANT, reason="manual reset", duration=0.0)
            self.torch_lost = False
            self.rearm_until = t + 0.5
            self.bus.publish(E.RESET, t, previous=was)
        elif cmd == "arm":
            if self.state == DORMANT and self._go(ARMED, t, "manual"):
                self.bus.publish(E.LIGHT_DETECTED, t, confidence=1.0, manual=True)


def cfg_float(cfg: dict, key: str) -> float:
    return float(cfg[key])
