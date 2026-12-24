# Changelog

## Unreleased

- Filament check: a lane that another color of the same print needs no longer counts as the backup, a
  spare lane isn't counted twice for two colors, tools that share a lane are added up, and the lane left
  in the toolhead by the last print can count as a backup.
- Fixed: with `print_start_check: False`, a lane needed for another color could be picked as the backup.
- PrusaSlicer sync: changing the printer preset, names or colors option after "Read lanes" now counts, and
  changes you made in PrusaSlicer in between are no longer undone. An empty name format works.
- Installer: Fluidd's accent color follows the color scheme you pick, and re-running it keeps custom colors.
- KlipperScreen: going back while the spools load no longer brings the list up anyway.
- Fixed: checking another file with `AFC_SUITE_CHECK_PRINT` during a print made the suite forget which
  lanes that print uses, so a lane needed for another color could be picked as the backup.
- Fixed: a print cancelled right after starting could still be paused by the filament check.
- Filament check for files that only give the total weight: it's counted for the tool that's really used
  instead of T0, and files with several tools no longer cause a false alarm.
- PrusaSlicer sync never writes over a filament preset of your own, whatever the name format, and skips
  presets it can't read instead of stopping.
- Fixed: in a print with several colors, a color change while the last filament of an empty spool
  was still printing could start a second tool change in the middle of AFC's. Prints with color
  changes ahead now switch AFC's normal way.
- After a runout with no backup lane, a new spool in the same lane can be picked too, the pop-up
  comes back when a lane gets loaded, and a load that failed can be tried again.
- GitHub checks every week that the suite still fits the newest AFC and KlipperScreen.
- Installer: the Moonraker update entry now uses `managed_services: klipper`. Listing
  `KlipperScreen` there made Moonraker show an "invalid value" warning. Re-run
  `./install.sh` to fix an existing install.

## 0.1.0 - 2026-12-06

First release.

- Klipper module `afc_suite`: finish-the-spool runout, automatic backup lanes,
  Spoolman spool prompt on insert, low filament warning, print start filament check,
  prompt-based spool menu (`SPOOLS`) for Fluidd, Mainsail and KlipperScreen.
- KlipperScreen "Spools" panel and the `afc-neon` theme (4 color schemes or custom).
- `install.sh`: menu-driven installer with backups, update manager entry, Fluidd update
  entry and theme, AFC lane LEDs in spool colors, `--uninstall`.
- Windows PrusaSlicer sync app (filament presets, extruder selection and colors).
