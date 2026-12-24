"""Runs install.sh against a throw-away fake printer home directory."""
import os
import shutil
import subprocess

import pytest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

PRINTER_CFG = """[include mainsail.cfg]
[mcu]
serial: /dev/null

[include AFC/*.cfg]

#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
"""
MOONRAKER_CONF = "[server]\nhost: 0.0.0.0\n\n[spoolman]\nserver: http://192.168.1.2:7912\n"
KS_CONF = ("#~# --- Do not edit below this line. This section is auto generated --- #~#\n"
           "#~#\n#~# [main]\n#~# screen_blanking = 300\n")
AFC_CFG = "[AFC]\nVarFile: ../printer_data/config/AFC/AFC.var\nled_fault: 1,0,0,0\n\n[AFC_prep]\nenable: True\n"
ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        '<path style="fill:#e2e2e2" d="M0 0h24v24H0z"/></svg>')


def sh(*cmd, cwd=None, env=None):
    return subprocess.run(list(cmd), cwd=cwd, env=env, capture_output=True, text=True)


@pytest.fixture
def home(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git not available")
    h = tmp_path / "home"
    cfg = h / "printer_data" / "config"
    (cfg / "AFC").mkdir(parents=True)
    (cfg / "printer.cfg").write_text(PRINTER_CFG)
    (cfg / "moonraker.conf").write_text(MOONRAKER_CONF)
    (cfg / "KlipperScreen.conf").write_text(KS_CONF)
    (cfg / "AFC" / "AFC.cfg").write_text(AFC_CFG)
    (h / "klipper" / "klippy" / "extras").mkdir(parents=True)
    (h / "klipper" / "klippy" / "extras" / "AFC.py").write_text("")
    sh("git", "init", "-q", str(h / "klipper"))
    ks = h / "KlipperScreen"
    (ks / "panels").mkdir(parents=True)
    images = ks / "styles" / "material-darker" / "images"
    images.mkdir(parents=True)
    for name in ("complete", "spoolman", "extrude"):
        (images / ("%s.svg" % name)).write_text(ICON)
    sh("git", "init", "-q", str(ks))
    (h / "fluidd").mkdir()
    repo = h / "AFC-Spool-Suite"
    shutil.copytree(REPO, str(repo), ignore=shutil.ignore_patterns(
        ".git", "build", "__pycache__", ".pytest_cache", ".ruff_cache"))
    sh("git", "init", "-q", "-b", "main", str(repo))
    sh("git", "-C", str(repo), "remote", "add", "origin",
       "https://github.com/example/AFC-Spool-Suite.git")
    sh("git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
       "--allow-empty", "-m", "test")
    return h


def install(home, *args):
    env = dict(os.environ, HOME=str(home), AFCS_ALLOW_ROOT="1",
               MOONRAKER_URL="http://127.0.0.1:9")
    result = sh("bash", "install.sh", *args, cwd=str(home / "AFC-Spool-Suite"), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def snapshot(home):
    cfg = home / "printer_data" / "config"
    return {p: (cfg / p).read_text() for p in
            ("printer.cfg", "moonraker.conf", "KlipperScreen.conf", "AFC/AFC.cfg")}


def test_install_rerun_uninstall(home):
    original = snapshot(home)
    out = install(home, "--defaults", "--no-restart")
    assert "installed" in out
    cfg = home / "printer_data" / "config"
    assert os.path.islink(home / "klipper" / "klippy" / "extras" / "afc_suite.py")
    assert os.path.islink(home / "KlipperScreen" / "panels" / "afc_suite.py")
    theme = home / "KlipperScreen" / "styles" / "afc-neon"
    assert (theme / "images" / "spoolman.svg").read_text().count("#00f0ff") >= 1
    assert "@define-color neon_accent #00f0ff;" in (theme / "style.css").read_text()

    printer = (cfg / "printer.cfg").read_text()
    assert "[include AFC/*.cfg]\n[include afc_suite/*.cfg]\n" in printer
    assert printer.index("[include afc_suite/*.cfg]") < printer.index("#*# <---")
    ks = (cfg / "KlipperScreen.conf").read_text()
    assert ks.index("[include afc_suite/ks_*.conf]") < ks.index("#~# ---")
    moon = (cfg / "moonraker.conf").read_text()
    assert "[update_manager fluidd]" in moon and "[update_manager afc-spool-suite]" in moon
    assert "primary_branch: main" in moon
    assert "managed_services: klipper\n" in moon
    assert "KlipperScreen" not in moon.split("[update_manager afc-spool-suite]")[1]
    assert "led_use_filament_color: True" in (cfg / "AFC" / "AFC.cfg").read_text()
    suite_cfg = (cfg / "afc_suite" / "afc_suite.cfg").read_text()
    assert "print_start_check_action: prompt" in suite_cfg
    assert (cfg / "afc_suite" / "ks_menu.conf").exists()
    assert "klippy/extras/afc_suite.py" in (home / "klipper" / ".git" / "info" / "exclude").read_text()

    after_first = snapshot(home)
    install(home, "--defaults", "--no-restart")
    assert snapshot(home) == after_first  # re-running changes nothing

    install(home, "--uninstall", "--yes", "--no-restart")
    final = snapshot(home)
    assert final["printer.cfg"] == original["printer.cfg"]
    assert "afc_suite" not in final["KlipperScreen.conf"]
    assert "afc-spool-suite" not in final["moonraker.conf"]
    assert not os.path.lexists(home / "klipper" / "klippy" / "extras" / "afc_suite.py")
    assert not os.path.lexists(theme)
    assert (cfg / "afc_suite").exists()  # settings kept unless asked


def test_settings_file_drives_options(home):
    install(home, "--defaults", "--no-restart")
    settings = home / "printer_data" / "config" / "afc_suite" / "suite.conf"
    text = settings.read_text().replace("OPT_TAILOUT=True", "OPT_TAILOUT=False") \
        .replace("OPT_PRINT_CHECK=prompt", "OPT_PRINT_CHECK=off") \
        .replace("NEON_PRESET=cyan_magenta", "NEON_PRESET=matrix")
    custom = home / "my.conf"
    custom.write_text(text.replace('NEON_ACCENT="#00f0ff"', 'NEON_ACCENT="#39ff88"'))
    install(home, "--config", str(custom), "--no-restart")
    suite_cfg = (home / "printer_data" / "config" / "afc_suite" / "afc_suite.cfg").read_text()
    assert "tailout: False" in suite_cfg and "print_start_check: False" in suite_cfg
    css = (home / "KlipperScreen" / "styles" / "afc-neon" / "style.css").read_text()
    assert "@define-color neon_accent #39ff88;" in css


def test_color_scheme_menu(home):
    """The questions, answered through a pipe: 7 parts and 5 Klipper settings come first."""
    conf = home / "printer_data" / "config" / "afc_suite" / "suite.conf"

    def menu(*answers):
        env = dict(os.environ, HOME=str(home), AFCS_ALLOW_ROOT="1",
                   MOONRAKER_URL="http://127.0.0.1:9")
        text = "\n" * 12 + "".join(a + "\n" for a in answers)
        result = subprocess.run(["bash", "install.sh", "--no-restart"], env=env, input=text,
                                cwd=str(home / "AFC-Spool-Suite"), capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
        return conf.read_text()

    saved = menu("3", "")  # matrix
    assert "NEON_PRESET=matrix" in saved and 'FLUIDD_COLOR="#39ff88"' in saved
    saved = menu("5", "#112233", "", "#010203", "")  # custom
    assert 'NEON_ACCENT="#112233"' in saved and 'FLUIDD_COLOR="#112233"' in saved
    saved = menu("", "", "", "", "")  # keep everything
    assert 'NEON_ACCENT="#112233"' in saved and 'NEON_BG="#010203"' in saved
    conf.write_text(saved.replace('FLUIDD_COLOR="#112233"', 'FLUIDD_COLOR="#abcdef"'))
    assert 'FLUIDD_COLOR="#abcdef"' in menu("1", "")
