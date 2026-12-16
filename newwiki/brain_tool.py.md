# `brain_tool.py` — brain window and inspection interface

**Applies to:** Dosidicus 3.5.0  
**Source:** `src/brain_tool.py`

`SquidBrainWindow` is the desktop window that hosts the live `BrainWidget` and presents the brain's inspection, learning, memory, decisions, knowledge, statistics, network and personality interfaces. It also coordinates the Brain Designer integration and related controls.

## Role in the current architecture

The window provides the desktop presentation and control surface. The underlying network state and live learning components are owned by `BrainWidget`; reusable algorithms are in the modules under `src/`.

The window creates a `BrainWorker`, starts it, connects its signals, monitors its health and shares the worker reference with the widget/task monitor. This is retained infrastructure and must not be described as proof that the worker performs the brain's learning computations.

## Learning and timers

The window's learning timer calls `BrainWidget.perform_hebbian_learning()`. That method commits the accumulated samples in the single `PlasticityEngine`; it does not run the old worker-side Hebbian implementation.

The learning UI can present updates and explanations, while the underlying provenance and weight changes are recorded by the brain. Action Discovery and causal learning are separate mechanisms and should not be collapsed into a generic "Hebbian worker" description.

## Designer integration

The Brain Designer can inspect and edit the network architecture. The window manages switching between game and designer modes, pausing/resuming as appropriate, exchanging state through the brain-state bridge and refreshing the displayed network. The Designer is an editing surface for the same brain representation, not a second runtime brain used during ordinary play.

## Related implementation

- [`src/brain_tool.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_tool.py)
- [`src/brain_widget.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_widget.py)
- [`src/brain_worker.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_worker.py)
- [`src/brain_state_bridge.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_state_bridge.py)
