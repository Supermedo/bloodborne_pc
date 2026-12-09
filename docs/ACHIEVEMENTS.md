# Recomp Achievements

The game's 39 trophies (the platinum is left out: finishing the list is "Mastered") are passed on to
[RecompLauncher](https://recomplauncher.com) as named events, with the SDK from
[RecompAchievements](https://github.com/elripalda/RecompAchievements) (`third_party/rl-achievements`,
Recomp Achievements License 1.0; this port is GPL, which that license allows for open-source games).

## How it works

- `sceNpTrophyUnlockTrophy` (`src/runtime_services.c`, `trophy_unlock`) already logs every new trophy. It now also
  calls `runtime_achievements_unlocked(id)` (`src/runtime_achievements.c`), which fires the event named in
  that file's table with `rl_ach_event`.
- The list that maps the events to achievements is `docs/bloodborne-achievements.json` (format version 1,
  `"source": "events"`). `tests/test_achievements.py` checks that its event names, the trophy list in
  `launcher/bbport_trophies.py` and the table in the C file agree.
- Trophies already in `trophies.log` when the game starts are sent as ones the player already had
  (`rl_ach_event_earlier`): kept, never Ranked.
- The first existing save mounted in a run is reported as a loaded save (`rl_ach_save_loaded`); unlocks right
  after it count as Casual.
- Cheats make unlocks Casual: `scripts/patches.py` writes the cheats that are on to `out/cheats.txt`, and
  `run.py` passes it as `BB_CHEATS_FILE`.
- With RecompLauncher's toast on, the game's own pop-up stays hidden (`rl_ach_quiet_toasts`).
- Outside RecompLauncher (no `RL_SESSION`) nothing happens. The port's own Achievements page and
  `trophies.log` work as before.

## Testing without RecompLauncher

```
set RL_ACH_TEST=docs\bloodborne-achievements.json
Bloodborne.exe
```

Every event is printed with the achievement's title in the console and in `rl_achievements_test.log`;
an event name missing from the list is marked PROBLEM.

## Open points

- The list's `"console": "ps4"` and `"game"` id have to be accepted or assigned in the RecompLauncher
  developer hub (https://recompstore.com/hub).
- The Windows build (`gpu/CMakeLists.txt`) and the Linux `build.sh` link the SDK; they were not compiled
  together with the whole port when this was written, only the new C file and the SDK on their own.
