# `vision_worker.py` — asynchronous visibility calculations

**Applies to:** Dosidicus 3.5.0  
**Source:** `src/vision_worker.py`

`VisionWorker` is a Qt worker thread dedicated to visibility calculations. It receives snapshots from the main simulation thread, calculates which scene objects are inside the squid's view cone, caches the latest result and emits signals when results are available.

## Input records

The worker receives a `SquidVisionState` containing the squid's position, dimensions, view direction, cone angle and window bounds. Scene objects are supplied as lightweight `SceneObject` records with position, size, category and optional identity/food metadata.

The main thread is responsible for extracting the scene objects from Qt graphics items. The worker should not be treated as an owner of the Qt scene.

## Output

`VisionResult` includes visible positions for food, plants, rocks, poop and other squid. It also includes the current binary percepts `can_see_food`, `can_see_plant` and `can_see_squid`, and nearest-food convenience information.

The worker uses the shared `in_view_cone()` geometry from `vision_cone.py`. The current cone is 72 degrees total, and the worker's maximum update rate is 20 Hz.

## Thread coordination

The worker stores the latest squid snapshot and scene-object list behind a mutex. State changes wake the worker. It calculates visibility away from the UI thread and emits `visibility_update`; it also emits `food_visibility_changed` when food visibility changes.

The worker's job is perception geometry and visibility caching. It does not run neural propagation, choose an action or execute the squid's behaviour.

## Source

- [`src/vision_worker.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/vision_worker.py)
- [`src/vision_cone.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/vision_cone.py)
