#!/usr/bin/env python3
"""
scripts/toshy-start-splash.py

The start splash: a small window shown by the start notice service
('scripts/toshy-start-notice.py') while the keymapper starts, to say "something is
happening, please wait".

An ordinary managed window: not resizable, kept above other windows where the toolkit
offers it, and placed by the toolkit where it can (see the backends below). The window
manager or compositor may give it the keyboard focus as it maps (whether it does is its own
business; nothing here depends on it). When it closes, the focus goes back to the window
that had it: for the window context providers (the KWin script, the wlroots service) that is
a window event, which is what the KWin kickstart dialog exists to produce. It ignores key
presses (Enter, Space or Escape cannot close it) and closes on a click.

Toolkits (backends), tried in this order, the first that imports and starts is used:
    gtk4    native on Wayland or X11, as the preferences app; the window manager or
            compositor places it (GTK4 cannot position a window; KWin centres new windows
            by default, sway floats a window of fixed size)
    tk      for installs without GTK4; an X11 client (on Wayland through XWayland; needs
            DISPLAY); asks for a place centred across the primary monitor ('xrandr
            --listmonitors') and a third of the way down it, which the window manager may
            override
With neither, the program ends with status 5 and the service falls back to notifications.
A backend is a class with the operations of Backend below; another toolkit is one more
class in BACKENDS, with no change anywhere else.

Dark or light: the window draws its own colours (PALETTES: GTK4 a style sheet of its own at
application priority, Tk its widget options), so the result does not depend on whether the
theme has a dark variant; on GTK 4.20 and later 'gtk-interface-color-scheme' is set too, for
the parts the theme still draws. The window never waits for the scheme. It opens with the
preferences app's theme ('gui_theme_mode' in the preferences database) when that is 'light'
or 'dark'; for 'auto' (the default) it opens in the toolkit's own colours and asks the
system's setting in the background, as the preferences app's 'Auto' gets it (libadwaita
reads the desktop portal's 'org.freedesktop.appearance' 'color-scheme': 1 dark, 0 or 2
light), here with 'busctl' or 'gdbus' under a short limit, and switches to its own colours
when the answer comes (one log line). No session bus, no portal (at a login it can take
many seconds to start), a hang, an unknown value or any error leaves the toolkit's own
colours, and the log says so. When the portal has no preference (0) or gives no answer, a
toolkit theme whose name clearly says dark draws the window dark (GTK_THEME when it is set,
else GTK's 'gtk-theme-name', ending in '-dark' or ':dark'; Xfce has no colour-scheme
preference at all), and the log line names which of them decided.

The window starts with the text of --initial ('starting' unless given) and can be shown for
a whole start sequence: it shows whenever the toolkit maps it, however late (a session that
is still coming up can take many seconds). Driven one way, by lines on stdin from the service:
    ready     show the ready text, close about 2 s after it is on screen
    failed    show the failure text, close about 10 s after it is on screen
    starting  back to the starting text, cancelling a close; the hard limit (--limit) starts
              again
    stopped   close now
    (EOF)     close now (the service has gone), or at the outcome's time when one shows
An --initial of 'ready' or 'failed' is that outcome from the start. It writes the line
'shown' to the status file once the toolkit reports the window mapped, and 'closed' when a
click (or the window's close button) closed it; '--status-file=-' writes them to stdout. The
texts come from the service (--text-starting, --text-ready, --text-failed), which holds them
for the notifications too; only the click line is kept here.

The click line: on a desktop whose window context provider needs a window activation to
start (KWin on Wayland, and the compositors that the keymapper's registry gives to its
wlroots provider; see needs_activation()), a window that has been on screen for
HINT_AFTER_MS without ever having the focus (focus stealing prevention, or focus under the
mouse) adds TEXT_CLICK_HINT, for the user to see where the window is visible: with KWin's
focus stealing prevention at 'Medium' or 'High' it can open behind the active window. The
first click after the line was shown only gives the window the focus (its close then hands
the focus back, the event the provider needs), whether the focus comes before the click
(GTK4 gives it on the press and the click on the release) or after it; later clicks close it
as usual. The cause goes to the log: on KWin, its focus stealing prevention level.

The window's application id (Wayland) and class (X11) are APP_ID, the name of the desktop
entry Toshy installs for it (NoDisplay), so that a task bar shows Toshy's icon and name.

Bounded: the whole program ends by SIGALRM after --limit seconds (also when a toolkit hangs
in its start), and it touches nothing but its window and the status file.

Usage: toshy-start-splash.py --status-file=PATH|- --text-starting=TEXT --text-ready=TEXT
                             --text-failed=TEXT [--initial=WORD] [--limit=SECONDS]
                             [--icon=PNG]
(each value joined to its option with '=', so a text starting with '-' is not an option)
"""
__version__ = '20261226'

import os
import re
import sys
import select
import shutil
import signal
import argparse
import importlib
import threading
import subprocess

# The Toshy folder (this file is in its 'scripts' folder), for the 'toshy_common' modules:
# last on the module path, so nothing in it can stand in for a standard module. The real path,
# as the folder can be reached through a link.
TOSHY_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if TOSHY_DIR not in sys.path:
    sys.path.append(TOSHY_DIR)

from toshy_common.window_icon import set_window_icon    # noqa: E402

TITLE = 'Toshy'
# The window's application id and class: the name of Toshy's desktop entry for the splash
# ('desktop-files/app.toshy.startsplash.desktop'). A context service may report it as the active
# window.
APP_ID = 'app.toshy.startsplash'
ICON_NAME = 'toshy_app_icon_rainbow'
# The owner's to change, like the other texts (those are in 'toshy-start-notice.py').
TEXT_CLICK_HINT = 'Click this window once, so Toshy can see which window is active.'
HINT_AFTER_MS = 2000
CLOSE_AFTER_MS = {'ready': 2000, 'failed': 10000}
POLL_MS = 100
STDIN_FD = 0                    # the service's pipe (a test sets another)
# The splash's own colours per scheme (background, text, border), drawn by both toolkits so
# that the window does not depend on whether the theme has a dark variant. Text on background
# is about 16:1 (dark) and 15:1 (light); every line, the click line included, is that text.
PALETTES = {'dark': ('#1c1c1c', '#f0f0f0', '#5a5a5a'),
            'light': ('#f6f5f4', '#1e1e1e', '#b0b0b0')}
# The GTK4 window's style class, the one the splash's own style sheet names.
CSS_CLASS = 'toshy-start-splash'
# The longest the window keeps looking for the portal's answer (its own calls are bounded by
# SCHEME_READ_SECS each); later, the colours stay as they are.
SCHEME_WAIT_MS = 5000
NO_PREFERENCE = 'default'       # the portal's 'no preference' (libadwaita's name for it)
NO_BACKEND_STATUS = 5
SCHEME_READ_SECS = 1.5          # each portal call ('ReadOne', then 'Read' on older portals)
PREFS_DB_SECS = 1               # the preferences database's busy wait
PORTAL_ARGS = ('org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop',
               'org.freedesktop.portal.Settings')
# Compositors that the keymapper gives to its wlroots window context provider: the names
# whose entry in the provider registry of xwaykeyz 'window_context.py', once every provider
# class is defined, is 'Wl_Wlroots_WindowContext', less the generic 'wlroots' (a test holds
# this list equal to that registry). Later classes take some of that class's own names
# (sway, Hyprland), and read the window from the compositor themselves. Compositors a user
# adds in the config ('wlroots_compositors') are not known here. With 'kwin_wayland', the
# process names of the desktops whose provider runs 'toshy-kwin-script-kickstart.sh'.
WLROOTS_COMPOSITORS = ('cwc', 'driftwm', 'kylin-wlcom', 'labwc', 'mango', 'miracle-wm', 'miriway',
                       'miriway-shell', 'niri', 'phoc', 'pinnacle', 'qtile', 'river', 'scroll',
                       'somewm', 'treeland', 'wayfire', 'xfwl4')
ACTIVATION_COMPOSITORS = ('kwin_wayland',) + WLROOTS_COMPOSITORS
PROC_SCAN_LIMIT = 4096
# KWin's 'FocusStealingPreventionLevel' (kwinrc, group 'Windows'): 0 to 4, default 1
# (KWin's 'kwin.kcfg').
KWIN_FSP_LEVELS = ('None', 'Low', 'Medium', 'High', 'Extreme')
KWIN_FSP_DEFAULT = 1


class BackendError(Exception):
    """A toolkit that is missing or cannot start (the expected miss: one log line)."""


def write_status(status_path, word):
    try:
        if status_path == '-':
            sys.stdout.write(word + '\n')
            sys.stdout.flush()
            return
        with open(status_path, 'a', encoding='utf-8') as status_file:
            status_file.write(word + '\n')
    except (OSError, ValueError, AttributeError):
        pass


def primary_monitor(screen_width, screen_height):
    """(x, y, width, height) of the primary monitor from 'xrandr --listmonitors' (the line
    with '*'), else the first monitor listed, else the whole screen."""
    whole = (0, 0, screen_width, screen_height)
    try:
        listing = subprocess.run(['xrandr', '--listmonitors'], capture_output=True, text=True,
                                 timeout=2, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return whole
    monitors = []
    for line in listing.splitlines()[1:]:
        words = line.split()
        if len(words) < 3:
            continue
        try:
            size, x_pos, y_pos = words[2].split('+')
            width = int(size.split('x')[0].split('/')[0])
            height = int(size.split('x')[1].split('/')[0])
            monitor = (int(x_pos), int(y_pos), width, height)
        except (ValueError, IndexError):
            continue
        if width > 0 and height > 0:
            monitors.append((words[1].startswith('+*'), monitor))
    for is_primary, monitor in monitors:
        if is_primary:
            return monitor
    return monitors[0][1] if monitors else whole


def stored_theme_mode(home):
    """'light', 'dark' or 'auto' from the preferences database ('auto' when unset or on
    any error). Read-only, with a short busy wait."""
    db_path = os.path.join(home or '/nonexistent', '.config', 'toshy',
                           'toshy_user_preferences.sqlite')
    if not os.path.isfile(db_path):
        return 'auto'
    try:
        import sqlite3
        from urllib.request import pathname2url
        cnxn = sqlite3.connect('file:' + pathname2url(db_path) + '?mode=ro', uri=True,
                               timeout=PREFS_DB_SECS)
        try:
            row = cnxn.execute('SELECT value FROM config_preferences WHERE name = ?',
                               ('gui_theme_mode',)).fetchone()
        finally:
            cnxn.close()
    except Exception:       # a missing table, a damaged file: the default
        return 'auto'
    value = str(row[0]).strip().lower() if row else 'auto'
    return value if value in ('light', 'dark') else 'auto'


def portal_color_scheme(environ, which=None, run=None):
    """The desktop portal's 'color-scheme' as 'dark', 'light' or NO_PREFERENCE, or None with
    a reason (no bus, no tool, no portal, a hang, an unknown value)."""
    which = which or shutil.which
    run = run or subprocess.run
    if not environ.get('DBUS_SESSION_BUS_ADDRESS'):
        return None, 'no session bus'
    commands = []
    for method in ('ReadOne', 'Read'):
        if which('busctl'):
            commands.append(['busctl', '--user', 'call', *PORTAL_ARGS, method, 'ss',
                             'org.freedesktop.appearance', 'color-scheme'])
        elif which('gdbus'):
            commands.append(['gdbus', 'call', '--session', '--dest', PORTAL_ARGS[0],
                             '--object-path', PORTAL_ARGS[1],
                             '--method', f'{PORTAL_ARGS[2]}.{method}',
                             'org.freedesktop.appearance', 'color-scheme'])
    if not commands:
        return None, "no 'busctl' or 'gdbus'"
    reason = 'no portal answer'
    for command in commands:
        try:
            answer = run(command, capture_output=True, text=True, timeout=SCHEME_READ_SECS,
                         stdin=subprocess.DEVNULL, env=dict(environ))
        except subprocess.TimeoutExpired:
            return None, 'the portal did not answer in time'
        except (OSError, subprocess.SubprocessError, ValueError) as run_err:
            return None, f"the portal read failed ('{run_err}')"
        if answer.returncode != 0:
            continue        # 'ReadOne' is missing on older portals: try 'Read'
        found = re.search(r'(?:\bu|uint32)\s+(\d{1,3})\b', answer.stdout or '')
        if not found:
            return None, f"an answer not understood ('{(answer.stdout or '').strip()[:60]}')"
        value = int(found.group(1))
        if value == 1:
            return 'dark', 'the system prefers dark'
        if value == 2:
            return 'light', 'the system prefers light'
        if value == 0:
            return NO_PREFERENCE, 'the system has no preference'
        return None, f'an unknown color-scheme value {value}'
    return None, reason


def initial_scheme(environ):
    """The scheme the window opens with, known without waiting: ('dark' or 'light', why,
    False) from the preferences' stored theme, else (None, why, True): the toolkit's own
    colours, and the portal is to be asked while the window opens."""
    stored = stored_theme_mode(environ.get('HOME'))
    if stored in PALETTES:
        return stored, f"the preferences' theme is '{stored}'", False
    return None, "the preferences' theme is 'auto'; asking the desktop portal", True


def dark_theme_hint(environ, toolkit_theme):
    """Why the toolkit's theme is a dark one when its name clearly says so (it ends in '-dark'
    or ':dark', case ignored), else None: GTK_THEME when it is set (GTK then uses it instead
    of its setting), else GTK's 'gtk-theme-name' (None from a toolkit without one)."""
    gtk_theme = environ.get('GTK_THEME', '')
    if gtk_theme.strip():
        source, name = 'GTK_THEME', gtk_theme
    elif isinstance(toolkit_theme, str):
        source, name = "GTK's 'gtk-theme-name'", toolkit_theme
    else:
        return None
    name = name.strip()
    if name.lower().endswith(('-dark', ':dark')):
        return f"{source} is '{name[:60]}', a dark theme"
    return None


def run_in_background(work):
    """Run 'work' in a daemon thread (a test runs it another way). It must touch no toolkit:
    the window's main loop picks up what it leaves."""
    threading.Thread(target=work, name='toshy-splash-scheme', daemon=True).start()


def palette_css(scheme):
    """The GTK4 style sheet of the splash's own colours for 'dark' or 'light': the window
    (CSS_CLASS), its labels and title bar, and their borders."""
    background, text, edge = PALETTES[scheme]
    window = f'window.{CSS_CLASS}'
    return (f'{window}, {window}.background {{ background-color: {background}; '
            f'color: {text}; border-color: {edge}; }}\n'
            f'{window} label {{ color: {text}; }}\n'
            f'{window} headerbar, {window} .titlebar {{ background: {background}; '
            f'color: {text}; border-color: {edge}; box-shadow: none; }}\n')


def load_css(provider, css):
    """Load 'css' into a GtkCssProvider, replacing what it held: 'load_from_string' from GTK
    4.12, else 'load_from_data' (bytes before 4.12; text and a length on newer bindings)."""
    if hasattr(provider, 'load_from_string'):
        provider.load_from_string(css)
        return
    try:
        provider.load_from_data(css.encode('utf-8'))
    except TypeError:
        provider.load_from_data(css, -1)


def needs_activation(environ, proc_dir='/proc', log=None):
    """The compositor's process name when this is a Wayland session whose window context
    provider needs a window activation (a process of this user named as in
    ACTIVATION_COMPOSITORS), else None. A bounded scan of the process folder: when it has
    more than PROC_SCAN_LIMIT processes, the rest are not looked at, and 'log' says so."""
    if (environ.get('XDG_SESSION_TYPE') or '').strip().lower() != 'wayland':
        return None
    try:
        entries = [name for name in os.listdir(proc_dir) if name.isdigit()]
    except OSError:
        return None
    if len(entries) > PROC_SCAN_LIMIT and log is not None:
        log(f"more than {PROC_SCAN_LIMIT} processes in '{proc_dir}'; only that many were "
            f"looked at for the compositor.")
    own_uid = os.getuid()
    for name in entries[:PROC_SCAN_LIMIT]:
        try:
            if os.stat(os.path.join(proc_dir, name)).st_uid != own_uid:
                continue
            with open(os.path.join(proc_dir, name, 'comm'), encoding='utf-8',
                      errors='replace') as comm_file:
                comm = comm_file.read(64).strip().lower()
        except OSError:
            continue
        if comm in ACTIVATION_COMPOSITORS:
            return comm
    return None


def color_scheme_setting(gtk_module, scheme):
    """The GtkSettings property and value that ask GTK's theme for the scheme, for the parts
    the theme still draws: from GTK 4.20 'gtk-interface-color-scheme' (a
    GtkInterfaceColorScheme, DARK or LIGHT); before it None. The older
    'gtk-application-prefer-dark-theme' is never set: GTK 4.20 deprecates it, and the
    splash's own colours do not need it."""
    enum = getattr(gtk_module, 'InterfaceColorScheme', None)
    try:
        has_scheme = (enum is not None and gtk_module.Settings.find_property(
            'gtk-interface-color-scheme') is not None)
    except (AttributeError, TypeError):
        has_scheme = False
    if has_scheme:
        return 'gtk-interface-color-scheme', enum.DARK if scheme == 'dark' else enum.LIGHT
    return None


def kwin_focus_stealing_level(which=None, run=None):
    """KWin's focus stealing prevention level as text for the log, read with 'kreadconfig6'
    (or 'kreadconfig5') under a short limit, or a reason it is not known."""
    which = which or shutil.which
    run = run or subprocess.run
    tool = which('kreadconfig6') or which('kreadconfig5')
    if not tool:
        return "unknown (no 'kreadconfig6' or 'kreadconfig5')"
    try:
        answer = run([tool, '--file', 'kwinrc', '--group', 'Windows', '--key',
                      'FocusStealingPreventionLevel', '--default', str(KWIN_FSP_DEFAULT)],
                     capture_output=True, text=True, timeout=SCHEME_READ_SECS,
                     stdin=subprocess.DEVNULL)
        level = int((answer.stdout or '').strip())
    except (OSError, subprocess.SubprocessError, ValueError):
        return 'unknown (could not be read)'
    if 0 <= level < len(KWIN_FSP_LEVELS):
        return f"'{KWIN_FSP_LEVELS[level]}' ({level})"
    return f'unknown ({level})'


class Backend:
    """What a toolkit provides. 'build' shows the window with 'events.text', and raises
    BackendError when the toolkit is missing or cannot start."""
    name = ''

    def build(self, icon_path, scheme, events):
        """'events' has on_click() and on_focus(has_focus), for the backend to call."""
        raise NotImplementedError

    def set_text(self, text):
        raise NotImplementedError

    def set_scheme(self, scheme):
        """Draw the splash's own colours for 'dark' or 'light' (PALETTES); None when done,
        else a few words on why not (the colours then stay as they were)."""
        raise NotImplementedError

    def theme_name(self):
        """The toolkit's theme name, for dark_theme_hint(); None when it has none."""
        return None

    def after(self, delay_ms, callback):
        raise NotImplementedError

    def shown(self):
        raise NotImplementedError

    def close(self):
        raise NotImplementedError

    def run(self):
        raise NotImplementedError


class TkBackend(Backend):
    name = 'tk'

    def __init__(self, tkinter=None):
        self.tkinter = tkinter

    def build(self, icon_path, scheme, events):
        on_click = events.on_click
        # (widget, its colour roles): the colours are given by set_scheme(), at once for a
        # scheme known now, later when the portal answers; until then Tk's own.
        self.coloured = []
        if self.tkinter is None:
            try:
                self.tkinter = importlib.import_module('tkinter')
            except ImportError as import_err:
                raise BackendError(f"no Tk ('{import_err}')") from None
        tkinter = self.tkinter
        try:
            # The class gives WM_CLASS (APP_ID, and the same with a capital first letter).
            self.root = tkinter.Tk(className=APP_ID)
        except tkinter.TclError as tcl_err:
            raise BackendError(f"Tk could not start ('{tcl_err}')") from None
        root = self.root
        root.withdraw()
        root.title(TITLE)
        root.resizable(False, False)
        root.protocol('WM_DELETE_WINDOW', on_click)
        # Key presses do nothing: 'break' ends their handling at the window.
        root.bind_all('<Key>', lambda _event: 'break')
        for name, value in (('-type', 'dialog'), ('-topmost', True)):
            try:
                root.attributes(name, value)    # '-type': X11 only, before the window maps
            except tkinter.TclError:
                pass
        self.coloured.append((root, ('background',)))
        frame = tkinter.Frame(root, padx=22, pady=16, highlightthickness=1)
        frame.pack(fill='both', expand=True)
        self.coloured.append((frame, ('background', 'highlightbackground',
                                      'highlightcolor')))
        self.icon = None
        if icon_path:
            try:
                self.icon = tkinter.PhotoImage(file=icon_path)
                factor = max(1, self.icon.width() // 64)
                self.icon = self.icon.subsample(factor, factor)
                icon_label = tkinter.Label(frame, image=self.icon)
                icon_label.grid(row=0, column=0, rowspan=2, padx=(0, 16), sticky='n')
                self.coloured.append((icon_label, ('background',)))
                root.iconphoto(True, self.icon)     # _NET_WM_ICON, for a task bar
            except (tkinter.TclError, OSError):
                self.icon = None
        title = tkinter.Label(frame, text=TITLE, font=('TkDefaultFont', 14, 'bold'),
                              anchor='w')
        title.grid(row=0, column=1, sticky='w')
        self.message = tkinter.Label(frame, text=events.text, justify='left', anchor='w',
                                     font=('TkDefaultFont', 11), wraplength=480)
        self.message.grid(row=1, column=1, sticky='w', pady=(6, 0))
        for label in (title, self.message):
            self.coloured.append((label, ('background', 'foreground')))
        if scheme in PALETTES:
            self.set_scheme(scheme)
        # On the window only: every child carries its toplevel in its bindtags, so a click
        # on any part reaches this binding once (a binding on a child as well ran twice).
        root.bind('<Button-1>', lambda _event=None: on_click())
        # Focus changes: asked again a moment later, when Tk has settled who has it.
        for event_name in ('<FocusIn>', '<FocusOut>'):
            root.bind(event_name, lambda _event=None: root.after(
                10, lambda: events.on_focus(root.focus_displayof() is not None)))
        root.update_idletasks()
        width, height = root.winfo_reqwidth(), root.winfo_reqheight()
        mon_x, mon_y, mon_width, mon_height = primary_monitor(root.winfo_screenwidth(),
                                                              root.winfo_screenheight())
        left = mon_x + max(0, (mon_width - width) // 2)
        top = mon_y + max(0, (mon_height - height) // 3)
        # The position only (the size follows the text): centred across the primary monitor,
        # a third of the way down; a window manager may place it elsewhere.
        root.geometry(f'+{left}+{top}')
        root.deiconify()

    def set_text(self, text):
        self.message.configure(text=text)

    def set_scheme(self, scheme):
        background, text, edge = PALETTES[scheme]
        values = {'background': background, 'foreground': text, 'highlightbackground': edge,
                  'highlightcolor': edge}
        try:
            for widget, roles in self.coloured:
                widget.configure(**{role: values[role] for role in roles})
        except self.tkinter.TclError as tcl_err:
            return f"Tk refused a colour ('{tcl_err}')"
        return None

    def after(self, delay_ms, callback):
        self.root.after(delay_ms, callback)

    def shown(self):
        return bool(self.root.winfo_viewable())

    def close(self):
        self.root.destroy()

    def run(self):
        self.root.mainloop()


class Gtk4Backend(Backend):
    name = 'gtk4'

    def __init__(self, gi_module=None):
        self.gi_module = gi_module
        self.mapped = False

    def build(self, icon_path, scheme, events):
        on_click = events.on_click
        try:
            gi_module = self.gi_module or importlib.import_module('gi')
            gi_module.require_version('Gtk', '4.0')
            gi_module.require_version('Gdk', '4.0')
            # Each namespace is imported as a module: 'gi.repository' has no 'Gtk' attribute
            # until 'gi.repository.Gtk' has been imported.
            prefix = gi_module.__name__ + '.repository.'
            Gtk, Gdk, self.GLib = (importlib.import_module(prefix + name)
                                   for name in ('Gtk', 'Gdk', 'GLib'))
        except (ImportError, ValueError, AttributeError) as import_err:
            raise BackendError(f"no GTK4 ('{import_err}')") from None
        # The program name is the Wayland application id (GTK uses it when no GtkApplication
        # sets one) and the X11 class (WM_CLASS): APP_ID, the desktop entry's name. Without it
        # the window reports a generic 'GTK Application'.
        self.GLib.set_prgname(APP_ID)
        self.GLib.set_application_name(TITLE)
        # 'init_check()' can say True with no display at all (seen with GTK 4.24 and no
        # DISPLAY or WAYLAND_DISPLAY), so the display itself is asked for too.
        if not Gtk.init_check() or Gdk.Display.get_default() is None:
            raise BackendError('GTK4 could not start (no display)')
        self.Gtk = Gtk
        self.display = Gdk.Display.get_default()
        self.provider = None
        self.loop = self.GLib.MainLoop()
        window = self.window = Gtk.Window(title=TITLE)
        # The splash's own style sheet names this class (palette_css()).
        window.add_css_class(CSS_CLASS)
        window.set_resizable(False)
        set_window_icon(window, ICON_NAME)      # on Wayland it comes from the desktop entry
        window.connect('map', lambda *_args: setattr(self, 'mapped', True))
        window.connect('notify::is-active', lambda win, *_args: events.on_focus(
            bool(win.get_property('is-active'))))
        # The close button: the same as a click; True keeps GTK from closing it by itself.
        window.connect('close-request', lambda *_args: on_click() or True)
        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', lambda *_args: True)    # handled: nothing happens
        window.add_controller(keys)
        click = Gtk.GestureClick()
        click.connect('released', lambda *_args: on_click())
        window.add_controller(click)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        for side in ('top', 'bottom', 'start', 'end'):
            getattr(box, f'set_margin_{side}')(18)
        if icon_path and os.path.isfile(icon_path):
            image = Gtk.Image.new_from_file(icon_path)
            image.set_pixel_size(64)
            box.append(image)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        title = Gtk.Label(label=TITLE, xalign=0)
        title.add_css_class('title-3')
        self.message = Gtk.Label(label=events.text, xalign=0, wrap=True, max_width_chars=60)
        texts.append(title)
        texts.append(self.message)
        box.append(texts)
        window.set_child(box)
        # A scheme known now is drawn from the first frame; with none, the theme's colours
        # until set_scheme() comes. A style that cannot be set leaves the theme's colours.
        if scheme in PALETTES:
            self.set_scheme(scheme)
        window.present()

    def set_text(self, text):
        self.message.set_text(text)

    def set_scheme(self, scheme):
        """The splash's own colours: a style sheet of its own at application priority (the
        theme cannot override it, with or without a dark variant), and, where GTK has it,
        'gtk-interface-color-scheme' for the parts the theme still draws."""
        Gtk = self.Gtk
        try:
            setting = color_scheme_setting(Gtk, scheme)
            settings = Gtk.Settings.get_default()
            if settings is not None and setting is not None:
                settings.set_property(*setting)
            if self.provider is None:
                provider = Gtk.CssProvider()
                Gtk.StyleContext.add_provider_for_display(
                    self.display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
                self.provider = provider
            load_css(self.provider, palette_css(scheme))
        except (AttributeError, TypeError, ValueError,
                getattr(self.GLib, 'Error', TypeError)) as style_err:
            return f"GTK refused the style ('{style_err}')"
        return None

    def theme_name(self):
        try:
            settings = self.Gtk.Settings.get_default()
            name = settings.get_property('gtk-theme-name') if settings is not None else None
        except (AttributeError, TypeError, ValueError):
            return None
        return name if isinstance(name, str) else None

    def after(self, delay_ms, callback):
        def once():
            callback()
            return False
        self.GLib.timeout_add(delay_ms, once)

    def shown(self):
        return self.mapped

    def close(self):
        self.window.destroy()
        self.loop.quit()

    def run(self):
        self.loop.run()


BACKENDS = (Gtk4Backend, TkBackend)


def choose_backend(icon_path, events, backends, scheme):
    """The first backend that starts, and a few words on why the ones before it did not."""
    passed = []
    for backend in backends:
        try:
            backend.build(icon_path, scheme, events)
        except BackendError as backend_err:
            passed.append(f"{backend.name}: {backend_err}")
            continue
        return backend, f"using {backend.name}" + (f" ({'; '.join(passed)})" if passed else '')
    return None, f"no window ({'; '.join(passed)})"


class Splash:
    """The window's logic, the same for every backend."""

    def __init__(self, status_path, texts, activation_by=None, log=None, rearm=None,
                 initial='starting'):
        self.status_path = status_path
        self.texts = texts                      # 'starting', 'ready', 'failed'
        self.activation_by = activation_by      # the compositor that needs an activation
        self.log = log or (lambda text: print(f'Toshy start splash: {text}', file=sys.stderr,
                                              flush=True))
        self.rearm = rearm or (lambda: None)    # starts the hard limit again
        self.backend = None
        self.closing = False
        self.stdin_open = True
        self.reported_shown = False
        self.pending = b''
        self.initial = initial if initial in texts else 'starting'
        self.text = texts[self.initial]
        self.outcome = None             # 'ready' or 'failed' while one shows
        self.generation = 0             # a scheduled close counts only for its own outcome
        self.ever_focused = False       # for the click line only
        self.hint_shown = False
        self.hint_clicked = False
        self.scheme = None              # the splash's own colours drawn now, if any
        self.scheme_answer = None       # (scheme, why) from the portal, once it answered
        self.scheme_watched = False
        self.scheme_waited_ms = 0
        self.environ = {}               # for dark_theme_hint() (GTK_THEME)

    def watch_scheme(self, lookup, background=None):
        """Ask 'lookup' (the portal's colour scheme: (scheme or None, why)) in the background,
        before the window is built; the window's loop switches the colours when it answers
        (check_scheme). The window never waits for it."""
        self.scheme_watched = True

        def work():
            try:
                answer = lookup()
            except Exception as lookup_err:     # a broken tool, a bug: the colours stay
                answer = (None, f"the portal read failed ('{lookup_err}')")
            self.scheme_answer = answer
        (background or run_in_background)(work)

    def check_scheme(self):
        """Switch to the portal's scheme once it answered (one log line either way); stop
        looking after SCHEME_WAIT_MS."""
        if self.closing:
            return
        answer = self.scheme_answer
        if answer is None:
            self.scheme_waited_ms += POLL_MS
            if self.scheme_waited_ms >= SCHEME_WAIT_MS:
                waited = f"no answer about the colour scheme in {SCHEME_WAIT_MS // 1000} s"
                hint = self.dark_hint()
                if hint is None:
                    self.log(f"{waited}; the colours stay as they are.")
                    return
                self.switch_scheme('dark', f"{waited}, and {hint}")
                return
            self.backend.after(POLL_MS, self.check_scheme)
            return
        try:
            scheme, why = answer
        except (TypeError, ValueError):
            scheme, why = None, f"an answer not understood ('{str(answer)[:60]}')"
        # No preference from the desktop, or no answer: a toolkit theme whose name says dark
        # decides (Xfce has no colour-scheme preference); otherwise as libadwaita shows no
        # preference (light), or the toolkit's own colours.
        if scheme not in PALETTES:
            hint = self.dark_hint()
            if hint is not None:
                if scheme != NO_PREFERENCE:
                    why = f"no colour scheme from the desktop ({why})"
                scheme, why = 'dark', f"{why}, and {hint}"
            elif scheme == NO_PREFERENCE:
                scheme, why = 'light', f"{why} (light, as libadwaita shows it)"
            else:
                self.log(f"no colour scheme from the desktop ({why}); the toolkit's own "
                         f"colours stay.")
                return
        self.switch_scheme(scheme, why)

    def dark_hint(self):
        """dark_theme_hint() for this window's toolkit and environment."""
        try:
            toolkit_theme = self.backend.theme_name()
        except Exception:       # a toolkit that fails to say: no hint
            toolkit_theme = None
        return dark_theme_hint(self.environ, toolkit_theme)

    def switch_scheme(self, scheme, why):
        """Draw 'scheme' now (one log line), unless it is drawn already."""
        if scheme == self.scheme:
            return
        refused = self.backend.set_scheme(scheme)
        if refused:
            self.log(f"the colours could not be switched to {scheme} ({why}): {refused}.")
            return
        self.scheme = scheme
        self.log(f"colours switched to {scheme} after the window opened ({why}).")

    def set_text(self, text):
        self.text = text
        self.backend.set_text(text)

    def hint_text(self):
        return f"{self.texts['starting']}\n\n{TEXT_CLICK_HINT}"

    def on_focus(self, has_focus):
        if self.closing or self.backend is None or not has_focus:
            return
        self.ever_focused = True
        if self.hint_shown and self.text == self.hint_text():
            self.set_text(self.texts['starting'])

    def maybe_hint(self):
        """Add the click line when the window has never had the focus."""
        if (self.closing or self.ever_focused or self.hint_shown
                or self.outcome is not None or self.text != self.texts['starting']):
            return
        self.hint_shown = True
        self.set_text(self.hint_text())
        cause = ''
        if self.activation_by == 'kwin_wayland':
            cause = f'; KWin focus stealing prevention: {kwin_focus_stealing_level()}'
        self.log(f"no keyboard focus after {HINT_AFTER_MS // 1000} s on "
                 f"'{self.activation_by}'; asking for a click{cause}.")

    def start(self, backend):
        self.backend = backend
        if self.initial in CLOSE_AFTER_MS:
            self.handle(self.initial)
        backend.after(POLL_MS, self.poll)
        backend.after(POLL_MS, self.check_shown)
        if self.scheme_watched:
            backend.after(POLL_MS, self.check_scheme)

    def check_shown(self):
        if self.closing or self.reported_shown:
            return
        if self.backend.shown():
            self.reported_shown = True
            write_status(self.status_path, 'shown')
            # An outcome that came before the window was on screen shows its full time now.
            self.schedule_close()
            if self.activation_by:
                self.backend.after(HINT_AFTER_MS, self.maybe_hint)
            return
        self.backend.after(POLL_MS, self.check_shown)

    def schedule_close(self):
        if self.outcome is None or not self.reported_shown:
            return
        generation = self.generation
        self.backend.after(CLOSE_AFTER_MS[self.outcome], lambda: self.close_for(generation))

    def on_click(self):
        # The first click after the click line was shown answers it: it gives the focus only.
        # Decided from that fact, not from the text shown, which the focus (GTK4 gives it on
        # the press, before the click on the release) may have changed back already.
        if self.hint_shown and not self.hint_clicked:
            self.hint_clicked = True
            return
        if self.backend is not None and not self.closing:
            write_status(self.status_path, 'closed')
            self.close()

    def close(self):
        if not self.closing and self.backend is not None:
            self.closing = True
            self.backend.close()

    def handle(self, word):
        if word in CLOSE_AFTER_MS:
            self.generation += 1
            self.outcome = word
            self.set_text(self.texts[word])
            self.schedule_close()
        elif word == 'starting':
            # The service follows a new start: the hard limit starts again, shown or not.
            self.rearm()
            if self.outcome is None:
                return
            self.generation += 1            # the outcome's close no longer counts
            self.outcome = None
            # The click line stays while the window has never had the focus.
            unanswered = self.hint_shown and not self.ever_focused
            self.set_text(self.hint_text() if unanswered else self.texts['starting'])
        elif word == 'stopped':
            self.close()

    def close_for(self, generation):
        if generation == self.generation:
            self.close()

    def poll(self):
        """Read whatever the service sent (never blocks; whole lines only)."""
        if self.closing or not self.stdin_open:
            return
        while True:
            try:
                readable, _, _ = select.select([STDIN_FD], [], [], 0)
                chunk = os.read(STDIN_FD, 4096) if readable else None
            except OSError:
                chunk = b''
            if chunk is None:
                break
            if chunk == b'':
                # The service has gone: close now, or at the outcome's time when one shows.
                self.stdin_open = False
                if self.outcome is None:
                    self.close()
                return
            self.pending += chunk
            while b'\n' in self.pending:
                line, self.pending = self.pending.split(b'\n', 1)
                self.handle(line.decode('utf-8', 'replace').strip())
                if self.closing or not self.stdin_open:
                    return
            if len(self.pending) > 4096:
                self.pending = b''
        self.backend.after(POLL_MS, self.poll)


def main(argv=None, backends=None):
    parser = argparse.ArgumentParser(description='The Toshy start splash window.')
    parser.add_argument('--status-file', required=True)
    parser.add_argument('--limit', type=int, default=90)
    parser.add_argument('--icon', default='')
    parser.add_argument('--initial', default='starting',
                        choices=('starting', 'ready', 'failed'))
    for name in ('starting', 'ready', 'failed'):
        parser.add_argument(f'--text-{name}', required=True)
    args = parser.parse_args(argv)
    texts = {'starting': args.text_starting, 'ready': args.text_ready,
             'failed': args.text_failed}
    # The hard limit: SIGALRM's default action ends the process, even inside a toolkit.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    limit_secs = max(1, min(args.limit, 600))
    signal.alarm(limit_secs)
    if backends is None:
        backends = [backend_class() for backend_class in BACKENDS]
    splash = Splash(args.status_file, texts, rearm=lambda: signal.alarm(limit_secs),
                    initial=args.initial)
    splash.activation_by = needs_activation(os.environ, log=splash.log)
    scheme, scheme_reason, ask_portal = initial_scheme(os.environ)
    if ask_portal:
        environ = dict(os.environ)
        splash.watch_scheme(lambda: portal_color_scheme(environ))
    backend, reason = choose_backend(args.icon, splash, backends, scheme)
    colours = scheme or "the toolkit's own colours"
    print(f"Toshy start splash: {reason}; {colours} ({scheme_reason}).", file=sys.stderr,
          flush=True)
    if backend is None:
        return NO_BACKEND_STATUS
    splash.scheme = scheme
    splash.environ = dict(os.environ)
    splash.start(backend)
    backend.run()
    return 0


if __name__ == '__main__':
    from toshy_common.stdio_fence import harden_stdio
    harden_stdio()
    sys.exit(main())

# End of file #
