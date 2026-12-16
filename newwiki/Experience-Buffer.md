# Experience Buffer

**Applies to:** Dosidicus 3.5.0  
**Implementation:** `ExperienceBuffer` in `src/neurogenesis.py`

The Experience Buffer stores recent snapshots of the squid's circumstances: active neurons, recent actions, environmental state, outcome/context and timestamp. It provides a compact record of what the squid has been experiencing and supports inspection of recurring patterns.

## What it records

An `ExperienceContext` contains a trigger/category label used for organising the snapshot, active-neuron values, recent actions, environmental context, an outcome label and a timestamp. The buffer is bounded (default capacity 50) and maintains counts for specific, parent and core pattern signatures. These counts help summarise recurring contexts and can be shown in the brain's network interface.

## What it does not decide

Pattern recurrence is **not the current neurogenesis authority**. A recurring event, high curiosity, high anxiety or positive outcome does not automatically earn a neuron.

The current decision chain is:

1. `CapabilityMonitor` observes the live network and builds evidence of its limitations.
2. A deficit must persist long enough, be observed sufficiently often, reach the severity floor and remain unresolved.
3. `EnhancedNeurogenesis` filters actionable deficits through its neuron-worthy categories and further evidence tests.
4. Only then can the growth engine create a neuron to represent something the existing network cannot distinguish.

Action Discovery can identify a useful conjunction of cues from outcome evidence. That combination may become a candidate representational deficit, but simple repeated co-occurrence is not enough.

## Why retain the buffer?

The buffer supplies the lived context surrounding a change and helps the system and player inspect what was happening around a growth event. It is part of the history and explanatory surface, not a substitute for capability diagnosis. The authoritative reason for a grown neuron is its recorded origin deficit/provenance, not merely the fact that a pattern occurred several times.

## Related source

- [`src/neurogenesis.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/neurogenesis.py)
- [`src/capability.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/capability.py)
- [`src/action_discovery.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/action_discovery.py)
- [`src/brain_network_tab.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_network_tab.py)
