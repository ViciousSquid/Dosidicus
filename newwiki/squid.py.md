# `squid.py` — the individual creature

**Applies to:** Dosidicus 3.5.0  
**Source:** `src/squid.py`

`Squid` represents one individual squid in the tank. It holds the identity and personality of that individual, life-cycle state, body/presentation state, movement and interaction behaviour, memory/statistics references and the connection to its simulation controller.

It is not the sole owner of the simulation loop or metabolism. `TamagotchiLogic` coordinates recurring world updates and needs. The historical `Squid.update_needs()` method is a stub.

## Behaviour selection

`Squid.make_decision()` lazily creates a `DecisionEngine` and delegates to it. It does not implement a separate Q-learning table or calculate an independent set of hand-authored reward values.

The network contains action neurons. Their activations are produced by the same forward-propagation system as other network-driven neurons. The action bank is wired for competition; the decision engine reads the activations, checks each action against its own threshold and selects the eligible behaviour with the greatest normalised urgency.

The shared module-level `select_action()` function is also important for multiplayer: a visiting squid's action must be selected by the same decision rule as when it is at home. A second implementation in the multiplayer plugin would allow the two decision rules to diverge.

If no voluntary action clears its threshold, the result is `None`; the caller can fall back to ordinary locomotion, subject to sleep/body gating. Reflex actions such as inking are not ordinary voluntary competitors.

## Learning is not all in this class

The squid's actual action and state transitions are evidence for the brain's learning systems. The principal mechanisms live elsewhere:

- `ActionOutcomeLedger` records action episodes and their consequences.
- `ActionDiscovery` learns selected cue-to-action associations from outcome contrasts.
- `PlasticityEngine` updates eligible non-motor synapses from accumulated correlation and timing evidence.
- `CapabilityMonitor` and `EnhancedNeurogenesis` decide whether new representational structure is warranted.

## Identity and life cycle

Each squid has a persistent UUID. Its lifecycle record tracks whether it is living, has reproduced, is a parent, has an egg, or is dead. The lifecycle record is persisted with the save. The UUID associates the squid with its save files and save slot and is also part of its persistent identity in encounters.

## Source references

- [`src/squid.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/squid.py)
- [`src/decision_engine.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/decision_engine.py)
- [`src/personality.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/personality.py)
- [`src/lifecycle.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/lifecycle.py)
