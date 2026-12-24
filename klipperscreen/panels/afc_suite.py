# AFC Spool Suite - KlipperScreen panel
#
# Shows every AFC lane as a tile (spool color, material, filament left,
# Spoolman spool, backup lane, state) and lets you load, eject, pick spools,
# set backup lanes, material and color from the touchscreen.
#
# Works with any KlipperScreen theme. The afc-neon theme that ships with
# AFC Spool Suite styles it with glowing neon accents.
#
# Copyright (C) 2026 AFC Spool Suite contributors
# This file may be distributed under the terms of the GNU GPLv3 license.

import html
import logging
import math

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from ks_includes.screen_panel import ScreenPanel  # noqa: E402

REFRESH_MS = 1000

DEFAULT_MATERIALS = ["PLA", "PETG", "ABS", "ASA", "TPU", "PC", "PA", "PLA-CF"]
DEFAULT_COLORS = [
    ("Black", "000000"), ("White", "FFFFFF"), ("Grey", "808080"), ("Red", "E01B24"),
    ("Orange", "FF7800"), ("Yellow", "F6D32D"), ("Green", "2EC27E"), ("Blue", "1A5FB4"),
    ("Purple", "9141AC"), ("Pink", "FF5FA2"), ("Brown", "865E3C"), ("Clear", "E8F4F8"),
]

# Used when the active theme does not style the panel (anything but afc-neon).
FALLBACK_CSS = b"""
.afcs-tile { border-radius: 0.6em; border: 2px solid alpha(currentColor, 0.25);
             padding: 0.3em; margin: 0.25em; }
.afcs-tile-tool { border-color: #00e5ff; }
.afcs-tile-empty { opacity: 0.55; }
.afcs-tile-finishing { border-color: #ffb300; }
.afcs-badge { border-radius: 0.4em; padding: 0 0.4em; font-size: 0.8em; }
.afcs-badge-tool { background-color: #006d7a; }
.afcs-badge-ready { background-color: #1f5f2a; }
.afcs-badge-empty { background-color: #444444; }
.afcs-badge-warn { background-color: #8a5a00; }
.afcs-badge-error { background-color: #8a1a1a; }
.afcs-dim { opacity: 0.7; }
.afcs-status { padding: 0.2em 0.5em; }
.afcs-info-key { opacity: 0.7; }
.afcs-swatch { border-radius: 0.5em; border: 2px solid alpha(currentColor, 0.4); }
"""


def esc(text):
    """Escape text for Pango markup."""
    return html.escape(str(text), quote=False)


def parse_hex(value, default=(0.5, 0.5, 0.5)):
    text = str(value or "").strip().lstrip("#")
    if len(text) not in (6, 8):
        return default
    try:
        return tuple(int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return default


def lane_maps(lane):
    raw = lane.get("map")
    if raw is None:
        return []
    if isinstance(raw, str):
        items = raw.split(",")
    else:
        items = raw
    return [str(m).strip() for m in items if str(m).strip() and str(m).strip().upper() != "NONE"]


class SpoolArt(Gtk.DrawingArea):
    """A spool seen from the side: color ring, remaining-filament arc, glow."""

    def __init__(self, size):
        super().__init__()
        self.size = size
        self.color = (0.5, 0.5, 0.5)
        self.fraction = 0.0
        self.empty = True
        self.active = False
        self.set_size_request(size, size)
        self.connect("draw", self.on_draw)

    def update(self, color, fraction, empty, active):
        changed = (color, fraction, empty, active) != (self.color, self.fraction,
                                                      self.empty, self.active)
        self.color, self.fraction, self.empty, self.active = color, fraction, empty, active
        if changed:
            self.queue_draw()

    def on_draw(self, widget, cr):
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()
        size = min(w, h)
        cx, cy = w / 2.0, h / 2.0
        outer = size * 0.46
        hole = size * 0.16
        r, g, b = self.color
        if self.empty:
            cr.set_source_rgba(0.5, 0.5, 0.5, 0.6)
            cr.set_line_width(max(2.0, size * 0.03))
            cr.set_dash([size * 0.06, size * 0.05])
            cr.arc(cx, cy, outer * 0.9, 0, 2 * math.pi)
            cr.stroke()
            return False
        if self.active:
            for i in range(4, 0, -1):  # soft glow
                cr.set_source_rgba(r, g, b, 0.08 * (5 - i))
                cr.arc(cx, cy, outer + i * size * 0.012, 0, 2 * math.pi)
                cr.fill()
        # flange
        cr.set_source_rgba(0.12, 0.12, 0.16, 1.0)
        cr.arc(cx, cy, outer, 0, 2 * math.pi)
        cr.fill()
        # filament, sized by what is left
        fill = hole + (outer * 0.92 - hole) * max(0.12, min(1.0, self.fraction))
        cr.set_source_rgb(r, g, b)
        cr.arc(cx, cy, fill, 0, 2 * math.pi)
        cr.fill()
        # faint outline so black / very dark filament stays visible
        cr.set_source_rgba(1, 1, 1, 0.28)
        cr.set_line_width(max(1.0, size * 0.012))
        cr.arc(cx, cy, fill, 0, 2 * math.pi)
        cr.stroke()
        # winding lines
        cr.set_source_rgba(0, 0, 0, 0.18)
        cr.set_line_width(1.0)
        ring = hole + size * 0.04
        while ring < fill:
            cr.arc(cx, cy, ring, 0, 2 * math.pi)
            cr.stroke()
            ring += size * 0.035
        # hub hole
        cr.set_source_rgba(0.05, 0.05, 0.07, 1.0)
        cr.arc(cx, cy, hole, 0, 2 * math.pi)
        cr.fill()
        # remaining-filament arc around the flange
        cr.set_line_width(max(2.0, size * 0.035))
        cr.set_source_rgba(1, 1, 1, 0.15)
        cr.arc(cx, cy, outer, 0, 2 * math.pi)
        cr.stroke()
        cr.set_source_rgb(min(1, r + 0.25), min(1, g + 0.25), min(1, b + 0.25))
        cr.arc(cx, cy, outer, -math.pi / 2, -math.pi / 2 + 2 * math.pi * self.fraction)
        cr.stroke()
        return False


class LaneTile:
    def __init__(self, panel, name, art_size):
        self.name = name
        self.button = Gtk.Button(hexpand=True, vexpand=True, relief=Gtk.ReliefStyle.NONE)
        self.button.get_style_context().add_class("afcs-tile")
        self.button.connect("clicked", panel.open_lane, name)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
        self.title = Gtk.Label(use_markup=True, ellipsize=Pango.EllipsizeMode.END)
        self.art = SpoolArt(art_size)
        self.material = Gtk.Label(ellipsize=Pango.EllipsizeMode.END)
        self.weight = Gtk.Label(ellipsize=Pango.EllipsizeMode.END)
        self.weight.get_style_context().add_class("afcs-dim")
        self.badge = Gtk.Label(halign=Gtk.Align.CENTER)
        self.badge.get_style_context().add_class("afcs-badge")
        self.backup = Gtk.Label(ellipsize=Pango.EllipsizeMode.END)
        self.backup.get_style_context().add_class("afcs-dim")
        for widget in (self.title, self.art, self.material, self.weight, self.badge, self.backup):
            box.add(widget)
        self.button.add(box)
        self._classes = set()

    def set_classes(self, widget_classes):
        ctx = self.button.get_style_context()
        for cls in self._classes - widget_classes:
            ctx.remove_class(cls)
        for cls in widget_classes - self._classes:
            ctx.add_class(cls)
        self._classes = set(widget_classes)


class Panel(ScreenPanel):
    def __init__(self, screen, title):
        title = title or _("AFC Spools")
        super().__init__(screen, title)
        self.lane_objects = {}
        self.lanes = {}
        self.suite = {}
        self.afc = {}
        self.tiles = {}
        self.timer = None
        self.history = []
        self.current_lane = None
        self.spools = []
        self._install_fallback_css()

        self.materials, self.colors = self._menu_options()

        self.stack = Gtk.Stack(hexpand=True, vexpand=True)
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.stack.set_transition_duration(150)
        self.content.add(self.stack)

        self.stack.add_named(self._build_lanes_page(), "lanes")
        self.detail_page = self._build_detail_page()
        self.stack.add_named(self.detail_page, "detail")
        self.choice_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        choice_scroll = self._gtk.ScrolledWindow()
        choice_scroll.add(self.choice_box)
        self.stack.add_named(choice_scroll, "choice")

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------
    def _install_fallback_css(self):
        provider = Gtk.CssProvider()
        try:
            provider.load_from_data(FALLBACK_CSS)
            Gtk.StyleContext.add_provider_for_screen(
                Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_FALLBACK)
        except Exception as e:
            logging.warning(f"afc_suite panel: could not load CSS: {e}")

    def _menu_options(self):
        """Materials / colors from [afc_suite] in printer.cfg, else defaults."""
        materials, colors = list(DEFAULT_MATERIALS), list(DEFAULT_COLORS)
        try:
            section = self._printer.get_config_section("afc_suite") or {}
        except Exception:
            section = {}
        if section.get("menu_materials"):
            materials = [m.strip().upper() for m in section["menu_materials"].split(",")
                         if m.strip()]
        if section.get("menu_colors"):
            parsed = []
            for item in section["menu_colors"].split(","):
                if ":" in item:
                    label, hexval = item.split(":", 1)
                    hexval = hexval.strip().lstrip("#").upper()
                    if len(hexval) == 6:
                        parsed.append((label.strip(), hexval))
            colors = parsed or colors
        return materials, colors

    def _art_size(self):
        return int(self._gtk.font_size * (4.2 if self._screen.vertical_mode else 3.6))

    def _columns(self, count):
        if self._screen.vertical_mode:
            return 2 if count > 1 else 1
        width = self._gtk.content_width
        per_tile = self._gtk.font_size * 8
        return max(1, min(count, int(width // per_tile), 4 if count <= 8 else 6))

    def _build_lanes_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.status = Gtk.Label(halign=Gtk.Align.START, ellipsize=Pango.EllipsizeMode.END)
        self.status.get_style_context().add_class("afcs-status")
        page.add(self.status)

        self.grid = Gtk.Grid(row_homogeneous=True, column_homogeneous=True,
                             hexpand=True, vexpand=True)
        scroll = self._gtk.ScrolledWindow()
        scroll.add(self.grid)
        page.pack_start(scroll, True, True, 0)

        actions = Gtk.Box(spacing=4, homogeneous=True)
        self.tailout_btn = self._gtk.Button("refresh", _("Finish spools: ?"), "color1",
                                            position=Gtk.PositionType.LEFT, lines=1)
        self.tailout_btn.connect("clicked", self.toggle_tailout)
        unload = self._gtk.Button("arrow-up", _("Unload tool"), "color2",
                                  position=Gtk.PositionType.LEFT, lines=1)
        unload.connect("clicked", self.confirm_gcode, "TOOL_UNLOAD",
                       _("Unload the filament from the toolhead?"))
        menu = self._gtk.Button("settings", _("Spool menu"), "color3",
                                position=Gtk.PositionType.LEFT, lines=1)
        menu.connect("clicked", self.send_gcode, "AFC_SUITE_MENU")
        for btn in (self.tailout_btn, unload, menu):
            btn.set_vexpand(False)
            actions.add(btn)
        page.add(actions)
        return page

    def _build_detail_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL if not self._screen.vertical_mode
                       else Gtk.Orientation.VERTICAL, spacing=8)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.CENTER)
        self.detail_title = Gtk.Label(use_markup=True)
        self.detail_art = SpoolArt(int(self._art_size() * 1.6))
        left.add(self.detail_title)
        left.add(self.detail_art)
        self.detail_info = Gtk.Grid(column_spacing=12, row_spacing=2)
        left.add(self.detail_info)
        page.add(left)

        self.detail_buttons = Gtk.Grid(row_homogeneous=True, column_homogeneous=True,
                                       hexpand=True, vexpand=True)
        page.pack_start(self.detail_buttons, True, True, 0)
        return page

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def activate(self):
        self.refresh()
        if self.timer is None:
            self.timer = GLib.timeout_add(REFRESH_MS, self.refresh)

    def deactivate(self):
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

    def back(self):
        if self.history:
            self.stack.set_visible_child_name(self.history.pop())
            return True
        return False

    def show_page(self, name):
        current = self.stack.get_visible_child_name()
        if current != name:
            self.history.append(current)
        self.stack.set_visible_child_name(name)
        self.stack.show_all()

    def go_home(self, *args):
        self.history = []
        self.stack.set_visible_child_name("lanes")

    # ------------------------------------------------------------------
    # Data
    # ------------------------------------------------------------------
    def refresh(self):
        objects = {"AFC": None, "afc_suite": None}
        for obj in self.lane_objects.values():
            objects[obj] = None
        self._screen._ws.send_method("printer.objects.query", {"objects": objects},
                                     self._on_query)
        return True

    def _on_query(self, response, method, params, *args):
        status = (response or {}).get("result", {}).get("status", {})
        if not status:
            return False
        self.afc = status.get("AFC") or {}
        self.suite = status.get("afc_suite") or {}
        names = list(self.afc.get("lanes") or [])
        if not names:
            self.status.set_text(_("AFC not found. Is the AFC-Klipper-Add-On installed?"))
            return False
        if set(names) != set(self.lane_objects):
            self._resolve_lane_objects(names)
            self.refresh()
            return False
        self.lanes = {name: status.get(obj) or {} for name, obj in self.lane_objects.items()}
        self._update_lanes_page()
        if self.stack.get_visible_child_name() == "detail" and self.current_lane:
            self._update_detail()
        return False

    def _resolve_lane_objects(self, names):
        mapping = {}
        suite_lanes = (self.suite or {}).get("lanes") or {}
        sections = []
        try:
            sections = self._printer.get_config_section_list("AFC_")
        except Exception:
            pass
        for name in names:
            obj = (suite_lanes.get(name) or {}).get("object")
            if not obj:
                for section in sections:
                    if section.split()[-1] == name and section.split()[0] in (
                            "AFC_stepper", "AFC_lane", "AFC_HTLF", "AFC_ACE"):
                        obj = section
                        break
            mapping[name] = obj or f"AFC_stepper {name}"
        self.lane_objects = mapping
        self._rebuild_grid(names)

    def _rebuild_grid(self, names):
        for child in self.grid.get_children():
            self.grid.remove(child)
        self.tiles = {}
        cols = self._columns(len(names))
        size = self._art_size()
        for i, name in enumerate(names):
            tile = LaneTile(self, name, size)
            self.tiles[name] = tile
            self.grid.attach(tile.button, i % cols, i // cols, 1, 1)
        self.grid.show_all()

    def _lane_state(self, name, lane):
        tailing = name in (self.suite.get("tailing") or {})
        if tailing:
            return "finishing", _("FINISHING"), "afcs-badge-warn"
        if lane.get("tool_loaded"):
            return "tool", _("IN TOOL"), "afcs-badge-tool"
        status = str(lane.get("status") or "")
        if status.lower() in ("error",):
            return "error", _("ERROR"), "afcs-badge-error"
        if lane.get("load") and lane.get("prep"):
            low = (self.suite.get("lanes") or {}).get(name, {}).get("low")
            if low:
                return "low", _("LOW"), "afcs-badge-warn"
            return "ready", _("READY"), "afcs-badge-ready"
        if lane.get("prep"):
            return "ready", _("PREP"), "afcs-badge-warn"
        return "empty", _("EMPTY"), "afcs-badge-empty"

    @staticmethod
    def _fraction(lane):
        weight = float(lane.get("weight") or 0)
        full = float(lane.get("initial_weight") or 0) or 1000.0
        return max(0.0, min(1.0, weight / full)) if weight > 0 else 0.0

    def _backup_text(self, name):
        info = (self.suite.get("lanes") or {}).get(name)
        lane = self.lanes.get(name, {})
        manual = lane.get("runout_lane")
        if info is None:
            return (_("Backup: %s") % manual) if manual else ""
        effective = info.get("backup_effective")
        if manual:
            return _("Backup: %s") % manual
        if effective:
            return _("Backup: %s (auto)") % effective
        return _("No backup")

    def _update_lanes_page(self):
        msg = self.afc.get("message") or {}
        text = msg.get("message") if isinstance(msg, dict) else str(msg or "")
        parts = []
        if self.suite.get("tailing"):
            for lane, info in self.suite["tailing"].items():
                parts.append(_("Finishing %s: %.0f mm") % (lane, info.get("mm", 0)))
        current = self.afc.get("current_load")
        if current:
            parts.append(_("In toolhead: %s") % current)
        if text:
            parts.append(text)
        if self.suite and not self.suite.get("active", True):
            parts.append(_("Suite off: %s") % self.suite.get("guard", "?"))
        self.status.set_text("  |  ".join(parts) if parts else _("Tap a lane"))

        tail_on = bool(self.suite.get("tailout"))
        self.tailout_btn.set_label(_("Finish spools: on") if tail_on else
                                   _("Finish spools: off"))
        self.tailout_btn.set_sensitive(bool(self.suite))

        for name, tile in self.tiles.items():
            lane = self.lanes.get(name, {})
            state, badge, badge_cls = self._lane_state(name, lane)
            maps = "/".join(lane_maps(lane))
            tile.title.set_markup(f"<b>{esc(name)}</b>"
                                  + (f"  {esc(maps)}" if maps else ""))
            loaded = state != "empty"
            tile.material.set_text(lane.get("material") or "-" if loaded else "")
            weight = float(lane.get("weight") or 0)
            spool = lane.get("spool_id")
            bits = []
            if loaded and weight > 0:
                bits.append(f"{weight:.0f} g")
            if spool:
                bits.append(f"#{spool}")
            tile.weight.set_text("  ".join(bits))
            tile.badge.set_text(badge)
            ctx = tile.badge.get_style_context()
            for cls in ("afcs-badge-tool", "afcs-badge-ready", "afcs-badge-empty",
                        "afcs-badge-warn", "afcs-badge-error"):
                ctx.remove_class(cls)
            ctx.add_class(badge_cls)
            tile.backup.set_text(self._backup_text(name) if loaded else "")
            tile.art.update(parse_hex(lane.get("color")), self._fraction(lane),
                            not loaded, state in ("tool", "finishing"))
            classes = {"afcs-tile"}
            if state == "tool":
                classes.add("afcs-tile-tool")
            elif state == "finishing":
                classes.add("afcs-tile-finishing")
            elif state == "empty":
                classes.add("afcs-tile-empty")
            tile.set_classes(classes)

    # ------------------------------------------------------------------
    # Lane detail page
    # ------------------------------------------------------------------
    def open_lane(self, widget, name):
        self.current_lane = name
        self._update_detail(rebuild=True)
        self.show_page("detail")

    def _info_row(self, row, key, value):
        k = Gtk.Label(label=key, halign=Gtk.Align.END)
        k.get_style_context().add_class("afcs-info-key")
        v = Gtk.Label(label=value, halign=Gtk.Align.START, ellipsize=Pango.EllipsizeMode.END)
        self.detail_info.attach(k, 0, row, 1, 1)
        self.detail_info.attach(v, 1, row, 1, 1)

    def _update_detail(self, rebuild=False):
        name = self.current_lane
        lane = self.lanes.get(name, {})
        state, badge, _cls = self._lane_state(name, lane)
        loaded = state != "empty"
        maps = "/".join(lane_maps(lane)) or "-"
        self.detail_title.set_markup(
            f"<big><b>{esc(name)}</b></big>  {esc(maps)}")
        self.detail_art.update(parse_hex(lane.get("color")), self._fraction(lane), not loaded,
                               state in ("tool", "finishing"))
        for child in self.detail_info.get_children():
            self.detail_info.remove(child)
        weight = float(lane.get("weight") or 0)
        rows = [
            (_("State"), badge),
            (_("Material"), lane.get("material") or "-"),
            (_("Color"), lane.get("color") or "-"),
            (_("Left"), f"{weight:.0f} g" if weight > 0 else _("unknown")),
            (_("Spool"), (f"#{lane.get('spool_id')}" + (
                f" {lane.get('spool_vendor') or ''} {lane.get('filament_name') or ''}".rstrip()))
                if lane.get("spool_id") else _("not linked")),
            (_("Backup"), self._backup_text(name).replace(_("Backup: "), "") or "-"),
        ]
        for i, (k, v) in enumerate(rows):
            self._info_row(i, k, v)
        self.detail_info.show_all()
        if rebuild:
            self._build_detail_buttons(lane, state)

    def _build_detail_buttons(self, lane, state):
        for child in self.detail_buttons.get_children():
            self.detail_buttons.remove(child)
        name = self.current_lane
        loaded = state != "empty"
        buttons = []
        if loaded and state != "tool":
            buttons.append(("load", _("Load to tool"), "color1",
                            self.confirm_gcode, f"CHANGE_TOOL LANE={name}",
                            _("Load %s into the toolhead?") % name))
        if state == "tool":
            buttons.append(("arrow-up", _("Unload tool"), "color2",
                            self.confirm_gcode, "TOOL_UNLOAD",
                            _("Unload the filament from the toolhead?")))
        if loaded and state != "tool":
            buttons.append(("arrow-left", _("Eject"), "color2",
                            self.confirm_gcode, f"LANE_UNLOAD LANE={name}",
                            _("Eject the filament from %s?") % name))
        buttons.append(("spoolman", _("Pick spool"), "color3", self.show_spools, None, None))
        buttons.append(("spool", _("Backup lane"), "color3", self.show_backups, None, None))
        buttons.append(("filament", _("Material"), "color4", self.show_materials, None, None))
        buttons.append(("light", _("Color"), "color4", self.show_colors, None, None))
        if lane.get("spool_id"):
            buttons.append(("cancel", _("Unlink spool"), "color2",
                            self.send_gcode, f"SET_SPOOL_ID LANE={name} SPOOL_ID=", None))
        cols = 2 if self._screen.vertical_mode else 3
        for i, (icon, label, style, handler, arg, confirm) in enumerate(buttons):
            btn = self._gtk.Button(icon, label, style, lines=1)
            if handler in (self.confirm_gcode,):
                btn.connect("clicked", handler, arg, confirm)
            elif arg is not None:
                btn.connect("clicked", handler, arg)
            else:
                btn.connect("clicked", handler)
            self.detail_buttons.attach(btn, i % cols, i // cols, 1, 1)
        self.detail_buttons.show_all()

    # ------------------------------------------------------------------
    # Choice pages (spools, backup lanes, materials, colors)
    # ------------------------------------------------------------------
    def _choice_page(self, title, items, columns=1):
        for child in self.choice_box.get_children():
            self.choice_box.remove(child)
        header = Gtk.Label(use_markup=True, halign=Gtk.Align.START)
        header.set_markup(f"<b>{esc(title)}</b>")
        self.choice_box.add(header)
        grid = Gtk.Grid(row_homogeneous=False, column_homogeneous=True,
                        column_spacing=4, row_spacing=4)
        for i, widget in enumerate(items):
            grid.attach(widget, i % columns, i // columns, 1, 1)
        self.choice_box.add(grid)
        self.show_page("choice")

    def _choice_button(self, label, gcode, swatch=None, style=None):
        btn = Gtk.Button(hexpand=True)
        box = Gtk.Box(spacing=8)
        if swatch is not None:
            art = Gtk.DrawingArea()
            size = int(self._gtk.font_size * 1.6)
            art.set_size_request(size, size)
            rgb = parse_hex(swatch)

            def draw(widget, cr, rgb=rgb):
                w = widget.get_allocated_width()
                h = widget.get_allocated_height()
                cr.set_source_rgb(*rgb)
                cr.arc(w / 2, h / 2, min(w, h) / 2 - 1, 0, 2 * math.pi)
                cr.fill_preserve()
                cr.set_source_rgba(1, 1, 1, 0.35)
                cr.set_line_width(1.5)
                cr.stroke()
                return False
            art.connect("draw", draw)
            box.add(art)
        lbl = Gtk.Label(label=label, halign=Gtk.Align.START, ellipsize=Pango.EllipsizeMode.END,
                        hexpand=True)
        box.add(lbl)
        btn.add(box)
        btn.set_size_request(-1, int(self._gtk.font_size * 2.6))
        if style:
            btn.get_style_context().add_class(style)
        btn.connect("clicked", self._choice_clicked, gcode)
        return btn

    def _choice_clicked(self, widget, gcode):
        self.send_gcode(widget, gcode)
        self.history = ["lanes"]
        self.stack.set_visible_child_name("detail")
        GLib.timeout_add(600, self._delayed_detail_refresh)

    def _delayed_detail_refresh(self):
        self.refresh()
        GLib.timeout_add(500, self._rebuild_detail_once)
        return False

    def _rebuild_detail_once(self):
        if self.current_lane:
            self._update_detail(rebuild=True)
        return False

    def show_spools(self, widget):
        name = self.current_lane
        api = getattr(self._screen, "spoolman_api", None)
        if api is None or not self._printer.spoolman:
            self._screen.show_popup_message(_("Spoolman is not configured in Moonraker"))
            return
        self._choice_page(_("Loading spools..."), [])
        api.load_all_spools(allow_archived=False, callback=lambda spools: self._spools_loaded(
            name, spools))

    def _spools_loaded(self, name, spools):
        if self.current_lane != name or self.stack.get_visible_child_name() != "choice":
            return False  # went back while they were loading
        if spools is None:
            self._choice_page(_("Could not load spools from Spoolman"), [])
            return False
        taken = {str(lane.get("spool_id")) for lane_name, lane in self.lanes.items()
                 if lane_name != name and lane.get("spool_id")}
        spools = [s for s in spools if str(s.get("id")) not in taken]
        spools.sort(key=lambda s: s.get("last_used") or s.get("registered") or "", reverse=True)
        items = []
        for spool in spools:
            fil = spool.get("filament") or {}
            vendor = (fil.get("vendor") or {}).get("name", "")
            label = f"#{spool.get('id')}  {vendor} {fil.get('material', '')} {fil.get('name', '')}"
            remaining = spool.get("remaining_weight")
            if remaining is not None:
                label += f"  ·  {remaining:.0f} g"
            items.append(self._choice_button(" ".join(label.split()),
                                             f"SET_SPOOL_ID LANE={name} SPOOL_ID={spool.get('id')}",
                                             swatch=fil.get("color_hex") or "808080"))
        title = _("Spool for %s") % name if items else _("No unassigned spools in Spoolman")
        self._choice_page(title, items, columns=1 if self._screen.vertical_mode else 2)
        self.choice_box.show_all()
        return False

    def show_backups(self, widget):
        name = self.current_lane
        use_suite = bool(self.suite)

        def command(target):
            if use_suite:
                return f"AFC_SUITE_SET_BACKUP LANE={name} BACKUP={target}"
            return f"SET_RUNOUT LANE={name} RUNOUT={target}"

        items = []
        for other, lane in self.lanes.items():
            if other == name:
                continue
            empty = not (lane.get("prep") and lane.get("load"))
            label = f"{other}  {lane.get('material') or ''}" + (_("  (empty)") if empty else "")
            items.append(self._choice_button(
                label, command(other), swatch=None if empty else (lane.get("color") or "808080")))
        if use_suite:
            items.append(self._choice_button(_("Automatic (same material and color)"),
                                             command("AUTO"), style="color3"))
        items.append(self._choice_button(_("No backup"), command("NONE"), style="color2"))
        self._choice_page(_("When %s runs out, continue with:") % name, items,
                          columns=1 if self._screen.vertical_mode else 2)
        self.choice_box.show_all()

    def show_materials(self, widget):
        name = self.current_lane
        items = [self._choice_button(m, f"SET_MATERIAL LANE={name} MATERIAL={m}")
                 for m in self.materials]
        self._choice_page(_("Material for %s") % name, items,
                          columns=3 if not self._screen.vertical_mode else 2)
        self.choice_box.show_all()

    def show_colors(self, widget):
        name = self.current_lane
        items = [self._choice_button(label, f"SET_COLOR LANE={name} COLOR={hexval}",
                                     swatch=hexval)
                 for label, hexval in self.colors]
        self._choice_page(_("Color for %s") % name, items,
                          columns=3 if not self._screen.vertical_mode else 2)
        self.choice_box.show_all()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def send_gcode(self, widget, script):
        self._screen._send_action(widget, "printer.gcode.script", {"script": script})

    def confirm_gcode(self, widget, script, question):
        if not question:
            self.send_gcode(widget, script)
            return
        label = Gtk.Label(label=question, wrap=True, vexpand=True,
                          justify=Gtk.Justification.CENTER)
        buttons = [
            {"name": _("Go"), "response": Gtk.ResponseType.OK, "style": "dialog-primary"},
            {"name": _("Cancel"), "response": Gtk.ResponseType.CANCEL,
             "style": "dialog-secondary"},
        ]
        self._gtk.Dialog(_("Confirm"), buttons, label, self._confirm_response, script)

    def _confirm_response(self, dialog, response_id, script):
        self._gtk.remove_dialog(dialog)
        if response_id == Gtk.ResponseType.OK:
            self.send_gcode(None, script)
            self.go_home()

    def toggle_tailout(self, widget):
        enable = 0 if self.suite.get("tailout") else 1
        self.send_gcode(widget, f"AFC_SUITE_TAILOUT ENABLE={enable}")
