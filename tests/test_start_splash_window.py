#!/usr/bin/env python3
"""
tests/test_start_splash_window.py

The splash window program 'scripts/toshy-start-splash.py' on its own, with stand-in toolkit
modules that record every call (no display is used):

  - The Tk backend: an ordinary managed window (no override-redirect), not resizable, of
    type 'dialog' and kept above, set before it is mapped; key presses are swallowed; the
    window manager's close and a click close it; centred on the primary monitor from
    'xrandr --listmonitors' (a stand-in answer).
  - The GTK4 backend (stand-in 'gi'): a window that is not resizable, swallows key presses,
    closes on a click or its close button, says 'shown' once mapped. The stand-in gives
    Gtk, Gdk and GLib only as imported submodules of 'gi.repository', like PyGObject; and
    with the real PyGObject ('/usr/bin/python3', skipped without GTK 4 typelibs), in a
    child with no display, no runtime folder content and no bus, the backend gets as far
    as the display check (no window can open there).
  - The choice: GTK4 first, Tk when GTK4 is missing or has no display, else no window
    (status 5) with one line naming why each was passed over, and no traceback.
  - The logic: the texts given on the command line; 'shown' in the status file; 'ready' and
    'failed' change the text and close after 2 s and 10 s (EOF after them does not close it
    sooner); 'starting' after an outcome goes back to the starting text, cancels the close
    and starts the hard limit again; 'stopped' (pipe open or not) and EOF close at once; a
    click writes 'closed'. Nothing else goes into the status file.
  - The application id and class (APP_ID, the desktop entry's name): GLib's program name
    before the GTK4 window is made, Tk's class name, and the entry in 'desktop-files/'.
  - Focus (Tk FocusIn/FocusOut, GTK4 'is-active') serves the click line only. On a desktop
    whose provider needs an activation (a stand-in answer), a
    window never focused for 2 s adds the click line and logs KWin's focus stealing level;
    the first click after the line does not close the window, whether the focus comes
    before it (GTK4: focus on the press, the click on the release) or after it; focus
    removes the line, a further click closes it. The stand-in Tk delivers a click as Tk
    does (the widget's binding, then its toplevel's), and a click on the text, the title,
    the frame or the bare window counts once. Focused in time, or another desktop: no
    line. The compositor list is held equal to the names the keymapper's provider registry,
    resolved after every class is defined, gives to its wlroots provider.
  - Dark or light: the stored 'gui_theme_mode' when it is light or dark, drawn before the
    window shows and with no portal read; else the window opens at once in the toolkit's
    own colours and the portal's 'color-scheme' (stand-in 'busctl'/'gdbus' answers: dark,
    light, no preference, the older 'Read', no portal, garbage, an unknown value, a hang,
    no bus, no tool), read in the background, switches it when it comes (late, or never:
    one log line each). Each backend draws the splash's own palette (Tk's widget options;
    GTK4 a style sheet at application priority on its window class, parsed by the real GTK
    where present, and 'gtk-interface-color-scheme' where GTK has it, never the deprecated
    prefer-dark setting, checked against the real GTK's typelib). The palettes' text has a
    contrast of at least 7:1.
"""
__version__ = '20261223'

import os
import re
import sys
import json
import types
import pytest
import sqlite3
import subprocess
import importlib.util

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR     # noqa: E402

# Texts as the service passes them (their wording is pinned in 'test_start_notice_rules.py').
TEXT_STARTING = 'Starting.\nHands off for a moment.\nRemapping soon.'
TEXT_READY = 'Ready, with "quotes" and (parentheses).'
TEXT_FAILED = "Did not start. Run 'toshy-services-log'."
TEXTS = {'starting': TEXT_STARTING, 'ready': TEXT_READY, 'failed': TEXT_FAILED}
SPLASH_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-start-splash.py')


def _load():
    spec = importlib.util.spec_from_file_location('toshy_start_splash', SPLASH_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Clock:
    """Timers on a fake clock, shared by the stand-in toolkits."""

    def __init__(self):
        self.now = 0
        self.timers = []
        self.stopped = False
        self.on_tick = lambda: None

    def add(self, delay, callback):
        self.timers.append((self.now + delay, len(self.timers), callback))

    def run(self):
        steps = 0
        while not self.stopped and self.timers and steps < 10000:
            steps += 1
            self.timers.sort(key=lambda timer: timer[:2])
            when, _, callback = self.timers.pop(0)
            self.now = max(self.now, when)
            self.on_tick()
            if self.stopped:
                break
            callback()


class Recorder:
    """A widget that records every call it does not define."""

    def __init__(self, calls, *args, **kwargs):
        self.calls = calls
        self.options = dict(kwargs)
        self.initial = dict(kwargs)
        self.bindings = {}
        self.signals = {}

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)

        def record(*args, **kwargs):
            self.calls.append((name, args, kwargs))
        return record


def fake_tkinter(clock, calls, widgets, broken=False):
    module = types.SimpleNamespace()

    class TclError(Exception):
        pass

    class Widget(Recorder):
        def __init__(self, *args, **kwargs):
            super().__init__(calls, *args, **kwargs)
            self.parent = args[0] if args else None    # the master, as tkinter takes it
            widgets.append(self)

        def configure(self, **kwargs):
            self.options.update(kwargs)
            calls.append(('configure', (), kwargs))

        def bind(self, event, handler):
            self.bindings[event] = handler

        def toplevel(self):
            widget = self
            while not isinstance(widget, Tk):
                assert widget is not None, 'a widget with no toplevel'
                widget = widget.parent
            return widget

        def click(self):
            """A click as Tk delivers it: through the widget's bindtags, its own binding and
            then its toplevel's (once, for the toplevel itself), until one returns 'break' or
            the window is gone. The class and 'all' tags have no click bindings here."""
            root = self.toplevel()
            for widget in ((self,) if self is root else (self, root)):
                handler = widget.bindings.get('<Button-1>')
                if root.destroyed:
                    return
                if handler is not None and handler(None) == 'break':
                    return

    class Tk(Widget):
        def __init__(self, *args, **kwargs):
            if broken:
                raise TclError('no display name and no $DISPLAY environment variable')
            super().__init__(*args, **kwargs)
            self.mapped = False
            self.has_focus = False
            self.destroyed = False

        def focus_displayof(self):
            return self if self.has_focus else None

        def after(self, delay, callback):
            clock.add(delay, callback)

        def deiconify(self):
            self.mapped = True
            calls.append(('deiconify', (), {}))

        def winfo_viewable(self):
            return self.mapped

        def winfo_reqwidth(self):
            return 520

        def winfo_reqheight(self):
            return 130

        def winfo_screenwidth(self):
            return 4480

        def winfo_screenheight(self):
            return 1440

        def destroy(self):
            self.destroyed = True
            clock.stopped = True
            calls.append(('destroy', (), {}))

        def mainloop(self):
            clock.run()

    class PhotoImage(Widget):
        def width(self):
            return 512

        def subsample(self, *args):
            calls.append(('subsample', args, {}))
            return self

    module.TclError = TclError
    module.Tk = Tk
    module.Frame = Widget
    module.Label = Widget
    module.PhotoImage = PhotoImage
    return module


class FakeNamespaceImporter:
    """Imports 'fake_gi.repository.<name>' the way PyGObject's importer does: a namespace
    is an attribute of 'fake_gi.repository' only once it was imported as a submodule
    (the import machinery sets it on the parent), never before."""

    PREFIX = 'fake_gi.repository.'

    def __init__(self, namespaces):
        self.namespaces = namespaces

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith(self.PREFIX):
            return None
        if fullname[len(self.PREFIX):] not in self.namespaces:
            return None
        return importlib.util.spec_from_loader(fullname, self)

    def create_module(self, spec):
        return self.namespaces[spec.name[len(self.PREFIX):]]

    def exec_module(self, module):
        pass


def fake_gi(clock, calls, widgets, can_start=True, display=True, color_scheme=False,
            theme_name=None):
    """A stand-in 'gi' package whose 'gi.repository' gives Gtk, Gdk and GLib only as
    imported submodules, as the real one does. 'color_scheme': a GTK of 4.20 or later, with
    'gtk-interface-color-scheme'. 'theme_name': its 'gtk-theme-name'."""
    gi_module = types.ModuleType('fake_gi')
    gi_module.__path__ = []
    repository = types.ModuleType('fake_gi.repository')
    repository.__path__ = []
    gi_module.require_version = lambda name, version: calls.append(
        ('require_version', (name, version), {}))

    class Widget(Recorder):
        def __init__(self, *args, **kwargs):
            super().__init__(calls, *args, **kwargs)
            self.parent = args[0] if args else None    # the master, as tkinter takes it
            widgets.append(self)

        def connect(self, signal_name, handler):
            self.signals[signal_name] = handler

        def set_text(self, text):
            self.options['label'] = text
            calls.append(('set_text', (text,), {}))

    class Window(Widget):
        active = False

        def get_display(self):
            return types.SimpleNamespace(__gtype__=types.SimpleNamespace(name='GdkX11Display'))

        def get_property(self, name):
            assert name == 'is-active', name
            return self.active

        def present(self):
            calls.append(('present', (), {}))
            self.signals['map'](self)

        def destroy(self):
            calls.append(('destroy', (), {}))

    class Image(Widget):
        @staticmethod
        def new_from_file(path):
            return Image(file=path)

    class Settings(Widget):
        def get_property(self, name):
            assert name == 'gtk-theme-name', name
            return theme_name

    settings = Settings()
    widgets.remove(settings)
    settings_class = types.SimpleNamespace(get_default=lambda: settings)
    if color_scheme:
        settings_class.find_property = lambda name: (
            'pspec' if name == 'gtk-interface-color-scheme' else None)
    class CssProvider(Widget):
        def load_from_string(self, css):
            self.options['css'] = css
            calls.append(('load_from_string', (css,), {}))

    style_context = types.SimpleNamespace(
        add_provider_for_display=lambda display, provider, priority: calls.append(
            ('add_provider_for_display', (display, provider, priority), {})))
    gtk = types.SimpleNamespace(
        Settings=settings_class,
        init_check=lambda: can_start, Window=Window, Box=Widget, Label=Widget, Image=Image,
        EventControllerKey=Widget, GestureClick=Widget, CssProvider=CssProvider,
        StyleContext=style_context, STYLE_PROVIDER_PRIORITY_APPLICATION=600,
        Orientation=types.SimpleNamespace(HORIZONTAL='horizontal', VERTICAL='vertical'))
    if color_scheme:
        gtk.InterfaceColorScheme = types.SimpleNamespace(DEFAULT='scheme-default',
                                                         DARK='scheme-dark',
                                                         LIGHT='scheme-light')

    class MainLoop:
        def run(self):
            clock.run()

        def quit(self):
            clock.stopped = True

    def timeout_add(delay, callback):
        clock.add(delay, callback)
    namespaces = {
        'Gtk': gtk,
        'Gdk': types.SimpleNamespace(Display=types.SimpleNamespace(
            get_default=lambda: 'display' if display else None)),
        'GLib': types.SimpleNamespace(
            MainLoop=MainLoop, timeout_add=timeout_add,
            set_prgname=lambda name: calls.append(('set_prgname', (name,), {})),
            set_application_name=lambda name: calls.append(
                ('set_application_name', (name,), {})))}
    # A fresh importer and no namespace left imported from an earlier stand-in.
    sys.meta_path[:] = [finder for finder in sys.meta_path
                        if not isinstance(finder, FakeNamespaceImporter)]
    for name in [name for name in sys.modules if name.startswith('fake_gi.')]:
        del sys.modules[name]
    sys.meta_path.insert(0, FakeNamespaceImporter(namespaces))
    sys.modules['fake_gi'] = gi_module
    sys.modules['fake_gi.repository'] = repository
    return gi_module


XRANDR_ANSWER = ('Monitors: 2\n'
                 ' 0: +DP-1 1920/527x1080/296+0+0  DP-1\n'
                 ' 1: +*HDMI-A-1 2560/597x1440/336+1920+0  HDMI-A-1\n')


def _refuse_tkinter(name):
    raise ImportError(f"No module named '{name}'")


class Answer:
    def __init__(self, stdout='', returncode=0):
        self.stdout, self.returncode = stdout, returncode


def _run(tmp_path, monkeypatch, capsys, lines=b'', close_pipe=True, on_tick=None,
         toolkits=('tk',), broken=(), portal='v u 1', activation=None, kwin_level='1\n',
         color_scheme=False, writes=(), extra_args=(), portal_at=None, theme_name=None,
         gtk_theme=None):
    """Run main() with the stand-in toolkits named in 'toolkits' (in order); 'broken' ones
    fail to start. The portal's answer is there at once, or from 'portal_at' ms on the
    clock ('never': it never comes). 'theme_name' is GTK's 'gtk-theme-name', 'gtk_theme' the
    GTK_THEME variable (unset when None). Returns a namespace of what happened."""
    module = _load()
    clock, calls, widgets = Clock(), [], []
    if on_tick:
        clock.on_tick = lambda: on_tick(clock, widgets)
    backends = []
    for toolkit in toolkits:
        if toolkit == 'tk':
            backends.append(module.TkBackend(fake_tkinter(clock, calls, widgets,
                                                          broken='tk' in broken)))
        elif toolkit == 'gtk4':
            backends.append(module.Gtk4Backend(fake_gi(clock, calls, widgets,
                                                       can_start='gtk4' not in broken,
                                                       display='no-display' not in broken,
                                                       color_scheme=color_scheme,
                                                       theme_name=theme_name)))
        elif toolkit == 'missing-gtk4':
            backends.append(module.Gtk4Backend())
            real_import = module.importlib.import_module
            monkeypatch.setattr(module.importlib, 'import_module',
                                lambda name: _refuse_tkinter(name) if name == 'gi'
                                else real_import(name))
        elif toolkit == 'missing-tk':
            backends.append(module.TkBackend())
            real_import = module.importlib.import_module
            monkeypatch.setattr(module.importlib, 'import_module',
                                lambda name: _refuse_tkinter(name) if name == 'tkinter'
                                else real_import(name))
    read_fd, write_fd = os.pipe()
    os.write(write_fd, lines)
    if close_pipe and not writes:
        os.close(write_fd)
    monkeypatch.setattr(module, 'STDIN_FD', read_fd)
    if writes:
        # (time in ms, bytes): written to the pipe when the clock reaches it; b'' closes it.
        pending_writes = sorted(writes, key=lambda write: write[0])
        tick_before = clock.on_tick

        def write_on_tick():
            nonlocal write_fd
            while pending_writes and clock.now >= pending_writes[0][0]:
                data = pending_writes.pop(0)[1]
                if data:
                    os.write(write_fd, data)
                elif write_fd is not None:
                    os.close(write_fd)
                    write_fd = None
            tick_before()
        clock.on_tick = write_on_tick

    def fake_run(command, **kwargs):
        if command[0] == 'xrandr':
            return Answer(XRANDR_ANSWER)
        if command[0].endswith('kreadconfig6'):
            return Answer(kwin_level)
        return Answer(portal)
    # The portal read, run in the background by the program: here at once, or when the
    # clock reaches 'portal_at'.
    portal_work = []
    if portal_at is None:
        monkeypatch.setattr(module, 'run_in_background', lambda work: work())
    else:
        monkeypatch.setattr(module, 'run_in_background', portal_work.append)
        if portal_at != 'never':
            tick_before_portal = clock.on_tick

            def portal_on_tick():
                if portal_work and clock.now >= portal_at:
                    portal_work.pop(0)()
                tick_before_portal()
            clock.on_tick = portal_on_tick
    monkeypatch.setattr(module, 'needs_activation', lambda environ, **kwargs: activation)
    monkeypatch.setattr(module.subprocess, 'run', fake_run)
    monkeypatch.setattr(module.shutil, 'which', lambda name: f'/usr/bin/{name}')
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('DBUS_SESSION_BUS_ADDRESS', 'unix:path=/nonexistent/bus')
    monkeypatch.delenv('GTK_THEME', raising=False)
    if gtk_theme is not None:
        monkeypatch.setenv('GTK_THEME', gtk_theme)
    alarms = []
    monkeypatch.setattr(module.signal, 'alarm', lambda seconds: alarms.append(seconds))
    status_path = tmp_path / 'status'
    if status_path.exists():
        status_path.unlink()
    try:
        status = module.main(['--status-file', str(status_path), '--limit', '90',
                              '--icon', SPLASH_PATH, '--text-starting', TEXT_STARTING,
                              '--text-ready', TEXT_READY, '--text-failed', TEXT_FAILED,
                              *extra_args], backends=backends)
    finally:
        os.close(read_fd)
        if (not close_pipe or writes) and write_fd is not None:
            os.close(write_fd)
        monkeypatch.undo()
    words = status_path.read_text().splitlines() if status_path.exists() else []
    log = capsys.readouterr().err
    used = re.search(r'using ([a-z0-9]+)', log)
    return types.SimpleNamespace(module=module, calls=calls, widgets=widgets, status=status,
                                 words=words, alarms=alarms, clock=clock, log=log,
                                 backend=used.group(1) if used else None)


def _names(result):
    return [name for name, _, _ in result.calls]


def _texts(result):
    return ([kwargs['text'] for name, _, kwargs in result.calls
             if name == 'configure' and 'text' in kwargs]
            + [args[0] for name, args, _ in result.calls if name == 'set_text'])


def test_tk_window_is_managed_and_ignores_keys(tmp_path, monkeypatch, capsys):
    result = _run(tmp_path, monkeypatch, capsys, b'ready\n')
    names = _names(result)
    assert result.status == 0 and result.alarms == [90]
    assert 'overrideredirect' not in names
    assert not [name for name in names if name in ('focus_set', 'focus_force', 'grab_set')]
    shown_at = names.index('deiconify')
    hints = [(name, args) for name, args, _ in result.calls[:shown_at]]
    assert ('attributes', ('-type', 'dialog')) in hints
    assert ('attributes', ('-topmost', True)) in hints
    assert ('resizable', (False, False)) in hints and ('title', ('Toshy',)) in hints
    key_bindings = [args for name, args, _ in result.calls if name == 'bind_all']
    assert len(key_bindings) == 1 and key_bindings[0][0] == '<Key>'
    assert key_bindings[0][1](None) == 'break'
    assert [args[0] for name, args, _ in result.calls if name == 'protocol'] == \
        ['WM_DELETE_WINDOW']
    assert result.words == ['shown']
    assert "using tk; the toolkit's own colours (" in result.log
    assert 'colours switched to dark after the window opened (the system prefers dark).' \
        in result.log
    assert ('configure', (), {'background': '#1c1c1c'}) in result.calls
    # Centred on the primary monitor (HDMI-A-1 at +1920+0, 2560x1440), a third down.
    geometry = [args[0] for name, args, _ in result.calls if name == 'geometry']
    assert geometry == [f'+{1920 + (2560 - 520) // 2}+{(1440 - 130) // 3}']
    message = [widget for widget in result.widgets
               if widget.initial.get('text') == TEXT_STARTING]
    assert len(message) == 1
    # The class (WM_CLASS) is the application id; the icon goes to the window manager.
    assert result.widgets[0].initial['className'] == result.module.APP_ID
    assert [args[0] for name, args, _ in result.calls if name == 'iconphoto'] == [True]


def test_outcomes_change_the_text_and_close(tmp_path, monkeypatch, capsys):
    for toolkit in ('tk', 'gtk4'):
        for lines, text, close_ms in ((b'ready\n', TEXT_READY, 2000),
                                      (b'noise\nfailed\n', TEXT_FAILED, 10000)):
            result = _run(tmp_path, monkeypatch, capsys, lines, toolkits=(toolkit,))
            assert _texts(result) == [text], toolkit
            assert result.clock.stopped and 'destroy' in _names(result)
            assert close_ms <= result.clock.now < close_ms + 500, (toolkit, result.clock.now)
        for lines in (b'stopped\n', b''):
            result = _run(tmp_path, monkeypatch, capsys, lines, toolkits=(toolkit,))
            assert result.clock.stopped and _texts(result) == [], (toolkit, lines)
            assert result.clock.now < 1000
        # 'stopped' with the pipe still open closes it too.
        result = _run(tmp_path, monkeypatch, capsys, b'stopped\n', close_pipe=False,
                      toolkits=(toolkit,))
        assert result.clock.stopped and 'destroy' in _names(result), toolkit
        assert result.clock.now < 1000 and 'closed' not in result.words, toolkit


def test_starting_again_after_an_outcome(tmp_path, monkeypatch, capsys):
    """'starting' while an outcome shows: the starting text, the outcome's close cancelled,
    the hard limit started again; the next outcome closes at its own time."""
    for toolkit in ('tk', 'gtk4'):
        writes = [(0, b'ready\n'), (1500, b'starting\n'), (6300, b'failed\n'), (6800, b'')]
        result = _run(tmp_path, monkeypatch, capsys, toolkits=(toolkit,), writes=writes)
        assert _texts(result) == [TEXT_READY, TEXT_STARTING, TEXT_FAILED], toolkit
        assert 16300 <= result.clock.now < 16800, (toolkit, result.clock.now)
        assert result.alarms == [90, 90], toolkit
        assert result.words == ['shown'], toolkit
        # 'starting' with no outcome showing keeps the text and starts the limit again (a
        # start by hand during a sequence).
        writes = [(300, b'starting\n'), (900, b'ready\n')]
        result = _run(tmp_path, monkeypatch, capsys, toolkits=(toolkit,), writes=writes,
                      close_pipe=False)
        assert _texts(result) == [TEXT_READY] and result.alarms == [90, 90], toolkit
        assert 2900 <= result.clock.now < 3400, (toolkit, result.clock.now)


def _maps_at(when_ms):
    """An on_tick for the Tk stand-in: the window is mapped only from when_ms on (a session
    still coming up)."""
    def on_tick(clock, widgets):
        widgets[0].mapped = clock.now >= when_ms
    return on_tick


def test_late_map_shows_the_outcome_its_full_time(tmp_path, monkeypatch, capsys):
    """The window is kept until it maps, however late: an outcome that came before shows for
    its full time from then (at a first login on Mint the window took about 17 s)."""
    for word, close_ms, maps_at in ((b'ready\n', 2000, 17000), (b'failed\n', 10000, 12300),
                                    (b'ready\n', 2000, 4100)):
        result = _run(tmp_path, monkeypatch, capsys, close_pipe=False,
                      on_tick=_maps_at(maps_at), writes=[(5000, word)])
        assert result.words == ['shown'], (word, maps_at)
        shown_at = max(maps_at, 5000)
        assert shown_at + close_ms <= result.clock.now < shown_at + close_ms + 300, \
            (word, maps_at, result.clock.now)
    # Never mapped: nothing is said, and the hard limit (SIGALRM, a stand-in here) ends it.
    result = _run(tmp_path, monkeypatch, capsys, close_pipe=False, on_tick=_maps_at(10 ** 9),
                  writes=[(700, b'ready\n'), (2400, b'starting\n'), (3900, b'failed\n')])
    assert result.words == [] and not result.clock.stopped
    assert result.alarms == [90, 90]


def test_initial_word_and_status_on_stdout(tmp_path, monkeypatch, capsys):
    """'--initial=ready' (a repaired loop: only "ready" is shown) starts on the ready text
    and closes 2 s after it is on screen; 'starting' then still works. '--status-file=-'
    writes the words to stdout."""
    result = _run(tmp_path, monkeypatch, capsys, close_pipe=False,
                  extra_args=('--initial=ready',))
    assert result.widgets and result.words == ['shown']
    message = [widget for widget in result.widgets if widget.initial.get('text') == TEXT_READY]
    assert len(message) == 1
    assert 2000 <= result.clock.now < 2400, result.clock.now
    writes = [(900, b'starting\n'), (3100, b'failed\n')]
    result = _run(tmp_path, monkeypatch, capsys, close_pipe=False, writes=writes,
                  extra_args=('--initial=ready',))
    assert _texts(result)[-2:] == [TEXT_STARTING, TEXT_FAILED]
    assert 13100 <= result.clock.now < 13500, result.clock.now
    module = _load()
    module.write_status('-', 'shown')
    module.write_status('-', 'closed')
    assert capsys.readouterr().out == 'shown\nclosed\n'


def test_click_closes_and_says_so(tmp_path, monkeypatch, capsys):
    def tk_click(clock, widgets):
        if clock.now >= 300:
            widgets[0].click()
    result = _run(tmp_path, monkeypatch, capsys, close_pipe=False, on_tick=tk_click)
    assert result.clock.stopped and result.words == ['shown', 'closed']

    def gtk_close_button(clock, widgets):
        if clock.now >= 300:
            assert widgets[0].signals['close-request'](widgets[0]) is True
    result = _run(tmp_path, monkeypatch, capsys, close_pipe=False, on_tick=gtk_close_button,
                  toolkits=('gtk4',))
    assert result.clock.stopped and result.words == ['shown', 'closed']


def test_gtk4_window(tmp_path, monkeypatch, capsys):
    result = _run(tmp_path, monkeypatch, capsys, b'ready\n', toolkits=('gtk4',))
    names = _names(result)
    assert result.status == 0 and result.words == ['shown']
    assert ('require_version', ('Gtk', '4.0'), {}) in result.calls
    assert ('set_resizable', (False,), {}) in result.calls
    assert names.index('set_child') < names.index('present')
    window = result.widgets[0]
    key_controllers = [widget for widget in result.widgets if 'key-pressed' in widget.signals]
    assert len(key_controllers) == 1 and key_controllers[0].signals['key-pressed']() is True
    assert [widget for widget in result.widgets if 'released' in widget.signals]
    assert 'close-request' in window.signals and 'notify::is-active' in window.signals
    assert not [name for name in names if name in ('grab_focus', 'set_focus')], names
    # The application id: GLib's program name, set before GTK starts and the window maps.
    app_id = result.module.APP_ID
    assert ('set_prgname', (app_id,), {}) in result.calls
    assert names.index('set_prgname') < names.index('present')
    assert ('set_icon_name', ('toshy_app_icon_rainbow',), {}) in result.calls


def test_application_id_has_its_desktop_entry():
    """APP_ID names a desktop entry in 'desktop-files/' that the desktop apps scripts install and
    remove like their siblings, hidden from menus, with Toshy's icon."""
    module = _load()
    entry_name = f'{module.APP_ID}.desktop'
    with open(os.path.join(SHIPPED_DIR, 'desktop-files', entry_name), encoding='utf-8') as entry_file:
        entry = dict(line.split('=', 1) for line in entry_file.read().splitlines()
                     if '=' in line and not line.startswith('#'))
    assert entry['StartupWMClass'] == module.APP_ID
    assert entry['Icon'] == module.ICON_NAME and entry['NoDisplay'] == 'true'
    assert entry['Name'] == module.TITLE
    for script in ('toshy-desktopapps-setup.sh', 'toshy-desktopapps-remove.sh'):
        with open(os.path.join(SHIPPED_DIR, 'scripts', script), encoding='utf-8') as script_file:
            assert f'"{entry_name}"' in script_file.read(), script


PATH_PROBE = """
import sys, importlib.util
spec = importlib.util.spec_from_file_location('toshy_start_splash', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
print(sys.path.count(module.TOSHY_DIR), sys.path.index(module.TOSHY_DIR), len(sys.path))
"""


def test_toshy_folder_goes_last_on_the_module_path(tmp_path):
    """The Toshy folder (for 'toshy_common') is appended to the module path, never put
    first: nothing in it can stand in for a standard module the program imports later
    ('sqlite3', 'tkinter', 'gi')."""
    probe = subprocess.run([sys.executable, '-I', '-B', '-c', PATH_PROBE, SPLASH_PATH],
                           capture_output=True, text=True, timeout=60, cwd=tmp_path,
                           env={'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path)},
                           stdin=subprocess.DEVNULL)
    assert probe.returncode == 0, probe.stderr
    count, index, length = (int(word) for word in probe.stdout.split())
    assert count == 1 and index == length - 1, probe.stdout


def test_backend_order(tmp_path, monkeypatch, capsys):
    module = _load()
    assert [backend.name for backend in module.BACKENDS] == ['gtk4', 'tk']
    # GTK4 missing: Tk, and one line saying why GTK4 was passed over.
    result = _run(tmp_path, monkeypatch, capsys, b'ready\n', toolkits=('missing-gtk4', 'tk'))
    assert result.backend == 'tk'
    assert "using tk (gtk4: no GTK4 ('No module named 'gi''))" in result.log
    # GTK4 there but no display: init_check() refusing, or saying True with no display.
    for broken in (('gtk4',), ('no-display',)):
        result = _run(tmp_path, monkeypatch, capsys, b'ready\n', toolkits=('gtk4', 'tk'),
                      broken=broken)
        assert result.backend == 'tk', broken
        assert 'gtk4: GTK4 could not start (no display)' in result.log
    # Tk missing behind a working GTK4: never tried.
    result = _run(tmp_path, monkeypatch, capsys, b'ready\n', toolkits=('gtk4', 'missing-tk'))
    assert result.backend == 'gtk4' and 'using gtk4;' in result.log
    # Neither: status 5, nothing written, one line, no traceback.
    result = _run(tmp_path, monkeypatch, capsys, toolkits=('gtk4', 'tk'),
                  broken=('gtk4', 'tk'))
    assert result.status == 5 and result.words == []
    assert result.log.count('\n') == 1 and 'Traceback' not in result.log
    assert 'no window (gtk4: GTK4 could not start (no display); tk: Tk could not start' \
        in result.log


def test_stand_in_gi_namespaces_are_submodules():
    fake_gi(Clock(), [], [])
    repository = sys.modules['fake_gi.repository']
    assert not hasattr(repository, 'Gtk')
    assert importlib.import_module('fake_gi.repository.Gtk') is repository.Gtk


REAL_GI_PYTHON = '/usr/bin/python3'
REAL_GI_PROBE = """
import sys, types, importlib.util
spec = importlib.util.spec_from_file_location('toshy_start_splash', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
events = types.SimpleNamespace(text='', on_click=lambda: None, on_focus=lambda focused: None)
try:
    module.Gtk4Backend().build(None, 'dark', events)
except module.BackendError as backend_err:
    print('reason:', backend_err)
    sys.exit(0)
print('built a window')
sys.exit(3)
"""


def test_real_pygobject_reaches_the_display_check(tmp_path):
    """With the real PyGObject and GTK 4 typelibs, and no display of any kind (no DISPLAY,
    no WAYLAND_DISPLAY, an empty runtime folder, no session bus), the backend gets as far
    as asking for a display: the namespaces themselves import."""
    if not os.access(REAL_GI_PYTHON, os.X_OK):
        pytest.skip(f"no '{REAL_GI_PYTHON}'")
    check = subprocess.run(
        [REAL_GI_PYTHON, '-I', '-c', "import gi; gi.require_version('Gtk', '4.0'); "
         "gi.require_version('Gdk', '4.0')"],
        capture_output=True, text=True, timeout=30, cwd=tmp_path, stdin=subprocess.DEVNULL)
    if check.returncode != 0:
        pytest.skip(f"no PyGObject with GTK 4 typelibs for '{REAL_GI_PYTHON}' "
                    f"({check.stderr.strip().splitlines()[-1:]})")
    folders = {}
    for name in ('home', 'runtime', 'config', 'cache', 'data'):
        folders[name] = tmp_path / name
        folders[name].mkdir(mode=0o700)
    environ = {'PATH': '/usr/bin:/bin', 'HOME': str(folders['home']),
               'XDG_RUNTIME_DIR': str(folders['runtime']),
               'XDG_CONFIG_HOME': str(folders['config']),
               'XDG_CACHE_HOME': str(folders['cache']),
               'XDG_DATA_HOME': str(folders['data']),
               'DBUS_SESSION_BUS_ADDRESS': f"unix:path={tmp_path / 'no-bus'}"}
    assert not {'DISPLAY', 'WAYLAND_DISPLAY', 'GDK_BACKEND'} & set(environ)
    probe = subprocess.run([REAL_GI_PYTHON, '-I', '-B', '-c', REAL_GI_PROBE, SPLASH_PATH],
                           capture_output=True, text=True, timeout=60, cwd=tmp_path,
                           env=environ, stdin=subprocess.DEVNULL)
    assert probe.returncode == 0, (probe.stdout, probe.stderr)
    assert probe.stdout.strip() == 'reason: GTK4 could not start (no display)', probe.stdout


def test_monitor_fallbacks(monkeypatch):
    module = _load()
    cases = [
        (None, (0, 0, 3840, 1080)),
        ('Monitors: 1\n 0: +eDP-1 1366/344x768/193+0+0  eDP-1\n', (0, 0, 1366, 768)),
        ('Monitors: 2\n 0: +HDMI-1 bad+line\n 1: +*DP-2 1920/600x1200/340+1366+0  DP-2\n',
         (1366, 0, 1920, 1200)),
        ('garbage', (0, 0, 3840, 1080)),
    ]
    for answer, expected in cases:
        def fake_run(command, answer=answer, **kwargs):
            if answer is None:
                raise FileNotFoundError('xrandr')
            return Answer(answer)
        monkeypatch.setattr(module.subprocess, 'run', fake_run)
        assert module.primary_monitor(3840, 1080) == expected, answer

def _portal(answers, tools=('busctl', 'gdbus')):
    """A stand-in 'which' and 'run' for the portal read: 'answers' maps the method to an
    Answer or an exception; every call is recorded."""
    calls = []

    def which(name):
        return f'/usr/bin/{name}' if name in tools else None

    def run(command, **kwargs):
        calls.append(command)
        method = 'ReadOne' if any('ReadOne' in word for word in command) else 'Read'
        outcome = answers.get(method, Answer('', 1))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    return which, run, calls


def test_portal_color_scheme_outcomes():
    module = _load()
    bus = {'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/run/user/1000/bus'}
    hang = subprocess.TimeoutExpired('busctl', 1.5)
    cases = [
        ('dark', {'ReadOne': Answer('v u 1\n')}, ('busctl',), 'dark', 1),
        ('light', {'ReadOne': Answer('v u 2\n')}, ('busctl',), 'light', 1),
        ('no preference', {'ReadOne': Answer('v u 0\n')}, ('busctl',), 'default', 1),
        ('gdbus dark', {'ReadOne': Answer('(<uint32 1>,)\n')}, ('gdbus',), 'dark', 1),
        ('older Read', {'Read': Answer('v v u 2\n')}, ('busctl',), 'light', 2),
        ('older Read, gdbus', {'Read': Answer('(<<uint32 1>>,)\n')}, ('gdbus',), 'dark', 2),
        ('no portal', {}, ('busctl',), None, 2),
        ('garbage', {'ReadOne': Answer('hello there\n')}, ('busctl',), None, 1),
        ('unknown value', {'ReadOne': Answer('v u 7\n')}, ('busctl',), None, 1),
        ('hang', {'ReadOne': hang}, ('busctl',), None, 1),
        ('broken tool', {'ReadOne': OSError('Exec format error')}, ('busctl',), None, 1),
        ('no tool', {}, (), None, 0),
    ]
    for label, answers, tools, expected, call_count in cases:
        which, run, calls = _portal(answers, tools)
        scheme, reason = module.portal_color_scheme(bus, which, run)
        assert scheme == expected and reason, (label, scheme, reason)
        assert len(calls) == call_count, (label, calls)
        assert all(command[0] == tools[0] for command in calls), label
    which, run, calls = _portal({'ReadOne': Answer('v u 1')})
    assert module.portal_color_scheme({}, which, run) == (None, 'no session bus')
    assert calls == []
    # A miss gives no scheme (the toolkit's own colours stay), with why.
    for answers, why in (({}, 'no portal answer'),
                         ({'ReadOne': hang}, 'the portal did not answer in time'),
                         ({'ReadOne': Answer('v s "dark"')}, 'an answer not understood')):
        which, run, calls = _portal(answers)
        scheme, reason = module.portal_color_scheme(bus, which, run)
        assert scheme is None and reason.startswith(why), reason


def test_stored_theme_mode_wins(tmp_path):
    """The stored theme, when it is light or dark, is the scheme the window opens with and
    the portal is not asked; anything else opens in the toolkit's own colours and asks."""
    module = _load()
    bus = {'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/run/user/1000/bus'}
    cases = [('light', 'light', False), ('Dark ', 'dark', False), ('auto', None, True),
             ('bogus', None, True), (None, None, True), ('no-table', None, True),
             ('not-a-db', None, True)]
    for number, (stored, expected, ask) in enumerate(cases):
        home = tmp_path / f'home{number}'
        config = home / '.config' / 'toshy'
        config.mkdir(parents=True)
        db_path = config / 'toshy_user_preferences.sqlite'
        if stored == 'not-a-db':
            db_path.write_text('this is not a database')
        elif stored is not None:
            cnxn = sqlite3.connect(str(db_path))
            if stored != 'no-table':
                cnxn.execute('CREATE TABLE config_preferences (name TEXT PRIMARY KEY, '
                             'value TEXT)')
                cnxn.executemany('INSERT INTO config_preferences VALUES (?, ?)',
                                 [('start_splash', 'True'), ('gui_theme_mode', stored),
                                  ('autoload_tray_icon', 'False')])
            cnxn.commit()
            cnxn.close()
        scheme, reason, ask_portal = module.initial_scheme(dict(bus, HOME=str(home)))
        assert (scheme, ask_portal) == (expected, ask) and reason, (stored, scheme, reason)


def _tk_colours(result):
    """{option: value} of the colour options the Tk widgets were given (at creation or by
    'configure')."""
    colours = {}
    for widget in result.widgets:
        for name in ('background', 'foreground', 'highlightbackground', 'highlightcolor'):
            if name in widget.options:
                colours.setdefault(name, set()).add(widget.options[name])
    return colours


def _css_loads(result):
    return [args[0] for name, args, _ in result.calls if name == 'load_from_string']


def test_backends_get_the_scheme(tmp_path, monkeypatch, capsys):
    """Both toolkits draw the splash's own palette for the scheme: Tk on every widget, GTK4
    a style sheet of its own at application priority on the window's class, with
    'gtk-interface-color-scheme' where GTK has it and never the deprecated prefer-dark
    setting."""
    module = _load()
    for portal, scheme in (('v u 2', 'light'), ('v u 1', 'dark'), ('v u 0', 'light')):
        background, text, edge = module.PALETTES[scheme]
        result = _run(tmp_path, monkeypatch, capsys, b'ready\n', portal=portal)
        assert _tk_colours(result) == {'background': {background}, 'foreground': {text},
                                       'highlightbackground': {edge},
                                       'highlightcolor': {edge}}, portal
        assert f'colours switched to {scheme} after the window opened' in result.log
        for color_scheme in (False, True):
            result = _run(tmp_path, monkeypatch, capsys, b'ready\n', toolkits=('gtk4',),
                          portal=portal, color_scheme=color_scheme)
            window = result.widgets[0]
            assert ('add_css_class', (module.CSS_CLASS,), {}) in window.calls
            assert _css_loads(result) == [module.palette_css(scheme)], portal
            providers = [args for name, args, _ in result.calls
                         if name == 'add_provider_for_display']
            assert len(providers) == 1 and providers[0][0] == 'display'
            assert providers[0][2] == 600       # STYLE_PROVIDER_PRIORITY_APPLICATION
            settings = [args for name, args, _ in result.calls if name == 'set_property']
            expected = ([('gtk-interface-color-scheme', f'scheme-{scheme}')]
                        if color_scheme else [])
            assert settings == expected, (portal, color_scheme)
    # No answer (garbage, an unknown value): no style sheet, no setting, Tk keeps its own
    # colours, and the log says so instead of naming a scheme.
    for portal in ('garbage', 'v u 9'):
        result = _run(tmp_path, monkeypatch, capsys, b'ready\n', toolkits=('gtk4',),
                      portal=portal, color_scheme=True)
        assert not {'set_property', 'load_from_string'} & set(_names(result)), portal
        assert "the toolkit's own colours stay" in result.log, result.log
        result = _run(tmp_path, monkeypatch, capsys, b'ready\n', portal=portal)
        assert _tk_colours(result) == {}, portal
        assert "using tk; the toolkit's own colours (" in result.log, result.log
        assert 'colours switched' not in result.log


def test_dark_theme_hint_reads_the_name():
    module = _load()
    cases = [({}, 'Greybird-dark', "GTK's 'gtk-theme-name' is 'Greybird-dark'"),
             ({}, ' Adwaita-DARK ', "GTK's 'gtk-theme-name' is 'Adwaita-DARK'"),
             ({}, 'Greybird', None), ({}, 'Mint-Y-Dark-Aqua', None), ({}, 'darkness', None),
             ({}, None, None), ({}, 7, None),
             ({'GTK_THEME': 'Adwaita:dark'}, None, "GTK_THEME is 'Adwaita:dark'"),
             ({'GTK_THEME': 'Arc-Dark'}, 'Greybird', "GTK_THEME is 'Arc-Dark'"),
             # GTK_THEME set: GTK uses it, so the setting's name does not count.
             ({'GTK_THEME': 'Adwaita'}, 'Greybird-dark', None),
             ({'GTK_THEME': '  '}, 'Greybird-dark', "GTK's 'gtk-theme-name' is "
                                                     "'Greybird-dark'")]
    for environ, theme, expected in cases:
        hint = module.dark_theme_hint(environ, theme)
        if expected is None:
            assert hint is None, (environ, theme, hint)
        else:
            assert hint == f'{expected}, a dark theme', (environ, theme, hint)


def test_a_dark_toolkit_theme_decides_without_a_preference(tmp_path, monkeypatch, capsys):
    """With no colour-scheme preference from the desktop (0) or no answer, a toolkit theme
    named dark draws the splash dark, and the log names it; otherwise as before."""
    module = _load()
    dark_css, light_css = module.palette_css('dark'), module.palette_css('light')
    gtk_hint = "GTK's 'gtk-theme-name' is 'Greybird-dark', a dark theme"
    cases = [
        ('no preference, dark setting', dict(portal='v u 0', theme_name='Greybird-dark'),
         dark_css, f'(the system has no preference, and {gtk_hint}).'),
        ('no preference, light setting', dict(portal='v u 0', theme_name='Greybird'),
         light_css, '(the system has no preference (light, as libadwaita shows it)).'),
        ('no answer understood, dark setting', dict(portal='garbage',
                                                    theme_name='Greybird-dark'),
         dark_css, f"(no colour scheme from the desktop (an answer not understood ('garbage')),"
                   f" and {gtk_hint})."),
        ('the portal prefers light', dict(portal='v u 2', theme_name='Greybird-dark'),
         light_css, '(the system prefers light).'),
        ('GTK_THEME light wins', dict(portal='v u 0', theme_name='Greybird-dark',
                                      gtk_theme='Adwaita'),
         light_css, '(light, as libadwaita shows it)).'),
        ('GTK_THEME dark', dict(portal='v u 0', theme_name='Greybird', gtk_theme='Adwaita:dark'),
         dark_css, "and GTK_THEME is 'Adwaita:dark', a dark theme)."),
    ]
    for label, options, css, said in cases:
        result = _run(tmp_path, monkeypatch, capsys, b'ready\n', toolkits=('gtk4',),
                      color_scheme=True, **options)
        assert _css_loads(result) == [css], (label, _css_loads(result))
        assert 'colours switched to' in result.log and said in result.log, (label, result.log)
    # Tk has no theme setting; GTK_THEME still counts.
    result = _run(tmp_path, monkeypatch, capsys, b'ready\n', portal='v u 0',
                  gtk_theme='Adwaita:dark')
    assert _tk_colours(result)['background'] == {module.PALETTES['dark'][0]}, result.log
    assert "and GTK_THEME is 'Adwaita:dark', a dark theme)." in result.log, result.log
    # A portal that never answers: the hint decides at the end of the wait.
    result = _run(tmp_path, monkeypatch, capsys, toolkits=('gtk4',), portal='v u 1',
                  portal_at='never', writes=[(7300, b'ready\n')], close_pipe=False,
                  theme_name='Greybird-dark')
    assert _css_loads(result) == [dark_css], result.log
    assert (f'colours switched to dark after the window opened (no answer about the colour '
            f'scheme in 5 s, and {gtk_hint}).') in result.log, result.log
    # No answer and no hint: the toolkit's own colours, as before.
    result = _run(tmp_path, monkeypatch, capsys, b'ready\n', toolkits=('gtk4',),
                  portal='garbage', theme_name='Greybird')
    assert _css_loads(result) == [] and "the toolkit's own colours stay" in result.log


def _stored_theme(tmp_path, mode):
    config = tmp_path / 'home' / '.config' / 'toshy'
    config.mkdir(parents=True, exist_ok=True)
    cnxn = sqlite3.connect(str(config / 'toshy_user_preferences.sqlite'))
    cnxn.execute('CREATE TABLE IF NOT EXISTS config_preferences (name TEXT PRIMARY KEY, '
                 'value TEXT)')
    cnxn.execute('INSERT OR REPLACE INTO config_preferences VALUES (?, ?)',
                 ('gui_theme_mode', mode))
    cnxn.commit()
    cnxn.close()


def test_window_opens_before_the_portal_answers(tmp_path, monkeypatch, capsys):
    """The window opens at once in the toolkit's own colours and says 'shown'; the portal's
    answer, 3.2 s later, switches it to the splash's own colours, with one log line. A
    portal that never answers leaves the colours after SCHEME_WAIT_MS, with one line."""
    module = _load()
    for toolkit in ('tk', 'gtk4'):
        writes = [(900, b'starting\n'), (6100, b'ready\n')]
        result = _run(tmp_path, monkeypatch, capsys, toolkits=(toolkit,), portal='v u 1',
                      portal_at=3200, writes=writes, close_pipe=False, color_scheme=True)
        assert result.words == ['shown'], toolkit
        opened = [name for name in _names(result) if name in ('deiconify', 'present')]
        assert opened, toolkit
        assert result.log.count('colours switched to dark after the window opened') == 1
        if toolkit == 'tk':
            assert _tk_colours(result)['background'] == {module.PALETTES['dark'][0]}
        else:
            names = _names(result)
            assert names.index('present') < names.index('load_from_string')
            assert _css_loads(result) == [module.palette_css('dark')]
        result = _run(tmp_path, monkeypatch, capsys, toolkits=(toolkit,), portal='v u 1',
                      portal_at='never', writes=[(7300, b'ready\n')], close_pipe=False)
        assert result.words == ['shown'] and 'colours switched' not in result.log, toolkit
        assert result.log.count('no answer about the colour scheme in 5 s') == 1, result.log
        assert _tk_colours(result) == {} and 'load_from_string' not in _names(result)


def test_stored_theme_is_drawn_from_the_start(tmp_path, monkeypatch, capsys):
    """A stored 'dark' or 'light' theme: the splash's own colours before the window is
    shown, and the portal is never asked (its answer here would be the other scheme)."""
    module = _load()
    for mode, portal in (('dark', 'v u 2'), ('light', 'v u 1')):
        _stored_theme(tmp_path, mode)
        result = _run(tmp_path, monkeypatch, capsys, b'ready\n', portal=portal,
                      toolkits=('gtk4',), color_scheme=True)
        names = _names(result)
        assert names.index('load_from_string') < names.index('present'), mode
        assert _css_loads(result) == [module.palette_css(mode)], mode
        assert f"using gtk4; {mode} (the preferences' theme is '{mode}')." in result.log
        assert 'colours switched' not in result.log and 'no colour scheme' not in result.log
        result = _run(tmp_path, monkeypatch, capsys, b'ready\n', portal=portal)
        assert _tk_colours(result)['background'] == {module.PALETTES[mode][0]}, mode


def _luminance(colour):
    channels = []
    for start in (1, 3, 5):
        value = int(colour[start:start + 2], 16) / 255
        channels.append(value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def test_palettes_are_legible():
    """Text on background in both palettes has a contrast of at least 7:1 (WCAG's enhanced
    level); the dark palette is darker than the light one; the border differs from the
    background."""
    module = _load()
    assert set(module.PALETTES) == {'dark', 'light'}
    for scheme, (background, text, edge) in module.PALETTES.items():
        lighter, darker = sorted((_luminance(background), _luminance(text)), reverse=True)
        assert (lighter + 0.05) / (darker + 0.05) >= 7, scheme
        assert edge != background, scheme
    assert _luminance(module.PALETTES['dark'][0]) < _luminance(module.PALETTES['light'][0])


REAL_CSS_PROBE = """
import sys, importlib.util
import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk
spec = importlib.util.spec_from_file_location('toshy_start_splash', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
errors = []
for scheme in ('dark', 'light'):
    provider = Gtk.CssProvider()
    provider.connect('parsing-error', lambda prov, section, error: errors.append(str(error)))
    module.load_css(provider, module.palette_css(scheme))
    colour = module.PALETTES[scheme][0]
    rgb = 'rgb(%d,%d,%d)' % tuple(int(colour[at:at + 2], 16) for at in (1, 3, 5))
    print(scheme, rgb in provider.to_string().replace(' ', ''))
print('errors', len(errors), errors)
"""


def test_real_gtk_parses_the_style_sheet(tmp_path):
    """With the real GTK 4 (no display needed for a style provider), both palettes' style
    sheets load without a parsing error and keep their background colour."""
    if not os.access(REAL_GI_PYTHON, os.X_OK):
        pytest.skip(f"no '{REAL_GI_PYTHON}'")
    environ = {'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path),
               'XDG_RUNTIME_DIR': str(tmp_path), 'PYTHONDONTWRITEBYTECODE': '1',
               'DBUS_SESSION_BUS_ADDRESS': f"unix:path={tmp_path / 'no-bus'}"}
    probe = subprocess.run([REAL_GI_PYTHON, '-I', '-B', '-c', REAL_CSS_PROBE, SPLASH_PATH],
                           capture_output=True, text=True, timeout=60, cwd=tmp_path,
                           env=environ, stdin=subprocess.DEVNULL)
    if probe.returncode != 0 and 'Namespace Gtk not available' in probe.stderr:
        pytest.skip(f"no GTK 4 typelib for '{REAL_GI_PYTHON}'")
    assert probe.returncode == 0, probe.stderr
    assert probe.stdout.splitlines() == ['dark True', 'light True', 'errors 0 []'], \
        (probe.stdout, probe.stderr)


REAL_SCHEME_PROBE = """
import sys, importlib.util
import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk, GObject
spec = importlib.util.spec_from_file_location('toshy_start_splash', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
for scheme in ('dark', 'light'):
    setting = module.color_scheme_setting(Gtk, scheme)
    if setting is None:
        print(scheme, 'none', Gtk.get_major_version(), Gtk.get_minor_version())
        continue
    name, value = setting
    pspec = Gtk.Settings.find_property(name)
    deprecated = bool(int(pspec.flags) & int(GObject.ParamFlags.DEPRECATED))
    print(scheme, name, int(value), deprecated, pspec.value_type.name,
          Gtk.get_major_version(), Gtk.get_minor_version())
"""


def test_real_gtk_color_scheme_setting(tmp_path):
    """With the real GTK 4 typelib (no display needed: only the classes are asked), the
    setting chosen exists, is not deprecated, and takes the value given: from GTK 4.20 the
    enum's DARK (2) or LIGHT (3); before it none (the deprecated prefer-dark setting is
    never chosen)."""
    if not os.access(REAL_GI_PYTHON, os.X_OK):
        pytest.skip(f"no '{REAL_GI_PYTHON}'")
    environ = {'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path),
               'XDG_RUNTIME_DIR': str(tmp_path), 'PYTHONDONTWRITEBYTECODE': '1',
               'DBUS_SESSION_BUS_ADDRESS': f"unix:path={tmp_path / 'no-bus'}"}
    probe = subprocess.run([REAL_GI_PYTHON, '-I', '-B', '-c', REAL_SCHEME_PROBE, SPLASH_PATH],
                           capture_output=True, text=True, timeout=60, cwd=tmp_path,
                           env=environ, stdin=subprocess.DEVNULL)
    if probe.returncode != 0 and 'Namespace Gtk not available' in probe.stderr:
        pytest.skip(f"no GTK 4 typelib for '{REAL_GI_PYTHON}'")
    assert probe.returncode == 0, probe.stderr
    lines = probe.stdout.splitlines()
    assert len(lines) == 2, probe.stdout
    for line in lines:
        words = line.split()
        if words[1] == 'none':
            assert (int(words[2]), int(words[3])) < (4, 20), line
            continue
        scheme, name, value, deprecated, value_type, major, minor = words
        assert deprecated == 'False', line
        assert (int(major), int(minor)) >= (4, 20), line
        assert name == 'gtk-interface-color-scheme', line
        assert value_type == 'GtkInterfaceColorScheme', line
        assert int(value) == (2 if scheme == 'dark' else 3), line


def _script(actions):
    """An on_tick that runs each (time in ms, action) once, when the clock reaches it."""
    pending = sorted(actions, key=lambda action: action[0])

    def on_tick(clock, widgets):
        while pending and clock.now >= pending[0][0]:
            pending.pop(0)[1](widgets)
    return on_tick


def _tk_focus(has_focus):
    def act(widgets):
        widgets[0].has_focus = has_focus
        widgets[0].bindings['<FocusIn>' if has_focus else '<FocusOut>']()
    return act


def _gtk_focus(has_focus):
    def act(widgets):
        widgets[0].active = has_focus
        widgets[0].signals['notify::is-active'](widgets[0], None)
    return act


def _tk_click(widgets):
    widgets[0].click()


def _gtk_click(widgets):
    [widget for widget in widgets if 'released' in widget.signals][0].signals['released']()


TOOLKIT_ACTIONS = {'tk': (_tk_focus, _tk_click), 'gtk4': (_gtk_focus, _gtk_click)}


def test_focus_is_not_written(tmp_path, monkeypatch, capsys):
    for toolkit, (focus, click) in TOOLKIT_ACTIONS.items():
        actions = [(300, focus(True)), (700, focus(False)), (900, focus(False)),
                   (1300, focus(True)), (1900, click)]
        result = _run(tmp_path, monkeypatch, capsys, close_pipe=False, toolkits=(toolkit,),
                      on_tick=_script(actions), activation='kwin_wayland')
        assert result.words == ['shown', 'closed'], toolkit
        assert _texts(result) == [], toolkit


def test_click_line_when_never_focused_on_a_provider_desktop(tmp_path, monkeypatch, capsys):
    module = _load()
    hint_text = f'{TEXT_STARTING}\n\n{module.TEXT_CLICK_HINT}'
    for toolkit, (focus, click) in TOOLKIT_ACTIONS.items():
        # The answering click keeps it open; the focus it brings removes the line; a
        # further click closes it.
        actions = [(2600, click), (2800, focus(True)), (3300, click)]
        result = _run(tmp_path, monkeypatch, capsys, close_pipe=False, toolkits=(toolkit,),
                      on_tick=_script(actions), activation='kwin_wayland', kwin_level='2\n')
        assert _texts(result) == [hint_text, TEXT_STARTING], toolkit
        assert result.words == ['shown', 'closed'], toolkit
        assert 3300 <= result.clock.now < 3500, result.clock.now
        assert ("no keyboard focus after 2 s on 'kwin_wayland'; asking for a click; "
                "KWin focus stealing prevention: 'Medium' (2).") in result.log
        # GTK4's order: the focus comes with the press, the click with the release; the
        # click still answers the line and does not close the window.
        actions = [(2600, focus(True)), (2700, click), (3400, click)]
        result = _run(tmp_path, monkeypatch, capsys, close_pipe=False, toolkits=(toolkit,),
                      on_tick=_script(actions), activation='kwin_wayland')
        assert _texts(result) == [hint_text, TEXT_STARTING], toolkit
        assert result.words == ['shown', 'closed'], toolkit
        assert 3400 <= result.clock.now < 3600, (toolkit, result.clock.now)
        # No focus ever comes: the second click closes it.
        actions = [(2600, click), (2900, click)]
        result = _run(tmp_path, monkeypatch, capsys, close_pipe=False, toolkits=(toolkit,),
                      on_tick=_script(actions), activation='labwc')
        assert _texts(result) == [hint_text] and result.words[-1] == 'closed', toolkit
        assert 2900 <= result.clock.now < 3100
        assert "on 'labwc'; asking for a click." in result.log
        assert 'KWin' not in result.log


def _tk_part(part):
    """A click on one part of the Tk window: the message text, the title, the frame around
    them or the bare window."""
    def find(widgets):
        if part == 'window':
            return widgets[0]
        if part == 'text':
            return [widget for widget in widgets if 'wraplength' in widget.initial][0]
        if part == 'title':
            return [widget for widget in widgets if widget.initial.get('text') == 'Toshy'][0]
        return [widget for widget in widgets if 'padx' in widget.initial
                and widget.parent is widgets[0]][0]

    def act(widgets):
        find(widgets).click()
    return act


def test_tk_click_on_any_part_counts_once(tmp_path, monkeypatch, capsys):
    """Tk runs a child's click binding and then its toplevel's, so a click on the text or
    the frame must reach the program once: with the click line showing, the first click
    only answers it and the second closes the window; without the line, one click closes
    it."""
    module = _load()
    hint_text = f'{TEXT_STARTING}\n\n{module.TEXT_CLICK_HINT}'
    for part, first_ms, second_ms in (('text', 2600, 2900), ('frame', 2700, 3300),
                                      ('window', 2550, 2800), ('title', 3100, 3250)):
        actions = [(first_ms, _tk_part(part)), (second_ms, _tk_part(part))]
        result = _run(tmp_path, monkeypatch, capsys, close_pipe=False, on_tick=_script(actions),
                      activation='labwc')
        assert _texts(result) == [hint_text], part
        assert result.words == ['shown', 'closed'], part
        assert second_ms <= result.clock.now < second_ms + 200, (part, result.clock.now)
        result = _run(tmp_path, monkeypatch, capsys, close_pipe=False,
                      on_tick=_script([(first_ms - 2000, _tk_part(part))]))
        assert _texts(result) == [] and result.words == ['shown', 'closed'], part
        assert first_ms - 2000 <= result.clock.now < first_ms - 1800, (part, result.clock.now)


def test_outcome_after_the_click_line(tmp_path):
    """'ready' replaces the click line; the first click after the line still only answers
    it, the next one closes the window. No click line once an outcome shows."""
    module = _load()
    closed = []
    backend = types.SimpleNamespace(set_text=lambda text: None, after=lambda delay, call: None,
                                    close=lambda: closed.append(True), name='stand-in')
    splash = module.Splash(str(tmp_path / 'status'), TEXTS, 'labwc', log=lambda text: None)
    splash.backend = backend
    splash.maybe_hint()
    assert splash.text.endswith(module.TEXT_CLICK_HINT)
    splash.handle('ready')
    assert splash.text == TEXT_READY
    splash.on_click()
    assert closed == []
    splash.on_click()
    assert closed == [True]
    assert (tmp_path / 'status').read_text() == 'closed\n'
    # A new start after the outcome: the click line comes back while the window has never
    # had the focus, and not once it has had it.
    splash = module.Splash(str(tmp_path / 'status-again'), TEXTS, 'labwc',
                           log=lambda text: None)
    splash.backend = backend
    splash.maybe_hint()
    splash.handle('failed')
    splash.handle('starting')
    assert splash.text == splash.hint_text()
    splash.handle('ready')
    splash.on_focus(True)
    splash.handle('starting')
    assert splash.text == TEXT_STARTING
    # A window that starts with the ready text (an outcome known before it opened) never asks
    # for a click.
    splash = module.Splash(str(tmp_path / 'status-ready'), TEXTS, 'labwc', log=lambda text: None,
                           initial='ready')
    splash.backend = backend
    splash.handle('ready')
    splash.maybe_hint()
    assert splash.text == TEXT_READY and not splash.hint_shown


def test_no_click_line_when_focused_or_not_needed(tmp_path, monkeypatch, capsys):
    for toolkit, (focus, click) in TOOLKIT_ACTIONS.items():
        for activation, actions in (('kwin_wayland', [(1500, focus(True)), (4000, click)]),
                                    ('niri', [(300, focus(True)), (900, focus(False)),
                                                  (4000, click)]),
                                    (None, [(4000, click)])):
            result = _run(tmp_path, monkeypatch, capsys, close_pipe=False,
                          toolkits=(toolkit,), on_tick=_script(actions),
                          activation=activation)
            assert _texts(result) == [], (toolkit, activation)
            assert result.words[-1] == 'closed' and 4000 <= result.clock.now < 4200
            assert 'asking for a click' not in result.log


def test_needs_activation(tmp_path):
    module = _load()
    cases = [
        ('wayland', {'812': 'kwin_wayland_wrapper', '813': 'kwin_wayland'}, 'kwin_wayland'),
        ('Wayland', {'40': 'Hyprland', '41': 'waybar'}, None),
        ('wayland', {'52': 'sway', '53': 'swaybar'}, None),
        ('Wayland', {'60': 'waybar', '61': 'labwc'}, 'labwc'),
        ('wayland', {'77': 'gnome-shell', '78': 'Xwayland', '79': 'kwin_wayland_wrapper'},
         None),
        ('x11', {'90': 'sway'}, None),
        ('wayland', {'self': 'sway', '5x': 'sway', '1203': 'niri'}, 'niri'),
        ('', {'91': 'labwc'}, None),
    ]
    for number, (session, processes, expected) in enumerate(cases):
        proc_dir = tmp_path / f'proc{number}'
        for pid, comm in processes.items():
            (proc_dir / pid).mkdir(parents=True)
            (proc_dir / pid / 'comm').write_text(comm + '\n')
        found = module.needs_activation({'XDG_SESSION_TYPE': session}, str(proc_dir))
        assert found == expected, (session, processes, found)
    assert module.needs_activation({'XDG_SESSION_TYPE': 'wayland'},
                                   str(tmp_path / 'missing')) is None


def test_needs_activation_says_when_the_scan_was_cut(tmp_path, monkeypatch):
    module = _load()
    monkeypatch.setattr(module, 'PROC_SCAN_LIMIT', 4)
    proc_dir = tmp_path / 'proc'
    for pid, comm in (('301', 'bash'), ('17', 'waybar'), ('2204', 'foot'), ('88', 'mako'),
                      ('9', 'pipewire'), ('1450', 'niri')):
        (proc_dir / pid).mkdir(parents=True)
        (proc_dir / pid / 'comm').write_text(comm + '\n')
    lines = []
    module.needs_activation({'XDG_SESSION_TYPE': 'wayland'}, str(proc_dir), log=lines.append)
    assert lines == [f"more than 4 processes in '{proc_dir}'; only that many were looked at "
                     "for the compositor."]
    lines.clear()
    monkeypatch.setattr(module, 'PROC_SCAN_LIMIT', 6)
    assert module.needs_activation({'XDG_SESSION_TYPE': 'wayland'}, str(proc_dir),
                                   log=lines.append) == 'niri'
    assert lines == []


REGISTRY_PROBE = """
import sys, json
sys.path.insert(0, sys.argv[1])
from xwaykeyz.lib import window_context
registry = window_context.WindowContextProviderInterface._environment_registry
print(json.dumps(sorted([env[0], env[1], cls.__name__] for env, cls in registry.items())))
"""


def test_compositor_list_matches_the_keymapper(tmp_path):
    """The list is the names that the provider registry of each vendored keymapper, after
    every class is defined (a later class takes a name over), gives to the wlroots provider;
    with KWin on Wayland, whose provider runs the kickstart."""
    module = _load()
    environ = {'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path), 'PYTHONDONTWRITEBYTECODE': '1'}
    for vendor in ('xwaykeyz-main', 'xwaykeyz-dev_beta'):
        probe = subprocess.run([sys.executable, '-I', '-B', '-c', REGISTRY_PROBE,
                                os.path.join(REPO_DIR, 'vendors', vendor, 'src')],
                               capture_output=True, text=True, timeout=60, cwd=tmp_path,
                               env=environ, stdin=subprocess.DEVNULL)
        assert probe.returncode == 0, (vendor, probe.stderr)
        registry = {(session, name): provider
                    for session, name, provider in json.loads(probe.stdout)}
        wlroots = tuple(sorted(name for (session, name), provider in registry.items()
                               if provider == 'Wl_Wlroots_WindowContext'
                               and session == 'wayland' and name != 'wlroots'))
        assert wlroots == module.WLROOTS_COMPOSITORS, vendor
        assert registry[('wayland', 'kwin_wayland')] == 'Wl_KWin_WindowContext', vendor
        # Taken over by later classes, which read the window themselves.
        assert registry[('wayland', 'sway')] == 'Wl_sway_WindowContext', vendor
        assert registry[('wayland', 'hyprland')] == 'Wl_Hyprland_WindowContext', vendor
    assert module.ACTIVATION_COMPOSITORS == ('kwin_wayland',) + module.WLROOTS_COMPOSITORS


def test_kwin_focus_stealing_level():
    module = _load()
    for stdout, expected in (('0\n', "'None' (0)"), ('1\n', "'Low' (1)"),
                             ('4\n', "'Extreme' (4)"), ('9\n', 'unknown (9)'),
                             ('', 'unknown (could not be read)'),
                             ('Medium\n', 'unknown (could not be read)')):
        def run(command, stdout=stdout, **kwargs):
            assert command[1:] == ['--file', 'kwinrc', '--group', 'Windows', '--key',
                                   'FocusStealingPreventionLevel', '--default', '1']
            return Answer(stdout)
        assert module.kwin_focus_stealing_level(lambda name: f'/usr/bin/{name}', run) == \
            expected, stdout
    tools = []
    assert module.kwin_focus_stealing_level(
        lambda name: tools.append(name) or None, None).startswith('unknown (no ')
    assert tools == ['kreadconfig6', 'kreadconfig5']

    def hang(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 1.5)
    assert module.kwin_focus_stealing_level(lambda name: f'/usr/bin/{name}', hang) == \
        'unknown (could not be read)'


# End of File #
