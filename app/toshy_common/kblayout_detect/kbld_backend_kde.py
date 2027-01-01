# toshy_common/kblayout_detect/kbld_backend_kde.py
"""KDE Plasma keyboard-layout backend.

Resolves the active layout via org.kde.KeyboardLayouts (getLayout plus the
layoutChanged signal) and maps the index to (layout, variant) through kxkbrc.
When kxkbrc lists no layouts, Plasma uses the system keyboard settings, and so
does this backend: on Wayland as Plasma passed them on at login
(XKB_DEFAULT_LAYOUT and XKB_DEFAULT_VARIANT), then from systemd-localed, or from
/etc/default/keyboard where localed can't tell.

Backends never import each other - only kbld_backend_base and the shared
kblayout_common types.
"""

__version__ = '20261231'

import os
import shlex
import threading


# Guarded PyGObject import: the module must still load (for graceful
# degradation) on systems without gi.
try:
    import gi
    gi.require_version('Gio', '2.0')
    gi.require_version('GLib', '2.0')
    from gi.repository import Gio, GLib
    _HAVE_GI = True
except (ImportError, ValueError):
    _HAVE_GI = False


from toshy_common.kblayout_common import make_layout_spec
from toshy_common.kblayout_detect.kbld_backend_base import (
    LayoutBackend,
    _warn,
)


KDE_DBUS_SERVICE    = 'org.kde.keyboard'
KDE_DBUS_PATH       = '/Layouts'
KDE_DBUS_INTERFACE  = 'org.kde.KeyboardLayouts'
KDE_DBUS_TIMEOUT_MS = 2000
KDE_KXKBRC_PATH     = '~/.config/kxkbrc'

LOCALE1_DBUS_SERVICE    = 'org.freedesktop.locale1'
LOCALE1_DBUS_PATH       = '/org/freedesktop/locale1'
LOCALE1_DBUS_INTERFACE  = 'org.freedesktop.locale1'
SYSTEM_KEYBOARD_PATH    = '/etc/default/keyboard'


def split_xkb_layouts(layouts_str, variants_str):
    """Split comma-separated XKB layout and variant strings into parallel lists.

    Returns (layout_lst, variant_lst), both the same length, where a missing or
    empty variant is the empty string, or ([], []) when no layout is given.
    """
    if not layouts_str.strip():
        return [], []
    layout_lst = [item.strip() for item in layouts_str.split(',')]
    variant_lst = [item.strip() for item in variants_str.split(',')]
    variant_lst += [''] * (len(layout_lst) - len(variant_lst))
    return layout_lst, variant_lst[:len(layout_lst)]


def parse_kxkbrc_layouts(text):
    """Parse a kxkbrc file's [Layout] section into parallel lists.

    Returns (layout_lst, variant_lst) as split_xkb_layouts does, or ([], [])
    if there is no usable [Layout] section. KDE writes LayoutList and
    VariantList as positionally-parallel, comma-separated values, e.g.

        LayoutList=us,us,fr
        VariantList=,mac-iso,azerty
    """
    values = {'LayoutList': '', 'VariantList': ''}
    in_layout_section = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('['):
            in_layout_section = (line == '[Layout]')
            continue
        if not in_layout_section or '=' not in line:
            continue

        key, _, value = line.partition('=')
        key = key.strip()
        if key in values:
            values[key] = value.strip()

    return split_xkb_layouts(values['LayoutList'], values['VariantList'])


def parse_etc_default_keyboard(text):
    """Parse XKBLAYOUT and XKBVARIANT from /etc/default/keyboard text.

    The file holds shell assignments, so values can be quoted and followed by a
    comment. Returns (layout_lst, variant_lst) as split_xkb_layouts does.
    """
    values = {'XKBLAYOUT': '', 'XKBVARIANT': ''}
    for raw_line in text.splitlines():
        try:
            words = shlex.split(raw_line, comments=True)
        except ValueError:          # a quote that is not closed
            continue
        for word in words:
            key, _, value = word.partition('=')
            if key in values:
                values[key] = value
    return split_xkb_layouts(values['XKBLAYOUT'], values['XKBVARIANT'])


class KdeBackend(LayoutBackend):
    """KDE Plasma layout detection.

    The live active index comes from org.kde.KeyboardLayouts.getLayout() and
    the layoutChanged(u) signal (focus-independent, since it is a session-bus
    broadcast). The index is resolved to (layout, variant) through kxkbrc's
    parallel LayoutList/VariantList, which carry the precise XKB variant codes
    that the D-Bus longName only describes in prose. getLayoutsList() is used
    as a cross-check (its shortNames must match the leading slice of kxkbrc's
    LayoutList) and as the source of the human-readable label.

    When kxkbrc lists no layouts, the system keyboard settings take its place,
    with the same cross-check; see _read_layout_sources.
    """

    name = 'kde-dbus'
    priority = 100

    @classmethod
    def claims(cls, desktop_env, session_type):
        return 'kde' in desktop_env or 'plasma' in desktop_env

    def __init__(self):
        self._init_watch_state()
        self.session_type = None    # the registry sets it
        self._table = []        # list of LayoutSpec, indexed by layout index
        self._sub_ids = []

    def available(self):
        if not _HAVE_GI:
            return False
        try:
            self._call_get_layout()     # liveness probe; no main loop needed
            return True
        except Exception:
            return False

    # ── synchronous D-Bus helpers (no running loop required) ──

    def _bus(self):
        return Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def _call_get_layout(self):
        reply = self._bus().call_sync(
            KDE_DBUS_SERVICE, KDE_DBUS_PATH, KDE_DBUS_INTERFACE,
            'getLayout', None, GLib.VariantType.new('(u)'),
            Gio.DBusCallFlags.NONE, KDE_DBUS_TIMEOUT_MS, None,
        )
        return reply.unpack()[0]

    def _call_get_layouts_list(self):
        reply = self._bus().call_sync(
            KDE_DBUS_SERVICE, KDE_DBUS_PATH, KDE_DBUS_INTERFACE,
            'getLayoutsList', None, GLib.VariantType.new('(a(sss))'),
            Gio.DBusCallFlags.NONE, KDE_DBUS_TIMEOUT_MS, None,
        )
        # Each entry is (shortName, displayName, longName).
        return reply.unpack()[0]

    def _read_kxkbrc(self):
        path = os.path.expanduser(KDE_KXKBRC_PATH)
        if not os.path.isfile(path):
            return [], []
        try:
            with open(path, 'r') as kxkbrc_file:
                text = kxkbrc_file.read()
        except OSError as read_err:
            _warn(f'Could not read {path}: {read_err}')
            return [], []
        return parse_kxkbrc_layouts(text)

    def _read_login_env(self):
        """Read the system layouts as Plasma passed them to KWin at login.

        startplasma-wayland sets these variables from systemd-localed, and the
        session's services inherit them. Unlike localed itself, they don't
        change when the system settings are changed during the session, and
        neither does the layout that KWin uses. Plasma on X11 doesn't use them.
        """
        if (self.session_type or '').casefold() != 'wayland':
            return [], []
        return split_xkb_layouts(
            os.environ.get('XKB_DEFAULT_LAYOUT', ''),
            os.environ.get('XKB_DEFAULT_VARIANT', ''),
        )

    def _read_localed(self):
        """Read the current system layouts from systemd-localed."""
        try:
            reply = Gio.bus_get_sync(Gio.BusType.SYSTEM, None).call_sync(
                LOCALE1_DBUS_SERVICE, LOCALE1_DBUS_PATH,
                'org.freedesktop.DBus.Properties', 'GetAll',
                GLib.Variant('(s)', (LOCALE1_DBUS_INTERFACE,)),
                GLib.VariantType.new('(a{sv})'),
                Gio.DBusCallFlags.NONE, KDE_DBUS_TIMEOUT_MS, None,
            )
            props = reply.unpack()[0]
        except Exception:           # no systemd, or localed can't be reached
            return [], []
        return split_xkb_layouts(props.get('X11Layout', ''), props.get('X11Variant', ''))

    def _read_etc_default_keyboard(self):
        """Read the system layouts from /etc/default/keyboard (Debian family)."""
        try:
            with open(SYSTEM_KEYBOARD_PATH, 'r') as keyboard_file:
                text = keyboard_file.read()
        except (OSError, UnicodeDecodeError):
            return [], []
        return parse_etc_default_keyboard(text)

    def _read_layout_sources(self):
        """Yield (source name, layouts, variants) of the settings Plasma can be using.

        Only kxkbrc when it lists layouts. Otherwise the system settings, the
        ones that KWin started with first.
        """
        layout_lst, variant_lst = self._read_kxkbrc()
        if layout_lst:
            yield 'kxkbrc', layout_lst, variant_lst
            return

        layout_lst, variant_lst = self._read_login_env()
        if layout_lst:
            yield 'XKB_DEFAULT_LAYOUT', layout_lst, variant_lst

        source = 'systemd-localed'
        layout_lst, variant_lst = self._read_localed()
        if not layout_lst:
            source = SYSTEM_KEYBOARD_PATH
            layout_lst, variant_lst = self._read_etc_default_keyboard()
        if layout_lst:
            yield source, layout_lst, variant_lst

    def _build_table(self):
        """Build the index -> LayoutSpec table from the D-Bus list and the settings."""
        dbus_list = self._call_get_layouts_list()
        dbus_names = [entry[0] for entry in dbus_list]
        mismatches = []

        # Preferred path: the settings supply precise variant codes. getLayout()
        # indexes the live (loaded) set that getLayoutsList returns, and that
        # set is the leading slice of kxkbrc: KDE loads only the first few
        # layouts as XKB groups (the "main layouts") and leaves any extras as
        # configured-but-unloaded "spares" further down kxkbrc. So kxkbrc is
        # normally *longer* than the D-Bus list, which is expected, not a
        # mismatch. Trust the variants as long as the layout codes line up with
        # the D-Bus order across that leading slice.
        for source, layout_lst, variant_lst in self._read_layout_sources():
            if layout_lst[:len(dbus_names)] == dbus_names:
                self._table = [
                    make_layout_spec(entry[0], variant, entry[2] or None)
                    for entry, variant in zip(dbus_list, variant_lst)
                ]
                return
            mismatches.append(f"{source} has '{','.join(layout_lst)}'")

        if mismatches:
            _warn(f"Plasma reports the layouts '{','.join(dbus_names)}', but "
                  f"{' and '.join(mismatches)}; falling back to layout-only "
                  f"resolution (variants unavailable).")

        # Degraded fallback: D-Bus shortName as the layout, no variant. Wrong
        # about the variant, but never wrong about which base layout is active.
        self._table = [
            make_layout_spec(entry[0], None, entry[2] or None) for entry in dbus_list
        ]

    def _resolve(self, index):
        if not self._table:
            self._build_table()
        if index < 0 or index >= len(self._table):
            _warn(f'Layout index {index} out of range for {len(self._table)} layouts.')
            return None
        return self._table[index]

    def get_active_layout(self):
        if not _HAVE_GI:
            return None
        try:
            self._build_table()
            index = self._call_get_layout()
        except Exception as query_err:
            _warn(f'KDE layout query failed: {query_err}')
            return None
        return self._resolve(index)

    # ── watch (GLib loop in a daemon thread) ──

    def start(self, callback):
        if not _HAVE_GI:
            _warn('PyGObject (gi) not available; cannot watch KDE layout changes.')
            return False
        if self._thread is not None:
            return True
        self._callback = callback
        self._thread = threading.Thread(
            target=self._run, name='kde-layout-watch', daemon=True)
        self._thread.start()
        return True

    def _run(self):
        ctx = GLib.MainContext.new()
        ctx.push_thread_default()
        self._loop = GLib.MainLoop.new(ctx, False)
        try:
            conn = self._bus()
            self._sub_ids = [
                conn.signal_subscribe(
                    KDE_DBUS_SERVICE, KDE_DBUS_INTERFACE, 'layoutChanged',
                    KDE_DBUS_PATH, None, Gio.DBusSignalFlags.NONE,
                    self._on_layout_changed),
                conn.signal_subscribe(
                    KDE_DBUS_SERVICE, KDE_DBUS_INTERFACE, 'layoutListChanged',
                    KDE_DBUS_PATH, None, Gio.DBusSignalFlags.NONE,
                    self._on_layout_list_changed),
            ]

            # Prime with current state so the consumer learns the start layout.
            try:
                self._build_table()
                self._emit(self._resolve(self._call_get_layout()))
            except Exception as prime_err:
                _warn(f'KDE initial layout read failed: {prime_err}')

            self._loop.run()

            for sub_id in self._sub_ids:
                conn.signal_unsubscribe(sub_id)
            self._sub_ids = []
        finally:
            ctx.pop_thread_default()

    def _on_layout_changed(self, conn, sender, path, iface, signal_name, params):
        index = params.unpack()[0]
        self._emit(self._resolve(index))

    def _on_layout_list_changed(self, conn, sender, path, iface, signal_name, params):
        # Layout set changed; rebuild the table and re-evaluate the active one,
        # since indices may have shifted. Dedup suppresses the signal's noise.
        try:
            self._build_table()
            self._emit(self._resolve(self._call_get_layout()))
        except Exception as rebuild_err:
            _warn(f'KDE layout-list rebuild failed: {rebuild_err}')

    def stop(self):
        self._stop_loop_thread()


# End of file #
