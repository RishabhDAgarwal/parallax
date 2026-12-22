"""Thread-safe publish/subscribe event bus.

Every state-machine transition and tracking milestone is published here.
The web server forwards events to the browser (projector / dashboard), and
future modules (e.g. audio) can subscribe without touching tracking code::

    bus.subscribe("portal_opening", lambda ev: play("ignite.wav"))
    bus.subscribe("*", log_everything)
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

# Public event names (see README "Events").
LIGHT_DETECTED = "light_detected"
LIGHT_LOST = "light_lost"
ACTIVATION_GESTURE = "activation_gesture_detected"
DEACTIVATION_GESTURE = "deactivation_gesture_detected"
GESTURE_REJECTED = "gesture_rejected"          # diagnostic: a raise that almost counted, with reasons
PORTAL_OPENING = "portal_opening"
PORTAL_OPENED = "portal_opened"
TORCH_LOST = "torch_tracking_lost"
TORCH_REGAINED = "torch_tracking_regained"
PORTAL_CLOSING = "portal_closing"
PORTAL_CLOSED = "portal_closed"
STATE_CHANGED = "state_changed"
CAMERA_DISCONNECTED = "camera_disconnected"
CAMERA_CONNECTED = "camera_connected"
RESET = "reset"


@dataclass
class Event:
    name: str
    t: float                      # monotonic seconds (engine clock)
    wall: float = field(default_factory=time.time)
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "t": round(self.t, 4), "wall": self.wall, "data": self.data}


Handler = Callable[[Event], None]


class EventBus:
    def __init__(self, history: int = 200):
        self._subs: dict[str, list[Handler]] = {}
        self._lock = threading.Lock()
        self.history: deque[Event] = deque(maxlen=history)

    def subscribe(self, name: str, handler: Handler) -> Callable[[], None]:
        """Subscribe to one event name, or "*" for all. Returns an unsubscribe function."""
        with self._lock:
            self._subs.setdefault(name, []).append(handler)

        def unsubscribe() -> None:
            with self._lock:
                if handler in self._subs.get(name, []):
                    self._subs[name].remove(handler)
        return unsubscribe

    def publish(self, name: str, t: float, **data: Any) -> Event:
        ev = Event(name=name, t=t, data=data)
        with self._lock:
            self.history.append(ev)
            handlers = list(self._subs.get(name, [])) + list(self._subs.get("*", []))
        for h in handlers:
            try:
                h(ev)
            except Exception as exc:  # a faulty subscriber must never break tracking
                print(f"[events] handler for {name} failed: {exc!r}")
        return ev
