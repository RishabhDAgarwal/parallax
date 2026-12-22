# PARALLAX: notes for Claude Code

This project is moving to a new laptop. Read this file first, then `README.md`, which covers
the features, the image-processing pipeline and the controls in detail.

## What it is

A dark-room projection-mapping installation. A projector shows pure black on a wall. When a
person switches on a flashlight (torch) and points it at a webcam, the system **arms**. A deliberate
**upward flick** of the torch triggers a ~3 s cinematic animation (particles, cracks, a portal
tearing open, warm light) that reveals an original, Minecraft-inspired voxel cave behind the
wall. In the cave the torch becomes a virtual torch: a spotlight with shadows that lights up
where it points. Switching the torch off closes the portal and returns to black.

- **Python side** (`parallax/`): reads the webcam with OpenCV and finds the LED with classical
  image processing (threshold, morphology, connected components, contours, moments, smoothing,
  rejection of static lights and reflections). It also recognises the gesture, runs the state
  machine and serves everything over a stdlib HTTP/WebSocket server. Entry point: `run.py`.
- **Browser side** (`web/`): `projector.html` is the Three.js scene shown on the projector, with
  Three.js vendored in `web/vendor`, so no internet or Node is needed. `dashboard.html` is the
  control and debug panel (camera processing stages, gesture readout, sliders, simulation buttons).
- States: DORMANT → ARMED → AWAKENING → ACTIVE → CLOSING → DORMANT (`parallax/state_machine.py`).

## Set up on a new machine (macOS, Windows or Linux)

The project runs on all three: plain Python + OpenCV + NumPy, and a browser. It was built on
Windows, and the README's commands use the Windows `py -3.14` launcher. **On a Mac use
`python3` wherever the README says `py -3.14`.**

1. Python 3.10+ (developed on 3.14). Mac: from python.org or `brew install python`.
   Optionally make a venv: `python3 -m venv .venv && source .venv/bin/activate`.
2. `python3 -m pip install -r requirements.txt`
3. Check: `python3 -m unittest discover -s tests -t .` (35 tests, about 20 s, all should pass).
4. Try it without hardware: `python3 run.py` (synthetic camera). The dashboard opens in the
   browser. Use **Test open→close cycle**, or the **Simulation** buttons.
5. With the webcam: `python3 run.py --source 0 --show-projector`.
   - **macOS camera permission:** the first run asks for camera access for the app running
     Python (Terminal / iTerm / VS Code). If the camera doesn't work, enable that app in
     **System Settings → Privacy & Security → Camera**, then restart that app.
   - The camera backend is chosen automatically (`camera.backend = "auto"`: AVFoundation on
     macOS, DirectShow on Windows). If the wrong camera opens (an iPhone can appear as a
     Continuity Camera), try `--source 1`.
6. With a projector:
   - Mac: **System Settings → Displays**, set the projector to **Extended display** (not
     Mirror), placed to the right of the main display.
   - Windows: **Win+P → Extend**.
   - Then `python3 run.py --source 0 --kiosk`. This opens the projector page fullscreen on the
     second display, using Chrome or Edge (macOS: looked up in `/Applications`). If it doesn't
     land there, open the projector URL, drag the window to the projector and press **F**.

`config/settings.json` is not in git. It holds per-machine tuning saved from the dashboard
(thresholds, projection corners) and is created when you save. Defaults are in
`parallax/config.py`.

## Status (December 2026)

Working and tested on a laptop webcam with a phone/white flashlight:
- The full loop works: arm → flick → portal → cave with torch → torch off → close.
- **Projection area (corner pin)** was added on 2026-12-22. Press **M** on the projector page
  (or **Edit area on projector** on the dashboard), drag the 4 dots onto the target surface
  and press Enter. It is implemented as a standalone reusable module, `web/js/cornerpin.js`.
  It was verified only with screenshots: **it has not been tried on a real projector yet.**

The user's decisions so far (respect these):
- **Keep the viewpoint fixed** (`world.pov_mode = "fixed"`). The user disliked the torch moving
  the viewpoint. Head tracking (head-coupled perspective, via the YuNet face model in `models/`)
  exists but is **switched off on purpose**, to be revisited later. Don't turn it on unless asked.
- The gesture thresholds were relaxed because the originals were too strict for a real torch.
  The defaults are now a 15 % rise, ≥0.25 s, a 0.4 s hold and 60 % tracked. LED mode is `white`.
- The user prefers simple, working steps over a lot of options, and wants feature explanations
  rather than code explanations.

Known quirks:
- White mode reacts to any bright white light. A ceiling light or window in the webcam view can
  arm the system by itself, so dim the room or angle the camera away.
- When a flick is rejected, the console prints `gesture_rejected` with the reason
  (`hold`, `duration`, `lateral`, ...). Use it to coach the user or to tune thresholds.

## Next steps

1. **Real projector setup.** Connect the projector, run with `--kiosk`, then map the projection
   area with M. Then run **Torch calibration → Start 4-point wizard** on the dashboard (hold the
   torch on each projected target). Then set **World → Projected width** to the real width
   in metres. Fix whatever the real hardware shows up.
2. Tune the detection and the gesture for the real room (projector light now reflects back
   toward the camera; the static-light rejection should handle that, but check it).
3. Later, only when the user asks: head tracking / head-coupled perspective, and sound
   (browser events are already exposed on `window.parallax.events`, see README "Events").
