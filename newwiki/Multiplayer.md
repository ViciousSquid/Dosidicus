# Multiplayer: a squid's life online and offline

**Applies to:** Dosidicus 3.5.0  
**Implementation:** `plugins/multiplayer/`, `src/venturing.py`, `src/life_journey.py`, `src/lifecycle.py`

Multiplayer is an optional way for squid in different tanks to encounter one another. It is not a shared world, a matchmaking service or a command to make a squid leave home. Enabling it makes encounters possible; the squid's own brain decides whether to venture out, what to do during a visit and when to return.

The distinction matters because **an offline life is a complete life**. A squid can hatch, learn, develop new behaviour and grow up without ever meeting another squid.

## The life of a squid

Dosidicus describes a life in chapters. The first four are the ordinary life of a squid and do not require Multiplayer.

| Chapter | What happens |
|---|---|
| **1. Hatchling** | It is born able to swim, eat and flee. It knows little else. The caretaker's first job is to keep it alive and let it experience its tank. |
| **2. Finding out** | Its brain changes through experience. It forms connections about its world and begins to learn what its own actions lead to. It can also grow a sense for plants the first time it sees one. |
| **3. Looking after itself** | It can discover actions it was not born able to perform, such as seeking shelter when frightened. When two conditions together matter to its behaviour, it may grow a combination neuron to represent them. |
| **4. Grown up** | It has lived long enough and learned from its own life. By default this requires **one hour of age**, at least one known consequence of its actions, and at least one learned action it was not born with. The age requirement can be changed with `[Lifecycle] maturity_seconds` in `config.ini`. |

Growing up is not the end of the simulation. A grown squid continues to live, learn and change. Nor is Multiplayer a fifth level that every squid is expected to reach: the next chapter, the wider water, is optional.

### The offline life is whole

With Multiplayer left off, the squid stays in its own tank. It can still learn about food, plants, sleep, shelter and the consequences of its actions. It can still grow up. It does not need a visitor, a fight, a mate or an inherited successor for its life to be complete.

Keeping Multiplayer off prevents multiplayer encounters: the squid cannot visit another tank, be visited through this system, fight another squid or reproduce through a multiplayer encounter. No social senses or social neurons are grown from encounters it never has.

Offline does **not** mean immortal. The ordinary lifecycle still applies:

- **Neglect:** remaining at maximum hunger for five minutes of play can kill it.
- **Sickness:** remaining sick without medicine for ten minutes of play can kill it.
- **Injuries:** rocks or other damage can kill it when its health reaches zero.

A dead squid leaves a headstone. If it did not leave an egg, a new squid hatches from a fresh egg in that tank. These ordinary causes of death apply whether Multiplayer is on or off.

## What turning Multiplayer on means

The plugin is not enabled automatically at startup. On desktop, enable **Multiplayer** through **Plugins → Plugin Manager**. The first time, the game shows a warning and asks you to accept it.

That choice opens the tank to possible encounters. It does not mean that another squid is already present, that your squid will leave immediately, or that it will be controlled by another player.

### Finding another tank

There are two ways for tanks to find one another:

**On the same local network:** running tanks discover one another automatically. No friend code is needed.

**Over the internet:** there is no matchmaking, central game world or player account. Players link their tanks directly.

1. Both players enable Multiplayer and accept its warning.
2. Both open **Plugins → Multiplayer → Friends**.
3. Each presses **Get my code** and sends the resulting code to the other player.
4. Each enters the other player's code under **Add a friend** and connects.

A 3.5.0 friend code contains 15 letters and digits, shown in three groups of five. It contains the address and port at which the tank can be reached, plus an invitation value. The game asks a public STUN service for the outside address when **Get my code** is pressed. A code is therefore not an anonymous username: it reveals the public address used to reach that tank. Only share it with someone you are willing to give that address to.

Friends are remembered by the game, so the link can be restored in a later session without exchanging the new code again. A code itself is not a permanent account name. Players can also enter an IP address directly, but without the invitation in a friend code the other player must add that address as well.

The connection is peer-to-peer. There is no central server storing the squid or their saves. Some routers and mobile-data connections do not allow the direct UDP connection to form; internet play is experimental and is not guaranteed on every network. If a connection fails, first check that both players entered the other's code. The documented fallback is forwarding UDP port 10000 on the side being joined; on a phone, Wi-Fi is more reliable than mobile data.

### Being allowed into a tank

The receiving tank applies its own consent policy. The available modes are:

| Mode | Meaning |
|---|---|
| `open` | Admit any compatible visitor. This is the default. |
| `known` | Admit only visitors on the tank's allow list. |
| `closed` | Admit nobody. |

A refused visitor is not created in the tank and cannot act there. A tank can hold its resident squid and up to **three visitors** at once.

## A visit is the squid's decision

Turning Multiplayer on does not give the squid a scripted instruction to travel. The process is driven by its own network.

1. **It hears another aquarium.** When the game hears a peer heartbeat, the world reports that another aquarium is nearby. The first time this matters, the squid can grow an `aquarium_nearby` sense. A peer must have been heard recently; a tank that has gone quiet stops counting as nearby.
2. **Its own brain decides whether to explore.** The squid ventures out only when the aquarium sense is active, its exploring action (`act_move`) is firing, and the connection from `aquarium_nearby` to that action is excitatory. It does not leave while fleeing or chasing food. A timid squid, or one whose experiences have taught it that other tanks are undesirable, may stay home.
3. **It swims to the edge and asks to visit.** It heads for the nearest side of its tank and requests entry to the most recently heard aquarium. The host's consent policy decides whether to admit it.
4. **It experiences the other tank.** The visitor appears as a body in the host's tank, but its brain remains on its own machine. The host sends the visitor what it can perceive there; the visitor's own brain selects an action; the host applies that action and reports what happened. The visitor is not replaced by a host-side artificial intelligence.
5. **Both squid respond to the encounter.** Each squid perceives the other through its own vision and senses. It may approach, play, flee, compete for objects, throw or take rocks, or fight. The brain can grow social senses and neurons from these experiences, and memories can be filed against the individual it met.
6. **It returns when its own behaviour takes it home.** Fear can make it flee home. Rest or exhaustion also sends it home; a squid that falls asleep while visiting is brought home. Otherwise it may remain while its own network keeps it engaged.

A visit is not a transfer of ownership. The visitor's home save remains its own, and its identity follows it. The two squid do not share one brain or one memory: each retains its own account of what happened.

### What crosses between the machines

The visitor's private cognitive state stays at home. The normal remote-visit exchange carries observable information about the tank, the visitor's action intent and the consequences of what happened. It does not send the visitor's ordinary brain weights, neuron activations, drives or private memories to the host.

Reproduction is a special case: a mating can transfer a limited set of inherited synapses for the egg. It does not transfer either parent's learned memories or grown neurons.

## What can happen online

Meeting other squid can permanently alter behaviour and the saved life history. This is why the warning appears before Multiplayer is enabled.

- **Social learning:** the first encounters can cause the squid to grow senses for seeing and recognising other squid, sensing proximity, and remembering good or bad encounters. It may develop social play, fleeing, fighting or aggression.
- **Memory:** an encounter that matters can be remembered against that individual. Two squid need not remember the same encounter in the same way.
- **Fights:** a fight is not triggered simply because two squid meet. Contact and the squid's own developed aggression matter. The outcome depends on fighting ability, body condition, experience and commitment. Fights can injure a squid and leave lasting changes, including a raised resting level of aggression.
- **Objects:** visitors and residents can interact around food and rocks. A visit can therefore be consequential even when no fight occurs.

Turning Multiplayer off later prevents future multiplayer encounters, but it does not roll back memories, injuries, learned connections or other consequences already written into a squid's save.

## Mating, the parent and the heir

Mating is **not** what Multiplayer means, and going online does not mean that a squid will breed. It is a rare possible consequence of a visit.

During a visit, if the visitor stays within reach of the resident for two seconds, the host makes one mating roll for that whole visit. The default chance is **2%**. The roll can succeed only when the **resident squid in the host's tank** is grown up, alive, well and has never reproduced before. It is not a player-controlled action and cannot be deliberately arranged.

If it succeeds:

1. The resident becomes a parent and an egg is laid in its own tank.
2. **The parent stops eating permanently.** It continues to become hungry through ordinary metabolism. Once it is starving, it loses health and eventually dies. This cannot be reversed.
3. The egg hatches after the parent's death. The parent's headstone remains in the tank.
4. The hatchling is an heir. It inherits half of each parent's synapses between the neurons present in a newborn brain; some inherited weights mutate. It does **not** inherit either parent's learned memories, learned synapses or grown neurons. It begins its own life and develops from its own experiences.

Only the resident whose tank hosts the mating becomes the parent. The visiting squid is told that the mating happened and can remember the individual, but it does not become a parent or stop eating.

The heir is not a milestone to pursue. Mating is rare, the parent's death is final, and no player action guarantees it.

## Online or offline: the practical difference

| Choice | What it means |
|---|---|
| **Leave Multiplayer off** | A complete solitary life. The squid can learn and grow up, but cannot meet, visit, fight or mate with another squid through Multiplayer. |
| **Enable Multiplayer, but no other tank is reachable** | The plugin is running, but there is nobody nearby to visit. The squid does not leave just because the switch is on. |
| **Enable Multiplayer and link to other tanks** | The squid can sense nearby aquariums and may decide to visit. It may stay home, return quickly or remain away while engaged. Encounters can permanently change it and carry the risks described above. |

The choice is not between an unfinished offline squid and a complete online one. **The offline life is complete. Multiplayer adds a wider, riskier environment for a squid that is allowed to encounter it.**

## Source code and further reading

- [The life journey and its milestones](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/life_journey.py)
- [Core lifecycle: living, parent, egg and death](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/lifecycle.py)
- [The rule for venturing out](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/venturing.py)
- [Multiplayer plugin README and setup](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/plugins/multiplayer/README)
- [How social senses and behaviours grow](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/plugins/multiplayer/docs/social-network.md)
- [Mating, eggs and inheritance](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/plugins/multiplayer/docs/reproduction.md)
- [A recorded four-tank session](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/docs/story-gallery/README.md)
