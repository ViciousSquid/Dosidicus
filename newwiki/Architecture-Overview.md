# Architecture Overview

**Applies to:** Dosidicus 3.5.0

Dosidicus is a digital squid whose behaviour is produced by a live, plastic neural network. The network is not just a display of statistics: its action-neuron activations participate in choosing what the squid does. The game supplies sensory and physiological state, the network propagates activity and accumulates learning evidence, and action outputs are carried out by the squid and world systems.

## Application and simulation layers

The root `main.py` is the desktop application entry point. It handles process setup, language selection, save-slot selection, window construction, loading or creating a squid, plugin setup and shutdown. It does not own the recurring simulation loop.

`TamagotchiLogic` is the game/simulation coordinator. It owns the simulation timers and update loop, world interactions, needs/metabolism integration, save/load orchestration, vision-worker integration and the bridges between the game world and the brain.

`Squid` is the individual creature and its body-facing model: identity, personality, lifecycle, presentation and many interaction behaviours. It delegates behavioural selection to `DecisionEngine`. Needs and world simulation are coordinated by `TamagotchiLogic`; `Squid.update_needs()` is a historical stub, not the current metabolism implementation.

## Brain runtime

The desktop brain is represented by `BrainWidget`, hosted inside `SquidBrainWindow` (`brain_tool.py`). The widget holds the current activation state, neuron positions, synaptic weights and the live cognitive subsystems. It coordinates the reusable algorithms in:

- `propagation.py` — the authoritative forward-propagation and signal-baseline rules.
- `plasticity.py` — the single ordinary synaptic-plasticity engine, including accumulated co-activation and STDP integration.
- `causal_learning.py` — action episodes, observed consequences and provisional beliefs about the world.
- `action_discovery.py` — exploration and outcome-gated learning of selected cue-to-action/motor associations.
- `capability.py` — diagnosis of what the current network cannot adequately distinguish or do.
- `neurogenesis.py` — creation, wiring, recording and review of new functional neurons.
- `neural_provenance.py` — records the origin and reasons for synaptic and structural changes.
- `consolidation.py` and `sleep_consolidation.py` — sleep-time replay and consolidation.

The mathematical rules are deliberately separate from the Qt presentation layer so the headless and portable implementations can reuse them.

## One simulation tick

At a high level:

1. The world updates the squid, objects and environment.
2. The vision worker calculates which objects are in the squid's view cone and reports percepts.
3. The game updates world-owned sensors and physiological values in the brain state.
4. `BrainWidget` drives externally supplied action/percept neurons, propagates the network and records one tick of evidence for learning.
5. The decision engine reads the action-neuron activations and chooses an eligible behaviour. Output bindings and body logic enact it.
6. Outcome episodes settle as their observation windows close. Action Discovery can use the outcomes to teach selected action associations.
7. Periodic plasticity commits accumulated correlation/STDP evidence. Capability diagnosis can eventually authorize a neuron when a persistent representational deficit qualifies.
8. During sleep, waking plasticity pauses and consolidation replays selected activity and prunes weak, unused structure.

This is a conceptual order, not a guarantee that every operation is performed synchronously in one Python call. Timers and worker signals coordinate parts of the desktop application.

## What is not the architecture

- `BrainWorker` is **not** the active neural-computation engine in 3.5.0. Its old learning, propagation and neurogenesis handlers are retired.
- Neurogenesis is **not** driven by a novelty counter, stress counter or reward counter crossing a threshold.
- The decision engine is **not** a Q-learning implementation. It selects from action-neuron activations and their thresholds/competition.
- Action-to-motor learning is **not** ordinary Hebbian correlation. It is handled separately by Action Discovery using outcome evidence with and without cues.

## Related pages

- [Data Flow Summary](Data-Flow-Summary.md)
- [Action Discovery](Action-Discovery.md)
- [Neurogenesis](Neurogenesis.md)
- [Causal Learning](Causal-Learning.md)
- [Portable Brain Architecture](Portable-Brain-Architecture.md)
