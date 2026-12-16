# Action Discovery — learning what is worth doing

**Applies to:** Dosidicus 3.5.0  
**Implementation:** `src/action_discovery.py`

Action Discovery is the mechanism that lets a squid learn whether a selected action is useful in a particular situation. It addresses a limitation of ordinary co-activation learning: if a cue drives an action neuron and the action then occurs, correlation alone cannot tell whether the cue was a useful reason to act or merely something that was present whenever the action happened.

## Two parts: exploration and teaching

### 1. Motor exploration

Some voluntary action neurons may be unwired or have no useful incoming association. Such an action cannot gather experience if the squid never tries it.

Action Discovery occasionally gives an eligible unwired motor neuron a short spontaneous urge. This is a probe, not a command to the body. The normal action contest in `DecisionEngine` still decides what the squid actually does, and urgent innate behaviours such as eating or fleeing can win instead.

The explored voluntary actions in the implementation are selected from play, shelter and rest. The mechanism also records outcomes for inking, which is treated as a reflex rather than a voluntary exploratory action.

### 2. Outcome evidence

When an action the squid actually carried out has completed its outcome window, `ActionOutcomeLedger` supplies the observed consequences. Action Discovery estimates how beneficial the result was, taking account of how much the squid needed the corresponding drive to improve.

For each cue, evidence is kept separately for trials where that cue was present and where it was absent. A cue-to-action association is only taught when there is enough evidence on both sides and the results differ. A cue that is always present, or whose presence makes no difference, does not earn credit.

Evidence decays so the squid can revise an old association when the relationship changes. Learned connections can weaken or reverse when the cue stops predicting a better outcome.

## Combinations

Some outcomes depend on two circumstances together. For example, sheltering may be useful when a plant is visible and the squid is frightened, but not when either condition is present alone.

Action Discovery tracks joint cue evidence and can report a combination that the network does not yet represent. That report can become evidence for a combination deficit in the capability/neurogenesis system. Mere co-occurrence is insufficient; the squid's own action outcomes must show that the combination matters.

## Separation from ordinary plasticity

`PlasticityEngine` deliberately excludes motor synapses from its normal correlation-based update. A cue that activates an action neuron is correlated with that action by construction; updating it through ordinary Hebbian correlation would risk reinforcing the action simply because it already happened.

Action Discovery instead uses the action's outcome and cue-present/cue-absent contrast to update those motor associations. It is not a replacement for all Hebbian/STDP learning; it has a narrower job.

## Where it fits

- `causal_learning.py` measures the action's consequences and maintains the action episodes.
- `action_discovery.py` decides which cue/action relationships are supported by the outcome contrasts.
- `capability.py` can identify a missing combination representation.
- `neurogenesis.py` may grow a neuron for a qualifying combination deficit.
- `decision_engine.py` continues to select the behaviour from the network's action activations.

The mechanism teaches the network from experience. It does not contain a table prescribing what the squid should do.

## Source

[`src/action_discovery.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/action_discovery.py)
