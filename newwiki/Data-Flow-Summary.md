# Data Flow Summary

**Applies to:** Dosidicus 3.5.0

This page follows information through the running simulation. It distinguishes world-owned inputs, network computation, learning evidence and behaviour outputs.

## 1. World state becomes neural input

`TamagotchiLogic.update_simulation()` advances the tank and squid simulation. It updates world objects and supplies the current squid state to the brain. Vision is handled separately by `VisionWorker`: the main thread sends a lightweight squid snapshot and extracted scene objects; the worker returns a `VisionResult`.

World-owned values include the seven core drives (hunger, happiness, cleanliness, sleepiness, satisfaction, anxiety and curiosity) and input/percept signals such as `can_see_food`, `can_see_plant`, `is_eating`, `is_sleeping`, `is_sick` and movement/action context. The brain does not independently invent these external facts.

## 2. External inputs and propagation

`BrainWidget.update_state(new_state)` accepts new world values and normalises sensor activations. On a propagation tick, `ExternallyDriven.drive_external_neurons()` writes world percepts and the squid's current actions into the network as externally driven neurons.

`BrainWidget.propagate_activations()` calls the one transfer-function implementation in `src/propagation.py`. World-owned sensor and core-drive values are not overwritten by forward propagation. Network-driven neurons are updated using their own resting levels, smoothing, thresholds and synaptic input.

## 3. Behaviour selection and enactment

Action neurons form the motor bank. The action competition wiring and the activation levels determine which outputs are viable. `Squid.make_decision()` delegates to `DecisionEngine`, whose shared `select_action()` function compares eligible action activations relative to their own thresholds. This is not a Q-table or a separate reward-maximising policy.

The selected behaviour is carried out through the squid/body logic and the neuron-output binding system (`brain_neuron_outputs.py`). Some outputs are reflexes and can fire through bindings without winning the voluntary action contest; locomotion is the fallback when no voluntary action clears its threshold.

## 4. Evidence accumulation and learning

Every propagation tick calls `BrainWidget.observe_for_learning()`. It feeds the same live state to three relevant systems:

- `PlasticityEngine` accumulates co-activation and spike-timing evidence for eligible non-motor synapses.
- `ActionOutcomeLedger` advances open action episodes and settles consequences against baseline drift.
- `CapabilityMonitor` accumulates evidence about persistent limitations in the network.

The normal plasticity timer later commits the accumulated evidence. In 3.5.0, the default `[Hebbian] learning_interval` in `config.ini` is 20 seconds. This interval controls when accumulated evidence is committed; it is not the sampling interval. Evidence is collected every simulation tick.

Motor synapses are excluded from the ordinary plasticity update. `ActionDiscovery` handles selected motor/action associations using the difference between outcomes when a cue is present and when it is absent. Its spontaneous motor exploration is a probe, not an automatic final decision: the ordinary action contest still determines what the body does.

## 5. Structural plasticity

The capability monitor identifies deficits that are persistent, sufficiently severe and unresolved. `EnhancedNeurogenesis.find_deficit()` only returns deficits in its neuron-worthy set and applies additional evidence checks. A deficit that can be addressed through a missing or weak synapse is left to learning rather than patched by adding a neuron.

When a neuron is warranted, `EnhancedNeurogenesis` chooses the representation, creates and wires the neuron, stores its origin deficit and records the structural changes in the provenance ledger. Combination neurons can begin quiet and unestablished; probation review can take back structure that never becomes useful.

## 6. Sleep and persistence

While the squid sleeps, ordinary waking plasticity pauses and the consolidation manager replays selected activity and prunes weak, unused connections.

The game persists its state through a UUID-named ZIP save archive. The archive contains JSON sections such as `game_state.json`, `brain_state.json`, memory/statistics data and, in 3.5.0, `timeline.json`. The timeline puts recorded life events, neuron births and synapse formation into chronological order for the Laboratory tools.

## Main source files

| Responsibility | Implementation |
|---|---|
| Application startup | [`main.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/main.py) |
| Simulation/world bridge | [`src/tamagotchi_logic.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/tamagotchi_logic.py) |
| Individual squid | [`src/squid.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/squid.py) |
| Brain state and coordination | [`src/brain_widget.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_widget.py) |
| Propagation | [`src/propagation.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/propagation.py) |
| Ordinary plasticity | [`src/plasticity.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/plasticity.py) |
| Causal episodes | [`src/causal_learning.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/causal_learning.py) |
| Motor/action learning | [`src/action_discovery.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/action_discovery.py) |
| Capability diagnosis | [`src/capability.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/capability.py) |
| Structural growth | [`src/neurogenesis.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/neurogenesis.py) |
