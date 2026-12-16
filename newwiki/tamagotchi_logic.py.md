# `tamagotchi_logic.py` — simulation and world coordinator

**Applies to:** Dosidicus 3.5.0  
**Source:** `src/tamagotchi_logic.py`

`TamagotchiLogic` coordinates the running tank simulation and connects the world, squid, brain, interface, plugins and persistence systems. It is the owner of the recurring simulation loop; it is not simply a thin wrapper around the squid.

## Responsibilities

The class creates and manages simulation timers, advances world objects, coordinates feeding/cleaning/medicine and other interactions, updates squid needs and lifecycle consequences, sends scene snapshots to the vision worker, updates the brain from world state and runs output bindings. It also manages saving/loading, statistics integration and plugin hooks.

The main update method is `update_simulation()`. It first runs the plugin pre-update hook and respects the paused simulation state. It then updates continuous statistics, decorations/world objects, interactions and vision input, and advances the squid's current physiology and behaviour. The simulation timer's interval represents elapsed simulation time; higher simulation speed changes the timer interval.

## Brain integration

The controller is the bridge between the simulated world and the neural system:

- `BrainNeuronHooks` provides input values derived from real game events and state.
- `VisionWorker` calculates visible objects and emits a `VisionResult`; the controller applies relevant percepts to the squid/brain.
- The brain window exposes the live `BrainWidget`.
- `NeuronOutputMonitor` evaluates output bindings and routes fired actions to game behaviours.
- The controller reports actual action starts and external interventions to the learning systems where applicable.

Do not model `neurogenesis_triggers` as the current growth authority. Historical counters and context flags may still be present in the controller, but 3.5.0 structural growth is diagnosed by `CapabilityMonitor` and authorized by the capability-driven neurogenesis path.

## Relationship to `Squid`

The controller owns the recurring world/simulation updates and many physiological transitions. `Squid` represents the individual creature and supplies identity, personality, lifecycle state, movement, interaction and body-facing behaviour. The historical `Squid.update_needs()` method is a stub; it was moved to the simulation/controller side.

## Persistence

The controller assembles the save sections, including game state, brain state, statistics, short- and long-term memory, optional custom-brain/achievement data and the 3.5.0 life timeline. The save manager writes those sections into a UUID-named ZIP archive.

## Source references

- [`src/tamagotchi_logic.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/tamagotchi_logic.py)
- [`src/brain_neuron_hooks.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_neuron_hooks.py)
- [`src/brain_neuron_outputs.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_neuron_outputs.py)
- [`src/vision_worker.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/vision_worker.py)
- [`src/life_timeline.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/life_timeline.py)
