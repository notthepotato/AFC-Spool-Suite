# PrusaSlicer sync

PrusaSlicer has no plugin system and can't ask a Klipper printer what's loaded, so this small
Windows app does it from the outside. (It runs from source on Linux and macOS too.)

## What a sync does

1. Reads each tool's filament from the printer: Moonraker's `lane_data`, which AFC publishes, plus
   Spoolman details when a lane is linked to a spool (temperatures, density, diameter, cost,
   vendor).
2. For each tool (T0, T1, ...), writes a filament preset such as `AFC T1 - ASA Black`. It's a
   **full copy of one of your own presets** for that material, with the lane's color and Spoolman
   values written over it. Your cooling, retraction and ramming settings carry over. If you have
   no preset for a material, the closest one is used (ASA from ABS, PLA-CF from PLA, and so on);
   double-click a row to choose.
3. Selects those presets on the matching extruders of your printer preset, and sets the printer
   preset's **extruder colors** to the lane colors. In PrusaSlicer, extruder colors override
   filament colors in the 3D view.
4. Backs up every file it touches to `%APPDATA%\PrusaSlicer\afc_sync_backup\<date>`. Presets from
   the previous sync are replaced, never left behind.

PrusaSlicer reads presets only when it starts, and rewrites `PrusaSlicer.ini` when it closes. So
**sync while PrusaSlicer is closed**; the app refuses otherwise and can start PrusaSlicer for you
afterwards. `PrusaSlicer.ini` carries a checksum on Windows; the app rewrites it exactly as
PrusaSlicer does and double-checks it.

## Using it

1. Get `AFC-PrusaSlicer-Sync.exe` from Releases, or install Python 3 from python.org and run
   `windows\AFC-PrusaSlicer-Sync.bat`.
2. The printer address is filled in from PrusaSlicer's physical printer (Moonraker host).
3. Close PrusaSlicer → **Read lanes** → check the table → **Sync to PrusaSlicer**.

Shortcut: after the first run, `windows\Sync-and-launch-PrusaSlicer.bat` syncs with your saved
settings and starts PrusaSlicer. Put it on your desktop or pin it to the taskbar.

Command line (from source, so you can see the output; the `.exe` is the window):

```
py -3 afc_prusaslicer_sync.py --sync --launch
py -3 afc_prusaslicer_sync.py --show                    (print what would change)
py -3 afc_prusaslicer_sync.py --bundle lanes.ini        (File > Import > Import Config Bundle)
py -3 afc_prusaslicer_sync.py --name-format "AFC {T}"   (stable names that never change)
```

Name placeholders: `{T}` `{tool}` `{material}` `{color_name}` `{vendor}` `{name}` `{lane}` `{spool}`.

## Notes

- Your printer preset needs as many extruders as you have lanes in use. For a Box Turtle, use a
  4-extruder "single extruder multi material" printer preset. Tools beyond that are listed as
  warnings and skipped.
- Built and tested against PrusaSlicer 2.9. The app warns if it finds a different major version.
