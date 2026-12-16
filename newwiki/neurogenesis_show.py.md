# `neurogenesis_show.py` — deprecated page

**Applies to:** Dosidicus 3.5.0

There is no `neurogenesis_show.py` in the 3.5.0 `src/` tree. This page describes a historical/removed implementation and should not be used as a current source-code reference.

Neurogenesis presentation still exists. The active implementation is distributed across the live brain and growth components:

- `EnhancedNeurogenesis` creates and records the new neuron.
- `BrainWidget` coordinates revealing and growing the neuron into the brain view.
- The renderer and animation helpers display the new structure and connections.
- The `showmanship` configuration remains available to control aspects of the presentation.

The continued presence of a showmanship setting does not mean there is a separate `neurogenesis_show.py` wrapper or a separate authority deciding when neurons should be created. The decision remains capability-driven.

For the current logic see [Neurogenesis](Neurogenesis.md) and [`src/neurogenesis.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/neurogenesis.py). For the visual runtime see [`src/brain_widget.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/brain_widget.py).
