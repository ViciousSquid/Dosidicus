# Portable Brain Architecture — desktop, headless and mobile

**Applies to:** Dosidicus 3.5.0  
**Core adapter:** `src/portable_brain.py`

Dosidicus separates cognitive rules from the desktop Qt interface so the same neural mechanisms can be used in more than one execution environment. The purpose is to avoid training or testing a second, divergent copy of the brain.

## Shared cognitive modules

The portable/headless brain imports the same core mechanisms used by the desktop brain:

- `brain_constants.py` — neuron populations, action/percept definitions and shared network conventions.
- `propagation.py` — forward propagation and externally driven action/percept neurons.
- `plasticity.py` — ordinary synaptic plasticity and STDP integration.
- `capability.py` — capability diagnosis.
- `causal_learning.py` — action episodes and outcome records.
- `action_discovery.py` — outcome-gated motor/action learning.
- `neural_provenance.py` — recorded structural and synaptic reasons.
- `consolidation.py` and `neurogenesis.py` — sleep consolidation and structural growth.

The desktop `BrainWidget` and the headless `HeadlessBrain`/portable adapter supply the state and operations those mechanisms require. The transfer function and learning mechanisms are imported, not reimplemented in the headless trainer.

## Headless trainer

`headless/headless_trainer.py` runs training without opening the Qt game. It uses `HeadlessBrain` from `src/portable_brain.py` and imports the shared modules. It can load a brain, run scenarios, use a fixed seed, save a trained brain and optionally serve a browser interface for observing and controlling a session.

The browser trainer is a view/control surface for the headless engine, not a separate JavaScript implementation of the cognitive rules. The older browser step trainer was removed because it had its own copy of brain behaviour and could drift from the game.

## Android

The Android build packages the shared UI-independent modules and its engine uses the same core concepts, including the shared decision/learning components where they are included by the build. Android still has its own platform-facing tank, rendering and lifecycle integration; "shared brain architecture" does not mean the entire desktop Qt application or world simulation runs unchanged on Android.

## Why this matters

A brain learned in a headless run is useful only if the game can interpret it with compatible rules. Sharing the propagation, plasticity, capability and learning modules reduces the risk that the trainer's brain behaves differently after loading into the game.

The headless environment is still an experimental simulation environment. Its world dynamics/scenarios can differ from a live desktop tank, so behavioural outcomes should be validated in the target runtime as well as in the trainer.

## Source references

- [`src/portable_brain.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/portable_brain.py)
- [`headless/headless_trainer.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/headless/headless_trainer.py)
- [`headless/README.md`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/headless/README.md)
- [`src/propagation.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/propagation.py)
- [Android module inclusion](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/android/prepare_apk.py)
