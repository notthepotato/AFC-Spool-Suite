#!/usr/bin/env python3
"""Does the suite still fit the newest AFC-Klipper-Add-On and KlipperScreen?

    python3 scripts/check_upstream.py path/to/AFC-Klipper-Add-On [path/to/KlipperScreen]

The suite checks AFC when Klipper starts and switches itself off if something it
needs is gone. This finds that out before printers do: it reads the sources
(nothing is run) and looks for everything the suite uses. GitHub Actions runs it
every week against both projects' current code.
"""
import ast
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBLEMS = []


def problem(text):
    PROBLEMS.append(text)
    print("  X " + text)


def parse(path):
    with open(path, encoding="utf-8") as f:
        return ast.parse(f.read(), path)


def suite_constant(name):
    for node in parse(os.path.join(ROOT, "klipper", "afc_suite.py")).body:
        if isinstance(node, ast.Assign) and node.targets[0].id == name:
            return ast.literal_eval(node.value)
    raise SystemExit("afc_suite.py has no %s" % name)


class Class:
    """A class's methods, properties and the attributes it sets on itself, with its parents' in the same project."""

    def __init__(self, folder, name):
        self.name, self.methods, self.attrs = name, {}, set()
        classes = {}
        for d, _dirs, files in os.walk(folder):
            for f in files:
                if f.endswith(".py"):
                    try:
                        body = parse(os.path.join(d, f)).body
                    except SyntaxError:
                        continue
                    classes.update({n.name: n for n in body if isinstance(n, ast.ClassDef)})
        if name not in classes:
            problem("there's no class %s any more" % name)
            return
        todo = [name]
        while todo:
            node = classes.get(todo.pop(0))
            if node is None:
                continue
            todo += [b.id for b in node.bases if isinstance(b, ast.Name)]
            for n in ast.walk(node):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.methods.setdefault(n.name, n)
                elif (isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
                      and isinstance(n.value, ast.Name) and n.value.id == "self"):
                    self.attrs.add(n.attr)

    def needs(self, *names):
        for n in names:
            if n not in self.methods and n not in self.attrs:
                problem("%s has no %s" % (self.name, n))

    def takes(self, method, *args):
        """The suite calls self.method with these named arguments."""
        node = self.methods.get(method)
        if node is None:
            problem("%s has no %s()" % (self.name, method))
            return
        have = {a.arg for a in node.args.args + node.args.kwonlyargs}
        for a in args:
            if a not in have and node.args.kwarg is None:
                problem("%s.%s() doesn't take %s=" % (self.name, method, a))


def check_afc(folder):
    extras = os.path.join(folder, "extras")
    with open(os.path.join(extras, "AFC.py"), encoding="utf-8") as f:
        version = re.search(r'AFC_VERSION\s*=\s*"([^"]+)"', f.read())
    print("AFC %s" % (version.group(1) if version else "(version unknown)"))
    afc = Class(extras, "afc")
    afc.needs(*suite_constant("AFC_REQUIRED_ATTRS"), "current", "error_state", "in_toolchange",
              "number_of_toolchanges", "current_toolchange")
    afc.takes("CHANGE_TOOL", "purge_length", "restore_pos", "gcmd")
    afc.takes("run_script", "gcmd")
    lane = Class(extras, "AFCLane")
    lane.needs(*suite_constant("LANE_REQUIRED_ATTRS"), "load_state", "tool_loaded", "hub_obj", "buffer_obj", "map",
               "spool_id", "dist_hub")
    for m in ("_perform_infinite_runout", "_perform_pause_runout", "set_unloaded"):
        lane.takes(m, "gcmd")
    lane.takes("set_tool_unloaded", "normal_toolchange", "gcmd")
    lane.takes("unsync_to_extruder", "gcmd")
    Class(extras, "afcFunction").needs("is_printing", "is_paused")
    Class(extras, "afcError").needs("AFC_error", "pause_resume")
    Class(extras, "AFCExtruder").needs("tool_start", "tool_start_state", "is_standalone")
    Class(extras, "afc_hub").needs("state", "afc_bowden_length")
    Class(extras, "AFCBuffer").needs("disable_fault_sensitivity", "restore_fault_sensitivity")
    commands = set()
    for d, _dirs, files in os.walk(folder):
        for f in files:
            if f.endswith((".py", ".cfg")):
                with open(os.path.join(d, f), encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
                commands.update(re.findall(r"def cmd_(\w+)\(", text))
                commands.update(re.findall(r"\[gcode_macro (\w+)\]", text))
                commands.update(re.findall(r"register_\w*command\(\s*['\"](\w+)", text))
    for c in ("AFC_SWAP_MAPPING", "SET_SPOOL_ID", "SET_MATERIAL", "SET_COLOR", "SET_RUNOUT", "LANE_UNLOAD", "CHANGE_TOOL"):
        if c not in commands:
            problem("AFC has no %s command any more" % c)


def check_klipperscreen(folder):
    print("KlipperScreen")
    panel = Class(os.path.join(folder, "ks_includes"), "ScreenPanel")
    panel.takes("__init__", "screen", "title")
    with open(os.path.join(ROOT, "klipperscreen", "panels", "afc_suite.py"), encoding="utf-8") as f:
        ours = f.read()
    gtk = Class(os.path.join(folder, "ks_includes"), "KlippyGtk")
    gtk.needs(*sorted(set(re.findall(r"self\._gtk\.(\w+)", ours))))
    screen = Class(folder, "KlipperScreen")
    screen.needs(*sorted(set(re.findall(r"self\._screen\.(\w+)", ours)) - {"_ws", "base_css", "get_toplevel"}))


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    check_afc(sys.argv[1])
    if len(sys.argv) > 2:
        check_klipperscreen(sys.argv[2])
    if PROBLEMS:
        sys.exit("%d things the suite uses have changed" % len(PROBLEMS))
    print("Everything the suite uses is there.")


if __name__ == "__main__":
    main()
