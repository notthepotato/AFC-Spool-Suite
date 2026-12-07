# Troubleshooting

Start with `AFC_SUITE_STATUS` in the console. It shows whether the suite is active, and why
not if it isn't.

**"AFC Spool Suite disabled: AFC ... is missing ..."**
AFC changed something the suite hooks into. Nothing breaks: AFC's own runout behaviour is used.
Update both AFC and this suite (Software Updates). If it persists after both are current, open an
issue with the message.

**`Internal error during connect: 'struct stepper_kinematics *(*)(double, double, double)' expects 3 arguments, got 1`**
This isn't the suite. Klipper changed how stepper kinematics are created (Klipper commit
`f7e0207c4`, December 2026) and an older AFC still uses the old call. Update AFC (Software Updates
→ `afc-software`, or `cd ~/AFC-Klipper-Add-On && git pull`) and restart Klipper. If it still
happens, the end of `klippy.log` names the plugin that still makes the old call.

**No Spools button on KlipperScreen**
Check that `KlipperScreen.conf` has `[include afc_suite/ks_*.conf]` above the
`#~# --- Do not edit below this line` block, then restart KlipperScreen.

**The neon theme doesn't show**
A theme chosen in KlipperScreen's Settings screen wins. Pick **afc-neon** under Settings → Theme.

**No spool pop-up when inserting a spool**
It needs `[spoolman]` in `moonraker.conf`, and AFC must see Spoolman. It also stays quiet if the
lane already has a spool ID (from a scanner or `remember_spool`), and while printing unless
`spool_prompt_while_printing: True`.

**The print start check pauses every print**
Without Spoolman, AFC's remaining-weight estimate for a lane can be far off. Link spools, set
weights with `SET_WEIGHT LANE=... WEIGHT=...`, or set `print_start_check_action: notify`.

**Fluidd has no AFC card**
The AFC card is in recent Fluidd versions. Update Fluidd from Software Updates (the installer adds
the update entry if it was missing).

**Undo everything**
`./install.sh --uninstall`. Backups of every file the installer changed are in
`printer_data/config/afc_suite/backups/`.
