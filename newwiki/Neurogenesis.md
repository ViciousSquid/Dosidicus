# Neurogenesis — capability-driven structural plasticity

**Applies to:** Dosidicus 3.5.0  
**Implementation:** `src/capability.py` and `src/neurogenesis.py`

Neurogenesis is the creation of new functional neurons and the connections that give them a role in the existing network. In 3.5.0, the governing idea is that a neuron is grown because the current network cannot adequately represent something it needs to distinguish—not simply because an interesting event occurred.

## Diagnosis and authorization

`CapabilityMonitor` observes the live network and accumulates evidence about functional deficits. It evaluates whether a recurring situation is represented by existing activity, whether input pathways are usable, whether important distinctions are collapsed and whether a cue/outcome capability has a usable expression path.

A deficit becomes actionable only after it meets configured persistence/observation/severity conditions and remains unresolved. This gives ordinary synaptic learning, causal learning and sleep consolidation an opportunity to address the problem first.

`EnhancedNeurogenesis.find_deficit()` then applies a stricter filter: only deficits in the neuron-worthy set and passing the engine's evidence tests can become new neurons. The capability monitor can diagnose problems that do not justify growth. A missing or weak connection, or a drive that remains uncomfortable, is not automatically a reason to add structure.

## What can warrant a neuron?

Examples include a percept the network has no sense organ for (such as seeing a plant or another squid), a distinction between the squid's own actions that the network cannot represent, or a conjunction of circumstances that the squid's own trials show must be distinguished together.

The exact categories and criteria are implemented in code and may evolve. Do not treat old novelty/stress/reward counters as the current growth decision.

## Creating and wiring a neuron

When a deficit qualifies, the growth engine:

1. Captures an `ExperienceContext` describing the squid's circumstances.
2. Creates a `FunctionalNeuron` carrying an `origin_deficit` record.
3. Chooses its type/specialisation and constructs remedy-oriented wiring.
4. Places it in the grown-neuron region of the brain layout.
5. Records its origin and new synapses in the provenance ledger.
6. Notifies the UI so the new structure can be revealed and animated.

The new neuron's context explains what was happening; the origin deficit states what the network could not represent and why that structure was created. The latter is the authoritative explanation.

Some combination neurons are born quiet and unestablished. Their inputs define the situation they represent. If the neuron never becomes useful, probation review can take it back and remove its associated wiring. The system also includes a connector/orphan-rescue path for restoring an isolated neuron to the rest of the network.

## What was retired

Earlier versions used event-like novelty, stress and reward conditions as direct growth triggers. The code still contains historical names, counters and configuration fields for compatibility, display or context capture. They should not be presented as the current authority.

In particular, the historical method name `BrainWidget.check_neurogenesis_triggers()` remains, but its implementation now asks the capability-driven engine for a qualifying deficit. The old worker-side neurogenesis check is retired.

## Source references

- [`src/capability.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/capability.py)
- [`src/neurogenesis.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/neurogenesis.py)
- [`src/brain_widget.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_widget.py)
- [`src/neural_provenance.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/neural_provenance.py)
