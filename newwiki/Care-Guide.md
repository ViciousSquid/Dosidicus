# Care Guide — understanding a squid's learning and needs

**Applies to:** Dosidicus 3.5.0

This guide explains what the player may observe and how the 3.5.0 learning mechanisms should be understood. It does not expose every internal timing constant; individual timers, simulation speed and configuration can affect what is seen.

## The brain learns continuously, then commits

The brain accumulates co-activation and spike-timing evidence every simulation tick. The default `[Hebbian] learning_interval` in `config.ini` is 20 seconds; at that interval, the accumulated samples are committed by the Plasticity Engine.

This is not the same as taking one brain snapshot every 20 seconds. Brief events can contribute because evidence is accumulated between commits. The interval is a pacing control for when updates are applied.

The ordinary plasticity engine does not teach every connection. Motor/action synapses are handled separately by Action Discovery, and fixed-input structure for certain representational neurons is protected from ordinary weight drift.

## Action learning is based on consequences

The squid sometimes explores selected unwired action neurons. The ordinary action contest still decides whether the body performs the action. When an action's outcome has been observed, Action Discovery compares what happened when cues were present with what happened when they were absent. It can strengthen, weaken or reverse a learned cue-to-action relationship.

This is why a squid may take time to develop useful habits. Repeated activity alone is not proof that an action was beneficial.

## New neurons are not awarded for stress or excitement

A squid does not automatically grow a neuron simply because it becomes anxious, curious or satisfied. Capability diagnosis looks for a persistent limitation in what the existing network can represent. Growth occurs only when the limitation is actionable and passes the neuron-worthiness tests.

A new neuron should therefore have a recorded reason. The Network/Knowledge interfaces and provenance records provide more useful explanations than assuming that every growth event was caused by a high stat.

## Sleep and consolidation

During sleep, ordinary waking plasticity pauses and the consolidation system replays selected activity into longer-lasting structure. It can also prune weak connections that have not proved useful. Sleep also changes the squid's physiological state through the simulation's sleep/recovery rules.

## Vision and exploration

A squid sees through a forward-facing 72-degree view cone. It does not receive the old all-direction plant-distance reading. The plant sense is grown the first time a plant is actually seen, while food has a required `can_see_food` input.

## Where to look for explanations

- **Brain view:** current activation and network structure.
- **Knowledge:** readable statements and recorded experiences behind learned relationships.
- **Neuron detail/Laboratory:** why a particular neuron or synapse exists.
- **Life History:** chronological development of the squid and its brain, stored in `timeline.json`.

## Relevant configuration

The checked 3.5.0 defaults include a 20-second plasticity commit interval, signed weights from -1 to +1, and a maximum of four eligible Hebbian pairs per commit. Configuration can be changed, so these are defaults rather than universal timings.

See [`config.ini`](config.ini.md), [Action Discovery](Action-Discovery.md), [Neurogenesis](Neurogenesis.md) and [Life Timeline](Life-Timeline.md).
