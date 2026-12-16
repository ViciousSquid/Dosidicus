# Mating, eggs and inheritance

Reproduction is an optional and rare consequence of a multiplayer visit. A squid kept offline can live a complete life without mating. For the wider context - including the four ordinary life chapters and the meaning of going online - see [the life-cycle guide](life-cycle.md).

## Mating

There is no mating action, in either brain. Each squid's own network moves its
own body; the **host** works out what that means in its tank, as it does a
contest (`HostBody._resolve_contact`):

- if the visitor stays within reach of the resident for **2 seconds**, the
  host makes **one roll for the whole visit**, at **2%** (`config.ini`
  `[Lifecycle] mating_chance`, `mating_contact_seconds`);
- only the **resident** in the host tank can become the parent. It must be in the living lifecycle stage, at home, able to move, and grown up; a parent cannot reproduce a second time. Maturity is not age alone: by default it requires one hour of life, at least one known consequence of its actions, and at least one learned action (`src/life_journey.py`).

On success the resident becomes a parent and lays its egg in its own tank, in
one record and one save (`src/lifecycle.py`); a pixel heart beats over the
pair; the visitor is told (and remembers the mating against that individual).

## The parent and the egg

A parent stops eating and cannot visit another tank. Its hunger continues to rise through ordinary metabolism; once it reaches the starvation threshold (90 by default), it loses health until it dies. Sickness or injuries can also kill a parent, as they can any squid. The egg then hatches into a new squid through the ordinary New Game sequence. The parent's headstone stays in the tank. The parent-to-egg transition is saved as one lifecycle record and cannot be cancelled.

## Death, and what comes after

Any squid can die, not only a parent (`src/lifecycle.py`): of **neglect** (hunger at 100 for 300 seconds of play), of **sickness** left untreated for 600 seconds of play, or of **injuries** that reduce health to zero. A parent can also die from starvation after it stops eating. A headstone is laid where it died, and its epitaph keeps its name, how long it lived and its fights won and lost (hover on desktop, tap on Android). After death, the parent's egg hatches if one exists; otherwise a fresh squid hatches. Headstones are never removed.

## Android

The Android game lives the same life through the same code: `HostBody`
resolves a mating on an Android host with the same chance and contact time,
the egg carries both gametes over the Nearby link, a parent does not eat or
go visiting, and the hatchling inherits as below
(`android/dosidicus_mobile/engine/simulation.py`: `record_reproduction`,
`on_squid_died`, `continue_after_death`).

## Inheritance

A hatchling inherits **half its weights from each parent**
(`src/inheritance.py`):

- At mating, each parent contributes a **gamete**: a random half of its
  synapses between the neurons every newborn has. No grown neuron is
  inherited - no social neuron, no aggression - so each generation grows its
  own social network from its own life.
- The resident's half is taken from its brain as the mating is recorded. The
  mate's half is made on the mate's own machine and sent to the host as a
  `gamete` message - **the one time any of a squid's weights cross the
  wire**, reduced on arrival to exactly that and kept only for the host's own
  egg, from that mating, from that mate. Both halves travel with the egg in
  the save.
- At hatch, the newborn's wiring is overlaid with both halves - a synapse both
  parents passed on comes from one of them, at random - and a tenth of the
  inherited weights mutate by up to ±0.1. Each inherited synapse is recorded
  with mechanism `inheritance`, the parent it came from and whether it
  mutated.

So a lineage drifts: what each parent's life did to its innate wiring is half
passed on, with a little variation, and selection is whatever the squid's
lives make of it.

## Code

| What | Where |
|---|---|
| Mating | `plugins/multiplayer/host_body.py`: `_resolve_contact`; `mp_plugin_logic.record_mating` |
| Parent, egg, death | `src/lifecycle.py`; `src/tamagotchi_logic.py`: `record_reproduction`, `begin_egg_hatching` |
| Inheritance | `src/inheritance.py`; `Lifecycle.add_genes`; `remote_protocol.Gamete`; `VisitorMind._send_gamete`; `MultiplayerPlugin.handle_gamete`; `main.py` `_begin_new_life` |
| Android | `android/dosidicus_mobile/engine/simulation.py`, `peer_visit.py` (`_on_mating`, `_keep_gamete`) |
| Specification | `tests/test_reproduction_lifecycle.py`, `tests/test_new_game_and_hatch.py`, `android/tests/test_mobile_lifecycle.py` |
