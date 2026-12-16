# The squid's life: offline, online and what comes after

**Applies to:** Dosidicus 3.5.0  
**Core lifecycle:** `src/life_journey.py`, `src/lifecycle.py`  
**Multiplayer:** `plugins/multiplayer/`

Multiplayer adds the possibility of meeting other squid. It is not a requirement for growing up, and enabling it does not tell a squid to leave home. The first four chapters of a squid's life take place entirely in its own tank. The wider-water chapter is optional.

## The ordinary life: four chapters

| Chapter | What it means |
|---|---|
| **1. Hatchling** | It is born able to swim, eat and flee. It knows little else. Its caretaker keeps it alive while it experiences the tank. |
| **2. Finding out** | Its brain changes through experience. It learns about its world and begins to work out what its own actions lead to. It can grow a plant sense the first time it sees a plant. |
| **3. Looking after itself** | It discovers actions it was not born able to perform, such as seeking shelter when frightened. It may also grow combination neurons for situations where two things matter together. |
| **4. Grown up** | It has lived long enough and learned from its own life. By default, maturity requires one hour of age, at least one known consequence of its actions, and at least one learned action it was not born with. The age requirement is configurable through `[Lifecycle] maturity_seconds`. |

The one-hour value is a default, not a timer that awards adulthood by itself. Age, learning about consequences and learning an action must all be true. A grown squid continues to live and learn; this is not the end of its simulation.

## Staying offline

With the Multiplayer plugin disabled, a squid remains in its own tank. It can eat, sleep, learn about the world, grow new neurons, develop new actions and become grown up. It does not need to meet another squid to have a complete life.

Keeping Multiplayer off means there are no encounters through this system. The squid cannot visit another tank or receive visitors through Multiplayer; it cannot fight another squid or mate through a multiplayer encounter. It will not grow the social senses and neurons that require those encounters.

Offline does not mean immortal. The ordinary lifecycle still applies to every squid:

- **Neglect:** remaining at maximum hunger for 300 seconds of play can cause death. A meal resets the neglect counter.
- **Sickness:** remaining sick without medicine for 600 seconds of play can cause death.
- **Injuries:** damage can kill a squid when its health reaches zero.

A death leaves a headstone in the tank. If the squid did not leave an egg, a new squid hatches from a fresh egg in that tank. These rules apply whether Multiplayer is enabled or not.

## What enabling Multiplayer means

Multiplayer is not enabled automatically at startup. On desktop, the player enables it in **Plugins → Plugin Manager**. On Android, internet friends are managed from **Menu → Friends**. The first enablement requires accepting the game's risk notice.

Enabling the plugin opens the possibility of encounters. It does not mean that a friend is already connected, that another squid is already in the tank, or that the resident squid will immediately leave. If no other tank is reachable, the squid has nobody to visit.

### Finding another tank

**On a local network**, tanks discover one another through UDP multicast. Players do not need to exchange friend codes when the devices can hear one another on the same network.

**Across the internet**, players link tanks directly using friend codes or an IP address. There is no matchmaking, public player directory, lobby or gameplay relay.

For friend-code linking, each player opens Friends, presses **Get my code**, shares the code, then enters the other player's code using **Add a friend**. A 3.5.0 code contains 15 letters and digits in three groups of five. It contains the outside IPv4 address and port at which the tank can be reached, plus an invitation value. The code is address information, not an anonymous username.

The public STUN request used by **Get my code** asks what outside address and port the tank is seen at. It is made when the player asks for a code; it does not relay gameplay. The actual connection is direct UDP between the two tanks. Friends are remembered locally, so an established friend can be linked again in a later session even though the invitation code changes.

A code should only be shared with someone the player is willing to give their public address to. Some routers and mobile-data connections do not permit the direct connection to form. Internet play is experimental and not guaranteed on every network; Wi-Fi is the recommended option on phones.

### The receiving tank decides whether to admit a visitor

The host's consent policy controls entry:

| Mode | Behaviour |
|---|---|
| `open` | Admit compatible visitors. This is the default. |
| `known` | Admit only peers on the allow list. |
| `closed` | Admit nobody. |

A refused visitor is not created in the tank and receives no behaviour controller. A tank can hold its resident and up to three visitors at once.

## Why a squid leaves

A connection is not an instruction. The squid's own network has to decide that leaving is appropriate.

1. A peer heartbeat is heard. A tank counts as nearby while a peer has been heard within the last 30 seconds.
2. The squid grows an `aquarium_nearby` sense the first time this situation matters to it. That sense is wired according to its temperament and can change through later encounters.
3. It ventures only when the aquarium sense is active, its exploring action (`act_move`) is firing, and the connection from `aquarium_nearby` to `act_move` is excitatory.
4. It does not leave while fleeing or chasing food. When it decides to venture, it swims to the nearest side of the tank and asks that peer's tank for entry.

A timid squid may have an inhibitory connection from `aquarium_nearby` to exploration and stay home. An adventurous squid may initially be drawn out, but repeated bad encounters can weaken that drive and eventually keep it home. The squid's own thoughts and `Squid.why_not_venturing()` explain why it did or did not leave.

## What happens during a visit

The visitor's brain remains on its home machine. The host runs the visitor's body in its tank; it does not receive a copy of the visitor's neural network.

The host sends a perception frame describing what the visitor can observe. The visitor processes those inputs through its own sensors and propagation, then sends an action intent chosen by its own `DecisionEngine`. The host applies the physical action and sends back the consequence. The visitor's own brain processes the result and updates its own drives and memories.

The resident also perceives the visitor through its own vision and senses. Both squid can develop social senses and neurons from the meeting. Each keeps its own memory of the other; their memories do not have to agree.

A visitor can play, flee, approach, compete for objects, pick up and throw rocks or poop, and fight. What it does comes from its own network. A host may admit the body, but it does not choose the visitor's action.

### Coming home

A visitor returns home when its own behavioural system chooses to:

- **Flee:** if its flight action wins, it swims home because it is frightened.
- **Rest:** if rest wins, it returns home to sleep.
- **Collapse:** exhaustion sends it home. A squid that falls asleep while visiting is brought home on the next tick.

Otherwise, it can remain away while its own network keeps it engaged. Coming home closes the encounter and lets its experiences be recorded.

## What can change online

Encounters can grow the social network: senses for seeing another squid, proximity, recognition and remembered good or bad encounters; and neurons for social play, fleeing, fighting or aggression. The first-sighting response is influenced by the squid's wiring, not by a fixed personality script.

Encounters can also change how it approaches squid it has never met. Good experiences can strengthen approach; bad experiences can strengthen caution and fleeing. These changes are written into its own synapses and saved. A fight can raise the resting level of aggression permanently.

Turning Multiplayer off later prevents new Multiplayer encounters, but does not erase memories, learned connections, fight statistics, aggression scars or other changes already saved.

## Mating, the parent and the heir

Going online is not breeding. Mating is a rare possible outcome of a visit, not an action selected by either squid and not something the player can arrange.

If the visitor remains within reach of the resident for two seconds, the host makes **one roll for the entire visit**. The default chance is **2%**. The resident in the host's tank must be in the living lifecycle stage, at home, able to move, and grown up. A parent cannot reproduce again. The maturity test requires the age and learning conditions described above.

Only the **resident** becomes the parent. If the roll succeeds:

1. The resident's lifecycle changes from `living` to `parent`, and an egg is recorded with that change in the same save.
2. The parent stops eating and cannot visit another tank. Its hunger continues to rise through ordinary metabolism. Once hunger reaches the starvation threshold (90 by default), it loses health and eventually dies. Sickness or injuries can also kill a parent, as they can any squid.
3. The egg hatches after the parent's death. The parent's headstone remains in the tank.
4. The hatchling inherits half of each parent's synapses between neurons present in a newborn brain. A portion of those inherited weights mutate. Grown neurons, learned connections and memories are not inherited; the heir develops its own brain through its own life.

The visiting squid is told that the mating occurred and can remember it against the resident. It does not become a parent, lay an egg or stop eating because of that event.

The egg and the parent's transition are saved together. Repeated messages cannot lay a second egg. The event is irreversible.

## Further reading

- [The multiplayer plugin README](../README)
- [The social network and venturing rule](social-network.md)
- [Social learning from encounters](social-learning.md)
- [Fights and their consequences](fights.md)
- [Mating, eggs and inheritance](reproduction.md)
- [The network protocol and trust limits](protocol.md)
- [A recorded four-tank session](../../../docs/story-gallery/README.md)

## Source

| Behaviour | Implementation |
|---|---|
| Life chapters and maturity | `src/life_journey.py` |
| Living, parent, egg and death states | `src/lifecycle.py` |
| Peer-heard window and venturing conditions | `src/venturing.py` |
| Social growth and wiring | `src/neurogenesis.py` |
| Homeward decisions | `plugins/multiplayer/visitor_mind.py` |
| Host-side body and mating contact | `plugins/multiplayer/host_body.py` |
| Consent | `plugins/multiplayer/consent.py` |
| Friend codes and direct peer transport | `plugins/multiplayer/friend_link.py`, `mp_network_node.py` |
