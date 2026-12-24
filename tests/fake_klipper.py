"""Minimal stand-ins for Klipper and AFC objects, enough to exercise afc_suite.

Attribute and method names mirror AFC-Klipper-Add-On so the guard in
afc_suite sees a compatible AFC.
"""
import enum


class FakeTimer:
    def __init__(self, callback, waketime):
        self.callback = callback
        self.waketime = waketime


class FakeReactor:
    NEVER = 9999999999.0

    def __init__(self):
        self.now = 100.0
        self.timers = []
        self.callbacks = []

    def monotonic(self):
        return self.now

    def register_timer(self, callback, waketime=NEVER):
        t = FakeTimer(callback, waketime)
        self.timers.append(t)
        return t

    def unregister_timer(self, timer):
        if timer in self.timers:
            self.timers.remove(timer)

    def register_callback(self, callback, waketime=0):
        self.callbacks.append(callback)

    def register_async_callback(self, callback, waketime=0):
        self.callbacks.append(callback)

    def advance(self, seconds=0.25):
        """Move time forward, firing due timers and queued callbacks."""
        self.now += seconds
        self.run_callbacks()
        for t in list(self.timers):
            if t in self.timers and t.waketime <= self.now:
                t.waketime = t.callback(self.now)
                if t.waketime >= self.NEVER and t in self.timers:
                    self.timers.remove(t)
        self.run_callbacks()

    def run_callbacks(self):
        while self.callbacks:
            cb = self.callbacks.pop(0)
            cb(self.now)


class CommandError(Exception):
    pass


class FakeGCmd:
    def __init__(self, params):
        self.params = {k.upper(): str(v) for k, v in params.items()}
        self.responses = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, minval=None, maxval=None):
        if name not in self.params:
            if default is None:
                raise CommandError("missing %s" % name)
            return default
        return int(self.params[name])

    def respond_info(self, msg):
        self.responses.append(msg)

    def error(self, msg):
        return CommandError(msg)


class FakeGCode:
    def __init__(self):
        self.commands = {}
        self.info = []
        self.raw = []
        self.scripts = []

    def register_command(self, name, func, desc=None):
        self.commands[name] = func

    def respond_info(self, msg):
        self.info.append(msg)

    def respond_raw(self, msg):
        self.raw.append(msg)

    def run_script(self, script):
        self.scripts.append(script)

    def run_script_from_command(self, script):
        self.scripts.append(script)

    def run(self, line):
        parts = line.split()
        params = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
        gcmd = FakeGCmd(params)
        self.commands[parts[0]](gcmd)
        return gcmd

    def prompts(self):
        return [r for r in self.raw if "action:prompt" in r]


class FakeConfig:
    def __init__(self, printer, values=None, name="afc_suite"):
        self.printer = printer
        self.values = values or {}
        self.name = name

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.name

    def get(self, key, default=None):
        return str(self.values.get(key, default)) if key in self.values else default

    def getboolean(self, key, default=None):
        v = self.values.get(key, default)
        if isinstance(v, str):
            return v.lower() in ("1", "true", "yes", "on")
        return bool(v)

    def getfloat(self, key, default=None, minval=None, maxval=None):
        return float(self.values.get(key, default))

    def getint(self, key, default=None, minval=None, maxval=None):
        return int(self.values.get(key, default))

    def getchoice(self, key, choices, default=None):
        v = self.values.get(key, default)
        return choices[v]


class FakeToolhead:
    def __init__(self):
        self.e = 0.0

    def get_position(self):
        return [0.0, 0.0, 0.0, self.e]


class FakePrintStats:
    def __init__(self):
        self.state = "standby"
        self.filename = ""

    def get_status(self, eventtime):
        return {"state": self.state, "filename": self.filename}


class FakePrinter:
    def __init__(self, tmpdir):
        self.reactor = FakeReactor()
        self.gcode = FakeGCode()
        self.objects = {"gcode": self.gcode, "toolhead": FakeToolhead(),
                        "print_stats": FakePrintStats()}
        self.handlers = {}
        self.tmpdir = tmpdir

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=Exception):
        if name in self.objects:
            return self.objects[name]
        if default is Exception:
            raise KeyError(name)
        return default

    def register_event_handler(self, event, cb):
        self.handlers.setdefault(event, []).append(cb)

    def send_event(self, event):
        for cb in self.handlers.get(event, []):
            cb()

    def get_start_args(self):
        return {"config_file": str(self.tmpdir / "printer.cfg")}


# --------------------------------------------------------------------------
# AFC stand-ins
# --------------------------------------------------------------------------
class AFCLaneState(str, enum.Enum):
    NONE = "None"
    LOADED = "Loaded"
    TOOLED = "Tooled"
    INFINITE_RUNOUT = "Infinite Runout"


class FakePauseResume:
    def __init__(self, log):
        self.log = log

    def send_pause_command(self):
        self.log.append("pause")

    def send_resume_command(self):
        self.log.append("resume")


class FakeError:
    def __init__(self, log, afc=None):
        self.pause_resume = FakePauseResume(log)
        self.log = log
        self.afc = afc

    def AFC_error(self, msg, pause=True, stack_name=None, *, gcmd):
        self.log.append(("AFC_error", msg, pause))
        if pause and self.afc is not None:
            self.afc.error_state = True   # AFC saves position and runs PAUSE
            self.log.append("PAUSE macro")


class FakeFunction:
    def __init__(self, afc):
        self.afc = afc
        self.printing = True
        self.paused = False

    def is_printing(self, check_movement=False):
        return self.printing

    def is_paused(self):
        return self.paused


class FakeBuffer:
    def __init__(self):
        self.fault = True

    def disable_fault_sensitivity(self):
        self.fault = False

    def restore_fault_sensitivity(self):
        self.fault = True


class FakeHub:
    def __init__(self):
        self.state = True
        self.afc_bowden_length = 1200.0


class FakeExtruder:
    def __init__(self, name="extruder", tool_start="EBB:PD0"):
        self.name = name
        self.tool_start = tool_start
        self.fila_tool_start = object() if tool_start not in (None, "buffer") else None
        self.tool_start_state = True
        self.lane_loaded = None
        self.leds = []

    def is_standalone(self):
        return False

    def set_print_leds(self, state, quiet=False):
        self.leds.append(state)


class FakeUnit:
    def __init__(self, log):
        self.log = log

    def lane_not_ready(self, lane, gcmd):
        self.log.append(("not_ready", lane.name))

    def lane_tool_loaded(self, lane, gcmd):
        self.log.append(("tool_loaded", lane.name))


class FakeLane:
    def __init__(self, afc, name, material="PLA", color="#FF0000", weight=500.0,
                 tmap="T0", extruder=None, hub=None, log=None):
        self.afc = afc
        self.name = name
        self.fullname = "AFC_stepper %s" % name
        self.material = material
        self.color = color
        self.weight = weight
        self.map = tmap
        self.prep_state = True
        self._load = True
        self.status = AFCLaneState.LOADED
        self.tool_loaded = False
        self.runout_lane = None
        self.spool_id = None
        self.extruder_obj = extruder
        self.hub_obj = hub
        self.buffer_obj = FakeBuffer()
        self.unit_obj = FakeUnit(log)
        self.log = log
        self.synced = False

    @property
    def raw_load_state(self):
        return self._load

    @property
    def load_state(self):
        return self._load

    # Methods AFC calls / afc_suite replaces
    def _perform_infinite_runout(self, gcmd):
        self.log.append(("stock_infinite", self.name, self.runout_lane))

    def _perform_pause_runout(self, gcmd):
        self.log.append(("stock_pause", self.name))

    def set_tool_unloaded(self, normal_toolchange=False, *, gcmd):
        self.tool_loaded = False
        self.extruder_obj.lane_loaded = None
        self.status = AFCLaneState.NONE
        self.log.append(("tool_unloaded", self.name))

    def set_unloaded(self, gcmd):
        self.tool_loaded = False
        self.status = AFCLaneState.NONE
        self.material = ""
        self.color = ""
        self.log.append(("unloaded", self.name))

    def disable_buffer(self):
        self.log.append(("disable_buffer", self.name))

    def unsync_to_extruder(self, update_current=True, *, gcmd):
        self.synced = False
        self.log.append(("unsync", self.name))


class FakeAFC:
    def __init__(self):
        self.log = []
        self.lanes = {}
        self.function = FakeFunction(self)
        self.error = FakeError(self.log, self)
        self.tool_cmds = {}
        self.spoolman = "http://spoolman:7912"
        self.error_state = False
        self.in_toolchange = False
        self.number_of_toolchanges = 0
        self.current_toolchange = -1

    @property
    def current(self):
        for lane in self.lanes.values():
            if lane.tool_loaded:
                return lane.name
        return None

    def add_lane(self, name, **kw):
        lane = FakeLane(self, name, log=self.log, **kw)
        self.lanes[name] = lane
        for t in [m.strip() for m in str(lane.map).split(",") if m.strip()]:
            self.tool_cmds[t] = name
        return lane

    def save_pos(self):
        self.log.append("save_pos")

    def restore_pos(self):
        self.log.append("restore_pos")

    def save_vars(self):
        pass

    def run_script(self, script, gcmd):
        self.log.append(("script", script))

    def CHANGE_TOOL(self, cur_lane, purge_length=None, restore_pos=True,
                    new_extruder_temp=None, *, gcmd):
        self.log.append(("CHANGE_TOOL", cur_lane.name, purge_length, restore_pos,
                         cur_lane.status))
        cur_lane.tool_loaded = True
        cur_lane.status = AFCLaneState.TOOLED
        cur_lane.extruder_obj.lane_loaded = cur_lane.name


class FakeMacro:
    def __init__(self, variables):
        self.variables = variables
