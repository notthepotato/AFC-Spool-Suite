# KlipperScreen panel and neon theme

## Spools panel

The installer adds a **Spools** button to KlipperScreen's main menu and print menu (the button
definitions are in `afc_suite/ks_menu.conf`).

- **Lane tiles** show the spool color with the remaining filament as a ring, material, grams left,
  Spoolman spool number, backup lane and state: `IN TOOL`, `READY`, `LOW`, `FINISHING` (the spool
  is empty and the rest is being printed), `PREP`, `EMPTY` or `ERROR`.
- **Tap a tile** for that lane's page, with Load to tool, Unload tool, Eject, Pick spool (your
  Spoolman spools, newest first, with color swatches), Backup lane, Material, Color and Unlink
  spool. Actions that move filament ask first.
- The **bottom row** has the finish-the-spool on/off switch, Unload tool, and the pop-up spool menu.

The panel adapts to the screen: 800×480, 1024×600, larger screens and portrait mode all work. It
also works without the Klipper module installed: backup lanes then use AFC's `SET_RUNOUT`
directly. Materials and colors offered come from `menu_materials` / `menu_colors` in
`afc_suite.cfg`.

## Neon theme

`afc-neon` restyles all of KlipperScreen, not only the panel: dark panels, glowing accents,
recolored icons. The installer generates it from the icon set of the KlipperScreen version you have
installed, so the icons always match your version.

Color schemes in the installer: **cyan + magenta** (default), **synthwave**, **matrix**,
**outrun**, or your own. To change colors later, edit the `NEON_*` values in
`printer_data/config/afc_suite/suite.conf` and run:

```bash
cd ~/AFC-Spool-Suite && ./install.sh --rebuild-theme
```

`NEON_GLOW` controls the icon glow (0 = off, 0.6 = soft, 1.2 = strong).

If you ever picked a theme in KlipperScreen's own Settings screen, that choice is saved at the end
of `KlipperScreen.conf` and wins. In that case, pick **afc-neon** under Settings → Theme.

To switch back, pick another theme in Settings → Theme, or delete `afc_suite/ks_theme.conf`.
