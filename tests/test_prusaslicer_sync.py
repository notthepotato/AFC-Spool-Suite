import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "windows"))
import afc_prusaslicer_sync as core  # noqa: E402
from conftest import LANE_DATA  # noqa: E402


def test_ini_roundtrip_and_checksum(prusa_dir):
    path = str(prusa_dir / "PrusaSlicer.ini")
    assert core.verify_checksum(path)
    before = open(path, "rb").read()
    core.IniFile(path).write()
    assert open(path, "rb").read() == before


def test_url_from_physical_printer(prusa_dir):
    prusa = core.PrusaConfig(str(prusa_dir))
    url, key = prusa.printer_url_guess()
    assert url == "http://192.168.0.40" and key is None


def test_full_sync(prusa_dir, moonraker):
    prusa = core.PrusaConfig(str(prusa_dir))
    tools = core.read_printer(core.Moonraker(moonraker), log=lambda m: None)
    assert [t["tool"] for t in tools] == [0, 1, 2, 3, 4]
    plan = core.make_plan(prusa, tools, log=lambda m: None)
    names = [n for _p, _i, n, _info, _b in plan.filaments]
    assert names == ["AFC T0 - ABS Green", "AFC T1 - ASA Black", "AFC T2 - ABS Green",
                     "AFC T3 - ABS Blue"]
    assert any("T4 is not used" in w for w in plan.warnings)  # printer has 4 extruders

    core.apply_plan(prusa, plan, log=lambda m: None)

    app = core.IniFile(str(prusa_dir / "PrusaSlicer.ini"))
    assert app.get("filament", section="presets") == "AFC T0 - ABS Green"
    assert app.get("filament_1", section="presets") == "AFC T1 - ASA Black"
    assert app.get("filament_3", section="presets") == "AFC T3 - ABS Blue"
    assert core.verify_checksum(str(prusa_dir / "PrusaSlicer.ini"))
    assert open(str(prusa_dir / "PrusaSlicer.ini"), "rb").read().count(b"\r\n") > 5

    asa = core.IniFile(str(prusa_dir / "filament" / "AFC T1 - ASA Black.ini")).as_dict()
    assert asa["filament_type"] == "ASA"            # copied from the ABS preset, then changed
    assert asa["filament_colour"] == "#111111"      # Spoolman beats lane_data
    assert asa["temperature"] == "255" and asa["bed_temperature"] == "105"
    assert asa["filament_density"] == "1.07" and asa["filament_cost"] == "30.00"
    assert asa["filament_vendor"] == "Polymaker"
    assert asa["max_fan_speed"] == "100"            # untouched settings kept
    assert asa["inherits"] == "Generic ABS @Template"
    assert core.MARKER in asa["filament_notes"]

    t0 = core.IniFile(str(prusa_dir / "filament" / "AFC T0 - ABS Green.ini")).as_dict()
    assert t0["temperature"] == "250"               # lane had no temp: keep the preset's

    printer = core.IniFile(str(prusa_dir / "printer" / "Voron 4T.ini"))
    assert printer.get("extruder_colour") == "#26A269;#111111;#2EC27E;#1A5FB4"
    backups = os.listdir(str(prusa_dir / "afc_sync_backup"))
    assert len(backups) == 1


def test_resync_replaces_old_presets(prusa_dir, moonraker):
    prusa = core.PrusaConfig(str(prusa_dir))
    tools = core.read_printer(core.Moonraker(moonraker), log=lambda m: None)
    core.apply_plan(prusa, core.make_plan(prusa, tools, log=lambda m: None), log=lambda m: None)
    LANE_DATA["T3"]["color"] = "#E01B24"
    try:
        prusa = core.PrusaConfig(str(prusa_dir))
        plan = core.make_plan(prusa, tools[:3] + [dict(tools[3], color="#E01B24")],
                              log=lambda m: None)
        assert any(p.endswith("AFC T3 - ABS Blue.ini") for p in plan.stale)
        core.apply_plan(prusa, plan, log=lambda m: None)
        files = os.listdir(str(prusa_dir / "filament"))
        assert "AFC T3 - ABS Red.ini" in files and "AFC T3 - ABS Blue.ini" not in files
        # Generated presets are never used as the base for new ones
        assert all(b in ("Generic  ABS", "Generic PC") for *_x, b in plan.filaments)
    finally:
        LANE_DATA["T3"]["color"] = "#1A5FB4"


def test_bundle_export(prusa_dir, moonraker, tmp_path):
    prusa = core.PrusaConfig(str(prusa_dir))
    tools = core.read_printer(core.Moonraker(moonraker), log=lambda m: None)
    plan = core.make_plan(prusa, tools, name_format="AFC {T}", log=lambda m: None)
    out = tmp_path / "bundle.ini"
    core.export_bundle(plan, str(out))
    text = out.read_text()
    assert "[filament:AFC T0]" in text and "[presets]" in text
    assert "filament_2 = AFC T2" in text


def test_color_names():
    assert core.color_name("#26A269") == "Green"
    assert core.color_name("1a5fb4") == "Blue"
    assert core.color_name(None) == ""


def test_never_writes_over_your_own_preset(prusa_dir, moonraker):
    prusa = core.PrusaConfig(str(prusa_dir))
    own = prusa_dir / "filament" / "abs green.ini"      # Windows: the same file as "ABS Green.ini"
    own.write_text("filament_type = ABS\nmax_fan_speed = 7\n", encoding="utf-8")
    (prusa_dir / "filament" / "Old one.ini").write_bytes(b"filament_vendor = Caf\xe9\n")   # not UTF-8
    tools = core.read_printer(core.Moonraker(moonraker), log=lambda m: None)
    fmt = "{material} {color_name}"
    plan = core.make_plan(prusa, tools, name_format=fmt, log=lambda m: None)
    names = [n for _p, _i, n, _info, _b in plan.filaments]
    assert "ABS Green (AFC)" in names
    assert len({n.lower() for n in names}) == len(names) and "abs green" not in [n.lower() for n in names]
    core.apply_plan(prusa, plan, log=lambda m: None)
    assert "max_fan_speed = 7" in own.read_text(encoding="utf-8")
    # The next sync replaces its own presets and still keeps yours
    again = core.make_plan(prusa, tools, name_format=fmt, log=lambda m: None)
    assert [n for _p, _i, n, _info, _b in again.filaments] == names and not again.stale
