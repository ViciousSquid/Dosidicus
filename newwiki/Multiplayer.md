# Multiplayer

**Applies to:** Dosidicus 3.5.0  
**Implementation:** `plugins/multiplayer/`

Multiplayer lets a squid visit another player's tank, perceive other squid, interact socially and retain memories of individuals it has met. The plugin is experimental and is not enabled automatically at startup.

## Ways to connect

On a local network, tanks can discover one another. For internet play, players can exchange friend codes through the Multiplayer Friends interface or enter a peer's IP address. There is no matchmaking system.

3.5.0 friend codes are 15 letters/digits displayed in three groups of five. A mistyped code is refused. A tank accepts an internet invitation only when the connecting player presents the code's invitation; repeated guessing triggers a temporary refusal period. Earlier 20-character codes from previous builds are not compatible with the 3.5.0 format.

The networking layer supports desktop and Android clients using the same friend-code system. 3.5.0 supports up to four squid in a tank: the resident and up to three visitors.

## The squid still makes its own decisions

Enabling a connection makes a visit possible; it does not force the squid to leave. The resident/visitor's own brain and behavioural state determine whether it ventures and what it does during an encounter. A visitor retains its colour/identity in another tank.

A shared decision rule is important: the visiting squid's action must be selected by the same `DecisionEngine.select_action()` logic used at home, rather than a separate multiplayer-only decision implementation.

## Social development and consequences

Meeting another squid can give the individual experiences that lead to lasting social senses and social neurons. The system supports social play, fighting, fleeing and aggression. The aggression decision is represented by a grown aggression neuron; it is not simply a personality label.

Fights, mating and reproduction can have permanent consequences for the affected squid. The plugin presents a risk notice before the first enablement. Reproduction is decided by the host tank during a qualifying encounter; the resulting lifecycle/egg state is stored by the core game, not solely by the plugin.

With multiplayer disabled, a squid has no multiplayer encounters and therefore cannot fight or reproduce through this system.

## Experimental limits

The 3.5.0 changelog identifies important limits: internet play was tested through simulated home routers rather than a broad range of real routers; some routers and mobile-data connections may not establish a direct connection. The changelog also distinguishes real-app testing on Linux from testing on physical Android devices. Treat internet connectivity as experimental, not guaranteed.

## Source and further reading

- [Plugin README](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/plugins/multiplayer/README)
- [Multiplayer source directory](https://github.com/ViciousSquid/Dosidicus/tree/3.5.0/plugins/multiplayer)
- [Lifecycle model](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/lifecycle.py)
- [Decision engine](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/decision_engine.py)
- [3.5.0 changelog](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/CHANGELOG.md)
