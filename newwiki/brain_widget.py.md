# `brain_widget.py` — live desktop brain runtime

**Applies to:** Dosidicus 3.5.0  
**Source:** `src/brain_widget.py`

`BrainWidget` is the desktop brain's live state holder and coordinator. It is also a Qt widget responsible for visualising the network, but its role is not merely decorative: it owns the activation state, neuron positions, synaptic weights and the live learning/structural-plasticity components used by the desktop squid.

## State and network responsibilities

The widget maintains the current neuron state, the weight map, neuron positions and related network metadata. It receives authoritative world/squid inputs through `update_state(new_state)`. When called with a new state, it normalises and stores the externally supplied values. A call without a new state advances network-driven neurons through the common propagation path.

The forward pass is implemented in `src/propagation.py`, not as a separate copy of the transfer function inside the widget. `BrainWidget.propagate_activations()` prepares external drives, chooses network-driven targets, supplies functional-neuron resting levels/strengths and calls the shared `propagate()` function.

## Learning systems owned by the live brain

The widget creates and coordinates the following components:

- `PlasticityEngine` — accumulates per-tick co-activation and spike-timing evidence and commits eligible non-motor synaptic changes.
- `CapabilityMonitor` — observes the live state and diagnoses persistent deficits.
- `ActionOutcomeLedger` — records action episodes, consequences and the squid's provisional beliefs.
- `ActionDiscovery` — explores selected unwired motor actions and learns cue-to-action associations from outcome differences.
- `EnhancedNeurogenesis` — creates and wires neurons when capability diagnosis establishes a qualifying representational need.
- `ConsolidationManager` — coordinates sleep-time replay/consolidation.
- `CausalLedger` / `RecordedSynapses` — preserve why structural and synaptic changes occurred.

`observe_for_learning()` is called from the propagation path each tick. It sends the same current state to capability observation and causal episode processing, and accumulates samples in the plasticity engine. The normal learning timer later commits accumulated evidence.

## Structural growth

The periodic neurogenesis entry point first handles orphan rescue, then consults the live capability monitor. The historical method name `check_neurogenesis_triggers()` is retained, but its meaning has changed: it no longer treats novelty, stress or reward thresholds as the growth decision. It passes an actionable deficit to the growth engine and records the cause.

## Rendering and UI

The widget also manages neuron positions, connection rendering, animations, tooltips, selection, zoom/pan interactions, reveal/growth animations and brain-view updates. Those presentation mechanisms display the state held by the runtime; they are not independent learning algorithms.

## Threading clarification

The widget may receive a `BrainWorker` reference from `SquidBrainWindow`, but 3.5.0 learning, forward propagation and capability-driven neurogenesis use the authoritative main-thread brain state. The worker's old compute handlers are retired.

## Source references

- [`src/brain_widget.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_widget.py)
- [`src/propagation.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/propagation.py)
- [`src/plasticity.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/plasticity.py)
- [`src/capability.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/capability.py)
- [`src/neurogenesis.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/neurogenesis.py)
