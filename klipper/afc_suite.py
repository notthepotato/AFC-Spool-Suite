# AFC Spool Suite - companion module for the AFC-Klipper-Add-On
#
# Adds, on top of AFC:
#   * Finish-the-spool runout ("tail-out"): when a spool runs empty the
#     filament still in the lane and bowden is printed instead of being cut
#     and pulled back out. The switch to the backup lane happens when the
#     end of the filament reaches the toolhead sensor; the backup filament
#     pushes the leftover piece through the nozzle and it is purged.
#   * Automatic backup lane selection (same material / colour).
#   * A spool picker prompt (Spoolman) when a spool is inserted.
#   * Low filament warnings and a print start filament check.
#
# Every hook into AFC is checked when Klipper starts. If AFC changed in a way
# this module does not recognise, the hooks are not installed and AFC's own
# runout behaviour is left untouched.
#
# Copyright (C) 2026 AFC Spool Suite contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import functools
import inspect
import json
import logging
import os
import queue
import threading
import urllib.error
import urllib.parse
import urllib.request

SUITE_VERSION = "0.1.0"

POLL_INTERVAL = 1.0          # seconds between housekeeping polls
TAIL_POLL_INTERVAL = 0.25    # seconds between tail-out polls

AFC_REQUIRED_ATTRS = (
    "lanes", "function", "error", "save_pos", "restore_pos",
    "CHANGE_TOOL", "save_vars", "run_script",
)
LANE_REQUIRED_ATTRS = (
    "_perform_infinite_runout", "_perform_pause_runout", "prep_state",
    "runout_lane", "set_tool_unloaded", "set_unloaded", "disable_buffer",
    "unsync_to_extruder", "extruder_obj", "status", "material", "color",
    "weight", "unit_obj",
)

# AFC lane states. AFCLaneState is a str Enum, so plain strings compare equal
# to its members; the real enum is used when AFC can be imported.
STATE_LOADED = "Loaded"
STATE_TOOLED = "Tooled"
STATE_INFINITE = "Infinite Runout"
try:
    from extras.AFC_lane import AFCLaneState as _AFCLaneState
    STATE_INFINITE = _AFCLaneState.INFINITE_RUNOUT
except Exception:
    _AFCLaneState = None

NONE_WORDS = ("", "NONE", "OFF", "NULL")


def _norm_material(material):
    return str(material or "").strip().upper()


def _parse_hex_color(value):
    """Return (r, g, b) for '#RRGGBB' / 'RRGGBB' / '#RRGGBBAA', or None."""
    if not value:
        return None
    text = str(value).strip().lstrip("#")
    if len(text) not in (6, 8):
        return None
    try:
        return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None


def color_distance(a, b):
    """Euclidean RGB distance between two hex colours, None if unknown."""
    ca, cb = _parse_hex_color(a), _parse_hex_color(b)
    if ca is None or cb is None:
        return None
    return sum((x - y) ** 2 for x, y in zip(ca, cb)) ** 0.5


def _lane_maps(lane):
    """T(n) commands mapped to a lane, for both old (str) and new (list) AFC."""
    raw = getattr(lane, "map", None)
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [m.strip() for m in raw.split(",")]
    else:
        items = [str(m).strip() for m in raw]
    return [m for m in items if m and m.upper() != "NONE"]


def _prompt_safe(text, limit=48):
    """Prompt buttons use '|' as a separator, so it cannot appear in labels."""
    text = str(text).replace("|", "/").replace("\n", " ").strip()
    if len(text) > limit:
        text = text[:limit - 1] + "…"
    return text


class MoonrakerClient:
    """Small threaded HTTP client so Klipper's reactor never blocks."""

    def __init__(self, reactor, url, api_key=None, timeout=5.0):
        self.reactor = reactor
        self.url = url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self._queue = queue.Queue()
        self._thread = None

    def _ensure_thread(self):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self._worker, name="afc_suite_http", daemon=True)
            self._thread.start()

    def request(self, method, path, body=None, query=None, callback=None):
        """Queue a request. callback(result, error) runs on the reactor."""
        self._ensure_thread()
        self._queue.put((method, path, body, query, callback))

    def _worker(self):
        while True:
            method, path, body, query, callback = self._queue.get()
            result, error = None, None
            try:
                result = self._do_request(method, path, body, query)
            except Exception as e:  # reported to the caller, never raised
                error = str(e)
            if callback is not None:
                self.reactor.register_async_callback(
                    functools.partial(self._deliver, callback, result, error))

    @staticmethod
    def _deliver(callback, result, error, eventtime):
        try:
            callback(result, error)
        except Exception:
            logging.exception("afc_suite: error in HTTP callback")

    def _do_request(self, method, path, body, query):
        url = self.url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method=method)
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8") or "null")
        if isinstance(payload, dict) and "result" in payload:
            return payload["result"]
        return payload


class TailState:
    """Book-keeping for a lane whose spool ran out and is being finished."""

    def __init__(self, lane_name, start_e, eventtime):
        self.lane = lane_name
        self.start_e = start_e
        self.started = eventtime
        self.hub_clear_e = None     # E position when the tail cleared the hub
        self.swap_at_e = None       # E position at which to swap (extra mm)
        self.swapping = False
        self.timer = None
        self.refilled = False

    def consumed(self, e_pos):
        return max(0.0, e_pos - self.start_e)


class AFCSuite:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.name = config.get_name()

        # --- Runout / tail-out -------------------------------------------
        self.tailout_enabled = config.getboolean("tailout", True)
        lanes = config.get("tailout_lanes", "all").strip()
        self.tailout_lanes = None if lanes.lower() == "all" else {
            x.strip() for x in lanes.split(",") if x.strip()}
        self.tailout_trigger = config.getchoice(
            "tailout_trigger",
            {"auto": "auto", "tool_start": "tool_start", "distance": "distance"},
            "auto")
        self.tailout_extra_mm = config.getfloat("tailout_extra_mm", 0.0, minval=0.0)
        self.tailout_purge = config.getfloat("tailout_purge", 60.0, minval=0.0)
        # 0 = automatic: lane-to-hub distance + bowden length + 300 mm
        self.tailout_max_mm = config.getfloat("tailout_max_mm", 0.0, minval=0.0)
        self.tailout_distance_margin = config.getfloat(
            "tailout_distance_margin", 40.0, minval=0.0)
        self.tailout_notify = config.getboolean("tailout_notify", True)

        # --- Backup lanes -------------------------------------------------
        self.backup_auto = config.getchoice(
            "backup_auto",
            {"off": "off", "material_color": "material_color",
             "material": "material"},
            "material_color")
        self.backup_color_tolerance = config.getfloat(
            "backup_color_tolerance", 60.0, minval=0.0)
        self.backup_prefer = config.getchoice(
            "backup_prefer", {"most": "most", "least": "least"}, "most")
        self.backup_min_weight = config.getfloat("backup_min_weight", 20.0, minval=0.0)
        self.no_backup_action = config.getchoice(
            "no_backup_action", {"pause": "pause", "afc": "afc"}, "pause")

        # --- Spool prompt ---------------------------------------------------
        self.spool_prompt = config.getboolean("spool_prompt", True)
        self.spool_prompt_count = config.getint("spool_prompt_count", 6, minval=1, maxval=12)
        self.spool_prompt_while_printing = config.getboolean(
            "spool_prompt_while_printing", False)
        self.spool_prompt_delay = config.getfloat("spool_prompt_delay", 3.0, minval=0.0)

        # --- Warnings / checks ----------------------------------------------
        self.low_weight = config.getfloat("low_weight_warning", 100.0, minval=0.0)
        self.low_weight_action = config.getchoice(
            "low_weight_action", {"notify": "notify", "prompt": "prompt"}, "notify")
        self.print_check = config.getboolean("print_start_check", True)
        self.print_check_action = config.getchoice(
            "print_start_check_action",
            {"notify": "notify", "prompt": "prompt", "pause": "pause"}, "prompt")
        self.print_check_margin = config.getfloat("print_start_margin", 5.0, minval=0.0)
        self.print_check_use_backup = config.getboolean("print_start_count_backup", True)

        # --- Menu (prompt dialogs in Fluidd / Mainsail / KlipperScreen) ------
        self.menu_materials = [m.strip().upper() for m in config.get(
            "menu_materials", "PLA, PETG, ABS, ASA, TPU, PC, PA, PLA-CF").split(",") if m.strip()]
        self.menu_colors = []
        for item in config.get(
                "menu_colors",
                "Black:000000, White:FFFFFF, Grey:808080, Red:E01B24, Orange:FF7800, "
                "Yellow:F6D32D, Green:2EC27E, Blue:1A5FB4, Purple:9141AC, Pink:FF5FA2, "
                "Brown:865E3C, Clear:E8F4F8").split(","):
            if ":" in item:
                label, hexval = item.split(":", 1)
                if _parse_hex_color(hexval.strip()):
                    self.menu_colors.append((label.strip(), hexval.strip().lstrip("#").upper()))

        # --- Moonraker ------------------------------------------------------
        self.moonraker = MoonrakerClient(
            self.reactor,
            config.get("moonraker_url", "http://127.0.0.1:7125"),
            config.get("moonraker_api_key", None) or None)
        self.debug = config.getboolean("debug", False)
        default_state = os.path.join(
            os.path.dirname(self.printer.get_start_args().get("config_file", "~/printer.cfg")),
            "afc_suite", "afc_suite_state.json")
        self.state_file = os.path.expanduser(config.get("state_file", default_state))
        self.saved = self._load_state_file()

        # Runtime state
        self.afc = None
        self.toolhead = None
        self.print_stats = None
        self.active = False
        self.guard_reason = "waiting for Klipper to start"
        self.afc_version = None
        self.tails = {}
        self.prompted_lanes = set()
        self.prep_seen = {}
        self.low_warned = set()
        self.last_print_state = None
        self.print_tools = set()
        self.last_check = ""
        self.last_event = ""
        self.status_cache = {"lanes": {}}
        self._prompt_open = False
        self.awaiting_lane = None
        self.awaiting_offered = set()   # lanes its prompt already shows
        self.picking_since = None       # the "which spool is it?" question is open
        self.recent_swaps = {}

        self.printer.register_event_handler("klippy:ready", self._handle_ready)
        self.printer.register_event_handler("klippy:shutdown", self._handle_shutdown)

        self.gcode.register_command(
            "AFC_SUITE_STATUS", self.cmd_STATUS,
            desc="Show AFC Spool Suite status")
        self.gcode.register_command(
            "AFC_SUITE_SET_BACKUP", self.cmd_SET_BACKUP,
            desc="Set the backup lane: LANE=<lane> BACKUP=<lane|AUTO|NONE>")
        self.gcode.register_command(
            "AFC_SUITE_BACKUP_MENU", self.cmd_BACKUP_MENU,
            desc="Show a prompt to pick the backup lane for LANE=<lane>")
        self.gcode.register_command(
            "AFC_SUITE_SPOOL_MENU", self.cmd_SPOOL_MENU,
            desc="Show a Spoolman spool picker for LANE=<lane>")
        self.gcode.register_command(
            "AFC_SUITE_ASSIGN", self.cmd_ASSIGN,
            desc="Assign SPOOL_ID=<id> to LANE=<lane> and close the prompt")
        self.gcode.register_command(
            "AFC_SUITE_TAILOUT", self.cmd_TAILOUT,
            desc="Turn finish-the-spool runout on or off: ENABLE=<0|1>")
        self.gcode.register_command(
            "AFC_SUITE_CHECK_PRINT", self.cmd_CHECK_PRINT,
            desc="Check loaded filament against a file: FILENAME=<file>")
        self.gcode.register_command(
            "AFC_SUITE_RESUME_WITH", self.cmd_RESUME_WITH,
            desc="After a runout with no backup, continue with LANE=<lane>")
        self.gcode.register_command(
            "AFC_SUITE_MENU", self.cmd_MENU,
            desc="Spool menu: AFC_SUITE_MENU [LANE=<lane>] [PAGE=material|color]")
        self.gcode.register_command(
            "AFC_SUITE_DISMISS", self.cmd_DISMISS,
            desc="Close an AFC Spool Suite prompt")

    # ------------------------------------------------------------------
    # Start-up and compatibility checks
    # ------------------------------------------------------------------
    def _handle_ready(self):
        self.toolhead = self.printer.lookup_object("toolhead")
        self.print_stats = self.printer.lookup_object("print_stats", None)
        ok, reason = self._check_afc()
        self.guard_reason = reason
        if ok:
            self._install_hooks()
            self.active = True
            self._info("AFC Spool Suite %s active (AFC %s)"
                       % (SUITE_VERSION, self.afc_version or "unknown"))
        else:
            self.active = False
            logging.warning("afc_suite: disabled - %s", reason)
            self._info("AFC Spool Suite disabled: %s. AFC runs unchanged." % reason)
        self.reactor.register_timer(self._poll, self.reactor.monotonic() + POLL_INTERVAL)

    def _handle_shutdown(self):
        self.tails.clear()

    def _check_afc(self):
        afc = self.printer.lookup_object("AFC", None)
        if afc is None:
            return False, "AFC is not installed or [AFC] is missing"
        self.afc = afc
        try:
            from extras.AFC import AFC_VERSION
            self.afc_version = AFC_VERSION
        except Exception:
            self.afc_version = getattr(afc, "version", None)
        missing = [a for a in AFC_REQUIRED_ATTRS if not hasattr(afc, a)]
        if missing:
            return False, "AFC is missing %s" % ", ".join(missing)
        if not getattr(afc, "lanes", None):
            return False, "AFC has no lanes configured"
        for lane in afc.lanes.values():
            missing = [a for a in LANE_REQUIRED_ATTRS if not hasattr(lane, a)]
            if missing:
                return False, "AFC lane %s is missing %s" % (
                    getattr(lane, "name", "?"), ", ".join(missing))
            for meth in ("_perform_infinite_runout", "_perform_pause_runout"):
                try:
                    params = inspect.signature(getattr(lane, meth)).parameters
                except (TypeError, ValueError):
                    return False, "cannot inspect AFC %s" % meth
                if "gcmd" not in params:
                    return False, "AFC %s has an unexpected signature" % meth
        pause_resume = getattr(afc.error, "pause_resume", None)
        if pause_resume is None or not hasattr(pause_resume, "send_pause_command"):
            return False, "AFC error handler has no pause_resume"
        return True, "ok"

    def _load_state_file(self):
        try:
            with open(self.state_file) as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_state_file(self):
        try:
            os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
            tmp = self.state_file + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.saved, f, indent=2, sort_keys=True)
            os.replace(tmp, self.state_file)
        except OSError:
            logging.exception("afc_suite: could not write %s", self.state_file)

    def _no_auto_backup(self, lane):
        return lane.name in self.saved.get("no_auto_backup", [])

    def _set_no_auto_backup(self, lane, value):
        names = set(self.saved.get("no_auto_backup", []))
        if value:
            names.add(lane.name)
        else:
            names.discard(lane.name)
        self.saved["no_auto_backup"] = sorted(names)
        self._save_state_file()

    def _install_hooks(self):
        for lane in self.afc.lanes.values():
            if getattr(lane, "_afc_suite_orig", None) is not None:
                continue  # already hooked (Klipper restart keeps objects fresh)
            orig_inf = lane._perform_infinite_runout
            orig_pause = lane._perform_pause_runout
            lane._afc_suite_orig = (orig_inf, orig_pause)
            lane._perform_infinite_runout = functools.partial(
                self._on_runout, lane, orig_inf, "infinite")
            lane._perform_pause_runout = functools.partial(
                self._on_runout, lane, orig_pause, "pause")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _info(self, msg):
        self.last_event = msg
        logging.info("afc_suite: %s", msg)
        try:
            self.gcode.respond_info(msg)
        except Exception:
            pass

    def _debug(self, msg):
        logging.info("afc_suite: %s", msg)
        if self.debug:
            try:
                self.gcode.respond_info("[afc_suite] " + msg)
            except Exception:
                pass

    def _raw(self, line):
        self.gcode.respond_raw(line)

    def _e_pos(self):
        try:
            return float(self.toolhead.get_position()[3])
        except Exception:
            return 0.0

    def _is_printing(self):
        try:
            return bool(self.afc.function.is_printing())
        except Exception:
            return False

    def _lane(self, name):
        if self.afc is None or not name:
            return None
        return self.afc.lanes.get(str(name).strip())

    def _current_lane_name(self):
        try:
            return self.afc.current
        except Exception:
            return None

    def _lane_loaded(self, lane):
        """Filament present and staged in the lane (ready to be used)."""
        status = getattr(lane, "status", None)
        if status == STATE_LOADED or status == STATE_TOOLED:
            return True
        try:
            return bool(lane.prep_state) and bool(lane.load_state)
        except Exception:
            return bool(getattr(lane, "prep_state", False))

    def _tool_sensor(self, lane):
        """(has_sensor, state) for the pre-extruder toolhead sensor."""
        ext = getattr(lane, "extruder_obj", None)
        if ext is None:
            return False, None
        pin = getattr(ext, "tool_start", None)
        if pin in (None, "", "buffer") and getattr(ext, "fila_tool_start", None) is None:
            return False, None
        return True, bool(getattr(ext, "tool_start_state", False))

    def _hub_state(self, lane):
        hub = getattr(lane, "hub_obj", None)
        if hub is None:
            return None
        try:
            return bool(hub.state)
        except Exception:
            return None

    def _load_state(self, lane):
        for attr in ("raw_load_state", "load_state"):
            if hasattr(lane, attr):
                try:
                    return bool(getattr(lane, attr))
                except Exception:
                    continue
        return None

    def _tailout_allowed(self, lane):
        if not (self.active and self.tailout_enabled):
            return False
        if self.tailout_lanes is not None and lane.name not in self.tailout_lanes:
            return False
        ext = getattr(lane, "extruder_obj", None)
        if ext is not None and hasattr(ext, "is_standalone"):
            try:
                if ext.is_standalone():
                    return False  # one lane per toolhead: nothing to save
            except Exception:
                pass
        return self._tail_trigger_for(lane) is not None

    def _tail_trigger_for(self, lane):
        has_tool, _ = self._tool_sensor(lane)
        has_hub = self._hub_state(lane) is not None
        if self.tailout_trigger in ("auto", "tool_start") and has_tool:
            return "tool_start"
        if self.tailout_trigger in ("auto", "distance") and has_hub:
            return "distance"
        return None

    # ------------------------------------------------------------------
    # Backup lane selection
    # ------------------------------------------------------------------
    def resolve_backup(self, lane, exclude=(), used_tools=None):
        """Lane object to switch to when `lane` runs out, or None.

        used_tools: plan ahead for a print that uses these tools, instead of
        looking at the one that's running."""
        manual = self._lane(getattr(lane, "runout_lane", None))
        if manual is not None and manual is not lane and self._lane_loaded(manual):
            return manual
        if self.backup_auto == "off" or self._no_auto_backup(lane):
            return None
        return self._auto_backup(lane, exclude, used_tools)

    def _auto_backup(self, lane, exclude=(), used_tools=None):
        want_mat = _norm_material(getattr(lane, "material", ""))
        ahead = used_tools is not None
        busy_tools = set(used_tools if ahead else self.print_tools) - set(_lane_maps(lane))
        candidates = []
        for other in self.afc.lanes.values():
            if other is lane or other.name in exclude:
                continue
            if getattr(other, "extruder_obj", None) is not getattr(lane, "extruder_obj", None):
                continue
            if not self._lane_loaded(other):
                continue
            if getattr(other, "tool_loaded", False) and not ahead:
                continue
            if busy_tools.intersection(_lane_maps(other)):
                continue  # another colour in this print uses that lane
            if want_mat and _norm_material(getattr(other, "material", "")) != want_mat:
                continue
            if self.backup_auto == "material_color":
                dist = color_distance(getattr(lane, "color", None),
                                      getattr(other, "color", None))
                if dist is None or dist > self.backup_color_tolerance:
                    continue
            weight = float(getattr(other, "weight", 0) or 0)
            if 0 < weight < self.backup_min_weight:
                continue
            candidates.append((weight, other))
        if not candidates:
            return None
        candidates.sort(key=lambda x: x[0], reverse=(self.backup_prefer == "most"))
        return candidates[0][1]

    # ------------------------------------------------------------------
    # Runout handling
    # ------------------------------------------------------------------
    def _on_runout(self, lane, original, kind, gcmd="callback"):
        """Replacement for AFC's lane._perform_{infinite,pause}_runout."""
        try:
            handled = self._handle_runout(lane, original, kind, gcmd)
        except Exception:
            logging.exception("afc_suite: runout handling failed, using AFC default")
            self.tails.pop(lane.name, None)
            handled = False
        if not handled:
            self._stock_runout(lane, original, kind, gcmd)

    def _stock_runout(self, lane, original, kind, gcmd):
        """AFC's own behaviour, with an automatic backup lane if one exists."""
        if (kind == "pause" and self.active
                and self.backup_auto != "off" and not self._no_auto_backup(lane)
                and getattr(lane, "runout_lane", None) is None
                and bool(getattr(lane, "prep_state", True)) is False
                and self._load_state(lane)):
            # Filament is still gripped by the lane, so AFC's own infinite
            # spool swap can run - it just had no backup lane configured.
            backup = self._auto_backup(lane)
            if backup is not None:
                self._info("%s ran out: using %s (%s %s) as the backup lane"
                           % (lane.name, backup.name, backup.material, backup.color))
                lane.runout_lane = backup.name
                try:
                    return lane._afc_suite_orig[0](gcmd=gcmd)
                finally:
                    lane.runout_lane = None
        return original(gcmd=gcmd)

    def _handle_runout(self, lane, original, kind, gcmd):
        if not self.active:
            return False
        swapped = self.recent_swaps.get(lane.name)
        if swapped is not None and self.reactor.monotonic() - swapped < 60.0:
            # The suite and AFC both noticed the same runout; it is handled.
            self._debug("ignoring %s runout for %s, just switched" % (kind, lane.name))
            return True
        prep = bool(getattr(lane, "prep_state", True))
        has_tool, tool = self._tool_sensor(lane)
        tail = self.tails.get(lane.name)

        if tail is not None and self._in_toolchange():
            return True  # AFC pulled the filament out of the sensor itself
        if tail is not None:
            if tail.swapping or tail.swap_at_e is not None:
                return True  # already switching, or printing the last few mm
            if has_tool and tool is False:
                self._tail_reached_toolhead(lane, tail, gcmd)
                return True
            if not has_tool:
                return True  # distance mode decides when to swap
            # Another trigger while finishing the spool (e.g. AFC's weight
            # threshold) - keep finishing the spool.
            self._debug("ignoring %s runout call for %s while finishing the spool"
                        % (kind, lane.name))
            return True

        if prep:
            # Spool is not physically empty (AFC weight threshold, etc).
            return False
        if not self._tailout_allowed(lane):
            return False
        if lane.name != self._current_lane_name() or not self._is_printing():
            return False

        upstream_empty = (not self._load_state(lane)
                          and self._hub_state(lane) is not True)
        if has_tool and tool is False and upstream_empty:
            # The end of the filament already reached the toolhead sensor
            # (for example the prep sensor was disabled in the UI).
            self._tail_reached_toolhead(lane, TailState(
                lane.name, self._e_pos(), self.reactor.monotonic()), gcmd)
            return True

        if self.no_backup_action == "afc" and self.resolve_backup(lane) is None:
            return False
        if self._tool_changes_ahead():
            self._info("%s spool is empty. This print still changes filament, so AFC switches "
                       "the normal way instead of finishing the spool." % lane.name)
            return False
        self._start_tail(lane)
        return True

    def _in_toolchange(self):
        return bool(getattr(self.afc, "in_toolchange", False))

    def _tool_changes_ahead(self):
        """Does this print still change lanes after this point?

        AFC can only pull the filament back out for that while the lane's gears
        still hold it, so an empty spool can't be finished then."""
        total = getattr(self.afc, "number_of_toolchanges", 0) or 0
        if total > 0:
            return (getattr(self.afc, "current_toolchange", 0) or 0) < total
        return len(self.print_tools) > 1

    def _start_tail(self, lane):
        tail = TailState(lane.name, self._e_pos(), self.reactor.monotonic())
        self.tails[lane.name] = tail
        buffer_obj = getattr(lane, "buffer_obj", None)
        if buffer_obj is not None and hasattr(buffer_obj, "disable_fault_sensitivity"):
            try:
                buffer_obj.disable_fault_sensitivity()
            except Exception:
                logging.exception("afc_suite: could not pause buffer fault detection")
        backup = self.resolve_backup(lane)
        trigger = self._tail_trigger_for(lane)
        if self.tailout_notify:
            target = ("then switching to %s" % backup.name) if backup else \
                "then pausing (no backup lane is loaded)"
            where = "the toolhead sensor" if trigger == "tool_start" else "the toolhead"
            self._info("%s spool is empty. Printing the filament left in the lane "
                       "until it reaches %s, %s." % (lane.name, where, target))
        self._ensure_tail_timer(tail)

    def _ensure_tail_timer(self, tail):
        if tail.timer is None:
            tail.timer = self.reactor.register_timer(
                functools.partial(self._tail_timer, tail.lane),
                self.reactor.monotonic() + TAIL_POLL_INTERVAL)

    def _tail_timer(self, lane_name, eventtime):
        tail = self.tails.get(lane_name)
        lane = self._lane(lane_name)
        if tail is None or lane is None or tail.swapping:
            return self.reactor.NEVER
        if self._in_toolchange():
            # AFC is moving filament itself: an empty toolhead sensor doesn't mean
            # that the end of the filament got there.
            return eventtime + TAIL_POLL_INTERVAL
        current = self._current_lane_name()
        if current is not None and current != lane_name:
            self._info("The print changed from %s to %s before %s's last filament was used. "
                       "Load a new spool into %s before it's needed again."
                       % (lane_name, current, lane_name, lane_name))
            self._end_tail(lane)
            return self.reactor.NEVER
        if not self._is_printing() and not self._is_paused():
            self._debug("print ended while finishing %s" % lane_name)
            self._end_tail(lane)
            return self.reactor.NEVER
        if bool(getattr(lane, "prep_state", False)) and not tail.refilled:
            # A new spool went into the lane while the old filament is still on
            # its way to the toolhead. The old filament still has to be used up
            # and switched out, so keep going.
            tail.refilled = True
            self._info("New filament in %s while the old filament is still being used. "
                       "Wait for the switch, then reload %s if AFC doesn't pick it up."
                       % (lane_name, lane_name))

        e_pos = self._e_pos()
        consumed = tail.consumed(e_pos)
        limit = self._tail_limit(lane)
        if consumed > limit:
            self._info("%s: the end of the filament did not reach the toolhead sensor "
                       "within %.0f mm. Pausing with AFC's normal runout." % (lane_name, limit))
            self._end_tail(lane)
            self.reactor.register_callback(
                lambda e: lane._afc_suite_orig[1](gcmd="callback"))
            return self.reactor.NEVER

        if tail.swap_at_e is not None and e_pos >= tail.swap_at_e:
            tail.swapping = True
            self.reactor.register_callback(
                lambda e: self._do_swap(lane, "callback"))
            return self.reactor.NEVER

        if tail.swap_at_e is None and self._tail_trigger_for(lane) == "tool_start":
            # Watch the sensor directly too, in case AFC's runout handling for
            # it is switched off in the web UI.
            _has, tool = self._tool_sensor(lane)
            if tool is False:
                self._tail_reached_toolhead(lane, tail, "callback", defer=True)
                if tail.swapping:
                    return self.reactor.NEVER

        if self._tail_trigger_for(lane) == "distance":
            hub = self._hub_state(lane)
            if hub is False and tail.hub_clear_e is None:
                tail.hub_clear_e = e_pos
                self._debug("%s tail cleared the hub at E%.1f" % (lane_name, e_pos))
            if tail.hub_clear_e is not None:
                bowden = float(getattr(getattr(lane, "hub_obj", None),
                                       "afc_bowden_length", 0) or 0)
                target = max(0.0, bowden - self.tailout_distance_margin)
                if e_pos - tail.hub_clear_e >= target:
                    tail.swapping = True
                    self.reactor.register_callback(
                        lambda e: self._do_swap(lane, "callback"))
                    return self.reactor.NEVER
        return eventtime + TAIL_POLL_INTERVAL

    def _is_paused(self):
        try:
            return bool(self.afc.function.is_paused())
        except Exception:
            return False

    def _tail_limit(self, lane):
        if self.tailout_max_mm > 0:
            return self.tailout_max_mm
        dist_hub = float(getattr(lane, "dist_hub", 0) or 0)
        bowden = float(getattr(getattr(lane, "hub_obj", None), "afc_bowden_length", 0) or 0)
        if dist_hub + bowden <= 0:
            return 3000.0
        return dist_hub + bowden + 300.0

    def _tail_reached_toolhead(self, lane, tail, gcmd, defer=False):
        """The end of the filament passed the toolhead sensor.

        defer=True when called from a timer: the switch itself waits for
        moves, so it must run as a reactor callback."""
        self.tails[lane.name] = tail
        if self.tailout_extra_mm > 0 and tail.swap_at_e is None:
            tail.swap_at_e = self._e_pos() + self.tailout_extra_mm
            self._debug("%s reached the toolhead sensor, printing %.1f mm more"
                        % (lane.name, self.tailout_extra_mm))
            self._ensure_tail_timer(tail)
            return
        tail.swapping = True
        if defer:
            self.reactor.register_callback(lambda e: self._do_swap(lane, "callback"))
        else:
            self._do_swap(lane, gcmd)

    def _end_tail(self, lane):
        tail = self.tails.pop(lane.name, None)
        if tail is not None and tail.timer is not None:
            try:
                self.reactor.unregister_timer(tail.timer)
            except Exception:
                pass
            tail.timer = None
        buffer_obj = getattr(lane, "buffer_obj", None)
        if buffer_obj is not None and hasattr(buffer_obj, "restore_fault_sensitivity"):
            try:
                buffer_obj.restore_fault_sensitivity()
            except Exception:
                pass

    def _release_empty_lane(self, lane, gcmd):
        """Mark the empty lane as unloaded without moving any filament."""
        try:
            lane.disable_buffer()
        except Exception:
            logging.exception("afc_suite: disable_buffer failed")
        try:
            lane.unsync_to_extruder(gcmd=gcmd)
        except TypeError:
            lane.unsync_to_extruder()
        try:
            lane.set_tool_unloaded(normal_toolchange=True, gcmd=gcmd)
        except TypeError:
            lane.set_tool_unloaded(gcmd=gcmd)
        lane.set_unloaded(gcmd=gcmd)
        self.afc.save_vars()

    def _default_purge(self):
        macro = self.printer.lookup_object("gcode_macro _AFC_POOP_VARS", None)
        if macro is None:
            return 0.0
        try:
            return float(macro.variables.get("purge_length", 0) or 0)
        except Exception:
            return 0.0

    def _do_swap(self, lane, gcmd):
        if self._in_toolchange():
            # The print changed tools just now: _tail_timer sorts it out.
            tail = self.tails.get(lane.name)
            if tail is not None:
                tail.swapping, tail.swap_at_e, tail.timer = False, None, None
                self._ensure_tail_timer(tail)
            return
        self.recent_swaps[lane.name] = self.reactor.monotonic()
        tail = self.tails.get(lane.name)
        consumed = tail.consumed(self._e_pos()) if tail else 0.0
        self._end_tail(lane)
        afc = self.afc
        backup = self.resolve_backup(lane)

        if backup is None:
            # Same as AFC's own runout pause: AFC_error saves the position and runs
            # the PAUSE macro, which parks the toolhead off the print.
            self._release_empty_lane(lane, gcmd)
            self.awaiting_lane = lane.name
            self._info("%s is used up (%.0f mm printed from the lane after the spool "
                       "emptied). No backup lane is loaded." % (lane.name, consumed))
            afc.error.AFC_error(
                "%s ran out and no backup lane is loaded. Load a spool into any lane, then "
                "pick it in the pop-up (or run AFC_SUITE_RESUME_WITH LANE=<lane>) and press "
                "RESUME. The leftover piece in the toolhead is purged when it loads."
                % lane.name, pause=True, gcmd=gcmd)
            self._no_backup_prompt(lane)
            return

        # Same order as AFC's own infinite-spool switch.
        afc.error.pause_resume.send_pause_command()
        afc.save_pos()
        self._release_empty_lane(lane, gcmd)
        self._info("%s finished (%.0f mm printed from the lane after the spool emptied). "
                   "Loading %s." % (lane.name, consumed, backup.name))
        self._load_replacement(lane, backup, gcmd, resume=True)

    def _load_replacement(self, empty, new, gcmd, resume):
        afc = self.afc
        purge = self._default_purge() + self.tailout_purge
        new.status = STATE_INFINITE
        was_error = bool(getattr(afc, "error_state", False))
        afc.CHANGE_TOOL(new, purge_length=purge if purge > 0 else None,
                        restore_pos=False, gcmd=gcmd)
        loaded = bool(getattr(new, "tool_loaded", False))
        if not loaded or (not was_error and getattr(afc, "error_state", False)):
            self._info("Loading %s failed - fix the error, then resume." % new.name)
            return False
        if new is empty:  # a new spool in the same lane: nothing to move over
            if resume:
                afc.restore_pos()
                afc.error.pause_resume.send_resume_command()
            return True
        try:
            afc.run_script("AFC_SWAP_MAPPING FROM=%s TO=%s" % (empty.name, new.name),
                           gcmd=gcmd)
        except Exception:
            logging.exception("afc_suite: AFC_SWAP_MAPPING failed")
            afc.error.AFC_error("Could not move the tool mapping from %s to %s"
                                % (empty.name, new.name), pause=True, gcmd=gcmd)
            return
        if getattr(empty, "extruder_obj", None) is not getattr(new, "extruder_obj", None):
            try:
                empty.extruder_obj.set_print_leds(0, quiet=True)
                new.extruder_obj.set_print_leds(1, quiet=True)
                new.unit_obj.lane_tool_loaded(new, gcmd=gcmd)
            except Exception:
                pass
        try:
            empty.unit_obj.lane_not_ready(empty, gcmd=gcmd)
        except Exception:
            pass
        if resume:
            afc.restore_pos()
            afc.error.pause_resume.send_resume_command()
        return True

    def _no_backup_prompt(self, lane):
        buttons = []
        self.awaiting_offered = self._loaded_lanes()
        for other in self.afc.lanes.values():
            if other.name not in self.awaiting_offered:
                continue
            label = "%s %s" % (other.name, other.material or "")
            if other is lane:
                label = "%s (the new spool)" % lane.name
            buttons.append((label, "AFC_SUITE_RESUME_WITH LANE=%s" % other.name, "primary"))
        self._show_prompt(
            "%s ran out" % lane.name,
            ["No backup lane is loaded.",
             "Load a spool into any lane, then pick it here to continue.",
             "The leftover piece in the toolhead is purged."],
            buttons,
            footer=[("Close", "AFC_SUITE_DISMISS", "secondary")])

    # ------------------------------------------------------------------
    # Prompts
    # ------------------------------------------------------------------
    def _show_prompt(self, title, lines, buttons, footer=None, columns=2):
        out = ["// action:prompt_begin %s" % _prompt_safe(title, 60)]
        for line in lines:
            out.append("// action:prompt_text %s" % _prompt_safe(line, 120))
        for start in range(0, len(buttons), columns):
            group = buttons[start:start + columns]
            if len(group) > 1:
                out.append("// action:prompt_button_group_start")
            for label, gcode, color in group:
                out.append("// action:prompt_button %s|%s|%s"
                           % (_prompt_safe(label), gcode, color))
            if len(group) > 1:
                out.append("// action:prompt_button_group_end")
        for label, gcode, color in footer or []:
            out.append("// action:prompt_footer_button %s|%s|%s"
                       % (_prompt_safe(label), gcode, color))
        out.append("// action:prompt_show")
        for line in out:
            self._raw(line)
        self._prompt_open = True

    def _close_prompt(self):
        self._raw("// action:prompt_end")
        self._prompt_open = False
        self.picking_since = None

    def _spool_menu(self, lane, page=0, reason=None):
        def done(result, error):
            if error:
                self.picking_since = None
                self._info("Could not load spools from Spoolman: %s" % error)
                return
            spools = result.get("response", result) if isinstance(result, dict) else result
            if not isinstance(spools, list):
                self.picking_since = None
                self._info("Spoolman returned no spool list (is [spoolman] set up in "
                           "moonraker.conf?)")
                return
            self._show_spool_page(lane, spools, page, reason)
        self.moonraker.request(
            "POST", "/server/spoolman/proxy",
            body={"request_method": "GET", "path": "/v1/spool",
                  "query": "allow_archived=false", "use_v2_response": True},
            callback=done)

    def _show_spool_page(self, lane, spools, page, reason):
        taken = {str(getattr(lane_obj, "spool_id", "")) for lane_obj in self.afc.lanes.values()
                 if lane_obj is not lane and getattr(lane_obj, "spool_id", None)}

        def sort_key(spool):
            return spool.get("last_used") or spool.get("registered") or ""
        spools = [s for s in spools if str(s.get("id")) not in taken]
        spools.sort(key=sort_key, reverse=True)
        per_page = self.spool_prompt_count
        pages = max(1, (len(spools) + per_page - 1) // per_page)
        page = max(0, min(page, pages - 1))
        chunk = spools[page * per_page:(page + 1) * per_page]
        buttons = []
        for spool in chunk:
            fil = spool.get("filament") or {}
            vendor = (fil.get("vendor") or {}).get("name", "")
            label = "#%s %s %s %s" % (spool.get("id"), vendor, fil.get("material", ""),
                                     fil.get("name", ""))
            remaining = spool.get("remaining_weight")
            if remaining is not None:
                label += " %.0fg" % remaining
            buttons.append((" ".join(label.split()),
                            "AFC_SUITE_ASSIGN LANE=%s SPOOL_ID=%s" % (lane.name, spool.get("id")),
                            "primary"))
        footer = []
        if page > 0:
            footer.append(("< Prev", "AFC_SUITE_SPOOL_MENU LANE=%s PAGE=%d" % (lane.name, page - 1),
                           "secondary"))
        if page < pages - 1:
            footer.append(("More >", "AFC_SUITE_SPOOL_MENU LANE=%s PAGE=%d" % (lane.name, page + 1),
                           "secondary"))
        footer.append(("Skip", "AFC_SUITE_DISMISS", "warning"))
        lines = [reason or "Pick the spool loaded in %s." % lane.name]
        if not chunk:
            lines.append("No unassigned spools found in Spoolman.")
        else:
            lines.append("Page %d of %d - newest first." % (page + 1, pages))
        self._show_prompt("Spool for %s" % lane.name, lines, buttons, footer, columns=1)

    def _backup_menu(self, lane):
        current = getattr(lane, "runout_lane", None)
        auto = self._auto_backup(lane) if self.backup_auto != "off" else None
        buttons = []
        for other in self.afc.lanes.values():
            if other is lane:
                continue
            mark = " (set)" if other.name == current else ""
            state = "" if self._lane_loaded(other) else " - empty"
            buttons.append(("%s %s%s%s" % (other.name, other.material or "", state, mark),
                            "AFC_SUITE_SET_BACKUP LANE=%s BACKUP=%s" % (lane.name, other.name),
                            "primary"))
        auto_label = "Auto (%s)" % (auto.name if auto else "none matches now")
        buttons.append((auto_label, "AFC_SUITE_SET_BACKUP LANE=%s BACKUP=AUTO" % lane.name, "info"))
        buttons.append(("No backup", "AFC_SUITE_SET_BACKUP LANE=%s BACKUP=NONE" % lane.name,
                        "warning"))
        self._show_prompt("Backup lane for %s" % lane.name,
                          ["When %s runs out, printing continues from the lane picked here."
                           % lane.name],
                          buttons, footer=[("Close", "AFC_SUITE_DISMISS", "secondary")])

    def _lane_summary(self, lane):
        weight = float(getattr(lane, "weight", 0) or 0)
        parts = [lane.name]
        maps = _lane_maps(lane)
        if maps:
            parts.append("/".join(maps))
        if self._lane_loaded(lane):
            parts.append(lane.material or "?")
            if weight > 0:
                parts.append("%.0fg" % weight)
        else:
            parts.append("empty")
        if getattr(lane, "tool_loaded", False):
            parts.append("*")
        return " ".join(parts)

    def _main_menu(self):
        buttons = [(self._lane_summary(lane), "AFC_SUITE_MENU LANE=%s" % lane.name,
                    "primary" if self._lane_loaded(lane) else "secondary")
                   for lane in self.afc.lanes.values()]
        lines = ["Pick a lane. * = in the toolhead."]
        if self.tails:
            lines.append("Finishing: %s" % ", ".join(self.tails))
        self._show_prompt("AFC spools", lines, buttons,
                          footer=[("Close", "AFC_SUITE_DISMISS", "secondary")])

    def _lane_menu(self, lane):
        backup = self.resolve_backup(lane)
        manual = getattr(lane, "runout_lane", None)
        lines = [
            "%s %s, %s" % (lane.material or "?", lane.color or "", (
                "%.0f g left" % float(lane.weight)) if getattr(lane, "weight", 0) else
                "weight unknown"),
            "Spool: %s" % (("#%s" % lane.spool_id) if getattr(lane, "spool_id", None)
                           else "not linked"),
            "Backup: %s" % ((manual + " (set)") if manual else
                            ((backup.name + " (auto)") if backup else "none")),
        ]
        n = lane.name
        buttons = [("Pick spool", "AFC_SUITE_SPOOL_MENU LANE=%s" % n, "primary"),
                   ("Backup lane", "AFC_SUITE_BACKUP_MENU LANE=%s" % n, "primary"),
                   ("Material", "AFC_SUITE_MENU LANE=%s PAGE=material" % n, "info"),
                   ("Color", "AFC_SUITE_MENU LANE=%s PAGE=color" % n, "info")]
        if self._lane_loaded(lane) and not getattr(lane, "tool_loaded", False):
            buttons.append(("Load to toolhead", "CHANGE_TOOL LANE=%s" % n, "warning"))
            buttons.append(("Eject", "LANE_UNLOAD LANE=%s" % n, "warning"))
        if getattr(lane, "spool_id", None):
            buttons.append(("Unlink spool", "SET_SPOOL_ID LANE=%s SPOOL_ID=" % n, "secondary"))
        self._show_prompt("Lane %s" % n, lines, buttons,
                          footer=[("< Lanes", "AFC_SUITE_MENU", "secondary"),
                                  ("Close", "AFC_SUITE_DISMISS", "secondary")])

    def _material_menu(self, lane):
        buttons = [(m, "SET_MATERIAL LANE=%s MATERIAL=%s" % (lane.name, m), "primary")
                   for m in self.menu_materials]
        self._show_prompt("Material for %s" % lane.name,
                          ["Current: %s" % (lane.material or "?")], buttons,
                          footer=[("< Back", "AFC_SUITE_MENU LANE=%s" % lane.name, "secondary")],
                          columns=3)

    def _color_menu(self, lane):
        buttons = [(label, "SET_COLOR LANE=%s COLOR=%s" % (lane.name, hexval), "primary")
                   for label, hexval in self.menu_colors]
        self._show_prompt("Color for %s" % lane.name,
                          ["Current: %s" % (lane.color or "?"),
                           "Exact colors: SET_COLOR LANE=%s COLOR=RRGGBB" % lane.name],
                          buttons,
                          footer=[("< Back", "AFC_SUITE_MENU LANE=%s" % lane.name, "secondary")],
                          columns=3)

    # ------------------------------------------------------------------
    # Periodic housekeeping: spool prompts, low weight, print start check
    # ------------------------------------------------------------------
    def _poll(self, eventtime):
        try:
            if self.active:
                self._watch_inserts(eventtime)
                self._watch_awaiting()
                self._watch_low_weight()
                self._watch_print_state()
                self._update_status_cache()
        except Exception:
            logging.exception("afc_suite: poll failed")
        return eventtime + POLL_INTERVAL

    def _loaded_lanes(self):
        return {lane.name for lane in self.afc.lanes.values() if self._lane_loaded(lane)}

    def _watch_awaiting(self):
        """After a runout without a backup: offer lanes as they get loaded."""
        lane = self._lane(self.awaiting_lane)
        if lane is None:
            return
        if self._current_lane_name() is not None:
            self.awaiting_lane = None   # loaded some other way
            return
        if self._is_printing():
            return
        loaded = self._loaded_lanes()
        if loaded - self.awaiting_offered:
            # The "which spool is it?" question comes first. (Closing it with the X in
            # Fluidd isn't reported, so don't wait for an answer forever.)
            if self.spool_prompt and loaded - self.awaiting_offered - self.prompted_lanes:
                return
            if (self.picking_since is not None
                    and self.reactor.monotonic() - self.picking_since < 120.0):
                return
            self._no_backup_prompt(lane)
        self.awaiting_offered &= loaded

    def _watch_inserts(self, eventtime):
        if not self.spool_prompt:
            return
        printing = self._is_printing()
        for lane in self.afc.lanes.values():
            prep = bool(getattr(lane, "prep_state", False))
            seen = self.prep_seen.get(lane.name)
            if seen is None:
                # First poll: remember what is loaded, never prompt at boot.
                self.prep_seen[lane.name] = (prep, None)
                if prep:
                    self.prompted_lanes.add(lane.name)
                continue
            was_prep, since = seen
            if not prep:
                self.prep_seen[lane.name] = (False, None)
                self.prompted_lanes.discard(lane.name)
                continue
            if not was_prep:
                self.prep_seen[lane.name] = (True, eventtime)
                continue
            if (lane.name in self.prompted_lanes or since is None
                    or eventtime - since < self.spool_prompt_delay):
                continue
            if not self._lane_loaded(lane):
                continue  # AFC is still loading it
            self.prompted_lanes.add(lane.name)
            if getattr(lane, "spool_id", None):
                continue  # spool already known (scanner, remember_spool, ...)
            if printing and not self.spool_prompt_while_printing:
                continue
            if getattr(self.afc, "spoolman", None) in (None, False, ""):
                continue  # Spoolman is not configured in AFC
            self.picking_since = eventtime
            self._spool_menu(lane, 0, "New spool in %s - which one is it?" % lane.name)

    def _watch_low_weight(self):
        if self.low_weight <= 0:
            return
        current = self._current_lane_name()
        for lane in self.afc.lanes.values():
            weight = float(getattr(lane, "weight", 0) or 0)
            if weight > self.low_weight + 25 or not self._lane_loaded(lane):
                self.low_warned.discard(lane.name)
                continue
            if weight <= 0 or lane.name in self.low_warned or lane.name != current:
                continue
            self.low_warned.add(lane.name)
            backup = self.resolve_backup(lane)
            msg = "%s is low: about %.0f g left." % (lane.name, weight)
            msg += (" Backup lane: %s." % backup.name) if backup else " No backup lane is set."
            self._info(msg)
            if self.low_weight_action == "prompt":
                self._show_prompt("Low filament", [msg],
                                  [("Set backup lane", "AFC_SUITE_BACKUP_MENU LANE=%s" % lane.name,
                                    "primary")],
                                  footer=[("OK", "AFC_SUITE_DISMISS", "secondary")])

    def _watch_print_state(self):
        if self.print_stats is None:
            return
        try:
            status = self.print_stats.get_status(self.reactor.monotonic())
        except Exception:
            return
        state = status.get("state")
        previous, self.last_print_state = self.last_print_state, state
        if state != "printing":
            if (previous in ("printing", "paused")
                    and state in ("complete", "cancelled", "error", "standby")):
                self.print_tools = set()
                self.awaiting_lane = None
                for name in list(self.tails):
                    lane = self._lane(name)
                    if lane is not None:
                        self._end_tail(lane)
            return
        if previous in (None, "printing", "paused"):
            return  # resumed, or module started mid-print
        filename = status.get("filename")
        if filename:
            # Also with the check switched off: backup lanes have to stay clear of
            # the lanes this print uses.
            self._check_file(filename, self.print_check_action if self.print_check else None,
                             starting=True)

    def _still_printing(self, filename):
        try:
            status = self.print_stats.get_status(self.reactor.monotonic())
        except Exception:
            return False
        return status.get("state") in ("printing", "paused") and status.get("filename") == filename

    def _check_file(self, filename, action, starting=False):
        def done(result, error):
            if starting and not self._still_printing(filename):
                return  # cancelled before Moonraker answered: nothing left to pause
            if (error or not isinstance(result, dict)) and action is None:
                self._debug("no metadata for %s (%s)" % (filename, error))
                return
            if error or not isinstance(result, dict):
                self._info("Print check skipped: no metadata for %s (%s)" % (filename, error))
                return
            self._evaluate_check(filename, result, action, starting)
        self.moonraker.request("GET", "/server/files/metadata",
                               query={"filename": filename}, callback=done)

    def evaluate_requirements(self, weights):
        """Compare per-tool grams from the slicer with what the lanes hold.

        Returns (problems, notes, used_tools)."""
        problems, notes, used = [], [], set()
        tool_cmds = getattr(self.afc, "tool_cmds", {}) or {}
        margin = 1.0 + self.print_check_margin / 100.0
        lanes = {}      # lane name -> [lane, its tools, grams they need together]
        for index, grams in enumerate(weights or []):
            try:
                grams = float(grams)
            except (TypeError, ValueError):
                continue
            if grams <= 0:
                continue
            tool = "T%d" % index
            used.add(tool)
            lane = self._lane(tool_cmds.get(tool))
            if lane is None:
                problems.append("%s needs %.0f g but is not mapped to a lane." % (tool, grams))
                continue
            entry = lanes.setdefault(lane.name, [lane, [], 0.0])
            entry[1].append(tool)
            entry[2] += grams
        taken = {}      # lane name -> grams of it that already back up another lane
        for lane, tools, grams in lanes.values():
            tool = "+".join(tools)
            if not self._lane_loaded(lane):
                problems.append("%s (%s) needs %.0f g but the lane is empty."
                                % (tool, lane.name, grams))
                continue
            have = float(getattr(lane, "weight", 0) or 0)
            if have <= 0:
                notes.append("%s (%s): remaining weight unknown." % (tool, lane.name))
                continue
            need = grams * margin
            if have >= need:
                continue
            extra, chain = 0.0, []
            if self.print_check_use_backup:
                seen = {lane.name}
                cur = lane
                while have + extra < need:
                    nxt = self.resolve_backup(cur, exclude=seen, used_tools=used)
                    if nxt is None or nxt.name in seen:
                        break
                    seen.add(nxt.name)
                    chain.append(nxt.name)
                    left = max(0.0, float(getattr(nxt, "weight", 0) or 0) - taken.get(nxt.name, 0.0))
                    part = min(left, need - have - extra)
                    taken[nxt.name] = taken.get(nxt.name, 0.0) + part
                    extra += part
                    cur = nxt
            if have + extra >= need - 0.001:
                notes.append("%s (%s) has %.0f g of %.0f g needed; it will continue on %s."
                             % (tool, lane.name, have, grams, ", ".join(chain)))
            else:
                problems.append("%s (%s) has %.0f g but the print needs %.0f g%s."
                                % (tool, lane.name, have, grams,
                                   (" (plus %.0f g on backup lanes)" % extra) if chain else ""))
        return problems, notes, used

    @staticmethod
    def _used_tools(meta):
        """Tool numbers the file uses, from newer Moonraker versions. [] if it doesn't say."""
        tools = meta.get("referenced_tools")
        if not isinstance(tools, (list, tuple)):
            return []
        return sorted({int(t) for t in tools if str(t).isdigit()})

    def _evaluate_check(self, filename, meta, action, starting=False):
        weights = meta.get("filament_weights")
        tools = self._used_tools(meta)
        total = meta.get("filament_weight_total")
        if not weights and total and len(tools) <= 1:
            # Only the total is known: it belongs to the one tool that is used.
            weights = [0] * (tools[0] if tools else 0) + [total]
        problems, notes, used = self.evaluate_requirements(weights)
        if not weights and len(tools) > 1:
            used = {"T%d" % t for t in tools}
            notes.append("%s doesn't say how much filament each tool needs, so that isn't checked."
                         % filename)
        if starting:   # checking some other file by hand says nothing about the print that's running
            self.print_tools = used
        if action is None:
            return
        for note in notes:
            self._info(note)
        if not problems:
            self.last_check = "ok: %s" % filename
            if weights:
                self._info("Filament check passed for %s." % filename)
            return
        self.last_check = "; ".join(problems)
        for problem in problems:
            self._info("Filament check: " + problem)
        if action == "notify":
            return
        if action in ("pause", "prompt"):
            self.reactor.register_callback(
                lambda e: self.gcode.run_script("PAUSE"))
        if action == "prompt":
            self._show_prompt("Not enough filament", problems,
                              [("Resume anyway", "AFC_SUITE_DISMISS ACTION=RESUME", "warning"),
                               ("Cancel print", "AFC_SUITE_DISMISS ACTION=CANCEL", "error")],
                              columns=2)

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------
    def _update_status_cache(self):
        lanes = {}
        for lane in self.afc.lanes.values():
            backup = None
            try:
                backup = self.resolve_backup(lane)
            except Exception:
                pass
            lanes[lane.name] = {
                "object": getattr(lane, "fullname", "AFC_stepper %s" % lane.name),
                "backup": getattr(lane, "runout_lane", None),
                "backup_effective": backup.name if backup else None,
                "tailout": self._tailout_allowed(lane),
                "low": lane.name in self.low_warned,
            }
        self.status_cache = {"lanes": lanes}

    def get_status(self, eventtime=None):
        tails = {}
        for name, tail in self.tails.items():
            tails[name] = {"mm": round(tail.consumed(self._e_pos()), 1),
                           "swapping": tail.swapping}
        return {
            "version": SUITE_VERSION,
            "active": self.active,
            "guard": self.guard_reason,
            "afc_version": self.afc_version,
            "tailout": bool(self.active and self.tailout_enabled),
            "tailing": tails,
            "backup_auto": self.backup_auto,
            "low_weight_warning": self.low_weight,
            "lanes": self.status_cache.get("lanes", {}),
            "last_event": self.last_event,
            "last_check": self.last_check,
        }

    # ------------------------------------------------------------------
    # G-code commands
    # ------------------------------------------------------------------
    def _need_lane(self, gcmd, key="LANE"):
        name = gcmd.get(key, None)
        lane = self._lane(name)
        if lane is None:
            raise gcmd.error("Unknown lane '%s'" % name)
        return lane

    def cmd_STATUS(self, gcmd):
        lines = ["AFC Spool Suite %s - %s" % (
            SUITE_VERSION, "active" if self.active else "disabled (%s)" % self.guard_reason)]
        if self.active:
            lines.append("Finish-the-spool runout: %s, backup auto: %s"
                         % ("on" if self.tailout_enabled else "off", self.backup_auto))
            self._update_status_cache()
            for name, info in self.status_cache["lanes"].items():
                lane = self._lane(name)
                lines.append("  %s: %s %s %.0fg, backup %s (effective %s)%s" % (
                    name, lane.material or "-", lane.color or "-",
                    float(getattr(lane, "weight", 0) or 0),
                    info["backup"] or "auto/none", info["backup_effective"] or "none",
                    " [finishing]" if name in self.tails else ""))
        gcmd.respond_info("\n".join(lines))

    def cmd_SET_BACKUP(self, gcmd):
        lane = self._need_lane(gcmd)
        value = gcmd.get("BACKUP", "AUTO").strip()
        if value.upper() in NONE_WORDS or value.upper() == "AUTO":
            lane.runout_lane = None
            self._set_no_auto_backup(lane, value.upper() != "AUTO")
        else:
            other = self._lane(value)
            if other is None or other is lane:
                raise gcmd.error("Invalid backup lane '%s'" % value)
            lane.runout_lane = other.name
            self._set_no_auto_backup(lane, False)
        self.afc.save_vars()
        self._close_prompt()
        self._update_status_cache()
        backup = self.resolve_backup(lane)
        gcmd.respond_info("%s backup: %s (now resolves to %s)" % (
            lane.name, lane.runout_lane or value.upper(), backup.name if backup else "none"))

    def cmd_BACKUP_MENU(self, gcmd):
        self._backup_menu(self._need_lane(gcmd))

    def cmd_SPOOL_MENU(self, gcmd):
        lane = self._need_lane(gcmd)
        self._spool_menu(lane, gcmd.get_int("PAGE", 0, minval=0))

    def cmd_ASSIGN(self, gcmd):
        lane = self._need_lane(gcmd)
        spool_id = gcmd.get_int("SPOOL_ID", minval=1)
        self._close_prompt()
        self.gcode.run_script_from_command(
            "SET_SPOOL_ID LANE=%s SPOOL_ID=%d" % (lane.name, spool_id))
        gcmd.respond_info("Spool %d assigned to %s" % (spool_id, lane.name))

    def cmd_TAILOUT(self, gcmd):
        self.tailout_enabled = bool(gcmd.get_int("ENABLE", 1, minval=0, maxval=1))
        gcmd.respond_info("Finish-the-spool runout %s"
                          % ("enabled" if self.tailout_enabled else "disabled"))

    def cmd_CHECK_PRINT(self, gcmd):
        filename = gcmd.get("FILENAME", None)
        if not filename and self.print_stats is not None:
            filename = self.print_stats.get_status(self.reactor.monotonic()).get("filename")
        if not filename:
            raise gcmd.error("FILENAME is required")
        self._check_file(filename, "notify")
        gcmd.respond_info("Checking %s..." % filename)

    def cmd_RESUME_WITH(self, gcmd):
        new = self._need_lane(gcmd)
        if not self._lane_loaded(new):
            raise gcmd.error("%s has no filament loaded" % new.name)
        empty = self._lane(gcmd.get("EMPTY", self.awaiting_lane))
        if empty is None:
            raise gcmd.error("No lane is waiting for a replacement (use EMPTY=<lane>)")
        self._close_prompt()
        if not self._load_replacement(empty, new, gcmd, resume=False):
            return
        self.awaiting_lane = None
        gcmd.respond_info("%s loaded in place of %s. Press RESUME to continue the print."
                          % (new.name, empty.name))
        self._show_prompt("%s loaded" % new.name,
                          ["The leftover filament was purged. Check the nozzle, then resume."],
                          [("Resume print", "AFC_SUITE_DISMISS ACTION=RESUME", "primary")],
                          footer=[("Close", "AFC_SUITE_DISMISS", "secondary")], columns=1)

    def cmd_MENU(self, gcmd):
        if self.afc is None:
            raise gcmd.error("AFC is not available")
        name = gcmd.get("LANE", None)
        if not name:
            self._main_menu()
            return
        lane = self._need_lane(gcmd)
        page = gcmd.get("PAGE", "").lower()
        if page == "material":
            self._material_menu(lane)
        elif page == "color":
            self._color_menu(lane)
        else:
            self._lane_menu(lane)

    def cmd_DISMISS(self, gcmd):
        self._close_prompt()
        action = gcmd.get("ACTION", "").upper()
        if action == "RESUME":
            self.gcode.run_script_from_command("RESUME")
        elif action == "CANCEL":
            self.gcode.run_script_from_command("CANCEL_PRINT")


def load_config(config):
    return AFCSuite(config)
