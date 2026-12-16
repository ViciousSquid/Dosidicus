# Dosidicus 3.5.0 — replacement wiki package

This directory is a **staging set of copy-ready wiki pages** for the 3.5.0 architecture. It does not alter the GitHub Wiki, the application source, or the existing wiki pages. The files are versioned in this repository so they can be reviewed before anyone copies them into the separate GitHub Wiki.

**Source baseline:** branch [`3.5.0`](https://github.com/ViciousSquid/Dosidicus/tree/3.5.0), reviewed against commit [`c1e2c08485b6746ce3071a7f399a7b85bccafd14`](https://github.com/ViciousSquid/Dosidicus/commit/c1e2c08485b6746ce3071a7f399a7b85bccafd14).

## How to use this package

Each file is a replacement for a page with the same subject, or a proposed new page. Internal links point to other files in this directory; when transferring a page to the GitHub Wiki, convert those relative links to the corresponding wiki-page links.

## Replacement pages

| Existing wiki subject | File |
|---|---|
| Architecture overview | [Architecture-Overview.md](Architecture-Overview.md) |
| Data Flow Summary | [Data-Flow-Summary.md](Data-Flow-Summary.md) |
| `main.py` | [main.py.md](main.py.md) |
| `tamagotchi_logic.py` | [tamagotchi_logic.py.md](tamagotchi_logic.py.md) |
| `squid.py` | [squid.py.md](squid.py.md) |
| `brain_worker.py` | [brain_worker.py.md](brain_worker.py.md) |
| `brain_widget.py` | [brain_widget.py.md](brain_widget.py.md) |
| `brain_tool.py` | [brain_tool.py.md](brain_tool.py.md) |
| How Dosidicus differs from other systems | [How-Dosidicus-differs-from-other-systems.md](How-Dosidicus-differs-from-other-systems.md) |
| Experience Buffer | [Experience-Buffer.md](Experience-Buffer.md) |
| Neurogenesis | [Neurogenesis.md](Neurogenesis.md) |
| Causal Learning | [Causal-Learning.md](Causal-Learning.md) |
| Multiplayer | [Multiplayer.md](Multiplayer.md) |
| Save file format | [Save-file-format.md](Save-file-format.md) |
| UUID | [uuid.md](uuid.md) |
| Vision system | [Vision-system.md](Vision-system.md) |
| `vision_worker.py` | [vision_worker.py.md](vision_worker.py.md) |
| Care Guide | [Care-Guide.md](Care-Guide.md) |
| `config.ini` | [config.ini.md](config.ini.md) |
| `neurogenesis_show.py` | [neurogenesis_show.py.md](neurogenesis_show.py.md) |

## Proposed new pages

| Subject | File |
|---|---|
| Outcome-gated motor learning | [Action-Discovery.md](Action-Discovery.md) |
| Chronological life record and Laboratory | [Life-Timeline.md](Life-Timeline.md) |
| Shared desktop/headless/mobile cognitive core | [Portable-Brain-Architecture.md](Portable-Brain-Architecture.md) |

## Architectural conventions used here

- The root-level `main.py` is the application entry point. The simulation loop is owned by `TamagotchiLogic`, not by the entry point.
- `BrainWidget` owns the live desktop brain state and coordinates the learning and structural-plasticity engines. The mathematical rules live in reusable modules under `src/`.
- `BrainWorker` is retained for worker lifecycle/health monitoring and compatibility. Its former learning, propagation and neurogenesis routines are retired no-ops; they are not the active cognitive pipeline.
- The ordinary plasticity engine learns from tick-by-tick evidence. Action-to-motor associations are handled separately by `ActionDiscovery`.
- `CapabilityMonitor` diagnoses deficits. Only deficits that meet the more restrictive neuron-worthiness tests can produce new structure; a difficult drive or weak connection is not, by itself, a reason to grow a neuron.
- A save slot is a mapping to a squid UUID. The squid's save remains a UUID-named ZIP archive; `timeline.json` is an additional chronological record inside it.

## Scope and caution

These pages describe the checked 3.5.0 source baseline, not a promise that every later development branch has the same design. Experimental systems (particularly multiplayer and the research-oriented learning mechanisms) are identified as such. Biological terms describe inspirations and computational analogies; they should not be read as claims that the simulation reproduces an animal brain in full.
