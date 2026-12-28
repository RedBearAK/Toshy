#!/usr/bin/env python3
"""
tests/test_gui_tk_app.py

The Tk version of the preferences app ('toshy_gui/gui_tk/'), as a real window on a virtual X server
(Xvfb). Each scenario runs in a child process of its own, 'python test_gui_tk_app.py <scenario>',
because Tk does not take several windows and threads in one process well. The settings are real, in a
folder of the test. The service manager, the notifications and the autostart functions are recorders.

Skipped without tkinter or Xvfb. Without the 'sv_ttk' theme the window has Tk's own 'clam' look, and
the scenario of the theme switch puts in a small stand-in.
"""
__version__ = '20261228'

import os
import re
import sys
import time
import types
import shutil
import pytest
import tempfile
import threading
import subprocess
import importlib.util

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import IMPORT_DIRS, SHIPPED_DIR     # noqa: E402

from toshy_common import control_texts, tray_icons      # noqa: E402
from toshy_common.modifier_modes import CAPSLOCK_MODE_HELP      # noqa: E402
from toshy_common.overlay_context import OVL_METADATA, OverlayFlag       # noqa: E402
from toshy_common.preference_items import PREF_CHOICE_GROUPS, PREF_TOGGLES, PrefToggle   # noqa: E402

GUI_TK_DIR = os.path.join(SHIPPED_DIR, 'toshy_gui', 'gui_tk')
ACTIONS = ('restart_services', 'stop_services', 'restart_config_only', 'stop_config_only',
            'enable_services', 'disable_services')


# -------- The scenarios' tools (in the child) --------------------------------

class Scene:
    """The app's window with recorders around it."""

    def __init__(self, desktop_env='kde', is_systemd=True, barebones=False, before=None):
        from toshy_common import autostart_manager
        from toshy_common.settings_class import Settings
        from toshy_gui.gui_tk.tk_window import PreferencesWindow
        self.folder = tempfile.mkdtemp()
        self.cnfg = Settings(self.folder)
        if before:
            before(self.cnfg)
            self.cnfg.save_settings()
        self.calls, self.notes, self.saves = [], [], 0
        self.enabled = False
        autostart_manager.are_services_enabled = lambda runtime: self.enabled
        for name in ('set_config_autostart', 'set_tray_icon_autostart'):
            setattr(autostart_manager, name,
                    lambda switched_on, runtime, name=name: self.calls.append((name, switched_on)))
        manager = types.SimpleNamespace(
            **{name: lambda name=name: self.calls.append(name) for name in ACTIONS})
        real_save = self.cnfg.save_settings

        def counted_save():
            self.saves += 1
            real_save()
        self.cnfg.save_settings = counted_save
        runtime = types.SimpleNamespace(config_dir=self.folder, home_dir=self.folder,
                                        barebones_config=barebones, is_systemd=is_systemd)
        ntfy = types.SimpleNamespace(
            send_notification=lambda message, **options: self.notes.append(message))
        self.window = PreferencesWindow(self.cnfg, runtime, manager, ntfy, desktop_env, '20260102')
        self.window.root.deiconify()
        self.options, self.keyboard, self.overlays, self.startup = (
            self.window.tabs.get(name) for name in ('Options', 'Keyboard', 'Overlays', 'Startup and Tools'))
        self.pump()

    def pump(self, until=None, seconds=5):
        """Run the window's loop, for a moment or until something is true."""
        end = time.monotonic() + (seconds if until else 0.25)
        while time.monotonic() < end and not (until and until()):
            self.window.root.update()
            time.sleep(0.01)
        assert until is None or until(), 'waited in vain'

    def stored(self):
        """Everything in the database, read by another Settings object, as the tray has one."""
        from toshy_common.settings_class import Settings
        ignored = ('first_run', 'calling_module', 'last_settings', 'current_settings')
        return {name: value for name, value in Settings(self.folder).get_settings_list()
                if name not in ignored}

    def changed_by(self, action):
        """What a user action changes in the database. It may save once."""
        before, saves = self.stored(), self.saves
        action()
        after = self.stored()
        assert self.saves - saves == (1 if before != after else 0)
        return {name: after[name] for name in after if after[name] != before[name]}

    def change_outside(self, change):
        """A change by another program, and what the settings monitor does then."""
        from toshy_common.settings_class import Settings
        other = Settings(self.folder)
        change(other)
        other.save_settings()
        self.cnfg.load_settings()       # what the watched database leads to
        thread = threading.Thread(
            target=lambda: self.window.in_main_thread(self.window.show_settings))
        thread.start()
        thread.join()
        self.pump()


def _texts(widget):
    """The texts of all labels and buttons in a widget"""
    found = []
    for child in widget.winfo_children():
        if 'text' in child.keys():
            found.append(str(child.cget('text')))
        found.extend(_texts(child))
    return found


# -------- The scenarios ------------------------------------------------------

def _shown_tabs(scene):
    """The titles in the notebook. Each belongs to the tab that has this name."""
    notebook = scene.window.notebook
    assert [notebook.nametowidget(page) for page in notebook.tabs()] == scene.window.pages
    for page, tab in zip(scene.window.pages, scene.window.tabs.values()):
        assert tab.master is page.body
    titles = [notebook.tab(page, 'text') for page in notebook.tabs()]
    assert titles == list(scene.window.tabs)
    return titles


def scenario_options_are_the_shared_ones():
    scene = Scene()
    assert _shown_tabs(scene) == ['Options', 'Keyboard', 'Overlays', 'Startup and Tools']
    assert list(scene.options.switches) == [toggle.attr_name for toggle in PREF_TOGGLES]
    for toggle in PREF_TOGGLES:
        assert scene.options.switches[toggle.attr_name].button.cget('text') == toggle.label_long
    assert set(scene.keyboard.choices) == {group.attr_name for group in PREF_CHOICE_GROUPS}
    for group in PREF_CHOICE_GROUPS:
        buttons = scene.keyboard.choices[group.attr_name].buttons
        assert [(value, button.cget('text')) for value, button in buttons.items()] == \
            [(value, group.value_labels[value]) for value in group.values]
    assert list(scene.overlays.switches) == [flag for flag, _name, _text in OVL_METADATA]
    for flag, name, _description in OVL_METADATA:
        assert scene.overlays.switches[flag].button.cget('text') == name
    assert list(scene.startup.tray_icon_set.buttons) == list(tray_icons.TRAY_ICON_SETS)
    assert _texts(scene.window.root).count('App Version 20260102') == 1


def scenario_new_option_appears():
    from toshy_common import preference_items
    from toshy_gui.gui_tk import tk_options
    made_up = PrefToggle('start_splash', 'Short', 'Made-up option', 'Title', 'Help', group='Made-up group')
    tk_options.PREF_TOGGLES = preference_items.PREF_TOGGLES + (made_up,)
    scene = Scene()
    assert scene.options.switches['start_splash'].button.cget('text') == 'Made-up option'
    assert 'Made-up group' in _texts(scene.options)


def scenario_every_item_has_its_help():
    from toshy_gui.gui_tk import tk_widgets
    shown = {}
    tk_widgets.show_help = lambda parent, title, text: shown.setdefault(title, text)
    scene = Scene()

    def press_all(widget):
        for child in widget.winfo_children():
            if 'text' in child.keys() and child.cget('text') == '?':
                child.invoke()
            press_all(child)
    press_all(scene.window.root)
    wanted = {toggle.help_title: toggle.help_text for toggle in PREF_TOGGLES}
    wanted.update({group.help_title: group.help_text for group in PREF_CHOICE_GROUPS})
    wanted.update({group.value_labels[value]: text for group in PREF_CHOICE_GROUPS
                    for value, text in group.value_help.items()})
    wanted.update({name: text for _flag, name, text in OVL_METADATA})
    for text in (control_texts.SERVICES_STATUS, control_texts.AUTOSTART_SETTINGS,
                    control_texts.CONFIG_FOLDER, control_texts.SERVICES_LOG):
        wanted[text.help_title] = text.help_text
    wanted[tray_icons.TRAY_ICON_SET_HELP_TITLE] = tray_icons.TRAY_ICON_SET_HELP_TEXT
    wanted[control_texts.OVERLAYS_HELP_TITLE] = control_texts.OVERLAYS_HELP_TEXT
    assert len(CAPSLOCK_MODE_HELP) > 5
    assert {title: shown.get(title) for title in wanted} == wanted


def scenario_each_control_saves_its_own_preference():
    scene = Scene()
    for name, switch in scene.options.switches.items():
        old = getattr(scene.cnfg, name)
        assert scene.changed_by(switch.button.invoke) == {name: not old}
        assert scene.changed_by(switch.button.invoke) == {name: old}
    for name, choice in scene.keyboard.choices.items():
        for value, button in reversed(list(choice.buttons.items())):
            changed = scene.changed_by(button.invoke)
            assert changed in ({name: value}, {}) and getattr(scene.cnfg, name) == value
            assert scene.changed_by(button.invoke) == {}, 'the chosen button again'
    assert scene.changed_by(scene.startup.start_splash.button.invoke) == {'start_splash': False}
    assert scene.changed_by(scene.window.theme_switch.button.invoke) in ({'gui_dark_theme': False}, {})
    scene.calls.clear()
    assert scene.changed_by(scene.startup.autoload_tray.button.invoke) == {'autoload_tray_icon': False}
    assert scene.calls == [('set_tray_icon_autostart', False)]
    scene.pump(lambda: any('Autoload tray icon DISABLED' in note for note in scene.notes))
    assert sum('temporary fix only' in note for note in scene.notes) == 4


def scenario_overlays():
    scene = Scene()
    switches = scene.overlays.switches
    full = scene.cnfg.overlay_mask
    assert all(switch.variable.get() == bool(full & flag) for flag, switch in switches.items())
    user_flag = OverlayFlag.USER_FLAG_C
    assert scene.changed_by(switches[user_flag].button.invoke) == {'overlay_mask': full | user_flag}
    # A parent takes its child along, off and on
    changed = scene.changed_by(switches[OverlayFlag.FINDER_MODS].button.invoke)['overlay_mask']
    assert not changed & OverlayFlag.ENTER_TO_RENAME and changed & user_flag
    child = switches[OverlayFlag.ENTER_TO_RENAME]
    assert not child.variable.get() and child.button.instate(['disabled'])
    scene.changed_by(switches[OverlayFlag.FINDER_MODS].button.invoke)
    assert child.variable.get() and child.button.instate(['!disabled'])
    for text, mask in control_texts.OVERLAY_PRESETS:
        scene.changed_by(scene.overlays.preset_buttons[text.label].invoke)
        assert scene.stored()['overlay_mask'] == mask, text.label
        assert {flag for flag, switch in switches.items() if switch.variable.get()} == \
            {flag for flag in switches if mask & flag}


def scenario_outside_changes_are_shown_not_saved():
    scene = Scene()

    def change(other):
        for toggle in PREF_TOGGLES:
            setattr(other, toggle.attr_name, not getattr(other, toggle.attr_name))
        for group in PREF_CHOICE_GROUPS:
            setattr(other, group.attr_name, group.values[1])
        other.overlay_mask = OverlayFlag.TERMINAL_ERGO | OverlayFlag.USER_FLAG_B
        other.start_splash = other.autoload_tray_icon = other.gui_dark_theme = False
        other.set_tray_icon_set('kde', 'grayscale')
        other.set_tray_icon_set('cosmic', 'symbolic')
    scene.change_outside(change)
    for name, switch in scene.options.switches.items():
        assert switch.variable.get() == getattr(scene.cnfg, name)
    assert scene.options.switches['multi_lang'].variable.get() is True
    for group in PREF_CHOICE_GROUPS:
        assert scene.keyboard.choices[group.attr_name].variable.get() == group.values[1]
    assert [flag for flag, switch in scene.overlays.switches.items() if switch.variable.get()] == \
        [OverlayFlag.TERMINAL_ERGO, OverlayFlag.USER_FLAG_B]
    assert not scene.startup.start_splash.variable.get() and not scene.startup.autoload_tray.variable.get()
    assert not scene.window.theme_switch.variable.get()
    assert scene.startup.tray_icon_set.variable.get() == 'grayscale'
    assert scene.saves == 0 and scene.calls == [] and scene.notes == []


def scenario_change_keeps_an_unseen_outside_change():
    """Another program saved, and this app has not heard of it yet when the user clicks."""
    from toshy_common.settings_class import Settings
    scene = Scene()
    other = Settings(scene.folder)
    other.media_arrows_fix = True
    other.capslock_mode = 'caps_is_cmd'
    other.save_settings()
    scene.options.switches['multi_lang'].button.invoke()
    stored = scene.stored()
    assert (stored['media_arrows_fix'], stored['capslock_mode'], stored['multi_lang']) == \
        (True, 'caps_is_cmd', True)


def scenario_failed_save_shows_the_stored_value():
    import sqlite3
    scene = Scene()

    def failing_save():
        raise sqlite3.OperationalError('database is locked')
    scene.cnfg.save_settings = failing_save
    scene.startup.autoload_tray.button.invoke()
    assert scene.startup.autoload_tray.variable.get() is True and scene.cnfg.autoload_tray_icon is True
    assert scene.calls == [], 'the autostart entry is left alone'
    scene.pump(lambda: any('could not be saved' in note for note in scene.notes))


def scenario_tray_icon_set_for_each_desktop():
    scene = Scene('xfce', before=lambda cnfg: cnfg.set_tray_icon_set('gnome', 'color'))
    buttons = scene.startup.tray_icon_set.buttons
    assert scene.startup.tray_icon_set.variable.get() == 'auto'
    for icon_set in ('symbolic', 'grayscale', 'color', 'auto', 'grayscale'):
        assert scene.changed_by(buttons[icon_set].invoke) == \
            {'tray_icon_sets': {'gnome': 'color', 'xfce': icon_set}}
    assert all(button.instate(['!disabled']) for button in buttons.values())


def scenario_lxde_does_not_offer_symbolic():
    scene = Scene('lxde', before=lambda cnfg: cnfg.set_tray_icon_set('lxde', 'symbolic'))
    choice = scene.startup.tray_icon_set
    assert choice.variable.get() == 'symbolic', 'the stored choice is shown'
    assert [name for name, button in choice.buttons.items() if button.instate(['disabled'])] == ['symbolic']
    assert scene.changed_by(choice.buttons['symbolic'].invoke) == {}
    assert scene.changed_by(choice.buttons['color'].invoke) == {'tray_icon_sets': {'lxde': 'color'}}


def scenario_service_buttons():
    scene = Scene()
    release = threading.Event()
    buttons = scene.window.services.buttons
    for button in buttons.values():
        button.invoke()
        scene.pump(lambda: not scene.window.working)
    assert scene.calls == list(ACTIONS[:4])
    scene.window.start_work(release.wait)
    assert all(button.instate(['disabled']) for button in buttons.values())
    scene.window.start_work(lambda: scene.calls.append('a second action'))
    release.set()
    scene.pump(lambda: not scene.window.working)
    assert all(button.instate(['!disabled']) for button in buttons.values())
    assert 'a second action' not in scene.calls
    reporter = threading.Thread(target=scene.window.on_service_report, args=('Active', 'Inactive'))
    reporter.start()
    reporter.join()
    scene.pump()
    services = scene.window.services
    assert (services.config_status.get(), services.session_status.get()) == ('Active', 'Inactive')


def scenario_autostart_with_systemd():
    scene = Scene()
    button, state = scene.startup.autostart_button, scene.startup.autostart
    assert state.get() is False

    def enable():
        scene.enabled = True
    scene.window.service_manager.enable_services = enable
    assert scene.changed_by(button.invoke) == {}, 'not a stored preference with systemd'
    scene.pump(lambda: not scene.window.working)
    scene.pump()
    assert state.get() is True

    def fail():
        raise subprocess.CalledProcessError(1, 'systemctl')
    scene.window.service_manager.disable_services = fail
    button.invoke()
    assert state.get() is False
    scene.pump(state.get)       # shows what is so, not what was asked for


def scenario_autostart_follows_the_service_reports():
    """An update takes the units away and enables them again while the window is open."""
    from toshy_common import autostart_manager
    scene = Scene()
    state, readers = scene.startup.autostart, []

    def read(runtime):
        readers.append(threading.current_thread())
        return scene.enabled
    autostart_manager.are_services_enabled = read

    def report():
        thread = threading.Thread(target=scene.window.on_service_report, args=('Active', 'Active'))
        thread.start()
        return thread
    for enabled in (True, False, False, True):
        scene.enabled = enabled
        report().join()
        scene.pump()
        assert state.get() is enabled
    assert scene.calls == [] and scene.saves == 0, 'shown, nothing switched'
    assert threading.main_thread() not in readers

    # The user switches it off while a reading of the old state is on its way
    reading, release = threading.Event(), threading.Event()

    def slow_read(runtime):
        reading.set()
        release.wait(5)
        return True
    autostart_manager.are_services_enabled = slow_read
    late_report = report()
    assert reading.wait(5)
    autostart_manager.are_services_enabled = lambda runtime: False
    scene.startup.autostart_button.invoke()
    scene.pump(lambda: not scene.window.working)
    release.set()
    late_report.join()
    scene.pump()
    assert state.get() is False and scene.calls == ['disable_services']


def scenario_without_systemd():
    scene = Scene(is_systemd=False)
    disabled = [name for name, button in scene.window.services.buttons.items()
                if button.instate(['disabled'])]
    assert disabled == ['services_start', 'services_stop']
    assert scene.startup.tool_buttons['Show Services Log'].instate(['disabled'])
    assert scene.changed_by(scene.startup.autostart_button.invoke) == {'autostart_config_nonsystemd': False}
    assert scene.calls == [('set_config_autostart', False)]
    scene.window.services.buttons['config_start'].invoke()
    scene.pump(lambda: not scene.window.working)
    assert scene.window.services.buttons['services_start'].instate(['disabled'])


def scenario_barebones():
    scene = Scene(barebones=True)
    assert _shown_tabs(scene) == ['Options', 'Keyboard', 'Startup and Tools'], 'it has no overlays'
    assert _texts(scene.options) == ['Barebones configuration']
    assert list(scene.keyboard.choices) == ['override_kbtype']
    scene.change_outside(lambda other: setattr(other, 'multi_lang', True))
    assert scene.changed_by(scene.keyboard.choices['override_kbtype'].buttons['IBM'].invoke) == \
        {'override_kbtype': 'IBM'}
    # The tab after the missing one follows changes too
    scene.change_outside(lambda other: setattr(other, 'start_splash', False))
    assert scene.startup.start_splash.variable.get() is False
    assert scene.changed_by(scene.startup.start_splash.button.invoke) == {'start_splash': True}
    scene.enabled = True
    scene.window.on_service_report('Active', 'Active')
    scene.pump(scene.startup.autostart.get)


def scenario_tools():
    from toshy_gui.gui_tk import tk_startup
    scene = Scene()
    started = []
    tk_startup.shutil = types.SimpleNamespace(which=lambda name: f'/x/{name}')
    tk_startup.detect_environment = lambda: types.SimpleNamespace(DE_MAJ_VER='6')
    tk_startup.launch_detached = lambda args: started.append(args) or True
    tk_startup.term_utils = types.SimpleNamespace(
        TerminalNotFoundError=RuntimeError,
        run_cmd_lst_in_terminal=lambda args, desktop_env: started.append((args, desktop_env)))
    for button in scene.startup.tool_buttons.values():
        button.invoke()
    assert started == [['kde-open', scene.folder], (['toshy-services-log'], 'kde')]
    tk_startup.launch_detached = lambda args: False
    scene.startup.tool_buttons['Open Config Folder'].invoke()
    scene.pump(lambda: any('xdg-utils' in note for note in scene.notes))


def scenario_theme_switch():
    themes = []
    stand_in = types.ModuleType('sv_ttk')

    def set_theme(theme, root):
        import tkinter.font as tkfont
        if not themes:
            stand_in.font = tkfont.Font(root, name='SunValleyBodyFont', size=-14)
        themes.append(theme)
    stand_in.set_theme = set_theme
    stand_in._load_theme = lambda style: None       # wrapped by the app with Tk 9
    sys.modules['sv_ttk'] = stand_in
    scene = Scene(before=lambda cnfg: setattr(cnfg, 'gui_dark_theme', False))
    assert themes[-1] == 'light'
    assert stand_in.font.actual('size') > 0, 'the text follows the scaling'
    count = len(themes)
    scene.change_outside(lambda other: setattr(other, 'multi_lang', True))
    assert len(themes) == count, 'not loaded again for another setting'
    assert scene.changed_by(scene.window.theme_switch.button.invoke) == {'gui_dark_theme': True}
    assert themes[-1] == 'dark'


def scenario_fits_the_screen():
    """The server has the screen of the smallest supported size, 1024x768."""
    from toshy_gui.gui_tk import tk_look, tk_widgets
    help_texts = [text for _name, text in CAPSLOCK_MODE_HELP.items()] + \
        [control_texts.SERVICES_STATUS.help_text, 'A long text.\n' * 90]
    for dpi in (0, 108, 144, 192):
        tk_look.xft_dpi = lambda dpi=dpi: dpi
        scene = Scene()
        root = scene.window.root
        assert float(root.tk.call('tk', 'scaling')) >= max(dpi, 96) / 72 - 0.01
        assert root.winfo_width() <= 1024 and root.winfo_height() <= 768 - 70, dpi
        # A notebook that got too little room would hide the row of tabs, or the bottom line
        for page in scene.window.pages:
            scene.window.notebook.select(page)
            scene.pump()
            assert page.canvas.winfo_height() > 100, dpi
            assert page.body.winfo_reqwidth() <= page.canvas.winfo_width() or dpi > 144, dpi
            if not dpi:
                assert not page.overflows()
            page.canvas.yview_moveto(1)
            root.update()
            bottom = page.body.winfo_rooty() + page.body.winfo_height()
            assert bottom <= page.canvas.winfo_rooty() + page.canvas.winfo_height() + 2
        for text in help_texts:
            dialog = tk_widgets.show_help(root, 'Title', text)
            scene.pump()
            assert dialog.winfo_rooty() >= 0
            assert dialog.winfo_rooty() + dialog.winfo_height() <= 768
            dialog.focus_force()        # there is no window manager here
            scene.pump()
            dialog.event_generate('<Escape>')
            assert not dialog.winfo_exists()
        root.destroy()


SCENARIOS = sorted(name for name in globals() if name.startswith('scenario_'))


# -------- The tests ----------------------------------------------------------

@pytest.fixture(scope='module')
def display():
    """The name of a virtual X server's display"""
    if importlib.util.find_spec('tkinter') is None or importlib.util.find_spec('_tkinter') is None:
        pytest.skip('this Python has no tkinter')
    if not shutil.which('Xvfb'):
        pytest.skip('Xvfb is not installed')
    read_end, write_end = os.pipe()
    server = subprocess.Popen(['Xvfb', '-displayfd', str(write_end), '-screen', '0', '1024x768x24',
                                '-dpi', '96', '-nolisten', 'tcp'], pass_fds=[write_end],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.close(write_end)
    try:
        with os.fdopen(read_end) as display_file:
            number = display_file.readline().strip()        # ends when the server ends
        if not number:
            pytest.skip('Xvfb does not start here')
        yield f':{number}'
    finally:
        server.terminate()
        server.wait(timeout=10)


def _child(args, **extra_env):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=os.pathsep.join(IMPORT_DIRS), **extra_env)
    return subprocess.run([sys.executable] + args, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, universal_newlines=True, timeout=120)


@pytest.mark.parametrize('scenario', SCENARIOS)
def test_window(display, scenario):
    result = _child([os.path.abspath(__file__), scenario], DISPLAY=display)
    assert result.returncode == 0 and 'Traceback' not in result.stdout.replace('A service action failed:\nTraceback', ''), \
        result.stdout


def test_import_does_nothing(tmp_path):
    """Importing the app's files opens no window, reads no settings and starts no thread: there
    is no display here, and the home folder is empty."""
    code = ('import sys, threading\n'
            'import toshy_gui.main_tkinter\n'
            "assert 'toshy_common.settings_class' not in sys.modules\n"
            'from toshy_gui.gui_tk import tk_window\n'
            'assert tk_window.tk._default_root is None and threading.active_count() == 1\n')
    if importlib.util.find_spec('_tkinter') is None:
        pytest.skip('this Python has no tkinter')
    result = _child(['-c', code], HOME=str(tmp_path))
    assert result.returncode == 0 and result.stdout == '', result.stdout
    assert os.listdir(str(tmp_path)) == []


def test_scaling():
    pytest.importorskip('tkinter')
    from toshy_gui.gui_tk.tk_look import wanted_scaling
    usual = 96 / 72
    assert wanted_scaling(1.0, 0) == usual, 'never tiny'
    assert wanted_scaling(usual, 144) == 2.0
    assert wanted_scaling(2.5, 120) == 2.5
    assert wanted_scaling(1.5, 96) == 1.5


def test_shared_labels_are_not_copied():
    """The Tk app's files spell none of the labels and help texts that a shared module has."""
    shared = [toggle.label_long for toggle in PREF_TOGGLES] + [name for _flag, name, _text in OVL_METADATA]
    shared += [text.label for text in vars(control_texts).values()
                if isinstance(text, control_texts.ControlText)]
    for file_name in os.listdir(GUI_TK_DIR):
        if file_name.endswith('.py'):
            with open(os.path.join(GUI_TK_DIR, file_name), encoding='utf-8') as source_file:
                literals = re.findall(r"'([^'\n]*)'", source_file.read())
            assert not set(literals) & set(shared), file_name


if __name__ == '__main__':
    globals()[sys.argv[1]]()

# End of file #
