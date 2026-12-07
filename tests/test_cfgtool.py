import os
import subprocess
import sys

TOOL = os.path.join(os.path.dirname(__file__), "..", "scripts", "cfgtool.py")

PRINTER_CFG = """[include mainsail.cfg]
[printer]
kinematics: corexy

[include AFC/*.cfg]

#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
#*# [include afc_suite/*.cfg]
"""
KS_CONF = """[include AFC_menu.conf]
#~# --- Do not edit below this line. This section is auto generated --- #~#
#~#
#~# [main]
#~# theme = z-bolt
"""


def run(*args):
    return subprocess.run([sys.executable, TOOL] + list(args), capture_output=True, text=True)


def test_include_after_afc_and_never_in_save_config(tmp_path):
    f = tmp_path / "printer.cfg"
    f.write_text(PRINTER_CFG)
    for _ in range(2):  # idempotent
        assert run("ensure-line", str(f), "[include afc_suite/*.cfg]",
                   "--after", r"^\[include AFC/").returncode == 0
    text = f.read_text()
    assert text.count("[include afc_suite/*.cfg]\n") == 2  # ours + the commented SAVE_CONFIG copy
    assert "[include AFC/*.cfg]\n[include afc_suite/*.cfg]\n" in text
    run("remove-line", str(f), "[include afc_suite/*.cfg]")
    assert f.read_text() == PRINTER_CFG  # SAVE_CONFIG copy untouched


def test_ks_include_goes_above_generated_block(tmp_path):
    f = tmp_path / "KlipperScreen.conf"
    f.write_text(KS_CONF)
    run("ensure-line", str(f), "[include afc_suite/ks_*.conf]")
    text = f.read_text()
    assert text.index("[include afc_suite/ks_*.conf]") < text.index("#~# ---")
    run("remove-line", str(f), "[include afc_suite/ks_*.conf]")
    assert f.read_text().replace("\n\n", "\n") == KS_CONF


def test_set_get_and_sections(tmp_path):
    f = tmp_path / "AFC.cfg"
    f.write_text("[AFC]\nVarFile: x\nled_fault: 1,0,0,0   # red\n\n# ---- next ----\n[AFC_prep]\n"
                 "enable: True\n")
    run("set", str(f), "AFC", "led_use_filament_color", "True")
    run("set", str(f), "AFC", "led_fault", "0,1,0,0")
    text = f.read_text()
    assert "led_fault: 0,1,0,0  # red" in text
    assert "led_use_filament_color: True\n\n# ---- next" in text
    assert run("get", str(f), "AFC", "led_use_filament_color").stdout.strip() == "True"
    assert run("has-section", str(f), "AFC_prep").returncode == 0
    assert run("has-section", str(f), "nope").returncode == 1
    block = tmp_path / "block"
    block.write_text("# AFC Spool Suite\n[update_manager x]\ntype: git_repo\n")
    run("add-block", str(f), "update_manager x", str(block))
    run("add-block", str(f), "update_manager x", str(block))
    assert f.read_text().count("[update_manager x]") == 1
    run("remove-section", str(f), "update_manager x")
    assert "update_manager x" not in f.read_text() and "AFC Spool Suite" not in f.read_text()


def test_multiline_value_replaced(tmp_path):
    f = tmp_path / "afc_suite.cfg"
    f.write_text("[afc_suite]\nmenu_colors: Black:000000,\n  White:FFFFFF\ndebug: False\n")
    run("set", str(f), "afc_suite", "menu_colors", "Red:FF0000")
    assert f.read_text() == "[afc_suite]\nmenu_colors: Red:FF0000\ndebug: False\n"
