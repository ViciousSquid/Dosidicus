# Vision System

**Applies to:** Dosidicus 3.5.0  
**Implementation:** `src/vision_cone.py`, `src/vision_worker.py`

The squid does not receive unrestricted coordinates for every object in the tank as its visual input. The game constructs a lightweight scene snapshot and the vision worker determines which objects fall inside the squid's view cone.

## View geometry

The shared geometry lives in `vision_cone.py`. The cone points in the direction the squid is facing and has a total angular width of 72 degrees. The visibility test uses the viewer's centre, view angle, cone angle, cone length and target centre.

The same geometry is used by the desktop vision worker and multiplayer/mobile-related perception paths, avoiding separate definitions of what the squid can see.

## Worker pipeline

The main thread extracts scene objects into simple records containing position, dimensions and category. It sends those records and a squid-vision snapshot to `VisionWorker`. The worker calculates visibility off the UI thread and emits a `VisionResult` when an update is ready.

The result contains visible food, plants, rocks, poop and other squid, plus convenience values such as `can_see_food`, `can_see_plant`, `can_see_squid` and nearest-food information. The current worker is limited to a maximum update frequency of 20 Hz.

## Brain-facing plant perception

The plant input changed in 3.5.0. The old `plant_proximity` value reported the distance to the nearest plant regardless of where the squid was facing and could report objects behind obstacles or behind the squid. The current percept is `plant_in_view`; the brain-facing sense is `can_see_plant`.

`can_see_plant` is a grown sense: the first time a plant enters the squid's view cone, neurogenesis can create the sensor. It is binary—there is a plant in view or there is not—not a distance reading. Legacy saved brains that contain `plant_proximity` are normalised by the brain I/O migration path to the current sensor name.

Food remains represented by the required `can_see_food` input. Seeing a squid is also a perceptual event and is distinct from proximity: the view cone determines whether the other squid is visible, while a separate proximity value can represent closeness independently of the direction the squid is facing.

## What the system does not imply

The vision worker calculates visibility; it does not decide what the squid wants to do. The resulting percepts feed the neural network, whose action activations and decision logic determine subsequent behaviour.

## Source

- [`src/vision_cone.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/vision_cone.py)
- [`src/vision_worker.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/vision_worker.py)
- [`src/brain_constants.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_constants.py)
- [`src/tamagotchi_logic.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/tamagotchi_logic.py)
