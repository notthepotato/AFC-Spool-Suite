import json
import os
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "klipper"))
sys.path.insert(0, HERE)

import afc_suite  # noqa: E402
from fake_klipper import (FakeAFC, FakeConfig, FakeExtruder, FakeHub,  # noqa: E402
                          FakeMacro, FakePrinter)


@pytest.fixture
def rig(tmp_path):
    """A printer like the one this was written for: one Box Turtle, 4 lanes."""
    printer = FakePrinter(tmp_path)
    afc = FakeAFC()
    ext = FakeExtruder()
    hub = FakeHub()
    printer.objects["AFC"] = afc
    printer.objects["gcode_macro _AFC_POOP_VARS"] = FakeMacro({"purge_length": 80})
    lane1 = afc.add_lane("lane1", material="ABS", color="#2EC27E", weight=899, tmap="T2",
                         extruder=ext, hub=hub)
    afc.add_lane("lane2", material="ASA", color="#000000", weight=873, tmap="T1",
                 extruder=ext, hub=hub)
    afc.add_lane("lane3", material="ABS", color="#26A269", weight=640, tmap="T0",
                 extruder=ext, hub=hub)
    afc.add_lane("lane4", material="ABS", color="#1A5FB4", weight=127, tmap="T3",
                 extruder=ext, hub=hub)
    printer.objects["print_stats"].state = "printing"
    lane1.tool_loaded = True
    lane1.status = "Tooled"
    ext.lane_loaded = "lane1"

    requests = []

    def build(**values):
        suite = afc_suite.AFCSuite(FakeConfig(printer, values))
        suite.moonraker.request = lambda *a, **k: requests.append((a, k))
        printer.send_event("klippy:ready")
        return suite

    class Rig:
        pass
    r = Rig()
    r.printer, r.afc, r.ext, r.hub, r.build, r.requests = printer, afc, ext, hub, build, requests
    r.reactor = printer.reactor
    r.gcode = printer.gcode
    r.toolhead = printer.objects["toolhead"]
    return r


def names(log, tag):
    return [entry for entry in log if isinstance(entry, tuple) and entry[0] == tag]


# --------------------------------------------------------------------------
# Compatibility guard
# --------------------------------------------------------------------------
def test_guard_without_afc(tmp_path):
    printer = FakePrinter(tmp_path)
    suite = afc_suite.AFCSuite(FakeConfig(printer, {}))
    printer.send_event("klippy:ready")
    assert not suite.active
    assert "AFC" in suite.guard_reason


def test_guard_detects_changed_afc(rig):
    del type(rig.afc.lanes["lane2"]).unsync_to_extruder
    try:
        suite = rig.build()
        assert not suite.active
        assert "unsync_to_extruder" in suite.guard_reason
    finally:
        from fake_klipper import FakeLane

        def unsync_to_extruder(self, update_current=True, *, gcmd):
            self.log.append(("unsync", self.name))
        FakeLane.unsync_to_extruder = unsync_to_extruder


def test_hooks_installed(rig):
    suite = rig.build()
    assert suite.active, suite.guard_reason
    lane = rig.afc.lanes["lane1"]
    assert lane._perform_pause_runout.func == suite._on_runout


# --------------------------------------------------------------------------
# Finish-the-spool runout
# --------------------------------------------------------------------------
def empty_spool(rig, lane_name="lane1"):
    lane = rig.afc.lanes[lane_name]
    lane.prep_state = False
    lane._perform_pause_runout(gcmd="callback")  # what AFC's prep handler calls
    return lane


def tail_reaches_toolhead(rig, lane):
    lane._load = False
    rig.hub.state = False
    rig.ext.tool_start_state = False
    lane._perform_pause_runout(gcmd="callback")  # AFC toolhead runout path


def test_runout_finishes_spool_then_switches_to_manual_backup(rig):
    suite = rig.build()
    rig.afc.lanes["lane1"].runout_lane = "lane3"
    lane = empty_spool(rig)
    # Nothing stops: no pause, no AFC runout, filament keeps printing.
    assert "pause" not in rig.afc.log
    assert not names(rig.afc.log, "stock_pause")
    assert "lane1" in suite.tails
    assert rig.afc.lanes["lane1"].buffer_obj.fault is False

    rig.toolhead.e += 1250.0  # bowden + lane worth of filament printed
    rig.reactor.advance(0.5)
    assert "lane1" in suite.tails  # still finishing

    tail_reaches_toolhead(rig, lane)
    log = rig.afc.log
    assert "pause" in log and "resume" in log
    change = names(log, "CHANGE_TOOL")
    assert change and change[0][1] == "lane3"
    assert change[0][2] == 80 + 60  # AFC purge + leftover purge
    assert change[0][3] is False  # position restored by the suite after mapping swap
    assert ("script", "AFC_SWAP_MAPPING FROM=lane1 TO=lane3") in log
    # Empty lane released without any filament motion commands.
    assert ("unsync", "lane1") in log and ("unloaded", "lane1") in log
    assert log.index("pause") < log.index(change[0]) < log.index("resume")
    assert "lane1" not in suite.tails
    assert rig.afc.lanes["lane1"].buffer_obj.fault is True


def test_auto_backup_same_material_similar_color(rig):
    suite = rig.build()
    lane = empty_spool(rig)
    tail_reaches_toolhead(rig, lane)
    change = names(rig.afc.log, "CHANGE_TOOL")
    assert change[0][1] == "lane3"  # ABS, green close to lane1's green
    assert suite.resolve_backup(rig.afc.lanes["lane2"]) is None  # ASA has no match


def test_auto_backup_material_only_prefers_most_filament(rig):
    suite = rig.build(backup_auto="material")
    pick = suite.resolve_backup(rig.afc.lanes["lane1"])
    assert pick.name == "lane3"  # 640 g beats lane4's 127 g
    suite.backup_prefer = "least"
    assert suite.resolve_backup(rig.afc.lanes["lane1"]).name == "lane4"


def test_auto_backup_skips_lane_used_by_this_print(rig):
    suite = rig.build()
    suite.print_tools = {"T0", "T2"}  # print uses lane3 (T0) as its own colour
    assert suite.resolve_backup(rig.afc.lanes["lane1"]) is None


def test_backup_none_disables_auto_and_persists(rig, tmp_path):
    suite = rig.build()
    rig.gcode.run("AFC_SUITE_SET_BACKUP LANE=lane1 BACKUP=NONE")
    assert suite.resolve_backup(rig.afc.lanes["lane1"]) is None
    data = json.loads((tmp_path / "afc_suite" / "afc_suite_state.json").read_text())
    assert data["no_auto_backup"] == ["lane1"]
    rig.gcode.run("AFC_SUITE_SET_BACKUP LANE=lane1 BACKUP=AUTO")
    assert suite.resolve_backup(rig.afc.lanes["lane1"]).name == "lane3"
    rig.gcode.run("AFC_SUITE_SET_BACKUP LANE=lane1 BACKUP=lane4")
    assert rig.afc.lanes["lane1"].runout_lane == "lane4"


def test_no_backup_pauses_parks_and_offers_lanes(rig):
    suite = rig.build(backup_auto="off")
    lane = empty_spool(rig)
    tail_reaches_toolhead(rig, lane)
    # AFC's error pause (runs PAUSE, which parks) - not a bare pause that skips parking
    errors = names(rig.afc.log, "AFC_error")
    assert errors and errors[0][2] is True and "PAUSE macro" in rig.afc.log
    assert "pause" not in rig.afc.log and "resume" not in rig.afc.log
    assert not names(rig.afc.log, "CHANGE_TOOL")
    prompt = "\n".join(rig.gcode.prompts())
    assert "AFC_SUITE_RESUME_WITH LANE=lane2" in prompt
    rig.gcode.run("AFC_SUITE_RESUME_WITH LANE=lane2")
    change = names(rig.afc.log, "CHANGE_TOOL")
    assert change[0][1] == "lane2"
    assert ("script", "AFC_SWAP_MAPPING FROM=lane1 TO=lane2") in rig.afc.log
    # The user resumes (AFC_RESUME clears AFC's error and restores the position)
    assert "resume" not in rig.afc.log
    assert "AFC_SUITE_DISMISS ACTION=RESUME" in "\n".join(rig.gcode.prompts())
    assert suite.awaiting_lane is None


def test_no_backup_action_afc_keeps_stock_behaviour(rig):
    rig.build(backup_auto="off", no_backup_action="afc")
    empty_spool(rig)
    assert names(rig.afc.log, "stock_pause")


def test_weight_threshold_switch_is_left_to_afc(rig):
    rig.build()
    lane = rig.afc.lanes["lane1"]
    lane.runout_lane = "lane3"
    lane._perform_infinite_runout(gcmd="callback")  # prep still sees filament
    assert names(rig.afc.log, "stock_infinite")


def test_tailout_off_uses_afc_with_auto_backup(rig):
    rig.build(tailout=False)
    lane = rig.afc.lanes["lane1"]
    lane.prep_state = False
    lane._perform_pause_runout(gcmd="callback")
    stock = names(rig.afc.log, "stock_infinite")
    assert stock == [("stock_infinite", "lane1", "lane3")]
    assert lane.runout_lane is None  # temporary assignment undone


def test_safety_limit_falls_back_to_afc(rig):
    suite = rig.build(tailout_max_mm=500)  # fixed limit instead of automatic
    rig.afc.lanes["lane1"].runout_lane = "lane3"
    empty_spool(rig)
    rig.toolhead.e += 600
    rig.reactor.advance(0.5)
    assert "lane1" not in suite.tails
    assert names(rig.afc.log, "stock_pause")


def test_extra_mm_waits_before_switching(rig):
    rig.build(tailout_extra_mm=10)
    rig.afc.lanes["lane1"].runout_lane = "lane3"
    lane = empty_spool(rig)
    tail_reaches_toolhead(rig, lane)
    assert not names(rig.afc.log, "CHANGE_TOOL")
    lane._perform_pause_runout(gcmd="callback")  # a repeat trigger must not switch early
    assert not names(rig.afc.log, "CHANGE_TOOL")
    rig.toolhead.e += 5
    rig.reactor.advance(0.5)
    assert not names(rig.afc.log, "CHANGE_TOOL")
    rig.toolhead.e += 6
    rig.reactor.advance(0.5)
    assert names(rig.afc.log, "CHANGE_TOOL")[0][1] == "lane3"
    assert len(names(rig.afc.log, "CHANGE_TOOL")) == 1


def test_distance_mode_without_toolhead_sensor(rig):
    rig.ext.tool_start = "buffer"
    rig.ext.fila_tool_start = None
    suite = rig.build()
    rig.afc.lanes["lane1"].runout_lane = "lane3"
    lane = empty_spool(rig)
    assert "lane1" in suite.tails
    rig.toolhead.e += 200
    rig.reactor.advance(0.5)
    lane._load = False
    rig.hub.state = False
    rig.reactor.advance(0.5)  # tail cleared the hub
    rig.toolhead.e += 1100
    rig.reactor.advance(0.5)
    assert not names(rig.afc.log, "CHANGE_TOOL")
    rig.toolhead.e += 70  # 1170 >= 1200 - 40 margin
    rig.reactor.advance(0.5)
    rig.reactor.run_callbacks()
    assert names(rig.afc.log, "CHANGE_TOOL")[0][1] == "lane3"


def test_new_spool_in_same_lane_keeps_finishing(rig):
    suite = rig.build()
    rig.afc.lanes["lane1"].runout_lane = "lane3"
    lane = empty_spool(rig)
    lane.prep_state = True               # user drops a new spool in early
    rig.reactor.advance(0.5)
    assert "lane1" in suite.tails        # the old filament still has to be used up
    assert any("New filament in lane1" in m for m in rig.gcode.info)
    lane.prep_state = False
    tail_reaches_toolhead(rig, lane)
    assert names(rig.afc.log, "CHANGE_TOOL")[0][1] == "lane3"


def test_not_current_lane_is_left_to_afc(rig):
    rig.build()
    lane = rig.afc.lanes["lane2"]
    lane.prep_state = False
    lane._perform_pause_runout(gcmd="callback")
    assert names(rig.afc.log, "stock_pause")


# --------------------------------------------------------------------------
# Print start check
# --------------------------------------------------------------------------
def test_print_check_counts_backup_chain(rig):
    suite = rig.build(backup_auto="material")
    problems, notes, used = suite.evaluate_requirements([0, 0, 1200, 0])
    # T2 = lane1 (899 g) + backups lane3 (640 g) + lane4 (127 g)
    assert not problems
    assert used == {"T2"}
    assert any("continue on lane3" in n for n in notes)


def test_print_check_reports_shortfall(rig):
    suite = rig.build(backup_auto="off")
    problems, notes, used = suite.evaluate_requirements([0, 900, 0, 0])
    assert problems and "T1 (lane2)" in problems[0]


def test_print_check_empty_or_unmapped(rig):
    suite = rig.build()
    rig.afc.lanes["lane4"].prep_state = False
    rig.afc.lanes["lane4"]._load = False
    rig.afc.lanes["lane4"].status = "None"
    problems, _, _ = suite.evaluate_requirements([0, 0, 0, 10, 5])
    assert any("lane is empty" in p for p in problems)
    assert any("T4 needs" in p for p in problems)


def test_print_start_triggers_metadata_lookup(rig):
    rig.build()
    stats = rig.printer.objects["print_stats"]
    stats.state = "standby"
    rig.reactor.advance(1.0)
    stats.state, stats.filename = "printing", "benchy.gcode"
    rig.reactor.advance(1.0)
    paths = [a[1] for a, k in rig.requests]
    assert "/server/files/metadata" in paths


# --------------------------------------------------------------------------
# Prompts and menus
# --------------------------------------------------------------------------
def test_spool_prompt_after_insert(rig):
    rig.build(spool_prompt_delay=1)
    rig.afc.function.printing = False
    lane = rig.afc.lanes["lane4"]
    rig.reactor.advance(1.0)        # first poll records state, no prompt at boot
    assert not rig.requests
    lane.prep_state = False
    rig.reactor.advance(1.0)
    lane.prep_state = True
    rig.reactor.advance(1.0)
    rig.reactor.advance(1.0)
    assert any(k.get("body", {}).get("path") == "/v1/spool" for a, k in rig.requests)


def test_spool_page_hides_spools_in_other_lanes(rig):
    suite = rig.build()
    rig.afc.lanes["lane2"].spool_id = 2
    spools = [
        {"id": 1, "last_used": "2026-01-01", "remaining_weight": 500,
         "filament": {"material": "ABS", "name": "Green|Glow", "vendor": {"name": "eSun"}}},
        {"id": 2, "last_used": "2026-02-01", "filament": {"material": "ASA"}},
    ]
    suite._show_spool_page(rig.afc.lanes["lane4"], spools, 0, None)
    prompt = rig.gcode.prompts()
    buttons = [p for p in prompt if "prompt_button " in p]
    assert len(buttons) == 1
    label = buttons[0].split("action:prompt_button ", 1)[1].split("|")
    assert len(label) == 3 and "AFC_SUITE_ASSIGN LANE=lane4 SPOOL_ID=1" == label[1]


def test_menus_render(rig):
    rig.build()
    rig.gcode.run("AFC_SUITE_MENU")
    rig.gcode.run("AFC_SUITE_MENU LANE=lane2")
    rig.gcode.run("AFC_SUITE_MENU LANE=lane2 PAGE=color")
    rig.gcode.run("AFC_SUITE_MENU LANE=lane2 PAGE=material")
    rig.gcode.run("AFC_SUITE_BACKUP_MENU LANE=lane2")
    prompts = rig.gcode.prompts()
    assert sum(1 for p in prompts if p.endswith("prompt_show")) == 5
    for p in prompts:
        if "prompt_button " in p or "footer_button" in p:
            assert p.count("|") == 2, p


def test_dismiss_actions(rig):
    rig.build()
    rig.gcode.run("AFC_SUITE_DISMISS ACTION=RESUME")
    assert "RESUME" in rig.gcode.scripts


def test_status_object(rig):
    suite = rig.build()
    rig.reactor.advance(1.0)
    status = suite.get_status()
    assert status["active"] and status["lanes"]["lane1"]["backup_effective"] == "lane3"
    assert status["lanes"]["lane1"]["object"] == "AFC_stepper lane1"
    json.dumps(status)  # must be serialisable for Moonraker


def test_print_end_clears_unfinished_tail(rig):
    suite = rig.build()
    empty_spool(rig)
    rig.reactor.advance(1.0)
    assert "lane1" in suite.tails
    rig.printer.objects["print_stats"].state = "cancelled"
    rig.afc.function.printing = False
    rig.reactor.advance(1.0)
    assert "lane1" not in suite.tails


def test_timer_notices_toolhead_sensor_when_afc_does_not(rig):
    """AFC's toolhead runout can be switched off in the UI; the suite still switches."""
    rig.build()
    lane = empty_spool(rig)
    lane._load = False
    rig.hub.state = False
    rig.ext.tool_start_state = False      # no AFC callback this time
    rig.reactor.advance(0.5)
    rig.reactor.run_callbacks()
    change = names(rig.afc.log, "CHANGE_TOOL")
    assert len(change) == 1 and change[0][1] == "lane3"
    # AFC's own (late) runout callback for the same event must not switch again
    lane.status = "Tooled"
    lane._perform_pause_runout(gcmd="callback")
    assert len(names(rig.afc.log, "CHANGE_TOOL")) == 1
    assert not names(rig.afc.log, "stock_pause")


def test_automatic_safety_limit_uses_filament_path(rig):
    suite = rig.build()
    lane = rig.afc.lanes["lane1"]
    lane.dist_hub = 157.35
    assert suite._tail_limit(lane) == pytest.approx(157.35 + 1200 + 300)
    empty_spool(rig)
    rig.toolhead.e += 1600
    rig.reactor.advance(0.5)
    assert "lane1" in suite.tails
    rig.toolhead.e += 100
    rig.reactor.advance(0.5)
    assert "lane1" not in suite.tails
    assert names(rig.afc.log, "stock_pause")


def test_tool_change_while_finishing_a_spool(rig):
    """AFC pulls the filament out of the toolhead to change color: that isn't the end of it arriving."""
    rig.build()
    lane = empty_spool(rig)
    rig.afc.in_toolchange = True            # T1: AFC cuts, retracts, and loads another lane
    lane.extruder_obj.tool_start_state = False
    rig.reactor.advance(0.5)
    rig.reactor.advance(0.5)
    assert not names(rig.afc.log, "CHANGE_TOOL"), "a second tool change started inside AFC's"
    assert "pause" not in rig.afc.log

    # AFC finishes the change: the other color prints on, and lane1's spool isn't followed any more.
    lane.tool_loaded = False
    rig.afc.lanes["lane2"].tool_loaded = True
    rig.afc.in_toolchange = False
    lane.extruder_obj.tool_start_state = True
    for _ in range(4):
        rig.toolhead.e += 5000      # far past the safety limit
        rig.reactor.advance(0.5)
    assert not names(rig.afc.log, "CHANGE_TOOL") and not names(rig.afc.log, "stock_pause")
    assert any("Load a new spool into lane1" in m for m in rig.gcode.info)


def test_more_colors_to_come_uses_afcs_own_switch(rig):
    suite = rig.build()
    rig.afc.number_of_toolchanges, rig.afc.current_toolchange = 40, 12
    empty_spool(rig)
    assert not suite.tails
    assert names(rig.afc.log, "stock_infinite") == [("stock_infinite", "lane1", "lane3")]   # with the automatic backup


def test_last_color_still_finishes_the_spool(rig):
    suite = rig.build()
    rig.afc.number_of_toolchanges, rig.afc.current_toolchange = 40, 40
    empty_spool(rig)
    assert "lane1" in suite.tails


def test_several_tools_without_afcs_count(rig):
    suite = rig.build()
    suite.print_tools = {"T1", "T2"}
    empty_spool(rig)
    assert not suite.tails


def test_new_spool_in_the_lane_that_ran_out(rig):
    """The obvious thing to do after a runout: put a new spool in the same lane."""
    suite = rig.build(backup_auto="off", spool_prompt=False)
    lane = empty_spool(rig)
    tail_reaches_toolhead(rig, lane)
    assert "LANE=lane1" not in "\n".join(rig.gcode.prompts())
    rig.afc.function.printing, rig.printer.objects["print_stats"].state = False, "paused"
    rig.gcode.raw.clear()
    rig.reactor.advance(1.0)
    assert not rig.gcode.prompts()                         # nothing new to say yet
    lane.prep_state, lane._load, lane.status, lane.material = True, True, "Loaded", "ABS"
    rig.reactor.advance(1.0)
    assert "AFC_SUITE_RESUME_WITH LANE=lane1" in "\n".join(rig.gcode.prompts())
    rig.gcode.raw.clear()
    rig.reactor.advance(1.0)
    assert not rig.gcode.prompts()                         # asked once, not every second
    rig.gcode.run("AFC_SUITE_RESUME_WITH LANE=lane1")
    change = names(rig.afc.log, "CHANGE_TOOL")
    assert change[0][1] == "lane1" and change[0][2] == 80 + 60
    assert not names(rig.afc.log, "script")                # no mapping to move
    assert suite.awaiting_lane is None


def test_failed_load_can_be_tried_again(rig):
    suite = rig.build(backup_auto="off")
    lane = empty_spool(rig)
    tail_reaches_toolhead(rig, lane)
    change = rig.afc.CHANGE_TOOL
    rig.afc.CHANGE_TOOL = lambda *a, **k: None             # it jams: the lane doesn't end up loaded
    rig.gcode.run("AFC_SUITE_RESUME_WITH LANE=lane2")
    assert suite.awaiting_lane == "lane1"
    rig.afc.CHANGE_TOOL = change
    rig.gcode.run("AFC_SUITE_RESUME_WITH LANE=lane2")
    assert suite.awaiting_lane is None and rig.afc.current == "lane2"


def test_spool_question_comes_before_the_resume_question(rig):
    suite = rig.build(backup_auto="off")
    rig.reactor.advance(1.0)
    lane = empty_spool(rig)
    tail_reaches_toolhead(rig, lane)
    rig.afc.function.printing, rig.printer.objects["print_stats"].state = False, "paused"
    rig.reactor.advance(1.0)
    rig.requests.clear()
    rig.gcode.raw.clear()
    lane.prep_state, lane._load, lane.status = True, True, "Loaded"
    for _ in range(6):
        rig.reactor.advance(1.0)
    assert len(rig.requests) == 1                          # asked Spoolman for the list...
    rig.requests[0][1]["callback"]([{"id": 5, "filament": {"material": "ABS"}}], None)
    for _ in range(3):
        rig.reactor.advance(1.0)
    prompts = "\n".join(rig.gcode.prompts())
    assert "SPOOL_ID=5" in prompts and "RESUME_WITH" not in prompts   # ... and that question stays up
    rig.gcode.run("AFC_SUITE_ASSIGN LANE=lane1 SPOOL_ID=5")
    rig.reactor.advance(1.0)
    assert "AFC_SUITE_RESUME_WITH LANE=lane1" in "\n".join(rig.gcode.prompts())
    assert suite.awaiting_lane == "lane1"


def start_print(rig, name="benchy.gcode"):
    """Start a print. Returns the callback that hands over Moonraker's metadata."""
    stats = rig.printer.objects["print_stats"]
    stats.state = "standby"
    rig.reactor.advance(1.0)
    rig.requests.clear()
    stats.state, stats.filename = "printing", name
    rig.reactor.advance(1.0)
    return rig.requests[0][1]["callback"]


def test_checking_another_file_leaves_the_running_print_alone(rig):
    suite = rig.build()
    start_print(rig)({"filament_weights": [0, 5, 5]}, None)
    assert suite.print_tools == {"T1", "T2"}
    rig.requests.clear()
    suite._check_file("other.gcode", "notify")
    rig.requests[0][1]["callback"]({"filament_weights": [5]}, None)
    assert suite.print_tools == {"T1", "T2"}


def test_late_metadata_does_not_pause_a_cancelled_print(rig):
    suite = rig.build()
    metadata = start_print(rig)
    rig.printer.objects["print_stats"].state = "cancelled"
    suite.last_check = ""
    metadata({"filament_weights": [99999]}, None)
    assert suite.last_check == ""


def test_print_check_with_only_a_total(rig):
    suite = rig.build(backup_auto="off")
    metadata = start_print(rig)
    metadata({"filament_weight_total": 10.0, "referenced_tools": [2]}, None)
    assert suite.print_tools == {"T2"} and suite.last_check.startswith("ok")
    # Several tools and one total: no telling which tool needs what, so no false alarm either
    metadata({"filament_weight_total": 99999.0, "referenced_tools": [1, 2]}, None)
    assert suite.print_tools == {"T1", "T2"} and suite.last_check.startswith("ok")
    metadata({"filament_weight_total": 99999.0}, None)
    assert suite.print_tools == {"T0"} and not suite.last_check.startswith("ok")


def test_print_check_does_not_borrow_from_lanes_the_print_needs(rig):
    suite = rig.build(backup_auto="material")
    # T2 (lane1, 899 g) is short, and T0 and T3 are the only other ABS lanes
    problems, _, _ = suite.evaluate_requirements([100, 0, 1200, 50])
    assert any(p.startswith("T2 (lane1)") for p in problems)


def test_print_check_counts_a_spare_lane_once(rig):
    suite = rig.build(backup_auto="material", print_start_margin=0)
    rig.afc.lanes["lane2"].material = "ABS"
    # T1 and T2 are each 200 g short; the spare lanes hold 300 g together
    rig.afc.lanes["lane4"].weight = 100
    rig.afc.lanes["lane3"].weight = 200
    problems, _, _ = suite.evaluate_requirements([0, 1073, 1099, 0])
    assert len(problems) == 1


def test_print_check_adds_up_tools_on_one_lane(rig):
    suite = rig.build(backup_auto="off")
    rig.afc.tool_cmds["T1"] = "lane1"
    problems, _, _ = suite.evaluate_requirements([0, 500, 500, 0])
    assert len(problems) == 1 and "T1+T2 (lane1)" in problems[0]


def test_print_check_can_back_up_on_the_lane_in_the_toolhead(rig):
    suite = rig.build(backup_auto="material")
    problems, notes, _ = suite.evaluate_requirements([1200, 0, 0, 0])  # lane1 is in the toolhead
    assert not problems and any("lane1" in n for n in notes)


def test_used_tools_are_known_with_the_check_off(rig):
    suite = rig.build(print_start_check=False)
    start_print(rig)({"filament_weights": [99999, 5]}, None)
    assert suite.print_tools == {"T0", "T1"}
    assert suite.last_check == ""
