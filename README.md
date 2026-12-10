# AFC Spool Suite

Add-ons for the [Armored Turtle AFC](https://github.com/ArmoredTurtle/AFC-Klipper-Add-On)
(Box Turtle and friends) on Klipper, installed with one script:

- **Finish-the-spool runout.** When a spool runs out, AFC normally cuts the filament and pulls
  everything still in the lane and bowden back out, which is often more than a metre of filament.
  With this, printing carries on until the end of the filament reaches the toolhead sensor. Then the
  backup lane loads, pushes the last piece through the nozzle and purges it. This is how AMS-style
  printers handle a runout.
- **Backup lanes that pick themselves.** Set a backup lane per lane, or let the suite pick a loaded
  lane with the same material and a similar color.
- **Spoolman prompts.** Insert a spool and a picker pops up (in Fluidd, Mainsail and KlipperScreen)
  asking which Spoolman spool it is.
- **Low filament warnings and a print start check.** Before the first layer, the suite compares
  the slicer's grams per tool with what each lane (plus its backups) holds.
- **A KlipperScreen spool panel and a neon theme.** Every lane is a tile showing its color,
  filament left, Spoolman spool, backup lane and state. Tap a tile to load, eject, pick a spool,
  set a backup, or set material or color.
- **A spool menu for Fluidd and Mainsail.** Run the `SPOOLS` macro for a pop-up menu covering every
  lane.
- **PrusaSlicer sync (Windows).** One click puts your lanes into PrusaSlicer as filament presets
  with the right colors, assigned to the right extruders, much like the filament sync on Bambu or
  Elegoo printers.

![KlipperScreen panel, neon theme (mockup)](docs/images/panel_mockup.png)
*Mockup of the KlipperScreen panel with the default neon colors.*

## Requirements

- Klipper (or Kalico) + Moonraker with the [AFC-Klipper-Add-On](https://github.com/ArmoredTurtle/AFC-Klipper-Add-On)
  installed and working. Keep AFC updated: it tracks Klipper closely.
- A pre-extruder toolhead sensor (`pin_tool_start`) for finish-the-spool runout. Printers without
  one can use the `distance` trigger instead (see [docs/runout.md](docs/runout.md)).
- Optional: [Spoolman](https://github.com/Donkie/Spoolman) set up in `moonraker.conf`,
  KlipperScreen, Fluidd or Mainsail.

## Install

SSH into the printer as your normal user (not root) and run:

```bash
cd ~
git clone https://github.com/notthepotato/AFC-Spool-Suite.git
cd AFC-Spool-Suite
./install.sh
```

The installer shows a menu where you pick the parts you want and answer a few questions (runout,
backup lanes, prompts, warnings, colors). It only changes these things, and it backs up each file
first, into `printer_data/config/afc_suite/backups/`:

| What | Change |
| --- | --- |
| `printer.cfg` | adds `[include afc_suite/*.cfg]` (after your AFC include, never inside `SAVE_CONFIG`) |
| `afc_suite/` folder | your settings: `afc_suite.cfg`, macros, KlipperScreen menu/theme includes |
| `klipper/klippy/extras/` | a link to `afc_suite.py` (hidden from git, so Klipper does not show as "dirty") |
| `KlipperScreen.conf` | adds `[include afc_suite/ks_*.conf]` above KlipperScreen's own saved settings |
| `KlipperScreen/panels`, `styles` | a link to the panel and the generated `afc-neon` theme |
| `moonraker.conf` | update manager entries for this repo and, if missing, for Fluidd |
| `AFC/AFC.cfg` | `led_use_filament_color: True` (if you pick "LEDs show the spool's color") |
| Fluidd | accent color and dark mode, saved in Fluidd's own settings (if you pick the Fluidd theme) |

Other ways to run it:

```bash
./install.sh --defaults        # everything, default settings, no questions
./install.sh --config my.conf  # answers from a file (same format as afc_suite/suite.conf)
./install.sh --rebuild-theme   # after editing NEON_* colors in afc_suite/suite.conf
./install.sh --uninstall       # remove it again (asks before deleting your settings)
```

After installing, the suite appears in Fluidd/Mainsail's **Software Updates** list, so you update
it like everything else.
Moonraker restarts Klipper after an update; restart KlipperScreen yourself (Fluidd's power
menu → Services, or reboot) so the screen picks up panel changes.

## Using it

| Where | How |
| --- | --- |
| KlipperScreen | **Spools** button on the main and print menus |
| Fluidd / Mainsail | the `SPOOLS` macro opens the spool menu; `SPOOL_STATUS` prints a summary |
| Console | `AFC_SUITE_STATUS`, `AFC_SUITE_SET_BACKUP LANE=lane1 BACKUP=lane3`, `AFC_SUITE_MENU`, `AFC_SUITE_TAILOUT ENABLE=0` |
| Settings | `printer_data/config/afc_suite/afc_suite.cfg`, with every option explained in comments |

Fluidd's own AFC card keeps working alongside the suite. A backup lane set there (the "infinite
spool" setting) is the same setting the suite uses.

## PrusaSlicer sync (Windows)

Download `AFC-PrusaSlicer-Sync.exe` from the Releases page, or run
`windows/AFC-PrusaSlicer-Sync.bat` with Python installed. Close PrusaSlicer, click
**Read lanes**, then **Sync to PrusaSlicer**. See [docs/prusaslicer.md](docs/prusaslicer.md).

OrcaSlicer users don't need this tool: Orca's own **Sync filaments** button already reads AFC's
lane data.

## Docs

- [Finish-the-spool runout and backup lanes](docs/runout.md), including a safe way to test it
- [KlipperScreen panel and theme](docs/klipperscreen.md)
- [PrusaSlicer sync](docs/prusaslicer.md)
- [Troubleshooting](docs/troubleshooting.md)

## How it stays safe across AFC updates

AFC changes often. When Klipper starts, the suite checks that every AFC function and setting it
hooks into exists, with the arguments it expects. If anything changed, the suite switches itself off
and AFC's own runout behaviour is used unchanged. `AFC_SUITE_STATUS` tells you why. Any error
inside the suite's runout handling falls back to AFC's normal behaviour for that runout.

## Credits and license

Built on the work of [Armored Turtle (AFC)](https://github.com/ArmoredTurtle/AFC-Klipper-Add-On),
[KlipperScreen](https://github.com/KlipperScreen/KlipperScreen), [Fluidd](https://github.com/fluidd-core/fluidd),
[Spoolman](https://github.com/Donkie/Spoolman) and [Klipper](https://github.com/Klipper3d/klipper).
Not affiliated with any of them.

GNU GPL v3, the same as Klipper, AFC and KlipperScreen. See [LICENSE](LICENSE).
