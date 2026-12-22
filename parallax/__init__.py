"""PARALLAX - The Awakening.

Head-tracked, LED-activated projection portal.

Modules
-------
config         live configuration store + parameter schema for the dashboard
events         thread-safe event bus (state changes, future audio hooks)
filters        One-Euro filter and small smoothing helpers
sources        camera / IP-stream / synthetic frame sources + LED simulator overlay
led_tracker    classical DIP pipeline for a self-illuminated LED in a dark room
gesture        temporal upward / downward gesture recognition on the LED trajectory
state_machine  DORMANT -> ARMED -> AWAKENING -> ACTIVE -> CLOSING finite state machine
head_tracker   YuNet face detection -> eye position in screen space (metres)
calibration    camera -> portal mapping for the torch (homography)
debugviz       intermediate stage visualisation for the dashboard
engine         vision loop tying everything together (one thread, no blocking sleeps)
server         stdlib asyncio HTTP + WebSocket + MJPEG server
"""

__version__ = "1.0.0"
