"""Window for the AFC Spool Suite PrusaSlicer sync (tkinter, standard library)."""
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import afc_prusaslicer_sync as core

BG = "#07080d"
SURFACE = "#0f1220"
SURFACE2 = "#171b30"
ACCENT = "#00f0ff"
ACCENT2 = "#ff2bd6"
TEXT = "#e6f7ff"
DIM = "#7f8aa3"
WARN = "#ffb300"


class App:
    def __init__(self, root):
        self.root = root
        self.settings = core.load_settings()
        self.tools = []
        self.plan = None
        self.prusa = None
        self.swatches = []
        self.events = queue.Queue()

        root.title(core.APP_NAME)
        root.configure(bg=BG)
        root.minsize(860, 560)
        self._style()
        self._build()
        self._load_prusa(initial=True)
        self.root.after(100, self._pump)
        self.root.after(500, self._watch_prusaslicer)

    # ------------------------------------------------------------------ UI
    def _style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", background=BG, foreground=TEXT, fieldbackground=SURFACE,
                        bordercolor=SURFACE2, lightcolor=SURFACE2, darkcolor=BG)
        style.configure("TLabel", background=BG, foreground=TEXT)
        style.configure("Dim.TLabel", foreground=DIM)
        style.configure("Warn.TLabel", foreground=WARN)
        style.configure("Title.TLabel", foreground=ACCENT, font=("Segoe UI", 14, "bold"))
        style.configure("TLabelframe", background=BG, bordercolor=SURFACE2)
        style.configure("TLabelframe.Label", background=BG, foreground=ACCENT)
        style.configure("TCheckbutton", background=BG, foreground=TEXT)
        style.map("TCheckbutton", background=[("active", BG)])
        style.configure("TEntry", fieldbackground=SURFACE, foreground=TEXT, insertcolor=ACCENT)
        style.configure("TCombobox", fieldbackground=SURFACE, foreground=TEXT,
                        background=SURFACE2, arrowcolor=ACCENT)
        style.configure("TButton", background=SURFACE2, foreground=TEXT, padding=(10, 5))
        style.map("TButton", background=[("active", SURFACE), ("disabled", BG)],
                  foreground=[("disabled", DIM)])
        style.configure("Accent.TButton", foreground=BG, background=ACCENT,
                        font=("Segoe UI", 10, "bold"))
        style.map("Accent.TButton", background=[("active", "#7ff7ff"), ("disabled", SURFACE2)])
        style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE,
                        foreground=TEXT, rowheight=26)
        style.configure("Treeview.Heading", background=SURFACE2, foreground=ACCENT)
        style.map("Treeview", background=[("selected", "#123a44")])

    def _build(self):
        pad = {"padx": 8, "pady": 4}
        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)
        ttk.Label(top, text="AFC → PrusaSlicer", style="Title.TLabel").pack(side="left")
        ttk.Label(top, text="v" + core.VERSION, style="Dim.TLabel").pack(side="left", padx=8)
        self.running_lbl = ttk.Label(top, text="", style="Warn.TLabel")
        self.running_lbl.pack(side="right")

        conn = ttk.LabelFrame(self.root, text="Printer")
        conn.pack(fill="x", **pad)
        ttk.Label(conn, text="Moonraker address").grid(row=0, column=0, sticky="w", **pad)
        self.url = tk.StringVar(value=self.settings.get("printer_url", ""))
        ttk.Entry(conn, textvariable=self.url, width=40).grid(row=0, column=1, sticky="we", **pad)
        ttk.Button(conn, text="Use PrusaSlicer's printer", command=self._guess_url).grid(
            row=0, column=2, **pad)
        ttk.Label(conn, text="API key (optional)").grid(row=1, column=0, sticky="w", **pad)
        self.key = tk.StringVar(value=self.settings.get("api_key", ""))
        ttk.Entry(conn, textvariable=self.key, width=40, show="•").grid(
            row=1, column=1, sticky="we", **pad)
        self.use_spoolman = tk.BooleanVar(value=self.settings.get("use_spoolman", True))
        ttk.Checkbutton(conn, text="Use Spoolman details (temps, density, cost)",
                        variable=self.use_spoolman).grid(row=1, column=2, sticky="w", **pad)
        conn.columnconfigure(1, weight=1)

        ps = ttk.LabelFrame(self.root, text="PrusaSlicer")
        ps.pack(fill="x", **pad)
        ttk.Label(ps, text="Settings folder").grid(row=0, column=0, sticky="w", **pad)
        self.config_dir = tk.StringVar(
            value=self.settings.get("config_dir") or core.default_config_dir())
        ttk.Entry(ps, textvariable=self.config_dir).grid(row=0, column=1, sticky="we", **pad)
        ttk.Button(ps, text="Browse…", command=self._browse).grid(row=0, column=2, **pad)
        ttk.Label(ps, text="Printer preset").grid(row=1, column=0, sticky="w", **pad)
        self.preset = tk.StringVar(value=self.settings.get("printer_preset", ""))
        self.preset_box = ttk.Combobox(ps, textvariable=self.preset, state="readonly")
        self.preset_box.grid(row=1, column=1, sticky="we", **pad)
        ttk.Label(ps, text="Preset names").grid(row=2, column=0, sticky="w", **pad)
        self.name_format = tk.StringVar(
            value=self.settings.get("name_format", core.DEFAULT_NAME_FORMAT))
        ttk.Entry(ps, textvariable=self.name_format).grid(row=2, column=1, sticky="we", **pad)
        ttk.Label(ps, text="{T} {material} {color_name} {vendor} {name} {lane} {spool}",
                  style="Dim.TLabel").grid(row=2, column=2, sticky="w", **pad)
        opts = ttk.Frame(ps)
        opts.grid(row=3, column=0, columnspan=3, sticky="w")
        self.set_colours = tk.BooleanVar(value=self.settings.get("set_colours", True))
        ttk.Checkbutton(opts, text="Set extruder colors in the printer preset",
                        variable=self.set_colours).pack(side="left", **pad)
        self.launch = tk.BooleanVar(value=self.settings.get("launch", True))
        ttk.Checkbutton(opts, text="Start PrusaSlicer after syncing",
                        variable=self.launch).pack(side="left", **pad)
        ps.columnconfigure(1, weight=1)

        table = ttk.Frame(self.root)
        table.pack(fill="both", expand=True, **pad)
        cols = ("lane", "material", "filament", "spool", "left", "base")
        self.tree = ttk.Treeview(table, columns=cols, height=6)
        headings = {"#0": "Tool", "lane": "Lane", "material": "Material", "filament": "Filament",
                    "spool": "Spool", "left": "Left", "base": "Copied from (double-click)"}
        widths = {"#0": 90, "lane": 70, "material": 80, "filament": 220, "spool": 60,
                  "left": 70, "base": 230}
        for col, text in headings.items():
            self.tree.heading(col, text=text)
            self.tree.column(col, width=widths[col], stretch=col in ("filament", "base"))
        self.tree.pack(fill="both", expand=True, side="left")
        self.tree.bind("<Double-1>", self._edit_base)

        buttons = ttk.Frame(self.root)
        buttons.pack(fill="x", **pad)
        self.read_btn = ttk.Button(buttons, text="Read lanes", command=self.read_lanes)
        self.read_btn.pack(side="left", padx=4)
        self.sync_btn = ttk.Button(buttons, text="Sync to PrusaSlicer", style="Accent.TButton",
                                   command=self.sync, state="disabled")
        self.sync_btn.pack(side="left", padx=4)
        self.bundle_btn = ttk.Button(buttons, text="Export bundle…", command=self.bundle,
                                     state="disabled")
        self.bundle_btn.pack(side="left", padx=4)
        ttk.Button(buttons, text="Open backups", command=self._open_backups).pack(
            side="right", padx=4)

        self.log_box = tk.Text(self.root, height=8, bg=SURFACE, fg=TEXT, insertbackground=ACCENT,
                               relief="flat", font=("Consolas", 9))
        self.log_box.pack(fill="both", padx=8, pady=(0, 8))

    # ------------------------------------------------------------- helpers
    def log(self, msg):
        self.events.put(("log", msg))

    def _pump(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "log":
                    self.log_box.insert("end", payload + "\n")
                    self.log_box.see("end")
                elif kind == "call":
                    payload()
        except queue.Empty:
            pass
        self.root.after(100, self._pump)

    def _thread(self, fn):
        def run():
            try:
                fn()
            except Exception as e:
                self.log("Error: %s" % e)
                self.events.put(("call", lambda: self._busy(False)))
        self._busy(True)
        threading.Thread(target=run, daemon=True).start()

    def _busy(self, busy):
        state = "disabled" if busy else "normal"
        self.read_btn.configure(state=state)
        ready = "normal" if (not busy and self.plan is not None) else "disabled"
        self.sync_btn.configure(state=ready)
        self.bundle_btn.configure(state=ready)

    def _save(self):
        self.settings.update({
            "printer_url": self.url.get().strip(), "api_key": self.key.get().strip(),
            "config_dir": self.config_dir.get().strip(), "printer_preset": self.preset.get(),
            "name_format": self.name_format.get().strip(), "set_colours": self.set_colours.get(),
            "launch": self.launch.get(), "use_spoolman": self.use_spoolman.get(),
        })
        core.save_settings(self.settings)

    def _load_prusa(self, initial=False):
        try:
            self.prusa = core.PrusaConfig(self.config_dir.get().strip())
        except Exception as e:
            self.prusa = None
            if not initial:
                self.log("PrusaSlicer settings not found: %s" % e)
            return
        printers = list(self.prusa.user_presets("printer"))
        selected = self.prusa.selected("printer")
        if selected and selected not in printers:
            printers.insert(0, selected)
        self.preset_box.configure(values=printers)
        if not self.preset.get() or self.preset.get() not in printers:
            self.preset.set(selected or (printers[0] if printers else ""))
        if not self.url.get():
            self._guess_url(quiet=True)
        ver = self.prusa.version
        self.log("PrusaSlicer %s settings: %s" % (ver or "?", self.prusa.dir))
        if ver and not ver.startswith("2."):
            self.log("Note: built and tested against PrusaSlicer 2.x; this is %s." % ver)

    def _guess_url(self, quiet=False):
        if self.prusa is None:
            return
        url, key = self.prusa.printer_url_guess()
        if url:
            self.url.set(url)
            if key and not self.key.get():
                self.key.set(key)
            self.log("Printer address from PrusaSlicer: %s" % url)
        elif not quiet:
            self.log("No Moonraker printer found in PrusaSlicer's physical printers.")

    def _browse(self):
        folder = filedialog.askdirectory(initialdir=self.config_dir.get())
        if folder:
            self.config_dir.set(folder)
            self._load_prusa()

    def _open_backups(self):
        folder = os.path.join(self.config_dir.get(), "afc_sync_backup")
        os.makedirs(folder, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(folder)  # noqa: S606 - opens Explorer
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])

    def _watch_prusaslicer(self):
        def check():
            running = core.prusaslicer_running()
            text = "PrusaSlicer is open: close it to sync" if running else ""
            self.events.put(("call", lambda: self.running_lbl.configure(text=text)))
        threading.Thread(target=check, daemon=True).start()
        self.root.after(3000, self._watch_prusaslicer)

    # ------------------------------------------------------------- actions
    def read_lanes(self):
        self._save()
        self._load_prusa()
        if self.prusa is None:
            messagebox.showerror(core.APP_NAME, "PrusaSlicer's settings folder was not found.")
            return
        client = core.Moonraker(self.url.get(), self.key.get().strip() or None)
        spoolman = self.use_spoolman.get()

        def work():
            tools = core.read_printer(client, use_spoolman=spoolman, log=self.log)
            self.tools = tools
            self._replan()
            self.events.put(("call", lambda: self._busy(False)))
        self._thread(work)

    def _replan(self):
        plan = core.make_plan(self.prusa, self.tools, self.preset.get() or None,
                              self.name_format.get().strip() or None,
                              self.settings.get("base_presets"), self.set_colours.get(),
                              log=self.log)
        self.plan = plan
        self.events.put(("call", self._show_plan))

    def _fresh_plan(self):
        """Plan again right before writing: the choices in the window, and PrusaSlicer's own
        files, may have changed since the lanes were read."""
        self._save()
        self._load_prusa()
        if self.prusa is None:
            messagebox.showerror(core.APP_NAME, "PrusaSlicer's settings folder was not found.")
            return False
        try:
            self._replan()
        except Exception as e:
            self.log("Error: %s" % e)
            return False
        return True

    def _swatch(self, hexval):
        img = tk.PhotoImage(width=16, height=16)
        img.put(hexval or "#808080", to=(0, 0, 16, 16))
        img.put(DIM, to=(0, 0, 16, 1))
        self.swatches.append(img)
        return img

    def _show_plan(self):
        self.tree.delete(*self.tree.get_children())
        self.swatches = []
        for _path, _ini, _name, info, base in self.plan.filaments:
            fil = " ".join(x for x in (info["vendor"], info["name"]) if x) or info["color_name"]
            self.tree.insert("", "end", iid="T%d" % info["tool"], text="  T%d" % info["tool"],
                             image=self._swatch(info["color"]),
                             values=(info["lane"], info["material"], fil,
                                     ("#%s" % info["spool_id"]) if info["spool_id"] else "",
                                     ("%.0f g" % info["remaining"]) if info["remaining"] else "",
                                     base))
        self.log(self.plan.summary())

    def _edit_base(self, event):
        item = self.tree.identify_row(event.y)
        if not item or self.prusa is None or self.plan is None:
            return
        info = next(i for _p, _ini, _n, i, _b in self.plan.filaments if "T%d" % i["tool"] == item)
        presets = [n for n in self.prusa.user_presets("filament")
                   if core.MARKER not in core.IniFile(
                       self.prusa.user_presets("filament")[n]).get("filament_notes", "")]
        win = tk.Toplevel(self.root, bg=BG)
        win.title("Base preset for %s" % info["material"])
        ttk.Label(win, text="Copy settings for %s filament from:" % info["material"]).pack(
            padx=10, pady=8)
        var = tk.StringVar(value=self.tree.set(item, "base"))
        box = ttk.Combobox(win, textvariable=var, values=presets, state="readonly", width=40)
        box.pack(padx=10, pady=4)

        def ok():
            base_map = self.settings.setdefault("base_presets", {})
            base_map[info["material"]] = var.get()
            self._save()
            win.destroy()
            self._replan()
        ttk.Button(win, text="Use for all %s" % info["material"], style="Accent.TButton",
                   command=ok).pack(pady=8)

    def sync(self):
        if self.plan is None:
            return
        if core.prusaslicer_running():
            messagebox.showwarning(
                core.APP_NAME, "Close PrusaSlicer first.\n\nIt rewrites its settings when it "
                "closes, which would undo the sync. Or use 'Export bundle…' and import it "
                "with File > Import > Import Config Bundle.")
            return
        if not self._fresh_plan():
            return
        launch = self.launch.get()

        def work():
            core.apply_plan(self.prusa, self.plan, log=self.log)
            self.log("Done.")
            if launch:
                exe = core.find_prusaslicer_exe(self.settings.get("prusaslicer_exe"))
                if exe:
                    core.launch_prusaslicer(exe)
                    self.log("Started PrusaSlicer.")
                else:
                    self.log("Could not find PrusaSlicer; start it yourself.")
            self.events.put(("call", lambda: self._busy(False)))
        self._thread(work)

    def bundle(self):
        if self.plan is None or not self._fresh_plan():
            return
        path = filedialog.asksaveasfilename(defaultextension=".ini",
                                            initialfile="AFC lanes bundle.ini",
                                            filetypes=[("PrusaSlicer config bundle", "*.ini")])
        if path:
            core.export_bundle(self.plan, path)
            self.log("Bundle saved: %s (File > Import > Import Config Bundle)" % path)


def run_gui():
    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0
