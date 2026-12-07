import importlib.util
import os
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)

import fake_gtk  # noqa: E402

LANES = {
    "lane1": {"map": "T2", "load": True, "prep": True, "tool_loaded": True, "material": "ABS",
              "color": "#2EC27E", "weight": 899, "spool_id": None, "runout_lane": None,
              "status": "Tooled"},
    "lane2": {"map": "T1", "load": True, "prep": True, "tool_loaded": False, "material": "ASA",
              "color": "#000000", "weight": 873, "spool_id": 7, "runout_lane": "lane4",
              "status": "Loaded", "spool_vendor": "Polymaker", "filament_name": "ASA Black"},
    "lane3": {"map": ["T0"], "load": False, "prep": False, "tool_loaded": False, "material": "",
              "color": "", "weight": 0, "spool_id": None, "runout_lane": None, "status": "None"},
    "lane4": {"map": "T3", "load": True, "prep": True, "tool_loaded": False, "material": "ABS",
              "color": "#1A5FB4", "weight": 127, "spool_id": None, "runout_lane": None,
              "status": "Loaded"},
}

SUITE = {"active": True, "tailout": True, "tailing": {"lane1": {"mm": 340.0}},
         "lanes": {name: {"object": "AFC_stepper %s" % name, "backup_effective": None,
                          "low": name == "lane4"} for name in LANES}}
SUITE["lanes"]["lane1"]["backup_effective"] = "lane4"

SPOOLS = [
    {"id": 7, "filament": {"material": "ASA", "name": "Black", "color_hex": "000000"}},
    {"id": 9, "last_used": "2026-11-30", "remaining_weight": 812.5,
     "filament": {"material": "PETG", "name": "Orange", "color_hex": "FF7800",
                  "vendor": {"name": "Sunlu"}}},
]


@pytest.fixture
def panel():
    fake_gtk.install()
    path = os.path.join(HERE, "..", "klipperscreen", "panels", "afc_suite.py")
    spec = importlib.util.spec_from_file_location("ks_panel_afc_suite", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sections = {"afc_suite": {"menu_materials": "PLA, PETG", "menu_colors": "Red:FF0000,Bad"},
                "AFC_stepper lane1": {}}
    screen = fake_gtk.FakeScreen(sections, SPOOLS)
    p = mod.Panel(screen, None)
    p.activate()
    return p, screen


def reply(screen, status):
    method, params, callback = screen._ws.sent[-1]
    assert method == "printer.objects.query"
    callback({"result": {"status": status}}, method, params)


def full_status(requested):
    status = {"AFC": {"lanes": list(LANES), "current_load": "lane1",
                      "message": {"message": "", "type": ""}},
              "afc_suite": SUITE}
    for obj in requested:
        if obj.startswith("AFC_stepper "):
            status[obj] = LANES[obj.split()[-1]]
    return status


def load(panel_screen):
    p, screen = panel_screen
    reply(screen, {"AFC": {"lanes": list(LANES)}, "afc_suite": SUITE})
    requested = screen._ws.sent[-1][1]["objects"]
    assert "AFC_stepper lane3" in requested
    reply(screen, full_status(requested))
    return p, screen


def test_tiles_show_lane_state(panel):
    p, screen = load(panel)
    assert set(p.tiles) == set(LANES)
    t1, t2, t3, t4 = (p.tiles[n] for n in ("lane1", "lane2", "lane3", "lane4"))
    assert t1.badge.label == "FINISHING"
    assert "afcs-tile-finishing" in t1.button.get_style_context().classes
    assert t1.backup.label == "Backup: lane4 (auto)"
    assert t2.backup.label == "Backup: lane4"
    assert "#7" in t2.weight.label
    assert t3.badge.label == "EMPTY"
    assert t4.badge.label == "LOW"
    assert "Finishing lane1: 340 mm" in p.status.label
    assert p.tailout_btn.label == "Finish spools: on"
    assert p.materials == ["PLA", "PETG"]
    assert p.colors == [("Red", "FF0000")]


def test_lane_detail_and_actions(panel):
    p, screen = load(panel)
    p.tiles["lane2"].button.click()
    assert p.stack.get_visible_child_name() == "detail"
    labels = [fake_gtk.button_text(b) for b in fake_gtk.find_buttons(p.detail_buttons)]
    assert "Load to tool" in labels and "Eject" in labels and "Unlink spool" in labels

    # Pick a spool: spool 7 belongs to lane2 itself, so it stays visible
    pick = [b for b in fake_gtk.find_buttons(p.detail_buttons)
            if fake_gtk.button_text(b) == "Pick spool"][0]
    pick.click()
    assert p.stack.get_visible_child_name() == "choice"
    spool_buttons = fake_gtk.find_buttons(p.choice_box)
    texts = [fake_gtk.button_text(b) for b in spool_buttons]
    assert any("#9" in t and "812 g" in t for t in texts)
    [b for b in spool_buttons if "#9" in fake_gtk.button_text(b)][0].click()
    assert ("printer.gcode.script", {"script": "SET_SPOOL_ID LANE=lane2 SPOOL_ID=9"}) \
        in screen.actions
    assert p.stack.get_visible_child_name() == "detail"
    assert p.back() is True and p.stack.get_visible_child_name() == "lanes"
    assert p.back() is False


def test_backup_material_color_pages(panel):
    p, screen = load(panel)
    p.open_lane(None, "lane1")
    p.show_backups(None)
    texts = [fake_gtk.button_text(b) for b in fake_gtk.find_buttons(p.choice_box)]
    assert any(t.startswith("lane3") and "(empty)" in t for t in texts)
    auto = [b for b in fake_gtk.find_buttons(p.choice_box)
            if "Automatic" in fake_gtk.button_text(b)][0]
    auto.click()
    assert screen.actions[-1][1]["script"] == "AFC_SUITE_SET_BACKUP LANE=lane1 BACKUP=AUTO"

    p.show_materials(None)
    fake_gtk.find_buttons(p.choice_box)[1].click()
    assert screen.actions[-1][1]["script"] == "SET_MATERIAL LANE=lane1 MATERIAL=PETG"
    p.show_colors(None)
    fake_gtk.find_buttons(p.choice_box)[0].click()
    assert screen.actions[-1][1]["script"] == "SET_COLOR LANE=lane1 COLOR=FF0000"


def test_backup_page_without_suite_uses_set_runout(panel):
    p, screen = panel
    reply(screen, {"AFC": {"lanes": list(LANES)}, "afc_suite": None})
    requested = screen._ws.sent[-1][1]["objects"]
    status = full_status(requested)
    status["afc_suite"] = None
    reply(screen, status)
    p.open_lane(None, "lane1")
    p.show_backups(None)
    texts = [fake_gtk.button_text(b) for b in fake_gtk.find_buttons(p.choice_box)]
    assert not any("Automatic" in t for t in texts)
    fake_gtk.find_buttons(p.choice_box)[0].click()
    assert screen.actions[-1][1]["script"] == "SET_RUNOUT LANE=lane1 RUNOUT=lane2"


def test_confirm_dialog_runs_gcode(panel):
    p, screen = load(panel)
    p.open_lane(None, "lane4")
    load_btn = [b for b in fake_gtk.find_buttons(p.detail_buttons)
                if fake_gtk.button_text(b) == "Load to tool"][0]
    load_btn.click()
    dialog, callback, args, buttons = screen.gtk.dialogs[-1]
    callback(dialog, -5, *args)
    assert screen.actions[-1][1]["script"] == "CHANGE_TOOL LANE=lane4"
    assert p.stack.get_visible_child_name() == "lanes"


def test_no_afc(panel):
    p, screen = panel
    reply(screen, {"AFC": {}, "afc_suite": None})
    assert "AFC not found" in p.status.label
