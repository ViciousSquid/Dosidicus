# Save File Format

**Applies to:** Dosidicus 3.5.0  
**Implementation:** `src/save_manager.py`, `src/save_slots.py`, `src/save_archive.py`

Dosidicus saves an individual squid as a ZIP archive containing JSON sections. Save slots are a separate index that maps slot numbers to squid UUIDs.

## On-disk layout

A typical saves directory contains:

```text
saves/
  slots.json
  <squid-uuid>.zip
  <squid-uuid>_autosave.zip
```

The manual save is named `<uuid>.zip`; the autosave is `<uuid>_autosave.zip`. The slot index is `slots.json`. Legacy save names are recognised during migration/compatibility handling.

## Save slots

There are three slots. The index has an active slot and a mapping of the three slot numbers to UUIDs, for example:

```json
{
  "active": 2,
  "slots": {
    "1": "11111111-1111-4111-8111-111111111111",
    "2": "22222222-2222-4222-8222-222222222222",
    "3": null
  }
}
```

The UUID values above are illustrative only. A slot is not a separate archive format; it identifies which squid's save is assigned to that game slot. Each slot has its own squid and tank state. The save-slot manager reconciles the index against the save files and can assign a free slot to a recognised older save or imported hatchling.

## ZIP members

The archive writer stores each section as a JSON file named after the section. Common 3.5.0 members include:

| Archive member | Contents |
|---|---|
| `game_state.json` | Squid/game state, tank decorations, controller state and lifecycle record |
| `brain_state.json` | Live neural state, network layout/weights and associated brain data |
| `statistics.json` | Persisted squid statistics |
| `ShortTerm.json` | Short-term memory |
| `LongTerm.json` | Long-term memory |
| `custom_brain.json` | Optional custom-brain definition/metadata |
| `timeline.json` | Chronological life and neural-structure history |
| `achievements.json` | Optional achievements/plugin data |
| `uuid.txt` | Squid signature/UUID for identifying the archive |

The exact set of optional sections depends on the squid and installed features. The archive writer serialises each supplied section separately, then writes the UUID signature file.

## Timeline

3.5.0 adds `timeline.json`. It is generated from the records already present in the save and supports the Laboratory's chronological History, Strata, Why, Family, Compare and Session views. It is not a replacement for `brain_state.json`; it is a chronological projection of the life and recorded structural history.

## Writing and loading

`SaveManager.save_game()` uses the live squid UUID when available, writes an archive to a temporary path, then replaces the target atomically. The save-slot index is updated for that UUID. On load, the manager reads each ZIP member and returns a dictionary keyed by the member basename, with the stored UUID attached.

## Source references

- [`src/save_manager.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/save_manager.py)
- [`src/save_slots.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/save_slots.py)
- [`src/save_archive.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/save_archive.py)
- [`src/life_timeline.py`](https://github.com/ViciousSquid/Dosidicus/blob/3.5.0/src/life_timeline.py)
