"""Visualisation of every intermediate processing stage for the dashboard."""
from __future__ import annotations

from typing import Any

import cv2
import numpy as np

STAGES = [
    ("raw", "Raw camera"),
    ("hsv", "HSV (B=H G=S R=V)"),
    ("bright", "Brightness mask"),
    ("color", "Colour mask"),
    ("seg", "LED segmentation"),
    ("morph", "Open + close"),
    ("components", "Components / contours"),
    ("overlay", "Tracking overlay"),
    ("head", "Head tracking"),
]
STAGE_NAMES = [s for s, _ in STAGES]
TILE = (320, 240)

GREEN, YELLOW, RED, MAGENTA, CYAN, WHITE = (80, 255, 80), (0, 220, 255), (60, 60, 255), (255, 80, 255), (255, 230, 60), (255, 255, 255)


def _bgr(img: np.ndarray | None, shape) -> np.ndarray:
    if img is None:
        out = np.zeros((shape[0], shape[1], 3), np.uint8)
        cv2.putText(out, "n/a", (shape[1] // 2 - 20, shape[0] // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (90, 90, 90), 2)
        return out
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR) if img.ndim == 2 else img.copy()


def _text(img, txt, org, color=WHITE, scale=0.45, thick=1):
    cv2.putText(img, txt, org, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thick + 2, cv2.LINE_AA)
    cv2.putText(img, txt, org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


def components_view(st: dict[str, Any], shape) -> np.ndarray:
    base = (st["morph"] // 3) if st.get("morph") is not None else np.zeros(shape[:2], np.uint8)
    img = cv2.cvtColor(base, cv2.COLOR_GRAY2BGR)
    chosen = st.get("chosen")
    for c in st.get("cands", []):
        x, y, w, h = c.bbox
        if c is chosen:
            col = GREEN
        elif c.reject:
            col = RED
        elif c.static:
            col = MAGENTA
        else:
            col = YELLOW
        cv2.rectangle(img, (x - 2, y - 2), (x + w + 2, y + h + 2), col, 1)
        if c.contour is not None:
            cv2.drawContours(img, [c.contour.astype(np.int32)], -1, col, 1)
        label = c.reject or ("static" if c.static else f"{c.score:.2f}")
        _text(img, f"{label} a{c.area}", (x, max(12, y - 5)), col, 0.4)
    return img


def overlay_view(frame: np.ndarray, st: dict[str, Any] | None, info: dict[str, Any]) -> np.ndarray:
    img = frame.copy()
    h, w = img.shape[:2]
    if st:
        for sp in st.get("static_points", []):
            p = (int(sp["x"] * w), int(sp["y"] * h))
            cv2.drawMarker(img, p, MAGENTA, cv2.MARKER_TILTED_CROSS, 16, 2)
        for c in st.get("cands", []):
            if c.contour is not None and not c.reject:
                cv2.drawContours(img, [c.contour.astype(np.int32)], -1, YELLOW, 1)
        g = st.get("gate")
        if g:
            cv2.circle(img, (int(g[0] * w), int(g[1] * h)), max(2, int(g[2] * h)), (120, 120, 120), 1)
        ch = st.get("chosen")
        if ch is not None and ch.contour is not None:
            cv2.drawContours(img, [ch.contour.astype(np.int32)], -1, GREEN, 2)
    traj = info.get("trajectory") or []
    n = len(traj)
    for i in range(1, n):
        t0, x0, y0, d0 = traj[i - 1]
        t1, x1, y1, d1 = traj[i]
        if d0 and d1:
            a = i / n
            col = (int(255 * a), int(200 * a), int(60 + 100 * (1 - a)))
            cv2.line(img, (int(x0 * w), int(y0 * h)), (int(x1 * w), int(y1 * h)), col, 2, cv2.LINE_AA)
    led = info.get("led")
    if led is not None and led.tracking:
        p = (int(led.x * w), int(led.y * h))
        col = GREEN if led.detected else YELLOW
        cv2.drawMarker(img, p, col, cv2.MARKER_CROSS, 26, 2)
        cv2.circle(img, p, 14, col, 1)
        vx, vy = led.vx, led.vy
        cv2.arrowedLine(img, p, (int(p[0] + vx * w * 0.25), int(p[1] + vy * h * 0.25)), CYAN, 2, tipLength=0.25)
    _text(img, f"{info.get('state', '')}", (10, 24), CYAN, 0.7, 2)
    if led is not None:
        _text(img, f"conf {led.confidence:.2f}  area {led.area}  cand {led.n_candidates}", (10, 46))
    g = info.get("gesture")
    if g is not None:
        _text(img, f"gesture {g.up_metrics.confidence:.2f}  dy {g.up_metrics.displacement:+.2f}", (10, 66))
    return img


def head_view(frame: np.ndarray, head) -> np.ndarray:
    img = frame.copy()
    if head is None:
        return img
    if head.box:
        x, y, w, h = head.box
        cv2.rectangle(img, (x, y), (x + w, y + h), GREEN if head.valid else RED, 2)
    if head.eyes_px:
        for e in head.eyes_px:
            cv2.circle(img, (int(e[0]), int(e[1])), 3, CYAN, -1)
    ex, ey, ez = head.eye
    _text(img, f"eye x{ex:+.2f} y{ey:+.2f} z{ez:.2f} m", (10, 24), CYAN, 0.55, 1)
    _text(img, f"conf {head.confidence:.2f}  face L{head.face_brightness:.0f} C{head.face_contrast:.0f}", (10, 46))
    for i, wtxt in enumerate(head.warnings[:3]):
        _text(img, wtxt, (10, 70 + 20 * i), (80, 160, 255))
    if head.simulated:
        _text(img, "SIMULATED HEAD", (10, img.shape[0] - 12), MAGENTA)
    return img


def render_stage(name: str, bundle: dict[str, Any]) -> np.ndarray:
    frame = bundle.get("frame")
    if frame is None:
        img = np.zeros((TILE[1], TILE[0], 3), np.uint8)
        _text(img, "no camera frame", (60, 120), RED, 0.6)
        return img
    st = bundle.get("stages") or {}
    shape = frame.shape
    if name == "raw":
        return frame
    if name == "hsv":
        return st.get("hsv") if st.get("hsv") is not None else frame
    if name in ("bright", "color", "seg", "morph"):
        return _bgr(st.get(name), shape)
    if name == "components":
        return components_view(st, shape)
    if name == "overlay":
        return overlay_view(frame, st, bundle)
    if name == "head":
        return head_view(frame, bundle.get("head"))
    return frame


def mosaic(bundle: dict[str, Any], cols: int = 3) -> np.ndarray:
    tw, th = TILE
    rows = (len(STAGES) + cols - 1) // cols
    out = np.zeros((rows * th, cols * tw, 3), np.uint8)
    for i, (name, label) in enumerate(STAGES):
        img = render_stage(name, bundle)
        img = _bgr(img, (th, tw)) if img.ndim == 2 else img
        tile = cv2.resize(img, (tw, th), interpolation=cv2.INTER_AREA)
        cv2.rectangle(tile, (0, 0), (tw, 18), (25, 25, 25), -1)
        cv2.putText(tile, label, (6, 13), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (230, 230, 230), 1, cv2.LINE_AA)
        r, c = divmod(i, cols)
        out[r * th:(r + 1) * th, c * tw:(c + 1) * tw] = tile
        cv2.rectangle(out, (c * tw, r * th), ((c + 1) * tw - 1, (r + 1) * th - 1), (50, 50, 50), 1)
    return out
