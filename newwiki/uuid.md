# Squid UUID

**Applies to:** Dosidicus 3.5.0

Every squid has a persistent UUID. It is the stable identity used to associate the living squid with its save archive and save slot. It is not the same thing as a multiplayer friend code.

## What the UUID is used for

- The manual save archive is named `<uuid>.zip`.
- The autosave archive is named `<uuid>_autosave.zip`.
- `saves/slots.json` maps each of the three save slots to the UUID of the squid assigned to it.
- The ZIP archive also contains `uuid.txt` with a squid signature, allowing the save-slot code to identify archives even when older naming conventions are encountered.
- Lifecycle, lineage and multiplayer encounter records can refer to the persistent identity of an individual squid.

A squid's display name is not a substitute for its UUID. Names may be changed or duplicated; the UUID is the persistent key used by the save system.

## UUID and friend codes are different

A friend code is an invitation mechanism used to connect players for internet multiplayer. It is exchanged between users and is subject to invitation/security rules. The squid UUID identifies a saved individual. Do not use the terms interchangeably.

## Source

- [`src/squid.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/squid.py)
- [`src/save_manager.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/save_manager.py)
- [`src/save_slots.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/save_slots.py)
- [`src/lifecycle.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/lifecycle.py)
- [`plugins/multiplayer/README`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/plugins/multiplayer/README)
