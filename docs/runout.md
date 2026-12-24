# Finish-the-spool runout and backup lanes

## What changes

**AFC on its own:** when the spool's entry sensor (prep) goes empty during a print, AFC pauses,
cuts the filament at the toolhead, pulls everything still in the lane and bowden back out, and
then loads the backup lane, or pauses if none is set. Everything between the lane and the nozzle
is wasted: on a typical Box Turtle with a 1.2 m bowden that's 1.3 to 1.5 m, about 3.5 g of 1.75 mm filament per runout.

**With the suite:** printing simply continues. The end of the filament travels through the lane,
the hub, the buffer and the bowden while the print uses it up.

```
 spool empty     end passes        end reaches the        backup lane loads,
 (prep sensor)   hub / buffer      toolhead sensor        pushes the last piece out
     │               │                   │                        │
     ▼               ▼                   ▼                        ▼
 keep printing ─► keep printing ─► pause, mark lane empty ─► purge, swap T-map, resume
```

When the end reaches the pre-extruder toolhead sensor, the suite:

1. pauses the print and remembers the position, the same way AFC does for its own runout,
2. marks the empty lane as unloaded without moving any filament (nothing is left to pull back),
3. loads the backup lane with AFC's normal tool change. The new filament pushes the last few
   centimetres of the old filament through the nozzle,
4. purges AFC's normal purge length **plus** `tailout_purge` (default 60 mm) to clear the old
   filament,
5. moves the tool mapping to the new lane (`AFC_SWAP_MAPPING`) and resumes.

With no backup lane, it pauses after step 2 the way AFC does: your PAUSE macro parks the
toolhead off the print. A pop-up lists the loaded lanes. Load a spool anywhere and tap it; the
lane loads, pushes the leftover through and purges, and the tool mapping moves. Then press
RESUME. A new spool in the lane that ran out works too: the pop-up comes back with that lane once
AFC has loaded it.

Don't put a new spool into the lane that just ran out until the switch has happened. Its old
filament is still being printed until then. If you do, the suite keeps finishing the old filament
and tells you to reload that lane afterwards.

## Backup lanes

A backup lane set by hand always wins. Fluidd's AFC card ("infinite spool"),
`SET_RUNOUT LANE=lane1 RUNOUT=lane3`, the KlipperScreen panel and
`AFC_SUITE_SET_BACKUP LANE=lane1 BACKUP=lane3` all store the same AFC setting.

Without one, `backup_auto` decides:

| `backup_auto` | Picks |
| --- | --- |
| `material_color` (default) | a loaded lane on the same extruder with the same material and a color within `backup_color_tolerance` |
| `material` | same material, any color |
| `off` | nothing |

A lane that the current print already uses for another tool is never picked, so a two-color print
can't turn into one color. `AFC_SUITE_SET_BACKUP LANE=lane1 BACKUP=NONE` turns automatic picking off
for one lane, and `BACKUP=AUTO` turns it back on. This choice survives restarts.

## Requirements and limits

- **Prints with several colors.** To change color, AFC pulls the filament back out of the toolhead,
  and it can only do that while the lane's gears still hold it. So while a print still has color
  changes ahead, an empty spool is switched AFC's normal way (cut, pull back, load the backup lane),
  with the suite's automatic backup lane. After the last color change, or in a single-color print,
  the spool is finished.

- **The filament end must come free from the spool.** If it's knotted or glued into the spool's
  hole, the prep sensor never empties. Most users snip the end out of the hole when loading a
  spool.
- **Pre-extruder toolhead sensor.** The switch triggers on `pin_tool_start`. Without one, set
  `tailout_trigger: distance`. The suite then counts extruded filament after the end clears the hub
  and switches `tailout_distance_margin` mm before the end should reach the toolhead. It's less
  exact, so test it.
- **One lane per extruder (toolchanger "standalone" lanes)** gains nothing from this and keeps AFC's
  own behaviour.
- **AFC's `auto_spool_switch`** (weight-based, off by default) is left to AFC. Those switches happen
  before the spool is physically empty and use AFC's normal cut-and-retract.
- **Safety net.** If the end hasn't reached the toolhead sensor after the lane's `dist_hub` + bowden
  length + 300 mm (or `tailout_max_mm` if you set it), the print pauses with AFC's normal runout.
  The suite also watches the toolhead sensor itself, so it works even if AFC's runout detection for
  that sensor is switched off in the web UI.

## Test it before trusting it (10 minutes)

Do this with a short scrap of filament, not a nearly-empty spool:

1. Cut about 2.5 m of filament (more than lane + bowden) with a clean end, and load it into a lane
   as if it were a spool. Mark that lane's color, for example red with
   `SET_COLOR LANE=lane1 COLOR=FF0000`.
2. Load a full spool of the same material into another lane, and run
   `AFC_SUITE_SET_BACKUP LANE=lane1 BACKUP=lane2`.
3. Start a simple single-color print (a 100 × 100 mm, 2-wall vase-mode cylinder works well) that
   uses lane1's tool.
4. Pull the scrap's tail out of the lane entry so the prep sensor reads empty. The console shows
   *"lane1 spool is empty. Printing the filament left in the lane..."* and printing continues.
5. Watch the end travel down. When it passes the toolhead sensor, the print pauses, lane2 loads,
   the purge shows a short stretch of lane1's color, and printing resumes.
6. Check the print at that layer. If you see a gap, raise `tailout_purge`. If the old piece jammed,
   look at how cleanly the end was cut.

To turn it off at any time: `AFC_SUITE_TAILOUT ENABLE=0`, or `tailout: False` in
`afc_suite/afc_suite.cfg`.

## Settings

All in `printer_data/config/afc_suite/afc_suite.cfg` (with comments): `tailout`, `tailout_lanes`,
`tailout_trigger`, `tailout_extra_mm`, `tailout_purge`, `tailout_distance_margin`,
`tailout_max_mm`, `tailout_notify`, `backup_auto`, `backup_color_tolerance`, `backup_prefer`,
`backup_min_weight`, `no_backup_action`.
