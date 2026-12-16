# Causal Learning — action episodes, outcomes and beliefs

**Applies to:** Dosidicus 3.5.0  
**Implementation:** `src/causal_learning.py`

Causal Learning gives the squid a record of what it was doing, what it sensed at the time and what changed afterwards. It supplements ordinary correlation-based plasticity with action-centred outcome evidence.

## Action episodes

When the squid begins an action, `ActionOutcomeLedger` can open an episode. The episode records the action, its start time and a snapshot of relevant cues. It remains open for an outcome window.

When the window closes, the ledger measures how the squid's drives changed. It compares those changes with the expected baseline drift when that action was not being performed. This is more informative than simply noticing that two values changed together.

The episode and its consequences can be associated with later synaptic changes through eligibility traces and the provenance ledger.

## Beliefs about the world

The ledger also maintains readable beliefs about what actions appear to do to percepts in the environment. For example, the squid may associate inking with another squid disappearing from view.

These beliefs are the squid's own working model, supported by the experiences it has recorded. They are not an external guarantee of truth. A coincident event can be attributed to the action even when another cause was responsible; the model can change its mind when later experiences conflict with the belief. The Knowledge interface can expose the statement and the experience behind it.

## How this differs from Action Discovery

The two systems are related but not interchangeable:

- **Causal Learning** records action episodes, measures consequences and maintains the squid's beliefs about what actions seem to cause.
- **Action Discovery** uses a stricter cue-present versus cue-absent comparison to teach selected cue-to-motor-action synapses. This avoids giving a cue credit merely because it co-occurred with an action.

Action Discovery also reports combinations of circumstances for which the action's outcome depends on cues being present together. Such a combination may become a candidate for capability-driven structural growth.

## How this differs from ordinary plasticity

`PlasticityEngine` learns from accumulated co-activation and spike timing for eligible synapses. The causal ledger adds the action/outcome context and can apply outcome valence to eligibility traces. Motor synapses are excluded from the ordinary plasticity commit and are handled by Action Discovery.

## Provenance

Episodes and the reason for a learning change are retained in the neural provenance system. This lets the game explain not just that a connection changed, but the recorded action, cue, consequence and mechanism associated with the change.

## Source

- [`src/causal_learning.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/causal_learning.py)
- [`src/action_discovery.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/action_discovery.py)
- [`src/neural_provenance.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/neural_provenance.py)
- [`src/plasticity.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/plasticity.py)
