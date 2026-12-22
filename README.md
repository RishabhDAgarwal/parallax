# PARALLAX — The Awakening

A head-tracked projection portal that sleeps in darkness and awakens when a visitor
deliberately raises a small LED. The same LED then becomes a virtual torch that lights a
procedural voxel cave behind the wall; switching it off returns the installation to black.

```
camera ─► LED DIP pipeline ─► gesture recogniser ─► state machine ─► events ─┐
   │                                                                           ├─► WebSocket ─► projector (Three.js)
   └────► head tracker (YuNet) ───────────────────────────────────────────────┘                └► dashboard (laptop)
```

## Quick start

```powershell
py -3.14 -m pip install -r requirements.txt      # OpenCV + NumPy only
py -3.14 run.py                                   # synthetic camera, no hardware needed
```

The commands use the Windows `py` launcher. On **macOS / Linux** use `python3` instead
(`python3 -m pip install -r requirements.txt`, `python3 run.py ...`); see **macOS notes** below.

* Dashboard (laptop): <http://127.0.0.1:8765/dashboard.html> (opens automatically)
* Projector: <http://127.0.0.1:8765/projector.html> — drag to the projector display,
  press **F** or double-click for fullscreen. Or start with `--kiosk` to open it fullscreen
  on the second display automatically.

With real hardware:

```powershell
py -3.14 run.py --source 0                                  # USB webcam / phone-as-webcam app
py -3.14 run.py --source http://192.168.1.20:8080/video     # IP-camera app stream
py -3.14 run.py --source 0 --kiosk                          # + projector page fullscreen on display 2
```

The source can also be switched live from the dashboard (Camera panel).

### Try it without hardware

1. Run `py -3.14 run.py`, open the projector page in a second window.
2. Dashboard → **Simulation** → drag in the LED pad (a simulated LED appears) → state becomes `ARMED`.
3. Press **Upward gesture** → `AWAKENING` → `ACTIVE`. Drag the pad: the torch follows.
4. Press **Loss 0.8 s**: the torch dims but the portal stays open.
5. Press **LED on/off**: after 2.5 s the portal closes and dissolves back to black.
6. Try the negative tests (**Jitter**, **Walk**, **Flick**): none of them opens the portal.

The simulator *draws* the LED (coloured halo, saturated white core, hand tremor) into the
camera frame, so simulation exercises the real image-processing pipeline — on synthetic frames
or on top of a live camera feed.

`projector.html?demo` runs the projector alone (no server): **O** open, **C** close, **R** reset,
mouse = torch, arrows/WASD/QE = head.

## Hardware setup

* Projector as an extended display (never power-cycled — darkness is rendered black).
* Camera (phone via USB-webcam or IP-camera app) placed at the projection wall, facing the room,
  so it sees both the LED and the viewer's face. Enter its position relative to the image
  centre in `head.cam_offset_m` (default: 0.7 m below the centre) and the projected width in
  **World → Projected width**.
* LED: a small battery LED, ideally **blue or green with a diffuser**. These hues are far from
  the warm palette of the projected cave, so colour segmentation separates them from the
  projection's own light. Set **LED detection → Hue centre** to its OpenCV hue (blue ≈ 105,
  green ≈ 60, red ≈ 0). The default `white` mode suits a phone flashlight or white torch;
  switch to `color` for a coloured LED (more robust once the world is lit).
* For reliable face tracking after activation, a dim lamp behind the viewer helps; the
  dashboard warns when the face is under-exposed (**World → Room light boost** also brightens
  the projected scene).

### Connecting the projector

1. Connect it (HDMI) and press **Win + P → Extend**. On a Mac: **System Settings → Displays**,
   select the projector and set it to **Extended display** (not Mirror), placed to the right.
2. `py -3.14 run.py --source 0 --kiosk` opens the projector page fullscreen on the second
   display (or drag a projector tab there and press **F**).
3. Map the projection area (below), then run **Torch calibration** on the dashboard.
4. Set **World → Projected width** to the real width of the image on the wall.

### macOS notes

* Use `python3` for every command. Install Python from python.org (or `brew install python`).
* The first webcam run triggers the macOS camera prompt for the app running Python (Terminal,
  iTerm or VS Code). If it was denied, enable that app in **System Settings → Privacy &
  Security → Camera** and restart it. A camera that "opens" but gives no frames is usually this.
* The webcam backend is picked automatically (`camera.backend = "auto"`: AVFoundation on macOS,
  DirectShow on Windows). `--source 0` is the built-in FaceTime camera. An iPhone nearby may
  show up as a Continuity Camera, so try `--source 1` if the wrong camera opens.
* `--kiosk` looks for Chrome or Edge in `/Applications`. If it can't find them, open the
  projector URL in any browser, drag the window to the projector and press **F**.

### Projection area (corner pin)

To project onto only part of the wall (a door, a panel, a poster), press **M** on the projector
page, or click **Edit area on projector** on the dashboard. A grid and four numbered dots
appear: drag each dot onto a corner of the surface. Dragging inside the area moves all of it,
**1–4**/**Tab** picks a corner, the arrow keys nudge it (Shift = ×10), **R** goes back to full
screen, **Enter**/**M** saves and **Esc** cancels. The whole render is warped into that shape
with a perspective-correct homography (so an angled projector works) and everything outside
stays black. The torch calibration targets are drawn inside the area too, so calibrate after
mapping.

The corners are saved in `config/settings.json` (`projector.corners`, fractions of the screen,
order TL TR BR BL) and in the browser. The mapping lives in [`web/js/cornerpin.js`](web/js/cornerpin.js),
a standalone file with no dependencies: copy it into any other web project and wrap your canvas
or video with `new CornerPin(element)`.

## Experience / state machine

| State | Projector | Leaves when |
|---|---|---|
| `DORMANT` | pure black | LED detected steadily for `arm_s` (0.4 s) → `ARMED` |
| `ARMED` | black (optionally a few faint embers that gather as the gesture progresses) | upward gesture → `AWAKENING`; LED gone `disarm_s` → `DORMANT` |
| `AWAKENING` | particles appear → converge on the boundary → cracks spread → opening expands → warm light floods the cave → torch ignites (`awaken_duration`, 3.2 s) | animation complete → `ACTIVE` |
| `ACTIVE` | head-coupled cave, LED-controlled torch, shadows, glinting minerals, chests | LED absent ≥ `close_loss_s` (2.5 s), or downward gesture if enabled → `CLOSING` |
| `CLOSING` | torch dies, world fades, boundary dissolves into particles (`close_duration`, 3 s) | → `DORMANT` (re-arm after `rearm_delay_s`) |

Transitions outside the allowed table are refused, so animations cannot double-trigger.
All timing is timestamp based (no sleeps). Brief occlusion only dims the torch
(`torch_tracking_lost` / `torch_tracking_regained`). LED loss is ignored during the
opening animation and the exposure-settle period. A camera disconnect gets a longer grace
period (`camera_loss_close_s`).

## Image-processing pipeline (`parallax/led_tracker.py`)

1. BGR → HSV (+ optional grayscale).
2. **Brightness threshold** `V ≥ v_min` (and `gray ≥ gray_min`).
3. **Colour threshold**: hue within `hue_center ± tol` (circular), `S ≥ s_min`, `V ≥ color_v_min`.
4. **LED segmentation**: `colour ∪ (bright ∩ dilate(colour, halo_px))`. A bright LED saturates
   the sensor, so its centre is white (low saturation). Bright pixels count only when the LED's
   coloured halo surrounds them, which rejects white reflections and projected highlights.
   White mode uses `bright ∩ (S ≤ white_s_max)`.
5. **Morphological opening** (removes hot pixels and sparkle), then **closing** (merges core and halo).
6. **Connected components** with area filter `[area_min, area_max]`.
7. **External contour** per component → circularity `4πA/P²` filter.
8. **Intensity-weighted image moments** → sub-pixel centroid; peak/mean V; colour support.
9. **Appearance score** = brightness × colour support × circularity.
10. **Temporal association**: constant-velocity prediction with a gate of
    `gate_base + max_speed·dt`, which rejects implausible jumps. A new track needs
    `confirm_frames` consecutive detections and may coast for `max_coast_frames`.
11. **Static-light rejection**: a light that has not moved more than `still_eps` for
    `static_reject_s` is blacklisted (6 s dormant, 12 s active). A hand-held LED always trembles.
    If a reflection was grabbed first, a comparable light that persists *and moves* takes over.
12. **One-Euro filter** smoothing, velocity estimate, confidence = score × confirmation × coasting decay.

Two parameter profiles (`dormant` / `active`) handle the dark room and the room lit by the
projected world. Camera exposure and white balance profiles are applied when the portal opens
and closes, if **Apply this profile** is enabled and the driver supports it. The dashboard
shows the values the driver accepted.

## Gesture recognition (`parallax/gesture.py`)

A sliding buffer of timestamped, normalised centroids. A raise fires when **all** of these hold:

* **final hold** — the LED has stayed within `hold_tolerance` for `hold_s` (0.5 s)
* **displacement** — before the hold it was ≥ `min_displacement` (20 % of frame height) lower
* **duration** — the rise took `min_duration`–`max_duration` (0.5–2 s)
* **straightness** — net displacement / path length ≥ 0.6
* **verticality** — `|dx|/|dy|` ≤ 0.8
* **tracking** — detected in ≥ 85 % of samples, with adequate confidence
* **cooldown** — no gesture in the last 3 s

Tremor fails the displacement and hold tests, walking fails verticality and straightness, and
noise fails tracking. A continuous confidence value drives the dashboard bar and the
armed-state embers. The optional downward gesture (deactivation = `down_gesture` / `both`)
must end in the lower part of the frame.

## Torch & calibration

The LED centroid is a **2-D controller**. It maps to portal coordinates through a homography
from the 4-point wizard (dashboard → *Torch calibration*: hold the LED over each projected
target; capture is automatic after 1.2 s still). Before calibration, a rectangle of the camera
image (`torch.input_rect`) is used. The projector casts a warm spotlight from the viewer's hand
position (eye + `hand_offset`) towards the point where the LED's portal position, seen from the
eye, meets the cave (exact voxel raycast). A single centroid does not give the torch's
orientation or its 3-D position, and the system does not claim to.

The torch has shadows (PCF soft), flame flicker, a faint volumetric beam, dust motes that
light up inside the beam, and mineral pixels that glint where the beam falls. Two treasure
chests open when lit for a moment; one is hidden in a side alcove that is only visible when
you move to the right.

## Viewpoint (World → Viewpoint follows)

* **`fixed` (default)**: a static viewpoint at `world.default_eye` — simplest, recommended to start.
* **`torch`**: the LED steers the viewpoint as well as the beam. The eye shifts
  *opposite* to where you point (by up to `pov_range_x` / `pov_range_y` metres), so pointing
  left lets you peek into the left of the cave and pointing up reveals the ceiling. It needs
  no face tracking, so it works in total darkness.
* **`head`**: head-coupled perspective from face tracking (below).

## Head-coupled perspective (optional, `pov_mode = head`)

YuNet face detection gives the eye midpoint and inter-ocular distance. A pinhole model
(`hfov_deg`, `iod_m`) converts these to metres, offset by the camera position. The projector
uses a generalised off-axis projection (Kooima): the frustum always passes through the edges of
the projected image, so the wall behaves like a window. Head and torch are independent. Use
**Calibrate head centre** while standing at the sweet spot. Below `min_confidence` the view
eases back to `world.default_eye`.

## Events (for future audio)

`light_detected`, `light_lost`, `activation_gesture_detected`, `deactivation_gesture_detected`,
`portal_opening`, `portal_opened`, `torch_tracking_lost`, `torch_tracking_regained`,
`portal_closing`, `portal_closed`, `state_changed`, `camera_connected`, `camera_disconnected`, `reset`.

Subscribe in Python without touching tracking code:

```python
bus.subscribe("portal_opening", lambda ev: play("ignite.wav"))
```

or in the browser (projector page):

```js
window.parallax.events.addEventListener('portal_opening', (e) => ...);
window.parallax.events.addEventListener('treasure_revealed', (e) => ...);   // local visual event
```

## Dashboard

Shows all nine processing stages (raw, HSV, brightness mask, colour mask, segmentation,
open+close, components/contours with rejection reasons, tracking overlay with gate and
trajectory, head tracking) and an enlargeable focus view. It also has the trajectory plot,
height + gesture-confidence timeline with state bands, every gesture criterion with
pass/fail, LED and head diagnostics, camera/processing/render FPS, state history and event
log. Its controls cover portal open/close/reset/test cycle, animation durations, LED and
head simulation, camera source and torch calibration. Every parameter has a live slider,
and **Save** writes `config/settings.json`, which is loaded at start-up.

## Tests

```powershell
py -3.14 -m unittest discover -s tests -t .
```

34 tests cover segmentation (saturated core, hot pixels, white reflections, static
reflections, jump rejection, white mode, coasting, reflection takeover), gesture acceptance
and rejection (tremor, walking, diagonal, flick, gaps, cooldown, downward), the state machine
(cycle, events, brief loss, duplicate triggers, camera loss, manual commands, re-arm), and an
end-to-end run from synthetic frames to the state machine with a simulated clock.

## Layout

```
run.py                     entry point
parallax/                  config, events, filters, sources (+simulator), led_tracker, gesture,
                           state_machine, head_tracker, calibration, debugviz, engine, server, websocket
web/projector.html         projector page   → js/projector/{main,world,textures,portal,torch,offaxis}.js
web/dashboard.html         laptop dashboard → js/dashboard.js, css/dashboard.css
web/vendor/                three.js r170 (vendored, works offline)
models/                    YuNet face detector (OpenCV Zoo)
tests/                     unittest suite
```
