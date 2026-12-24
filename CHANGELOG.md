# Changelog

## Unreleased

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
