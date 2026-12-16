# `config.ini` — application and neural configuration

**Applies to:** Dosidicus 3.5.0  
**Source:** repository-root `config.ini`, read through `src/config_manager.py`

`config.ini` contains user-adjustable settings for language, display, interactions, neurogenesis presentation/capacity, learning, animation, lifecycle, sleep and multiplayer. The file is not a complete description of the algorithms: the authoritative behaviour is implemented in the Python modules.

## Hebbian / ordinary plasticity

The 3.5.0 `[Hebbian]` defaults include:

| Setting | Default | Meaning |
|---|---:|---|
| `learning_interval` | 20 | Seconds between plasticity commits |
| `base_learning_rate` | 0.04 | Update scale applied to measured correlation |
| `weight_decay` | 0.04 | Convergence/decay term used by the plasticity rule |
| `min_weight` | -1.0 | Lower signed-weight bound |
| `max_weight` | 1.0 | Upper signed-weight bound |
| `max_hebbian_pairs` | 4 | Pair-update budget per commit |
| `stdp_weight` | 0.4 | Blend toward spike-timing evidence |

The interval is stored in seconds and converted to milliseconds for the Qt timer. Importantly, evidence is accumulated every simulation tick; this interval controls the commit cadence, not the frequency of sampling.

## Neurogenesis settings

The `[Neurogenesis]` section includes general growth controls such as enabled state, showmanship, pruning, cooldowns, experience-buffer size, utility threshold and maximum neuron count. The checked file sets `max_neurons = 128` and `cooldown = 60.0`.

The nested Novelty, Stress and Reward sections and their threshold/decay settings remain in the configuration. Their presence should not be interpreted as the 3.5.0 growth decision. Those values may still be loaded for configuration compatibility, context/experience labelling and presentation-related legacy behaviour, but the authority for structural growth is the capability diagnosis in `src/capability.py`, followed by the neuron-worthiness checks in `src/neurogenesis.py`.

## Other sections

- `[Compute]` selects the compute backend; NumPy is the default in the checked configuration. Optional ONNX Runtime support is implemented in `src/compute_backend.py`.
- `[Animation]` selects the brain connection animation style.
- `[Lifecycle]` configures multiplayer-related mating and death/neglect consequences.
- `[Sleep]` configures sleep-related recovery and presentation parameters.
- `[Multiplayer]` stores the risk-notice acknowledgement and related settings.
- `[Display]`, `[RockInteractions]`, `[Decorations]` and related sections configure presentation and world interactions.

## Configuration path

`ConfigManager` locates and reads the file and provides typed accessors. `LearningConfig` imports the relevant plasticity and neurogenesis values so the runtime engines consume the configured values.

## Sources

- [`config.ini`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/config.ini)
- [`src/config_manager.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/config_manager.py)
- [`src/learning.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/learning.py)
- [`src/plasticity.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/plasticity.py)
- [`src/compute_backend.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/compute_backend.py)
