"""PARALLAX - The Awakening.  Start the installation.

    python run.py                              # synthetic camera (no hardware needed)
    python run.py --source 0                   # first webcam (USB / phone-as-webcam app)
    python run.py --source http://192.168.1.20:8080/video   # IP-camera stream
    python run.py --source 0 --kiosk           # also open the projector page fullscreen on display 2

Then open the dashboard (laptop) and the projector page (projector display):
    http://127.0.0.1:8765/dashboard.html
    http://127.0.0.1:8765/projector.html      (press F or double-click for fullscreen)
"""
from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import webbrowser

from parallax.config import ConfigStore
from parallax.engine import Engine
from parallax.events import EventBus
from parallax.server import Server


def primary_width() -> int:
    """Width of the main display (the projector is assumed to sit to its right)."""
    try:
        if sys.platform == "win32":
            import ctypes
            return int(ctypes.windll.user32.GetSystemMetrics(0))
        import tkinter                      # macOS / Linux (ships with the python.org installers)
        root = tkinter.Tk()
        root.withdraw()
        w = int(root.winfo_screenwidth())
        root.destroy()
        return w
    except Exception:
        return 1920


def open_kiosk(url: str, x: int) -> None:
    """Open the projector page fullscreen on the extended display (Chrome or Edge)."""
    candidates = [
        shutil.which("msedge"), shutil.which("chrome"), shutil.which("google-chrome"), shutil.which("chromium"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ]
    exe = next((c for c in candidates if c and os.path.exists(c)), None)
    if not exe:
        print("[run] no Chrome/Edge found for kiosk mode - open the projector URL manually "
              "(drag the window to the projector, press F)")
        return
    profile = os.path.join(tempfile.gettempdir(), "parallax-projector-profile")
    subprocess.Popen([exe, f"--user-data-dir={profile}", "--kiosk", url, f"--window-position={x},0",
                      "--autoplay-policy=no-user-gesture-required", "--no-first-run",
                      "--disable-features=Translate"])


def main() -> None:
    ap = argparse.ArgumentParser(description="PARALLAX - The Awakening")
    ap.add_argument("--source", help="synthetic | webcam index | stream URL (overrides config)")
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to reach the dashboard from another device")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="do not open the dashboard automatically")
    ap.add_argument("--show-projector", action="store_true",
                    help="also open the projector page in a normal browser tab (laptop-only testing)")
    ap.add_argument("--kiosk", action="store_true", help="open the projector page fullscreen on the second display")
    ap.add_argument("--kiosk-x", type=int, default=None, help="x position of the projector display (default: primary width)")
    args = ap.parse_args()

    cfg = ConfigStore()
    if args.source is not None:
        cfg.set("camera.source", args.source)
    bus = EventBus()
    bus.subscribe("*", lambda ev: print(f"[event] {ev.name} {ev.data if ev.data else ''}"))
    engine = Engine(cfg, bus)
    server = Server(engine, cfg, bus, args.host, args.port)
    engine.start()

    base = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '') else args.host}:{args.port}"
    print(f"PARALLAX running - camera source: {cfg.get('camera.source')}")
    print(f"  dashboard : {base}/dashboard.html")
    print(f"  projector : {base}/projector.html   (F / double-click = fullscreen)")
    if not args.no_browser:
        webbrowser.open(f"{base}/dashboard.html")
    if args.show_projector:
        webbrowser.open_new(f"{base}/projector.html")
    if args.kiosk:
        open_kiosk(f"{base}/projector.html", args.kiosk_x if args.kiosk_x is not None else primary_width())
    try:
        asyncio.run(server.serve())
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        engine.stop()
        print("PARALLAX stopped")


if __name__ == "__main__":
    sys.exit(main())
