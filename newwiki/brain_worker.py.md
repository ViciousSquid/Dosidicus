# `brain_worker.py` — retained worker and retired computation paths

**Applies to:** Dosidicus 3.5.0  
**Source:** `src/brain_worker.py`

This page needs particular care because the class name and much of its original documentation predate the 3.5.0 architecture.

`BrainWorker` is still created and started by `SquidBrainWindow` in `brain_tool.py`. The window monitors its health and connects its signals; the task manager can display worker status. The worker class and its queue API remain in the code for lifecycle/compatibility purposes.

## What the worker no longer computes

The following handlers are explicitly retired in 3.5.0:

- `_perform_neurogenesis_check()` emits a negative/no-growth result. Structural diagnosis and growth are performed against the authoritative live brain state by `CapabilityMonitor` and `BrainWidget` on the main thread.
- `_perform_hebbian_learning()` emits an empty update. Ordinary plasticity is implemented by `PlasticityEngine` and committed by `BrainWidget.perform_hebbian_learning()`.
- `_process_state_update()` is a health-check path. It does not provide an alternative forward-propagation implementation.

These handlers were retired because the worker operated on cached/stale copies of the network and had duplicated rules for learning, propagation and growth. Keeping those implementations active would allow two copies of the brain to disagree about what it learned or when it should grow.

## Where the work happens now

| Operation | Current implementation |
|---|---|
| Forward propagation | `BrainWidget.propagate_activations()` using `src/propagation.py` |
| Per-tick learning evidence | `BrainWidget.observe_for_learning()` |
| Ordinary synaptic plasticity | `src/plasticity.py` |
| Action-outcome episodes | `src/causal_learning.py` |
| Outcome-gated motor learning | `src/action_discovery.py` |
| Capability diagnosis | `src/capability.py` |
| Structural growth | `src/neurogenesis.py`, coordinated by `BrainWidget` |
| Sleep consolidation | `src/consolidation.py` and `src/sleep_consolidation.py` |

## Why keep the class?

The UI still starts and monitors it, and its public queue/signal surface can be reached by older integrations. Its presence does not mean that learning or neurogenesis is being calculated in the thread. Do not describe the 3.5.0 worker as a live neural-processing engine.

## Source references

- [`src/brain_worker.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_worker.py)
- [`src/brain_tool.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_tool.py)
- [`src/brain_widget.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_widget.py)
