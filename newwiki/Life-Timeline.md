# Life Timeline and Laboratory

**Applies to:** Dosidicus 3.5.0  
**Implementation:** `src/life_timeline.py`

Every 3.5.0 save can carry a chronological record of the squid's life and the neural structure it developed. The record is written as `timeline.json` inside the squid's save archive and is consumed by the browser-based Laboratory tools.

## What the timeline contains

The timeline is built from data already persisted by the game. It orders events and structural history rather than attempting to infer a new story from incomplete information. Depending on what is present in the save, it includes:

- the squid's birth/end points and life stages;
- recorded events from the squid's life;
- neuron births and the reasons/provenance recorded for them;
- synapse formation and the recorded mechanism/reason;
- lineage and inherited structure for a hatchling;
- journey chapters when the game supplies them;
- summary counts suitable for comparing multiple saves.

The event stream and the time each neuron or connection came into existence allow a viewer to reconstruct which parts of the brain existed at a given point in the squid's life.

## How it is produced

The desktop save assembly in `TamagotchiLogic` calls `life_timeline.build()` using the assembled save sections and, where available, journey information from `life_journey.py`. It adds the result under the `timeline` save section, which the archive writer stores as `timeline.json`.

The common `write_save_archive()` helper also adds a timeline when a save writer has not supplied one and the archive contains a suitable brain-state section. Timeline construction is best-effort: a failure to build it warns, but does not prevent the rest of the save from being written.

## Browser tools

The `extras/Laboratory.html` page can inspect one or many saves. The 3.5.0 tools include a chronological History view, Strata, Why, Family, Compare and Session views. The history scrubber can display the brain as it existed at a selected event.

The Save Viewer exposes the fields stored in the archive. The Squid Breeder can create a child save with parent and inherited-synapse information. These tools are distributed in the `extras/` folder; they do not need to send the save to a remote service.

## Important distinction

The timeline does not independently decide what the squid learned or why a neuron exists. It puts the game's recorded provenance and life data into chronological order. The authoritative explanation for a structural or synaptic change remains the corresponding provenance record.

## Source and tools

- [`src/life_timeline.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/life_timeline.py)
- [`src/life_journey.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/life_journey.py)
- [`src/save_archive.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/save_archive.py)
- [`extras/README.md`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/extras/README.md)
- [`extras/Laboratory.html`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/extras/Laboratory.html)
