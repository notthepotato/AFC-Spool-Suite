"""Runs the PrusaSlicer sync window's logic with stand-in tkinter objects."""
import os
import sys
import time
import types

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "windows"))
sys.path.insert(0, HERE)


class Var:
    def __init__(self, value=None, **kw):
        self.value = kw.get("value", value)

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class W:
    def __init__(self, *a, **kw):
        self.kw = kw
        self.rows = {}
        self.order = []

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: None

    def configure(self, *a, **kw):
        if not a:
            self.kw.update(kw)

    # Treeview
    def insert(self, parent, index, iid=None, text="", image=None, values=()):
        self.rows[iid] = {"text": text, "values": values}
        self.order.append(iid)

    def delete(self, *items):
        for i in items:
            self.rows.pop(i, None)
            self.order.remove(i)

    def get_children(self):
        return list(self.order)

    def set(self, item, column):
        cols = ("lane", "material", "filament", "spool", "left", "base")
        return self.rows[item]["values"][cols.index(column)]


class Root(W):
    def after(self, ms, fn):
        self.pending = fn


def install_fake_tk(monkeypatch):
    tk = types.ModuleType("tkinter")
    for name in ("Tk", "Toplevel", "Text"):
        setattr(tk, name, Root if name == "Tk" else W)
    tk.StringVar = tk.BooleanVar = Var
    tk.TclError = Exception

    class PhotoImage(W):
        pass
    tk.PhotoImage = PhotoImage
    ttk = types.ModuleType("tkinter.ttk")
    for name in ("Style", "Frame", "Label", "LabelFrame", "Entry", "Button", "Checkbutton",
                 "Combobox", "Treeview"):
        setattr(ttk, name, W)
    fd = types.ModuleType("tkinter.filedialog")
    fd.askdirectory = lambda **k: ""
    fd.asksaveasfilename = lambda **k: ""
    mb = types.ModuleType("tkinter.messagebox")
    mb.shown = []
    mb.showerror = mb.showwarning = lambda *a: mb.shown.append(a)
    tk.ttk, tk.filedialog, tk.messagebox = ttk, fd, mb
    for name, mod in (("tkinter", tk), ("tkinter.ttk", ttk), ("tkinter.filedialog", fd),
                      ("tkinter.messagebox", mb)):
        monkeypatch.setitem(sys.modules, name, mod)
    return mb


def pump(app, timeout=5.0):
    """Process queued UI events until the worker thread is done."""
    end = time.time() + timeout
    while time.time() < end:
        app._pump()
        if app.read_btn.kw.get("state") == "normal":
            return
        time.sleep(0.02)
    raise AssertionError("worker did not finish")


@pytest.fixture
def gui(monkeypatch, tmp_path, prusa_dir, moonraker):
    mb = install_fake_tk(monkeypatch)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    import afc_prusaslicer_sync as core
    monkeypatch.setattr(core, "settings_path", lambda: str(tmp_path / "settings.json"))
    monkeypatch.setattr(core, "prusaslicer_running", lambda: False)
    monkeypatch.setattr(core, "find_prusaslicer_exe", lambda *a: None)
    monkeypatch.setattr(core, "default_config_dir", lambda: str(prusa_dir))
    if "afc_prusaslicer_gui" in sys.modules:
        del sys.modules["afc_prusaslicer_gui"]
    import afc_prusaslicer_gui
    app = afc_prusaslicer_gui.App(Root())
    app.url.set(moonraker)
    return app, core, mb, prusa_dir


def test_read_and_sync(gui):
    app, core, mb, prusa_dir = gui
    assert app.preset.get() == "Voron 4T"
    app.read_lanes()
    pump(app)
    assert app.plan is not None
    assert app.tree.get_children() == ["T0", "T1", "T2", "T3"]
    assert app.tree.set("T1", "spool") == "#7"
    assert app.sync_btn.kw["state"] == "normal"
    app.sync()
    pump(app)
    app._pump()
    files = os.listdir(str(prusa_dir / "filament"))
    assert "AFC T1 - ASA Black.ini" in files
    assert core.verify_checksum(str(prusa_dir / "PrusaSlicer.ini"))
    assert not mb.shown


def test_sync_refused_while_prusaslicer_runs(gui, monkeypatch):
    app, core, mb, prusa_dir = gui
    app.read_lanes()
    pump(app)
    monkeypatch.setattr(core, "prusaslicer_running", lambda: True)
    app.sync()
    assert mb.shown and "Close PrusaSlicer" in mb.shown[0][1]
    assert not any(f.startswith("AFC") for f in os.listdir(str(prusa_dir / "filament")))


def test_changes_after_reading_the_lanes_count(gui):
    app, core, mb, prusa_dir = gui
    app.read_lanes()
    pump(app)
    # Meanwhile: another name format here, and a setting saved in PrusaSlicer
    app.name_format.set("Lane {T}")
    printer = prusa_dir / "printer" / "Voron 4T.ini"
    printer.write_text(printer.read_text() + "z_offset = 0.123\n")
    app.sync()
    pump(app)
    app._pump()
    assert "Lane T1.ini" in os.listdir(str(prusa_dir / "filament"))
    assert "z_offset = 0.123" in printer.read_text()


def test_empty_name_format(gui):
    app, core, mb, prusa_dir = gui
    app.name_format.set("")
    app.read_lanes()
    pump(app)
    assert app.plan.filaments[1][2] == "AFC T1 - ASA Black"
