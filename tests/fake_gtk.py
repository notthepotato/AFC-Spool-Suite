"""Stand-ins for gi.repository (Gtk/GLib/Gdk/Pango) and KlipperScreen's
ScreenPanel, so the KlipperScreen panel's logic can run without a display."""
import builtins
import html
import sys
import types


class _Ctx:
    def __init__(self):
        self.classes = set()

    def add_class(self, c):
        self.classes.add(c)

    def remove_class(self, c):
        self.classes.discard(c)


class Widget:
    def __init__(self, *args, **kwargs):
        self._children = []
        self.label = kwargs.get("label")
        self.markup = None
        self._style = _Ctx()
        self._signals = {}
        self.visible_child = None
        self.named = {}

    # containers
    def add(self, child):
        self._children.append(child)

    def pack_start(self, child, *args):
        self._children.append(child)

    def attach(self, child, *args):
        self._children.append(child)

    def remove(self, child):
        self._children.remove(child)

    def get_children(self):
        return list(self._children)

    # stack
    def add_named(self, child, name):
        self.named[name] = child
        if self.visible_child is None:
            self.visible_child = name

    def set_visible_child_name(self, name):
        assert name in self.named, name
        self.visible_child = name

    def get_visible_child_name(self):
        return self.visible_child

    # signals / labels / style
    def connect(self, signal, callback, *args):
        self._signals[signal] = (callback, args)

    def click(self):
        callback, args = self._signals["clicked"]
        callback(self, *args)

    def get_style_context(self):
        return self._style

    def set_text(self, text):
        self.label = text

    def set_markup(self, markup):
        self.markup = markup

    def set_label(self, text):
        self.label = text

    def get_allocated_width(self):
        return 100

    def get_allocated_height(self):
        return 100

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: None


def walk(widget):
    yield widget
    for child in getattr(widget, "_children", []):
        yield from walk(child)
    for child in getattr(widget, "named", {}).values():
        yield from walk(child)


def find_buttons(widget):
    out = []
    for w in walk(widget):
        if "clicked" in getattr(w, "_signals", {}):
            out.append(w)
    return out


def button_text(button):
    texts = []
    for w in walk(button):
        if w.label:
            texts.append(str(w.label))
    return " ".join(texts)


class _Enum:
    def __getattr__(self, name):
        return name


def install():
    gtk = types.SimpleNamespace(
        Box=Widget, Label=Widget, Button=Widget, Grid=Widget, DrawingArea=Widget,
        Stack=Widget, ScrolledWindow=Widget,
        CssProvider=Widget,
        StyleContext=types.SimpleNamespace(add_provider_for_screen=lambda *a: None),
        Orientation=_Enum(), Align=_Enum(), PositionType=_Enum(), ReliefStyle=_Enum(),
        StackTransitionType=_Enum(), Justification=_Enum(),
        ResponseType=types.SimpleNamespace(OK=-5, CANCEL=-6),
        STYLE_PROVIDER_PRIORITY_FALLBACK=1,
    )
    glib = types.SimpleNamespace(
        timeout_add=lambda ms, fn, *a: 42, source_remove=lambda i: None,
        idle_add=lambda fn, *a, **k: fn(*a),
        markup_escape_text=lambda t: html.escape(str(t)))
    gdk = types.SimpleNamespace(Screen=types.SimpleNamespace(get_default=lambda: None))
    pango = types.SimpleNamespace(EllipsizeMode=_Enum())
    repo = types.ModuleType("gi.repository")
    repo.Gtk, repo.GLib, repo.Gdk, repo.Pango = gtk, glib, gdk, pango
    gi = types.ModuleType("gi")
    gi.require_version = lambda *a: None
    gi.repository = repo
    sys.modules["gi"] = gi
    sys.modules["gi.repository"] = repo

    ks = types.ModuleType("ks_includes")
    sp = types.ModuleType("ks_includes.screen_panel")

    class ScreenPanel:
        def __init__(self, screen, title, **kwargs):
            self._screen = screen
            self._printer = screen.printer
            self._gtk = screen.gtk
            self.title = title
            self.content = Widget()
    sp.ScreenPanel = ScreenPanel
    sys.modules["ks_includes"] = ks
    sys.modules["ks_includes.screen_panel"] = sp
    builtins._ = lambda s: s


class FakeKSGtk:
    font_size = 20
    content_width = 720

    def __init__(self):
        self.dialogs = []

    def ScrolledWindow(self, *a, **k):
        return Widget()

    def Button(self, image_name=None, label=None, style=None, scale=None, position=None,
               lines=2):
        b = Widget(label=label)
        b.icon = image_name
        return b

    def Dialog(self, title, buttons, content, callback=None, *args):
        d = Widget()
        self.dialogs.append((d, callback, args, buttons))
        return d

    def remove_dialog(self, dialog, *args):
        pass


class FakeWS:
    def __init__(self):
        self.sent = []

    def send_method(self, method, params=None, callback=None, *args):
        self.sent.append((method, params, callback))
        return True


class FakeSpoolmanAPI:
    def __init__(self, spools):
        self.spools = spools

    def load_all_spools(self, allow_archived=False, callback=None):
        callback(self.spools)


class FakeKSPrinter:
    spoolman = True

    def __init__(self, sections):
        self.sections = sections

    def get_config_section(self, name):
        return self.sections.get(name)

    def get_config_section_list(self, search=""):
        return [s for s in self.sections if s.startswith(search)]


class FakeScreen:
    vertical_mode = False

    def __init__(self, sections, spools):
        self.printer = FakeKSPrinter(sections)
        self.gtk = FakeKSGtk()
        self._ws = FakeWS()
        self.spoolman_api = FakeSpoolmanAPI(spools)
        self.actions = []
        self.popups = []

    def _send_action(self, widget, method, params):
        self.actions.append((method, params))

    def show_popup_message(self, msg, level=3):
        self.popups.append(msg)
