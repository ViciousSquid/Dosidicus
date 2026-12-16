# How Dosidicus differs from other systems

**Applies to:** Dosidicus 3.5.0

Dosidicus is an experimental digital organism whose behaviour and internal representations change through a combination of neural activity, synaptic plasticity, outcome-based learning, structural plasticity and sleep-time consolidation.

It should not be described as a conventional hand-authored state machine, but it is also not a general-purpose artificial intelligence or a complete biological brain simulation.

## Behaviour is read from a network

The brain contains core drive neurons, sensory/percept neurons and action neurons. Network propagation and action competition produce activations. `DecisionEngine` reads those action activations, applies action-specific thresholds and selects an eligible behaviour.

This differs from a design where a large external rule table directly maps each combination of needs to a scripted action. There are still body constraints, output bindings, reflexes, threshold contracts and fallback behaviour; the network does not remove the need for a functioning simulated body.

## Several learning mechanisms have different jobs

Dosidicus 3.5.0 separates learning problems that would be conflated by one generic "Hebbian learning" label.

**Ordinary plasticity:** `PlasticityEngine` accumulates activity evidence every simulation tick and periodically commits signed correlation-based weight updates blended with spike-timing-dependent evidence. This gives brief events a chance to affect learning and allows inhibitory as well as excitatory associations.

**Action-outcome learning:** `ActionOutcomeLedger` opens episodes when actions occur, records the cue state and measures subsequent drive changes against baseline drift. It also maintains readable, revisable beliefs about what actions appear to do to the world. These beliefs are the squid's working model, not externally verified facts.

**Action Discovery:** an otherwise unwired voluntary action can occasionally be explored. When the action's outcome window closes, the system compares the results when a cue was present and absent. Selected cue-to-action synapses are changed only when that contrast provides evidence that the cue matters. This prevents ordinary correlation from simply rewarding an action because its own output neuron caused the action.

**Structural plasticity:** a network that cannot distinguish a recurring situation may eventually need a new neuron. Capability diagnosis measures persistent representational deficits; growth is permitted only when the deficit passes additional neuron-worthiness checks. The existence of stress, novelty or reward is not, by itself, sufficient.

**Sleep consolidation:** while the squid sleeps, waking plasticity pauses and selected activity is replayed into durable structure; weak, unused synapses can be pruned.

## Growth is not a reward counter

Older versions used novelty, stress and reward-style event counters as visible triggers. In 3.5.0, those counters are not the authority for whether the brain should grow. `CapabilityMonitor` diagnoses deficits from the live network; `EnhancedNeurogenesis` grows only structure that has a representational purpose and records the reason.

A missing/weak connection or a drive that is difficult to regulate should first be addressed by learning. A neuron is not a generic patch for every problem.

## Transparency and limits

Synaptic and structural changes are recorded with provenance so the game can explain why a connection changed or a neuron appeared. The 3.5.0 save format also carries a chronological life timeline for later inspection in the Laboratory.

The model remains an engineered simulation. Its use of terms such as neuron, synapse, STDP, sleep replay and causal learning indicates computational inspiration and analogy. It does not establish equivalence to the mechanisms, scale or cognitive abilities of an animal nervous system.

## Core implementation

- [Propagation](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/propagation.py)
- [Plasticity](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/plasticity.py)
- [Causal learning](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/causal_learning.py)
- [Action Discovery](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/action_discovery.py)
- [Capability monitor](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/capability.py)
- [Neurogenesis](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/neurogenesis.py)
- [Consolidation](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/consolidation.py)
