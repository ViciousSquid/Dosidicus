# `main.py` — desktop application entry point

**Applies to:** Dosidicus 3.5.0  
**Canonical file:** repository-root `main.py`

The root-level `main.py` is the desktop application's entry point. It prepares the process and starts the Qt application. It is not the owner of the recurring tank simulation loop.

## Responsibilities

The entry point handles process-level setup, including Windows multiprocessing support, exception/logging setup and platform-specific runtime preparation. On macOS it prepares writable runtime locations so a built application does not write generated files into its signed bundle.

It parses command-line options such as personality selection, debug mode, neurogenesis cooldown override, cleanup, standalone Brain Designer and the multiplayer network self-test. The network self-test exits without opening the game.

The normal startup path selects the language, initializes the application and windows, offers the save-slot chooser where appropriate, then loads an existing squid or creates a new one. It connects the UI, squid, `TamagotchiLogic`, brain window and plugin manager, and starts the simulation after initialization/tutorial handling.

The main window also coordinates slot switching, autosave/manual-save delegation, hatch/death transitions, achievement-data restoration and orderly shutdown.

## Where the simulation actually runs

`main.py` starts and coordinates the application. The simulation timers and recurring update loop are in `src/tamagotchi_logic.py`:

- `TamagotchiLogic.setup_timers()` creates the simulation timer and connects it to `update_simulation()`.
- `TamagotchiLogic.update_simulation()` advances world state, vision input, squid physiology and the brain/world update sequence.
- Brain propagation and learning are coordinated by `BrainWidget` and the reusable modules under `src/`.

A diagram that shows `main.py` directly running neural propagation or owning the main simulation loop is misleading.

## Save slots

3.5.0 supports three independent save slots. A slot is an index entry mapping a slot number to a squid UUID; it is not itself a second save-file format. Opening another slot saves the current squid and loads the selected squid through the save manager.

## Source references

- [Root `main.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/main.py)
- [`TamagotchiLogic`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/tamagotchi_logic.py)
- [`SaveSlots`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/save_slots.py)
- [`SaveManager`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/save_manager.py)
