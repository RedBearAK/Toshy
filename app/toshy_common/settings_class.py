"""
Toshy user-preferences store.

toshy_common/settings_class.py

A single `Settings` object holds every user preference (booleans, a few
strings, the overlay bitmask, and the most-recently-used keyboard layout) and
persists them in a small SQLite database, `toshy_user_preferences.sqlite`, kept
in the config directory. That database is the only bridge between Toshy's
processes: the config/keymapper process, the tray icon, and the preferences GUI
each build their own `Settings` instance, and a change written by one is picked
up live by the others.

Interacting with it:
  - Construct once with `cnfg = Settings(config_dir_path)`. Construction creates
    the DB and tables if missing (`ensure_database_setup`) and loads the current
    values (`load_settings`).
  - Read and write preferences as plain attributes (e.g. `cnfg.forced_numpad`,
    `cnfg.mru_layout = ('us', 'default')`).
  - Call `cnfg.save_settings()` to write the current attribute values back to
    the database. Only what this program has changed is written: each instance
    remembers the stored values as it last read or wrote them, so a program
    whose copy is out of date does not undo what another has just stored.
  - Call `cnfg.watch_database()` once to start a watchdog observer on the DB
    file. When any process writes the DB, `on_database_modified` fires and
    `_safe_reload` re-reads the values into this instance, so edits apply live
    without a restart. `_safe_reload` is deliberately crash-proof: it retries a
    transient "database is locked" (heavy-I/O contention) a few times and
    otherwise logs and swallows, because an exception escaping the observer
    thread would silently kill live reload for the rest of the session.
  - A program that shows the settings is told of changes by a `SettingsMonitor`
    (`toshy_common/monitoring.py`), which registers with `add_listener`. Listeners
    are called after each load and save, in the thread that did it: mostly the
    observer's, so a UI hands the work over to its own thread.
  - `watch_shared_devices()` (server side only) tracks KVM / screen-sharing
    focus and is independent of the preference storage described above.

Adding a new preference means adding one entry to the `PREFERENCES` table below: its name (of
the attribute and of the row in the database), its default, and how the stored text becomes the
value. The table is used for the defaults, for loading, for saving and for the debug output.

Two things are not in the table:
  - The tray icon set, which is stored for each desktop, in rows named `tray_icon_set_<desktop>`,
    and used through `get_tray_icon_set` and `set_tray_icon_set`. All rows are loaded and saved,
    so a program need not know which desktop it runs on.
  - The most recently used layout, which has a table of its own in the database, `mru_layouts`.
"""

__version__ = '20261226'

import os
import time
import inspect
import sqlite3
import textwrap
import threading
import traceback

import xwaykeyz.lib.logger

from collections import namedtuple
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from xwaykeyz.lib.logger import debug, error, warn

from toshy_common.modifier_modes import CAPSLOCK_MODES, CAPSLOCK_MODE_DEFAULT
from toshy_common.preference_items import (
    KBTYPES,
    KBTYPE_DEFAULT,
    OPTSPEC_LAYOUTS,
    OPTSPEC_LAYOUT_DEFAULT,
)
from toshy_common.shared_device_context import SharedDeviceContext
from toshy_common.tray_icons import TRAY_ICON_SETS, TRAY_ICON_SET_DEFAULT
from toshy_common.overlay_context import (
    OverlayFlag,
    DEFAULT_OVERLAY_MASK,
    OVL_DEPENDENCIES,
    active_flags,
    apply_dependencies,
)

GUI_THEME_MODES             = ('auto', 'light', 'dark')
# The tray icon set is stored in one row for each desktop: this prefix and 'env_ctx.DESKTOP_ENV'
TRAY_ICON_SET_ROW_PREFIX    = 'tray_icon_set_'
# Stands for a desktop that is not known, the same name as in EnvironmentInfo
NO_DESKTOP_ENV              = 'none_detected'


# -------- The table of preferences -------------------------------------------

# The database holds only text. 'from_text' makes the value from it, and raises ValueError when
# the text is of no use: that is reported, and the default is used. 'to_text' is the way back.
Preference = namedtuple('Preference', 'name default from_text to_text', defaults=(str,))


def yes_no(text):
    return text.lower() == 'true'


def one_of(allowed_values):
    """For a preference with a fixed list of values. (One that takes any text would use 'str'.)"""
    def from_text(text):
        if text not in allowed_values:
            raise ValueError(text)
        return text
    return from_text


def overlay_mask_from_text(text):
    return apply_dependencies(OverlayFlag(int(text)))


def overlay_mask_to_text(mask):
    return str(int(mask))       # the plain number, not the names of the flags


PREFERENCES = (
    #          name                             default                 from_text (to_text)
    Preference('autoload_tray_icon',            True,                   yes_no),
    # Start the config process at login on systems without systemd user services (XDG autostart entry)
    Preference('autostart_config_nonsystemd',   True,                   yes_no),
    Preference('start_splash',                  True,                   yes_no),
    Preference('gui_dark_theme',                True,                   yes_no),    # Older tkinter GUI
    Preference('gui_theme_mode',                'auto',                 one_of(GUI_THEME_MODES)),    # Newer GTK-4 GUI
    Preference('override_kbtype',               KBTYPE_DEFAULT,         one_of(KBTYPES)),

    # Overlay system: bitmask of OverlayFlag values controlling which groups of keymaps and
    # modmaps are active. See toshy_common/overlay_context.py.
    Preference('overlay_mask',                  DEFAULT_OVERLAY_MASK,   overlay_mask_from_text, overlay_mask_to_text),

    # Disabled by default for performance, and international keyboard users
    Preference('optspec_layout',                OPTSPEC_LAYOUT_DEFAULT, one_of(OPTSPEC_LAYOUTS)),

    Preference('forced_numpad',                 True,                   yes_no),
    Preference('altgr_on_menu_key',             True,                   yes_no),
    Preference('media_arrows_fix',              False,                  yes_no),
    Preference('multi_lang',                    False,                  yes_no),
    Preference('capslock_mode',                 CAPSLOCK_MODE_DEFAULT,  one_of(CAPSLOCK_MODES)),
    Preference('Enter2Ent_Cmd',                 False,                  yes_no),

    # Super tap passthrough
    Preference('l_cmd_is_sup_and_cmd',          False,                  yes_no),
    Preference('l_opt_is_sup_and_opt',          False,                  yes_no),

    Preference('ST3_in_VSCode',                 False,                  yes_no),

    # Swap Cmd+Space (Spotlight/launcher) with Ctrl+Space (input switch).
    # Historical provenance: before Mac OS X 10.4 Tiger (2005) claimed
    # Cmd+Space for Spotlight, Cmd+Space was the input source switch;
    # Tiger upgraders with the Input Menu enabled even kept Cmd+Space
    # for input switching, with Spotlight remapped to Ctrl+Space. This
    # toggle restores that arrangement for long-time multilingual Mac
    # users. Consumed by keymap conditions for live switching.
    Preference('swap_spotlight_and_input',      False,                  yes_no),
)


def value_from_row(preference, text):
    """The value of a preference from its text in the database, or its default"""
    try:
        return preference.from_text(text)
    except (ValueError, TypeError, AttributeError):     # the last two when the row holds no text at all
        error(f"Unknown {preference.name} '{text}' in prefs DB, "
                f"using default '{preference.to_text(preference.default)}'")
        return preference.default


class Settings:
    def __init__(self, config_dir_path: str = '..') -> None:
        self.config_dir_path        = config_dir_path
        self.prefs_db_file_name     = 'toshy_user_preferences.sqlite'
        self.prefs_db_file_path     = os.path.join(self.config_dir_path, self.prefs_db_file_name)
        self.first_run              = True
        self.last_settings          = None
        self.current_settings       = None
        # Get the name of the module that instantiated the class
        calling_frame               = inspect.stack()[1]
        calling_file_path           = calling_frame.filename
        calling_module              = os.path.split(calling_file_path)[1]
        self.calling_module         = calling_module
        # Called after each load and save (see 'add_listener'). Always replaced, never changed in place.
        self._listeners             = ()

        # What the database holds, as last read or written here: the text of each preference row, and
        # the layout. Always replaced, never changed in place.
        self._stored_rows           = {}
        self._stored_mru_layout     = None
        # Loads (observer thread) and saves (the program's own) must not mix. A save holds the lock
        # until it is done. A load holds it only to take over the values, never while it waits for
        # the database, so it cannot delay a save.
        self._values_lock           = threading.Lock()
        self._values_version        = 0         # goes up with each: what a load has read may be out of date

        for preference in PREFERENCES:
            self._set_preference(preference.name, preference.default)

        # Icon set of the tray icon for each desktop (see get_tray_icon_set). Never changed in place,
        # always replaced, so that comparisons with an earlier value see the change.
        self.tray_icon_sets         = {}                        # Default: {} (all 'auto')
        self.mru_layout             = ('us', 'default')         # Default: ('us', 'default')

        # Shared device context
        self.screen_has_focus       = True  # True if focus is on the screen, False otherwise
        self.shared_device_context  = None  # Will be initialized later if needed

        # Make sure the database and tables are actually existing before trying to load settings
        self.ensure_database_setup()
        # Load user's custom settings from database (defaults will be saved if no DB)
        self.load_settings()

    def _set_preference(self, name, value):
        """Take over a default or a stored value."""
        # Not through the 'overlay_mask' setter. That is for a switch in this program, where a parent
        # flag that goes on brings its child along; here it would change the choice that another
        # program has stored.
        setattr(self, '_overlay_mask' if name == 'overlay_mask' else name, value)

    @property
    def overlay_mask(self):
        """Current overlay flag bitmask. Returns OverlayFlag value."""
        return self._overlay_mask

    @overlay_mask.setter
    def overlay_mask(self, value):
        """Set overlay mask, automatically enforcing flag dependencies.

        For a switch by the user in this program. 'load_settings' does not come through here.

        Accepts OverlayFlag values or plain ints. Converts to OverlayFlag
        and applies dependency rules:
        - When a parent flag transitions off → on, its child is auto-enabled
        - When a parent flag is off, its child is forced off
        - Otherwise, the child's state is left alone (allowing manual disable
            while parent stays on)
        """
        if not isinstance(value, OverlayFlag):
            value = OverlayFlag(int(value))

        old_mask = self._overlay_mask
        new_mask = value

        for child, parent in OVL_DEPENDENCIES.items():
            parent_was_on = bool(old_mask & parent)
            parent_is_on = bool(new_mask & parent)
            if parent_is_on and not parent_was_on:
                new_mask |= child           # parent just turned on, restore child
            elif not parent_is_on:
                new_mask &= ~child          # parent off, child must be off too

        self._overlay_mask = new_mask

    def get_tray_icon_set(self, desktop_env: 'str | None') -> 'str':
        """The tray icon set chosen on a desktop (a value of 'env_ctx.DESKTOP_ENV'), one of
        TRAY_ICON_SETS in toshy_common/tray_icons.py"""
        return self.tray_icon_sets.get(desktop_env or NO_DESKTOP_ENV, TRAY_ICON_SET_DEFAULT)

    def set_tray_icon_set(self, desktop_env: 'str | None', icon_set: 'str'):
        """Choose the tray icon set for one desktop. Stored by save_settings()."""
        if icon_set not in TRAY_ICON_SETS:
            error(f"Unknown tray icon set '{icon_set}' ignored")
            return
        self.tray_icon_sets = {**self.tray_icon_sets, desktop_env or NO_DESKTOP_ENV: icon_set}

    def ensure_database_setup(self):
        # This will create the database file if it doesn't exist yet
        with sqlite3.connect(self.prefs_db_file_path) as db_connection:
            db_cursor = db_connection.cursor()

            # Function to check if a table exists
            def table_exists(table_name):
                """Utility function to check if a database table exists"""
                query = '''
                    SELECT name FROM sqlite_master WHERE type='table' AND name=?
                '''
                db_cursor.execute(query, (table_name,))
                return db_cursor.fetchone() is not None

            def table_is_empty(table_name):
                """Check if a database table is empty."""
                db_cursor.execute(f"SELECT COUNT(*) FROM {table_name}")
                return db_cursor.fetchone()[0] == 0

            # Create the table for user preferences if it does not exist
            if not table_exists("config_preferences"):
                db_cursor.execute('''
                    CREATE TABLE IF NOT EXISTS config_preferences
                    (
                        name TEXT PRIMARY KEY, 
                        value TEXT
                    )
                    ''')

            if table_is_empty("config_preferences"):
                # Save the default values, only if the table is empty
                self._save_config_preferences(db_cursor, self._config_preference_rows())

            # Create the table for Most Recently Used Layouts if it does not exist
            if not table_exists("mru_layouts"):
                db_cursor.execute('''
                    CREATE TABLE IF NOT EXISTS mru_layouts
                    (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        layout_code TEXT,
                        variant_code TEXT,
                        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
                    )
                    ''')
                # Create a trigger to keep only the 12 most recent records
                db_cursor.execute('''
                    CREATE TRIGGER IF NOT EXISTS trg_afterInsert_trim_MRU_Rows 
                        AFTER INSERT ON mru_layouts
                    BEGIN
                        DELETE FROM mru_layouts 
                        WHERE id IN (
                            SELECT id FROM mru_layouts 
                            ORDER BY timestamp DESC
                            LIMIT -1 OFFSET 12  -- Keeps the newest 12 rows
                        );
                    END;
                ''')

            if table_is_empty("mru_layouts"):
                # Save the default values, only if the table is empty
                self._save_mru_layouts(db_cursor, self.mru_layout)

    def add_listener(self, listener):
        """Have 'listener()' called after each load and save, with or without a change. It runs in
        the thread that loaded or saved, mostly the observer's, and must return quickly."""
        self._listeners += (listener,)

    def remove_listener(self, listener):
        """End 'add_listener'. A call that is already under way is not waited for."""
        self._listeners = tuple(known for known in self._listeners if known != listener)

    def _call_listeners(self):
        for listener in self._listeners:
            try:
                listener()
            except Exception:
                # Not the problem of the thread that loaded or saved, nor of the other listeners
                error(f'A listener for settings changes failed:\n{traceback.format_exc()}')

    def watch_database(self):
        # initialize observer to watch for database changes
        event_handler = FileSystemEventHandler()
        event_handler.on_modified = self.on_database_modified
        observer = Observer()
        observer.schedule(event_handler, path=self.config_dir_path, recursive=False)
        observer.start()

    def on_database_modified(self, event: 'FileSystemEvent | None'):
        # Guard first, so `event` is a concrete FileSystemEvent below.
        if event is None:
            return
        if event.src_path != self.prefs_db_file_path:
            return
        self._safe_reload()

    def _safe_reload(self, max_attempts=4, backoff_secs=0.25):
        """Reload settings without ever letting an exception escape.

        The watchdog observer calls this from its dispatch thread, and ANY
        exception that escapes the handler tears down that thread and silently
        disables live reload for the rest of the session (the failure that
        started this). So this boundary must swallow everything.

        Three tiers, most specific first:
          - OperationalError 'locked'/'busy' is the expected transient: the
            write that triggered this notification can still hold the lock, and
            during a heavy I/O storm a writer stalled on fsync can hold it for
            seconds. A few patient retries clear it (each load_settings() call
            already waits up to sqlite3's default 5s busy timeout, so the sleeps
            just add headroom on top).
          - Any other sqlite3.Error (malformed image, integrity, programming)
            is not retryable -- log it as a database error and move on.
          - Anything else is an unexpected bug: log it loudly with a traceback.
        In every case we return instead of raising, so the observer survives.
        """
        for attempt in range(1, max_attempts + 1):
            try:
                self.load_settings()
                return
            except sqlite3.OperationalError as op_err:
                err_txt = str(op_err).lower()
                db_is_busy = 'locked' in err_txt or 'busy' in err_txt
                if db_is_busy and attempt < max_attempts:
                    time.sleep(backoff_secs * attempt)
                    continue
                warn(f'_safe_reload: settings reload skipped after '
                     f'{attempt} attempt(s) (DB busy): {op_err}')
                return
            except sqlite3.Error as db_err:
                error(f'_safe_reload: settings reload skipped '
                      f'(database error): {db_err}')
                return
            except Exception:
                error(f'_safe_reload: settings reload failed; observer kept '
                      f'alive:\n{traceback.format_exc()}')
                return

    def _config_preference_rows(self) -> 'dict[str, str]':
        """The current preferences as rows of the database: the text to store for each name."""
        rows = {preference.name: preference.to_text(getattr(self, preference.name))
                    for preference in PREFERENCES}
        # One row for each desktop, those of the other desktops too
        for desktop, icon_set in self.tray_icon_sets.items():
            rows[f'{TRAY_ICON_SET_ROW_PREFIX}{desktop}'] = icon_set
        return rows

    def _save_config_preferences(self, db_cursor: sqlite3.Cursor, rows: 'dict[str, str]'):
        sql_query = "INSERT OR REPLACE INTO config_preferences (name, value) VALUES (?, ?)"
        for setting_name, setting_value in rows.items():
            db_cursor.execute(sql_query, (setting_name, setting_value))

    def _save_mru_layouts(self, db_cursor: sqlite3.Cursor, mru_layout: 'tuple[str, str]'):
        sql_query = '''
            INSERT INTO mru_layouts
            (layout_code, variant_code)
            VALUES (?, ?)
        '''
        # mru_layout is a tuple, taking care of both fields being inserted
        db_cursor.execute(sql_query, mru_layout)

    def save_settings(self):
        """Store what has changed here since the values were last read or written: rows that
        differ, and rows that the database did not have. The other rows are left alone."""
        # First of all, before any wait for the database, in which a reload by the observer thread
        # could put back the old value of what the caller has just set
        stored_rows     = self._stored_rows
        changed_rows    = { name: value for name, value in self._config_preference_rows().items()
                            if stored_rows.get(name) != value }
        mru_layout      = self.mru_layout
        layout_changed  = mru_layout != self._stored_mru_layout

        with self._values_lock:
            with sqlite3.connect(self.prefs_db_file_path) as db_connection:
                db_cursor = db_connection.cursor()
                self._save_config_preferences(db_cursor, changed_rows)
                if layout_changed:
                    self._save_mru_layouts(db_cursor, mru_layout)

            # Only now, after the commit: what failed to be saved is still a change
            self._stored_rows = {**self._stored_rows, **changed_rows}
            self._stored_mru_layout = mru_layout
            self._values_version += 1
        debug("Settings saved in database using Settings class method.")
        self._call_listeners()

    def _load_values(self) -> 'bool':
        """Read the database and take over its values. False when another thread of this program has
        saved or loaded meanwhile: what was read may be older than that, and must be read again."""
        version = self._values_version

        with sqlite3.connect(self.prefs_db_file_path) as db_connection:
            db_cursor = db_connection.cursor()

            db_cursor.execute("SELECT * FROM config_preferences")

            stored_rows = dict(db_cursor.fetchall())

            db_cursor.execute('''
                SELECT layout_code, variant_code from mru_layouts 
                ORDER BY timestamp DESC 
                LIMIT 1;
                ''')

            row_mru_layout = db_cursor.fetchone()     # redundant limit since query limited to one row

        with self._values_lock:
            if version != self._values_version:
                return False

            for preference in PREFERENCES:
                if preference.name in stored_rows:
                    self._set_preference(preference.name,
                                            value_from_row(preference, stored_rows[preference.name]))

            tray_icon_sets = {}
            for name, text in stored_rows.items():
                if name.startswith(TRAY_ICON_SET_ROW_PREFIX):
                    preference = Preference(name, TRAY_ICON_SET_DEFAULT, one_of(TRAY_ICON_SETS))
                    tray_icon_sets[name[len(TRAY_ICON_SET_ROW_PREFIX):]] = value_from_row(preference, text)
            self.tray_icon_sets = tray_icon_sets

            if row_mru_layout:
                # Convert MRU Layouts record columns back to a Python tuple
                self.mru_layout     = (row_mru_layout[0], row_mru_layout[1])
            else:
                self.mru_layout     = ('us', 'default')

            # Last, so that a save that looks meanwhile for what has changed does not take an old value
            # for a change. As the text that was read: an unusable value is replaced by the next save.
            self._stored_rows       = stored_rows
            self._stored_mru_layout = row_mru_layout
            self._values_version    += 1

        return True

    def load_settings(self):

        while not self._load_values():
            pass

        # Compare the current settings with the last settings, and 
        # update last_settings if they are different
        self.current_settings = self.get_settings_list()
        if self.last_settings != self.current_settings:
            self.last_settings = self.current_settings
            if not self.first_run:
                debug(f'User preferences database modified... loading new settings...')
                if xwaykeyz.lib.logger.VERBOSE:
                    debug(self, ctx="CG")   # print out the changed settings when verbose logging
            else:
                self.first_run = False

        self._call_listeners()

    def get_settings_list(self):
        # get all attributes from the object
        all_attributes = [  attr for attr in dir(self) 
                            if not callable(getattr(self, attr)) and 
                            not attr.startswith("__") and
                            not attr.startswith("_")                    ]

        # Leave out the two lists made here. With them inside, each list would hold the one before
        # it, and the comparison in 'load_settings' would find a difference every time.
        filtered_attributes = [ attr for attr in all_attributes
                                if attr not in ('current_settings', 'last_settings') ]

        # create a list of tuples with attribute name and value pairs
        settings_list = [(attr, getattr(self, attr)) for attr in filtered_attributes]
        return settings_list

    def watch_shared_devices(self):
        """
        Start monitoring for shared device (network KVM switch) software 
        
        Examples of what the module supports: 
        
        - Synergy
        - Deskflow
        - Input Leap
        - Barrier

        This replaces the old Synergy-specific watching.
        """
        # Initialize the shared device context if it doesn't exist
        if self.shared_device_context is None:
            try:
                self.shared_device_context = SharedDeviceContext()
                # Set up a callback to update the screen_has_focus property
                original_on_focus_change = self.shared_device_context.on_focus_change
                
                def on_focus_change(has_focus: bool):
                    # Call the original callback
                    original_on_focus_change(has_focus)
                    # Update our screen_has_focus property
                    self.screen_has_focus = has_focus
                    # These debugging lines are kind of redundant with the output from the 
                    # shared_device_context module debug lines.
                    # if has_focus:
                    #     debug("Shared device focus returned to this screen")
                    # else:
                    #     debug("Shared device focus left this screen")
                
                # Replace the callback
                self.shared_device_context.on_focus_change = on_focus_change
                
                # Start monitoring
                self.shared_device_context.start_monitoring()
                
                if self.shared_device_context.active_monitors:
                    active_list = ", ".join(self.shared_device_context.active_monitors)
                    debug(f"Monitoring active shared device software: {active_list}")
                else:
                    debug("No shared device software detected to monitor")
            except Exception as e:
                error(f"Failed to initialize shared device context: {e}")
                self.screen_has_focus = True  # Assume focus is on the screen if monitoring fails

    def watch_synergy_log(self):
        """
        Legacy method for backward compatibility.
        Now uses the shared device context.
        """
        self.watch_shared_devices()

    def refresh_shared_device_monitoring(self):
        """
        Refresh the shared device monitoring, checking for newly started/stopped software
        """
        if self.shared_device_context is not None:
            self.shared_device_context.refresh_monitoring()

    def __str__(self):
        active_monitors = (
            ", ".join(self.shared_device_context.active_monitors)
            if self.shared_device_context and self.shared_device_context.active_monitors
            else "None"
        )
        preference_lines = []
        for preference in PREFERENCES:
            value           = getattr(self, preference.name)
            shown_value     = f"'{value}'" if isinstance(value, str) else f"{value}"
            preference_lines.append(f"{preference.name:<27} = {shown_value}")
        preferences_str     = '\n        '.join(preference_lines)

        mask_active         = active_flags(self.overlay_mask)
        mask_names_str      = ', '.join(f.name for f in mask_active) if mask_active else '(none)'
        
        # Wrap to fit within the visual budget. The continuation indent matches the
        # value-column position so wrapped lines align under the first chunk.
        wrap_width = 76
        indent = ' ' * 12  # adjust to match desired continuation indent
        wrapped = textwrap.wrap(mask_names_str, width=wrap_width)

        if len(wrapped) <= 1:
            # Fits on one line — keep on the same line as the field name.
            active_overlays_str = mask_names_str
        else:
            # Doesn't fit — break to next line, indent continuation chunks.
            active_overlays_str = '\n' + '\n'.join(indent + chunk for chunk in wrapped)

        return f"""Current settings:
        ------------------------------------------------------------------------------
        calling_module              = '{self.calling_module}'
        prefs_db_file_path          = '{self.prefs_db_file_path}'
        ------------------------------------------------------------------------------
        {preferences_str}
        ------------------------------------------------------------------------------
        active_overlays             = {active_overlays_str}
        tray_icon_sets              = {self.tray_icon_sets}
        mru_layout                  = {self.mru_layout}
        ------------------------------------------------------------------------------
        screen_has_focus            = {self.screen_has_focus}
        active_monitors             = {active_monitors}
        ------------------------------------------------------------------------------
        """


# End of file #
