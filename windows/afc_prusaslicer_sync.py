#!/usr/bin/env python3
"""AFC Spool Suite - PrusaSlicer sync.

Reads the filament loaded in each AFC lane (Moonraker lane_data, enriched with
Spoolman when a spool is linked) and puts it into PrusaSlicer:

  * one filament preset per tool (T0, T1, ...), copied from a preset you
    already have for that material, with the lane's color, temperatures,
    density, diameter, vendor and cost,
  * those presets selected for the matching extruders of your printer preset,
  * the printer preset's extruder colors set to the lane colors.

PrusaSlicer only reads its presets when it starts, and rewrites PrusaSlicer.ini
when it closes, so sync while PrusaSlicer is closed (the tool can start it
for you afterwards). Every file it changes is backed up first.

Run without arguments for the window, or:
  afc_prusaslicer_sync.py --sync [--launch] [--printer-url URL] [--preset NAME]
  afc_prusaslicer_sync.py --bundle out.ini      (config bundle, File > Import)
  afc_prusaslicer_sync.py --show                (print what would change)

Standard library only (Python 3.8+), so it also runs from source on any OS.
Copyright (C) 2026 AFC Spool Suite contributors - GNU GPLv3
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

VERSION = "0.1.0"
APP_NAME = "AFC Spool Suite - PrusaSlicer sync"
MARKER = "afc_spool_suite"
DEFAULT_NAME_FORMAT = "AFC {T} - {material} {color_name}"
CHECKSUM_PREFIX = "# MD5 checksum "

# When there is no preset of a material, start from the closest one.
MATERIAL_FALLBACKS = {
    "ASA": ["ABS", "PETG"], "ABS": ["ASA", "PETG"], "PC": ["PC-ABS", "ABS", "PETG"],
    "PLA+": ["PLA"], "PLA-CF": ["PLA"], "PETG-CF": ["PETG"], "PCTG": ["PETG"],
    "PA": ["PA-CF", "PC", "ABS"], "PA-CF": ["PA", "PC", "ABS"], "TPU": ["FLEX"],
    "HIPS": ["ABS"], "PVB": ["PLA"],
}

COLOR_NAMES = [
    ("Black", "000000"), ("White", "FFFFFF"), ("Grey", "808080"), ("Silver", "C0C0C0"),
    ("Red", "E01B24"), ("Dark Red", "8B0000"), ("Orange", "FF7800"), ("Yellow", "F6D32D"),
    ("Gold", "D4AF37"), ("Lime", "A6E22E"), ("Green", "2EC27E"), ("Dark Green", "1E5631"),
    ("Teal", "008080"), ("Cyan", "00BCD4"), ("Light Blue", "87CEEB"), ("Blue", "1A5FB4"),
    ("Navy", "1F2A5A"), ("Purple", "9141AC"), ("Magenta", "D62AD0"), ("Pink", "FF5FA2"),
    ("Brown", "865E3C"), ("Beige", "E8D8B0"), ("Natural", "F0EAD6"),
]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def norm_hex(value):
    text = str(value or "").strip().lstrip("#")
    if len(text) >= 6 and re.match(r"^[0-9a-fA-F]{6}", text):
        return "#" + text[:6].upper()
    return None


def color_name(hexval):
    value = norm_hex(hexval)
    if value is None:
        return ""
    rgb = [int(value[i:i + 2], 16) for i in (1, 3, 5)]
    best, best_d = "", None
    for name, ref in COLOR_NAMES:
        r = [int(ref[i:i + 2], 16) for i in (0, 2, 4)]
        d = sum((a - b) ** 2 for a, b in zip(rgb, r))
        if best_d is None or d < best_d:
            best, best_d = name, d
    return best


def safe_filename(name):
    return re.sub(r'[<>:"/\\|?*]', "_", name).strip()


def default_config_dir():
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA", os.path.expanduser("~\\AppData\\Roaming"))
        return os.path.join(base, "PrusaSlicer")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/PrusaSlicer")
    return os.path.expanduser("~/.config/PrusaSlicer")


def settings_path():
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
    else:
        base = os.path.expanduser("~/.config")
    return os.path.join(base, "AFC-Spool-Suite", "prusaslicer_sync.json")


def load_settings():
    try:
        with open(settings_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(data):
    path = settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=2)


# ---------------------------------------------------------------------------
# PrusaSlicer files
# ---------------------------------------------------------------------------
class IniFile:
    """Order-preserving PrusaSlicer .ini (preset or PrusaSlicer.ini).

    Keys before the first [section] live in section None."""

    def __init__(self, path=None):
        self.path = path
        self.header = []          # leading comment lines
        self.sections = [(None, [])]
        self.had_checksum = False
        if path is not None:
            self.read(path)

    def read(self, path):
        with open(path, "r", encoding="utf-8", newline=None) as f:
            lines = f.read().split("\n")
        if lines and lines[-1] == "":
            lines.pop()  # artifact of the final newline
        self.header, self.sections = [], [(None, [])]
        current = self.sections[0][1]
        for raw in lines:
            line = raw.rstrip("\r")
            stripped = line.strip()
            if stripped.startswith(CHECKSUM_PREFIX.strip()):
                self.had_checksum = True
                continue
            if stripped.startswith("[") and stripped.endswith("]"):
                current = []
                self.sections.append((stripped[1:-1], current))
                continue
            if not stripped:
                current.append(("", None))
                continue
            if stripped.startswith("#") and len(self.sections) == 1 and not current:
                self.header.append(line)
                continue
            if stripped.startswith("#"):
                current.append((line, None))
                continue
            if " = " in line:
                key, value = line.split(" = ", 1)
            elif "=" in line:
                key, value = line.split("=", 1)
                value = value.lstrip()
            else:
                current.append((line, None))
                continue
            current.append((key.strip(), value))

    def section(self, name, create=False):
        for sec, items in self.sections:
            if sec == name:
                return items
        if create:
            items = []
            self.sections.append((name, items))
            return items
        return None

    def get(self, key, default=None, section=None):
        items = self.section(section) or []
        for k, v in items:
            if v is not None and k == key:
                return v
        return default

    def set(self, key, value, section=None):
        items = self.section(section, create=True)
        for i, (k, v) in enumerate(items):
            if v is not None and k == key:
                items[i] = (k, value)
                return
        items.append((key, value))

    def remove(self, key, section=None):
        items = self.section(section) or []
        items[:] = [(k, v) for k, v in items if not (v is not None and k == key)]

    def keys(self, section=None):
        return [k for k, v in (self.section(section) or []) if v is not None]

    def as_dict(self, section=None):
        return {k: v for k, v in (self.section(section) or []) if v is not None}

    def render(self):
        out = list(self.header)
        for name, items in self.sections:
            if name is not None:
                if out and out[-1] != "":
                    out.append("")
                out.append("[%s]" % name)
            for k, v in items:
                out.append(k if v is None else "%s = %s" % (k, v))
        return "\n".join(out) + "\n"

    def write(self, path=None, checksum=None):
        """Write with Windows line endings. When `checksum` (default: whatever
        the file had) is on, append PrusaSlicer's MD5 line, computed over the
        text with '\\n' line endings exactly like PrusaSlicer does."""
        path = path or self.path
        text = self.render()
        if checksum is None:
            checksum = self.had_checksum
        if checksum:
            text += CHECKSUM_PREFIX + hashlib.md5(text.encode("utf-8")).hexdigest().upper() + "\n"
        tmp = path + ".afc_tmp"
        with open(tmp, "w", encoding="utf-8", newline="\r\n") as f:
            f.write(text)
        os.replace(tmp, path)


def verify_checksum(path):
    """True if the PrusaSlicer.ini checksum matches (or there is none)."""
    with open(path, "rb") as f:
        raw = f.read()
    idx = raw.rfind(CHECKSUM_PREFIX.encode())
    if idx < 0:
        return True
    body = raw[:idx].replace(b"\r\n", b"\n")
    expected = raw[idx + len(CHECKSUM_PREFIX):].strip().decode()
    return hashlib.md5(body).hexdigest().upper() == expected.upper()


class PrusaConfig:
    def __init__(self, directory):
        self.dir = directory
        self.app_path = os.path.join(directory, "PrusaSlicer.ini")
        if not os.path.exists(self.app_path):
            raise FileNotFoundError("PrusaSlicer.ini not found in %s" % directory)
        self.app = IniFile(self.app_path)

    @property
    def version(self):
        return self.app.get("version", default="")

    def user_presets(self, kind):
        folder = os.path.join(self.dir, kind)
        if not os.path.isdir(folder):
            return {}
        out = {}
        for name in sorted(os.listdir(folder)):
            if name.lower().endswith(".ini"):
                out[name[:-4]] = os.path.join(folder, name)
        return out

    def selected(self, key):
        return self.app.get(key, section="presets", default="")

    def selected_physical_printer(self):
        value = self.selected("physical_printer")
        if not value:
            return None
        name = value.split(" * ")[0]
        path = os.path.join(self.dir, "physical_printer", name + ".ini")
        return IniFile(path) if os.path.exists(path) else None

    def printer_url_guess(self):
        phys = self.selected_physical_printer()
        candidates = [phys] if phys else []
        for path in self.user_presets("physical_printer").values():
            candidates.append(IniFile(path))
        for ini in candidates:
            if ini.get("host_type") in ("moonraker", "octoprint") and ini.get("print_host"):
                host = ini.get("print_host").strip().strip('"')
                if "://" not in host:
                    host = "http://" + host
                key = ini.get("printhost_apikey", "").strip().strip('"') or None
                return host.rstrip("/"), key
        return None, None


# ---------------------------------------------------------------------------
# Printer (Moonraker) side
# ---------------------------------------------------------------------------
class Moonraker:
    def __init__(self, url, api_key=None, timeout=6.0):
        url = url.strip().rstrip("/")
        if "://" not in url:
            url = "http://" + url
        self.url = url
        self.api_key = api_key
        self.timeout = timeout

    def _request(self, method, path, body=None, query=None):
        url = self.url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            payload = json.loads(resp.read().decode() or "null")
        return payload.get("result", payload) if isinstance(payload, dict) else payload

    def lane_data(self):
        try:
            result = self._request("GET", "/server/database/item",
                                   query={"namespace": "lane_data"})
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {}
            raise
        return (result or {}).get("value") or {}

    def afc_lanes(self):
        """Fallback when lane_data is empty: read AFC's lane objects."""
        result = self._request("GET", "/printer/objects/query", query={"AFC": ""})
        afc = (result or {}).get("status", {}).get("AFC", {})
        names = afc.get("lanes") or []
        if not names:
            return {}
        objs = self._request("GET", "/printer/objects/list").get("objects", [])
        lane_objs = [o for o in objs if o.split()[-1] in names and o.startswith("AFC_")]
        query = {o: "" for o in lane_objs}
        status = self._request("GET", "/printer/objects/query", query=query).get("status", {})
        out = {}
        for obj, lane in status.items():
            maps = lane.get("map") or []
            if isinstance(maps, str):
                maps = [m.strip() for m in maps.split(",")]
            for tool in maps:
                if re.match(r"^T\d+$", str(tool)):
                    out[tool] = {
                        "color": lane.get("color"), "material": lane.get("material"),
                        "vendor_name": lane.get("spool_vendor"),
                        "name": lane.get("filament_name"),
                        "nozzle_temp": lane.get("extruder_temp"),
                        "bed_temp": lane.get("bed_temp"), "spool_id": lane.get("spool_id"),
                        "weight": lane.get("weight"), "lane": tool[1:],
                        "lane_name": lane.get("name") or obj.split()[-1],
                        "loaded": bool(lane.get("load") and lane.get("prep")),
                    }
        return out

    def spool(self, spool_id):
        result = self._request("POST", "/server/spoolman/proxy", body={
            "request_method": "GET", "path": "/v1/spool/%s" % int(spool_id),
            "use_v2_response": True})
        if isinstance(result, dict) and "response" in result:
            if result.get("error"):
                return None
            return result["response"]
        return result


def tool_index(key, record):
    match = re.match(r"^T(\d+)$", str(key))
    if match:
        return int(match.group(1))
    lane = str((record or {}).get("lane", ""))
    return int(lane) if lane.isdigit() else None


def read_printer(client, use_spoolman=True, log=print):
    """List of per-tool dicts, sorted by tool number."""
    records = client.lane_data()
    source = "lane_data"
    if not records:
        records = client.afc_lanes()
        source = "AFC objects"
    tools = {}
    for key, rec in records.items():
        idx = tool_index(key, rec)
        if idx is None or not isinstance(rec, dict):
            continue
        tools[idx] = dict(rec, tool=idx)
    if not tools:
        raise RuntimeError("The printer reported no lanes. Is AFC running and are "
                           "lanes mapped to tools (T0, T1, ...)?")
    log("Read %d tools from %s (%s)." % (len(tools), client.url, source))
    for idx, rec in tools.items():
        rec["spool"] = None
        if use_spoolman and rec.get("spool_id"):
            try:
                rec["spool"] = client.spool(rec["spool_id"])
            except Exception as e:  # Spoolman is optional
                log("  T%d: Spoolman lookup for spool %s failed (%s)" % (idx, rec["spool_id"], e))
    return [tools[i] for i in sorted(tools)]


# ---------------------------------------------------------------------------
# Building presets
# ---------------------------------------------------------------------------
def describe(tool):
    """Values for one tool, merged from lane_data and Spoolman."""
    spool = tool.get("spool") or {}
    fil = spool.get("filament") or {}
    vendor = (fil.get("vendor") or {}).get("name") or tool.get("vendor_name") or ""
    material = (fil.get("material") or tool.get("material") or "").strip().upper()
    color = norm_hex(fil.get("color_hex")) or norm_hex(tool.get("color"))
    name = fil.get("name") or tool.get("name") or ""

    def num(*values):
        for v in values:
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if f > 0:
                return f
        return None

    price = num(spool.get("price"), fil.get("price"))
    net = num(fil.get("weight"))
    return {
        "tool": tool["tool"],
        "lane": tool.get("lane_name") or "",
        "material": material,
        "color": color,
        "color_name": color_name(color),
        "vendor": vendor,
        "name": name,
        "nozzle_temp": num(fil.get("settings_extruder_temp"), tool.get("nozzle_temp")),
        "bed_temp": num(fil.get("settings_bed_temp"), tool.get("bed_temp")),
        "density": num(fil.get("density")),
        "diameter": num(fil.get("diameter")),
        "cost_per_kg": (price / net * 1000.0) if (price and net) else None,
        "spool_weight": num(spool.get("spool_weight"), fil.get("spool_weight")),
        "spool_id": tool.get("spool_id"),
        "remaining": num(spool.get("remaining_weight"), tool.get("weight")),
    }


def preset_name(info, fmt):
    values = dict(info)
    values["T"] = "T%d" % info["tool"]
    values["tool"] = info["tool"]
    values["spool"] = ("#%s" % info["spool_id"]) if info.get("spool_id") else ""
    try:
        name = fmt.format(**values)
    except (KeyError, IndexError, ValueError):
        name = "AFC T{tool}".format(**values)
    name = re.sub(r"\s+", " ", name).strip(" -")
    return safe_filename(name) or "AFC T%d" % info["tool"]


def material_of(ini):
    return (ini.get("filament_type") or "").strip().strip('"').upper()


def pick_base(material, presets, base_map, generated_names):
    """Choose the user filament preset to copy for a material."""
    candidates = {n: p for n, p in presets.items() if n not in generated_names}
    if material in base_map and base_map[material] in candidates:
        return base_map[material]
    by_type = {}
    for name, path in candidates.items():
        try:
            ini = IniFile(path)
        except (OSError, ValueError):  # unreadable, or not UTF-8
            continue
        if ini.get("filament_notes", "").find(MARKER) >= 0:
            continue
        by_type.setdefault(material_of(ini), []).append(name)
    for mat in [material] + MATERIAL_FALLBACKS.get(material, []):
        if by_type.get(mat):
            return sorted(by_type[mat], key=len)[0]
    for names in by_type.values():
        if names:
            return names[0]
    return None


def build_filament(base_ini, info, name):
    ini = IniFile()
    ini.sections = [(None, list(base_ini.section(None) or []))]
    stamp = datetime.datetime.now().strftime("%Y-%m-%d at %H:%M:%S")
    ini.header = ["# generated by AFC Spool Suite %s on %s (%s)" % (VERSION, stamp, MARKER)]

    def setnum(key, value, digits=0):
        if value is not None:
            ini.set(key, ("%.*f" % (digits, value)) if digits else "%d" % round(value))

    if info["color"]:
        ini.set("filament_colour", info["color"])
    if info["material"]:
        ini.set("filament_type", info["material"])
    if info["vendor"]:
        ini.set("filament_vendor", info["vendor"])
    if info["nozzle_temp"]:
        setnum("temperature", info["nozzle_temp"])
        setnum("first_layer_temperature", info["nozzle_temp"])
    if info["bed_temp"]:
        setnum("bed_temperature", info["bed_temp"])
        setnum("first_layer_bed_temperature", info["bed_temp"])
    setnum("filament_density", info["density"], 2)
    setnum("filament_diameter", info["diameter"], 2)
    setnum("filament_cost", info["cost_per_kg"], 2)
    setnum("filament_spool_weight", info["spool_weight"])
    ini.set("compatible_printers", "")
    ini.set("compatible_printers_condition", '""')
    ini.set("filament_settings_id", '""')
    note = "%s: tool T%d, lane %s, spool %s, %s %s %s" % (
        MARKER, info["tool"], info["lane"] or "?", info["spool_id"] or "-",
        info["vendor"], info["material"], info["name"])
    ini.set("filament_notes", json.dumps(note, ensure_ascii=False))
    return ini


class Plan:
    def __init__(self):
        self.filaments = []       # (path, IniFile, preset name, info, base)
        self.selection = {}       # [presets] key -> preset name
        self.printer_preset = None
        self.printer_ini = None
        self.extruder_colours = None
        self.stale = []           # old generated presets to remove
        self.warnings = []

    def summary(self):
        lines = []
        for _path, _ini, name, info, base in self.filaments:
            lines.append("T%d -> %s   (from '%s'%s)" % (
                info["tool"], name, base,
                ", %s %s" % (info["material"], info["color"] or "") if info["material"] else ""))
        for key, value in sorted(self.selection.items()):
            lines.append("  select %s = %s" % (key, value))
        if self.extruder_colours:
            lines.append("  printer '%s' extruder_colour = %s" % (self.printer_preset,
                                                                  self.extruder_colours))
        for path in self.stale:
            lines.append("  remove old preset %s" % os.path.basename(path))
        lines.extend("WARNING: " + w for w in self.warnings)
        return "\n".join(lines)


def make_plan(prusa, tools, printer_preset=None, name_format=None,
              base_map=None, set_colours=True, log=print):
    plan = Plan()
    name_format = name_format or DEFAULT_NAME_FORMAT
    base_map = {k.upper(): v for k, v in (base_map or {}).items()}
    presets = prusa.user_presets("filament")
    generated = set()
    for name, path in presets.items():
        try:
            if MARKER in IniFile(path).get("filament_notes", ""):
                generated.add(name)
        except (OSError, ValueError):
            pass

    printer_preset = printer_preset or prusa.selected("printer")
    plan.printer_preset = printer_preset
    printer_path = prusa.user_presets("printer").get(printer_preset)
    extruders = None
    if printer_path:
        plan.printer_ini = IniFile(printer_path)
        nozzles = plan.printer_ini.get("nozzle_diameter", "")
        extruders = len([n for n in nozzles.split(",") if n.strip()]) or None
    else:
        plan.warnings.append("Printer preset '%s' is not a user preset, so its extruder "
                             "colors are left alone." % printer_preset)

    new_names = set()
    # Names of your own presets, which must never be written over. Windows ignores upper/lower case.
    own_names = {n.lower() for n in presets if n not in generated}
    for tool in tools:
        info = describe(tool)
        if extruders is not None and info["tool"] >= extruders:
            plan.warnings.append("T%d is not used: printer preset '%s' has %d extruders."
                                 % (info["tool"], printer_preset, extruders))
            continue
        if not info["material"]:
            plan.warnings.append("T%d (%s) has no material set, skipped." %
                                 (info["tool"], info["lane"] or "?"))
            continue
        base = pick_base(info["material"], presets, base_map, generated)
        if base is None:
            raise RuntimeError("No filament presets found in %s. Create at least one "
                               "filament preset in PrusaSlicer first." % prusa.dir)
        name = preset_name(info, name_format)
        if name.lower() in own_names:
            name += " (AFC)"
        if name.lower() in {n.lower() for n in new_names} | own_names:
            name = "%s (T%d)" % (name, info["tool"])
        new_names.add(name)
        ini = build_filament(IniFile(presets[base]), info, name)
        path = os.path.join(prusa.dir, "filament", name + ".ini")
        plan.filaments.append((path, ini, name, info, base))
        key = "filament" if info["tool"] == 0 else "filament_%d" % info["tool"]
        plan.selection[key] = name

    kept = {n.lower() for n in new_names}
    plan.stale = [presets[n] for n in generated if n.lower() not in kept]

    if set_colours and plan.printer_ini is not None and extruders:
        current = (plan.printer_ini.get("extruder_colour", "") or "").split(";")
        current += [""] * (extruders - len(current))
        for _p, _ini, _n, info, _b in plan.filaments:
            if info["color"]:
                current[info["tool"]] = info["color"]
        plan.extruder_colours = ";".join(c if c else '""' for c in current[:extruders])
    return plan


def backup(files, prusa_dir):
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = os.path.join(prusa_dir, "afc_sync_backup", stamp)
    os.makedirs(folder, exist_ok=True)
    for path in files:
        if os.path.exists(path):
            rel = os.path.relpath(path, prusa_dir)
            target = os.path.join(folder, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(path, target)
    return folder


def apply_plan(prusa, plan, log=print):
    touched = [prusa.app_path] + [p for p, *_ in plan.filaments] + plan.stale
    if plan.printer_ini is not None and plan.extruder_colours:
        touched.append(plan.printer_ini.path)
    folder = backup(touched, prusa.dir)
    log("Backup: %s" % folder)
    os.makedirs(os.path.join(prusa.dir, "filament"), exist_ok=True)
    for path, ini, name, _info, _base in plan.filaments:
        ini.write(path, checksum=False)
        log("Wrote filament preset '%s'" % name)
    for path in plan.stale:
        os.remove(path)
        log("Removed old preset '%s'" % os.path.basename(path)[:-4])
    if plan.printer_ini is not None and plan.extruder_colours:
        plan.printer_ini.set("extruder_colour", plan.extruder_colours)
        plan.printer_ini.write(checksum=False)
        log("Set extruder colors on printer preset '%s'" % plan.printer_preset)
    app = IniFile(prusa.app_path)
    for key, value in plan.selection.items():
        app.set(key, value, section="presets")
    if plan.printer_preset:
        app.set("printer", plan.printer_preset, section="presets")
    app.write()
    if app.had_checksum and not verify_checksum(prusa.app_path):
        shutil.copy2(os.path.join(folder, "PrusaSlicer.ini"), prusa.app_path)
        raise RuntimeError("PrusaSlicer.ini checksum check failed; the original was restored.")
    log("Selected the presets in PrusaSlicer.ini")
    return folder


def export_bundle(plan, path):
    """PrusaSlicer config bundle: File > Import > Import Config Bundle."""
    out = ["# AFC Spool Suite config bundle, generated %s" %
           datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), ""]
    for _p, ini, name, _info, _b in plan.filaments:
        out.append("[filament:%s]" % name)
        for k, v in ini.section(None):
            if v is not None:
                out.append("%s = %s" % (k, v))
        out.append("")
    out.append("[presets]")
    for key, value in sorted(plan.selection.items()):
        out.append("%s = %s" % (key, value))
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(out) + "\n")


# ---------------------------------------------------------------------------
# PrusaSlicer process handling
# ---------------------------------------------------------------------------
def prusaslicer_running():
    try:
        if sys.platform.startswith("win"):
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                                 text=True, timeout=10,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            return "prusa-slicer" in out.lower()
        out = subprocess.run(["ps", "-A", "-o", "comm="], capture_output=True, text=True,
                             timeout=10).stdout
        return any("prusa-slicer" in line.lower() or "prusaslicer" in line.lower()
                   for line in out.splitlines())
    except Exception:
        return False


def find_prusaslicer_exe(configured=None):
    if configured and os.path.exists(configured):
        return configured
    candidates = []
    for env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if base:
            candidates.append(os.path.join(base, "Prusa3D", "PrusaSlicer", "prusa-slicer.exe"))
    candidates += ["/Applications/PrusaSlicer.app", shutil.which("prusa-slicer") or ""]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None


def launch_prusaslicer(exe):
    if exe.endswith(".app"):
        subprocess.Popen(["open", exe])
    else:
        subprocess.Popen([exe], close_fds=True)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------
def run_cli(args):
    settings = load_settings()
    prusa = PrusaConfig(args.config_dir or settings.get("config_dir") or default_config_dir())
    url, key = args.printer_url or settings.get("printer_url"), args.api_key or settings.get(
        "api_key")
    if not url:
        url, guessed_key = prusa.printer_url_guess()
        key = key or guessed_key
    if not url:
        print("No printer address. Use --printer-url http://<printer>")
        return 2
    tools = read_printer(Moonraker(url, key), use_spoolman=not args.no_spoolman)
    plan = make_plan(prusa, tools, args.preset or settings.get("printer_preset"),
                     args.name_format or settings.get("name_format",
                                                      "AFC {T} - {material} {color_name}"),
                     settings.get("base_presets"), not args.keep_colours)
    print(plan.summary())
    if args.bundle:
        export_bundle(plan, args.bundle)
        print("Bundle written to %s (PrusaSlicer: File > Import > Import Config Bundle)"
              % args.bundle)
        return 0
    if args.show:
        return 0
    if prusaslicer_running():
        print("PrusaSlicer is running. Close it first (it rewrites its settings on exit), "
              "or use --bundle.")
        return 3
    apply_plan(prusa, plan)
    if args.launch:
        exe = find_prusaslicer_exe(settings.get("prusaslicer_exe"))
        if exe:
            launch_prusaslicer(exe)
        else:
            print("Could not find PrusaSlicer to start it.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--sync", action="store_true", help="sync without the window")
    parser.add_argument("--show", action="store_true", help="only print what would change")
    parser.add_argument("--bundle", help="write a config bundle .ini instead")
    parser.add_argument("--launch", action="store_true", help="start PrusaSlicer afterwards")
    parser.add_argument("--printer-url")
    parser.add_argument("--api-key")
    parser.add_argument("--config-dir", help="PrusaSlicer configuration folder")
    parser.add_argument("--preset", help="printer preset to sync to")
    parser.add_argument("--name-format", help="e.g. 'AFC {T} - {material} {color_name}'")
    parser.add_argument("--keep-colours", action="store_true",
                        help="leave the printer preset's extruder colors alone")
    parser.add_argument("--no-spoolman", action="store_true")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args(argv)
    if args.sync or args.show or args.bundle:
        return run_cli(args)
    from afc_prusaslicer_gui import run_gui  # noqa: E402  (tkinter only when needed)
    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
