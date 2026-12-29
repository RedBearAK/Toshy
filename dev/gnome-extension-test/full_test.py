"""Installs a copy of the extension from files and compares its D-Bus answers with what the test windows and the shell
are known to be doing."""
import atexit, glob, json, re, time
import dbus
from rawclients import Popup, WaylandClient, X11Window
from shellrun import *

NO_OBJECT = ('UnknownMethod', 'UnknownObject')

# --- 1. Install from files while the shell runs -------------------------------------------------------------------
gsettings('set', 'org.gnome.shell', 'welcome-dialog-last-shown-version', '999')
shell = Shell('before-install')
note('call without the extension', dbus_error(shell.info) in NO_OBJECT, dbus_error(shell.info))
install_files(COPY)
note('enabled-extensions written', enable_in_settings())
time.sleep(2)
note('files copied, state in the running shell', None, 'state %s' % shell.state())
try:
    note('EnableExtension in the running shell', None, str(bool(shell.ext('EnableExtension', UUID))))
except dbus.DBusException as err:
    note('EnableExtension in the running shell', None, err.get_dbus_name())
note('active without a new login', None, str(shell.state() == 1))
shell.stop()

# --- 2. The next login -------------------------------------------------------------------------------------------
shell = Shell('installed')
atexit.register(lambda: print('shell under test at the end: exit status', shell.proc.poll()))
state = wait_for(shell.state, 1, 10)
note('installed from files, active after a new login', state == 1, 'state %s' % state)
if state != 1:
    print(json.dumps({k: str(v) for k, v in shell.ext('GetExtensionInfo', UUID).items()}))
note('InterfaceVersion', int(shell.prop('InterfaceVersion')) == 1)
note('Capabilities', [str(c) for c in shell.prop('Capabilities')] == ['class', 'title', 'keyboard'])


def expect(name, wanted, seconds=5):
    got = wait_for(shell.info, wanted, seconds)
    note(name, got == wanted, json.dumps(got, ensure_ascii=False))
    return got == wanted


def win(klass, title, keyboard='window'):
    return {'class': klass, 'title': title, 'keyboard': keyboard}


if HEADLESS:
    shell.js('Main.overview.hide(); 0')
    wait_for(lambda: shell.js('Main.overview.visible'), False)
expect('no window at all', win('', ''))
shell.js('Main.overview.show(); 0')
expect('overview without a window', win('', '', 'overview'))
time.sleep(1)
shell.js('Main.overview.hide(); 0')
expect('no window, after closing the overview', win('', ''))

client = WaylandClient(shell.wayland)


def activate(title):
    shell.js("""(() => { const w = global.get_window_actors().map(a => a.meta_window).find(
        w => w.get_title() === %s); if (w) w.activate(global.get_current_time()); return !!w; })()""" % json.dumps(title))


editor = client.window(b'notes.txt', b'org.example.Editor')
activate('notes.txt')
expect('Wayland window', win('org.example.Editor', 'notes.txt'))
odd_title = 'b\u00fcro \u65e5\u672c \U0001f389 \u202eabc'
editor.set_title(odd_title.encode())
client.roundtrip()
expect('title change in the same window', win('org.example.Editor', odd_title))
editor.set_app_id(b'org.example.Terminal')
client.roundtrip()
expect('class change in the same window', win('org.example.Terminal', odd_title))
editor.set_title(b'main')
client.roundtrip()
dialog = client.window(b'Save as', b'org.example.Dialog', parent=editor)
activate('Save as')
expect('dialog of a window (transient)', win('org.example.Dialog', 'Save as'))
dialog.close()
expect('back to the parent after closing it', win('org.example.Terminal', 'main'))

nameless = client.window(b'nameless', None)
activate('nameless')
got = wait_for(shell.info, win('', 'nameless'))
note('window without an app id', got == win('', 'nameless'), json.dumps(got))
nameless.close()

try:
    broken_client = WaylandClient(shell.wayland)
    broken = broken_client.window(b'soon broken', b'org.example.Broken')
    activate('soon broken')
    wait_for(shell.info, win('org.example.Broken', 'soon broken'))
    broken.set_title(b'bad \xff\xfe title')
    broken_client.roundtrip()
    time.sleep(0.5)
    note('title that is not valid UTF-8', shell.info().get('class') == 'org.example.Broken', json.dumps(shell.info()))
    broken.close()
except (OSError, TimeoutError) as err:
    note('title that is not valid UTF-8', None, 'the compositor closed the client: %s; then %s' % (
        type(err).__name__, dbus_error(shell.info)))
activate('main')
expect('back on the first window', win('org.example.Terminal', 'main'))

# X11 windows through Xwayland
displays = [int(re.search(r'X(\d+)$', p).group(1)) for p in glob.glob('/tmp/.X11-unix/X*') if not p.endswith('X99')]
if displays:
    try:
        xwin = X11Window(min(displays), b'X shell', b'xterm', b'XTerm')
        end = time.monotonic() + 15
        while time.monotonic() < end and not shell.js(
                "global.get_window_actors().some(a => a.meta_window.get_title() === 'X shell')"):
            time.sleep(0.2)
        activate('X shell')
        expect('X11 window through Xwayland', win('XTerm', 'X shell'))
        menu = X11Window(min(displays), b'X menu', b'menu', b'XMenu', override_redirect=True)
        time.sleep(1)
        expect('X11 override-redirect menu keeps its owner', win('XTerm', 'X shell'))
        menu.close()
        xwin.close()
        time.sleep(0.5)
    except Exception as err:
        note('X11 window through Xwayland', None, 'not run: %s: %s' % (type(err).__name__, err))
else:
    note('X11 window through Xwayland', None, 'not run: no Xwayland socket')
activate('main')
expect('first window again', win('org.example.Terminal', 'main'))

# --- 3. Who has the keyboard ------------------------------------------------------------------------------------
MAKE_KEYBOARD = """(() => {
    const Clutter = imports.gi.Clutter, kind = Clutter.InputDeviceType.KEYBOARD_DEVICE;
    const ways = [() => global.stage.context.get_backend().get_default_seat(),
                  () => Clutter.get_default_backend().get_default_seat(),
                  () => Clutter.DeviceManager.get_default()];
    for (const way of ways) {
        try { global.toshyTestKeyboard = way().create_virtual_device(kind); return 'ok'; } catch (e) {}
    }
    throw new Error('no way to make a keyboard'); })()"""


def key_reaches_window():
    """Send F13, which nothing is bound to, and see whether the test window's program gets it."""
    client.pump(0.1)
    del client.keys[:]
    shell.js("""(() => { const now = imports.gi.GLib.get_monotonic_time(), C = imports.gi.Clutter;
        global.toshyTestKeyboard.notify_key(now, 183, C.KeyState.PRESSED);
        global.toshyTestKeyboard.notify_key(now + 1000, 183, C.KeyState.RELEASED); return 0; })()""")
    client.pump(0.6)
    return bool(client.keys)


HAVE_KEYS = False
try:
    shell.js(MAKE_KEYBOARD)
    key_reaches_window()
    HAVE_KEYS = key_reaches_window()
    note('test keyboard', None, 'key reaches the focused window: %s' % HAVE_KEYS)
except Exception as err:
    note('test keyboard', None, 'not available: %s' % str(err)[:150])


def shell_part(name, wanted, open_js, close_js, settle=1.2):
    try:
        shell.js(open_js)
        time.sleep(settle)
        # Some dialogs open late (3.32 waits for polkit's answer first), hence the longer look
        got = wait_for(shell.info, win('org.example.Terminal', 'main', wanted), 12)
        detail = json.dumps(got)
        if isinstance(got, str):
            note(name + ': an answer at all', False, got)
            got = shell.info()
        if HAVE_KEYS:
            reached = key_reaches_window()
            note(name + ': key and answer agree', reached == (got.get('keyboard') == 'window'), 'key reached the window: %s' % reached)
        note(name, got == win('org.example.Terminal', 'main', wanted), detail)
        shell.js(close_js)
        after = wait_for(shell.info, win('org.example.Terminal', 'main'))
        note(name + ', closed again', after == win('org.example.Terminal', 'main'), json.dumps(after))
        if HAVE_KEYS:
            reached = key_reaches_window()
            note(name + ', closed again: key and answer agree', reached == (after.get('keyboard') == 'window'),
                 'key reached the window: %s, shell counts %s modal' % (reached, shell.js('Main.modalCount')))
    except Exception as err:
        note(name, None, 'not run: %s' % str(err)[:200])


shell_part('Activities overview', 'overview', 'Main.overview.show(); 0', 'Main.overview.hide(); 0')
shell_part('application grid', 'overview',
           '(Main.overview.showApps ? Main.overview.showApps() : Main.overview.viewSelector.showApps()); 0',
           'Main.overview.hide(); 0')
shell_part('run dialog (Alt+F2)', 'dialog', 'Main.openRunDialog(); 0', 'Main.runDialog.close(); 0')
shell_part('calendar menu in the panel', 'menu', 'Main.panel.statusArea.dateMenu.menu.open(); 0',
           'Main.panel.statusArea.dateMenu.menu.close(); 0')
shell.js_module('ui/altTab', 'toshyTestAltTab')
second = client.window(b'second', b'org.example.Second')
activate('main')
time.sleep(0.5)
shell_part('window switcher (Alt+Tab)', 'shell',
           """(() => { global.toshyTestSwitcher = new global.toshyTestAltTab.WindowSwitcherPopup();
               return global.toshyTestSwitcher.show(false, 'switch-windows', 0); })()""",
           'global.toshyTestSwitcher.destroy(); 0', settle=0.4)
second.close()
shell.js_module('ui/components/polkitAgent', 'toshyTestPolkit')
shell_part('password dialog (polkit)', 'dialog',
           # The container has no polkit helper; before 45 the dialog would retry it without end, so it doesn't start it
           """(() => { const Dialog = global.toshyTestPolkit.AuthenticationDialog;
               if (Dialog) Dialog.prototype.performAuthentication = function () {};
               const agent = new global.toshyTestPolkit.Component(); global.toshyTestAgent = agent;
               agent._onInitiate(null, 'org.example.mount', 'Authentication is needed', '', 'cookie', ['root']);
               if (agent._currentDialog) agent._currentDialog.open();     // some releases wait for polkit first
               return 0; })()""",
           "(() => { const d = global.toshyTestAgent._currentDialog; if (d) d.close(); return 0; })()")

# A notification takes the keyboard when the user focuses it (Super+N), without a mode of its own
shell.js_module('ui/messageTray', 'toshyTestTray')
SHOW_BANNER = """(() => {
    const tray = global.toshyTestTray, urgency = tray.Urgency.CRITICAL;
    let source, banner;
    if (tray.Source.prototype.addNotification) {        // from 46 on
        source = new tray.Source({title: 'Test', iconName: 'dialog-information'});
        Main.messageTray.add(source);
        banner = new tray.Notification({source, title: 'Hello', body: 'Text', urgency});
        banner.addAction('First', () => {});
        source.addNotification(banner);
    } else {
        source = new tray.Source('Test', 'dialog-information');
        Main.messageTray.add(source);
        banner = new tray.Notification(source, 'Hello', 'Text');
        banner.setUrgency(urgency);
        banner.addAction('First', () => {});
        if (source.showNotification) source.showNotification(banner); else source.notify(banner);
    }
    global.toshyTestBanner = banner;
    return 0; })()"""
BANNER_SHOWN = 2        # State.SHOWN of messageTray.js
FOCUS_BANNER = 'Main.messageTray._expandActiveNotification(); 0'        # what Super+N calls
FOCUS_WINDOW = """(() => { global.get_window_actors().map(a => a.meta_window).find(
    w => w.get_title() === 'main').activate(global.get_current_time()); return 0; })()"""
activate('main')
try:
    shell.js(SHOW_BANNER)       # stays until the test dismisses it
    shown = wait_for(lambda: shell.js('Main.messageTray._notificationState'), BANNER_SHOWN, 10)
    note('notification on the screen', shown == BANNER_SHOWN, 'state %s' % shown)
except Exception as err:
    note('notification on the screen', False, str(err)[:200])
shell_part('notification that nobody focused', 'window', '0', '0')
shell_part('focused notification, then the window again', 'notification', FOCUS_BANNER, FOCUS_WINDOW)
shell_part('focused notification, then dismissed', 'notification', FOCUS_BANNER, 'global.toshyTestBanner.destroy(); 0')

# Other parts of the shell that could hold the keyboard, or only look like it
shell_part('top bar by Ctrl+Alt+Tab', 'notification', """(() => { const manager = Main.ctrlAltTabManager;
    manager.focusGroup(manager._items.find(i => i.root === Main.panel || i.root === Main.panel.actor),
                       global.get_current_time()); return 0; })()""", FOCUS_WINDOW)
shell_part('looking glass', 'shell', 'Main.createLookingGlass().open(); 0', 'Main.lookingGlass.close(); 0')
gsettings('set', 'org.gnome.desktop.a11y.applications', 'screen-keyboard-enabled', 'true')
time.sleep(1)
shell_part('on-screen keyboard', 'window', """(() => { const board = Main.keyboard, index = Main.layoutManager.bottomIndex;
    if (board.open) board.open(index); else board.show(index); return 0; })()""", '0', settle=2)
gsettings('set', 'org.gnome.desktop.a11y.applications', 'screen-keyboard-enabled', 'false')
time.sleep(1)
try:
    shell.js_module('misc/ibusManager', 'toshyTestIBus')
    shell_part('input method candidates', 'window', """(() => {
        const popup = global.toshyTestIBus.getIBusManager()._candidatePopup, box = popup._boxPointer || popup;
        popup._candidateArea.setCandidates(['1', '2', '3'], ['one', 'two', 'three'], 0, true);
        if (popup._dummyCursor) box.setPosition(popup._dummyCursor, 0);
        box.open(); global.toshyTestCandidates = box; return 0; })()""", 'global.toshyTestCandidates.hide(); 0')
except Exception as err:
    note('input method candidates', None, 'not run: %s' % str(err)[:200])

# "... is not responding", with Force Quit and Wait: a part of the shell that takes the keyboard without a mode
client.hang()
activate('main')
got = wait_for(shell.info, win('org.example.Terminal', 'main', 'notification'), 25)
note('dialog over a program that hangs', got == win('org.example.Terminal', 'main', 'notification'), json.dumps(got))
if HAVE_KEYS:
    reached = key_reaches_window()
    note('dialog over a program that hangs: key and answer agree', reached == (got.get('keyboard') == 'window'),
         'key reached the window: %s' % reached)
client.recover()


def info_of_live_program():
    client.pump(0.05)       # the shell asks again while its dialog is open
    return shell.info()


got = wait_for(info_of_live_program, win('org.example.Terminal', 'main'), 15)
note('dialog over a program that hangs, closed again', got == win('org.example.Terminal', 'main'), json.dumps(got))
if HAVE_KEYS:
    note('dialog over a program that hangs, closed again: the program gets the key', key_reaches_window())

# A menu that belongs to the program: the shell grabs the input for it, and the program gets the keys
if HAVE_KEYS and key_reaches_window():
    popup = Popup(client, editor)
    time.sleep(0.5)
    client.roundtrip()
    if popup.done or not popup.mapped:
        note("program's own popup menu", None, 'not run: the shell refused it')
    else:
        expect("program's own popup menu", win('org.example.Terminal', 'main'))
        note("program's own popup menu: the program gets the key", key_reaches_window())
    popup.close()
    time.sleep(0.5)
    # 3.32 and 3.34 often leave the window without keys then, also without the extension, until the focus moves
    other = client.window(b'other', b'org.example.Other')
    time.sleep(0.3)
    other.close()
    time.sleep(0.3)
activate('main')
expect('window after all of that', win('org.example.Terminal', 'main'))


def note_key(when):
    if HAVE_KEYS:
        note(when + ': the program gets the key', key_reaches_window())


note_key('window after all of that')

# --- 4. Lock screen, switching the extension off and on ---------------------------------------------------------
shell.js("Main.sessionMode.pushMode('unlock-dialog'); 0")
time.sleep(1.5)
note('lock screen mode: no answer', dbus_error(shell.info) in NO_OBJECT, dbus_error(shell.info))
shell.js("Main.sessionMode.popMode('unlock-dialog'); 0")
expect('unlocked: answers again', win('org.example.Terminal', 'main'), 10)
note_key('unlocked')
set_enabled([])
time.sleep(1.5)
note('switched off: no answer', dbus_error(shell.info) in NO_OBJECT, dbus_error(shell.info))
enable_in_settings()
expect('switched on again', win('org.example.Terminal', 'main'), 10)
note_key('switched on again')



def rounds(name, count, off, on):
    """Many quick rounds of off and on. After each one the extension has to answer, not only be 'active': on GNOME 3.32
    it once answered "No such method" from then on, after 2 of 260 unlocks."""
    window_info = win('org.example.Terminal', 'main')
    dead, wrong, first_error, longest = [], [], '', 0.0
    for number in range(1, count + 1):
        client.pump()       # answers the shell, which else shows its "not responding" dialog after a while
        off()
        end = time.monotonic() + 5
        while not dbus_error(shell.info) in NO_OBJECT and time.monotonic() < end:
            time.sleep(0.005)
        if time.monotonic() >= end:
            wrong.append(number)
        # Without this the shell frees what the extension left behind only now and then
        shell.js('imports.system.gc(); 0')
        on()
        start, answer = time.monotonic(), None
        while answer != window_info and time.monotonic() < start + 5:
            try:
                answer = shell.info()
            except dbus.DBusException as err:
                answer = err.get_dbus_message()
                time.sleep(0.005)
        if answer != window_info:
            dead.append(number)
            first_error = first_error or 'state %s, %s, key focus: %s, key reached the window: %s' % (
                shell.state(), answer, shell.js('String(global.stage.key_focus)'), HAVE_KEYS and key_reaches_window())
            if len(dead) == 3:
                break
        else:
            longest = max(longest, time.monotonic() - start)
    note('%d rounds of %s' % (count, name), not dead and not wrong,
         'dead after %s, still answering while off %s, longest wait %.2f s %s' % (dead, wrong, longest, first_error))


rounds('switching off and on', 300, lambda: set_enabled([]), enable_in_settings)
rounds('locking and unlocking', 300, lambda: shell.js("Main.sessionMode.pushMode('unlock-dialog'); 0"),
       lambda: shell.js("Main.sessionMode.popMode('unlock-dialog'); 0"))
if not expect('answers after the rounds', win('org.example.Terminal', 'main')):
    shell.stop()
    finish('full_test.json')
    raise SystemExit(1)

# --- 5. Time per call -------------------------------------------------------------------------------------------
service = dbus.Interface(shell.bus.get_object('org.gnome.Shell', OBJECT_PATH, introspect=False), IFACE)
props = dbus.Interface(shell.obj, 'org.freedesktop.DBus.Properties')


def timing(name, call, count=300, during=None):
    times = []
    for number in range(count):
        if during and number % 60 == 0:
            shell.js(during[number // 60 % len(during)])
        start = time.perf_counter()
        call()
        times.append((time.perf_counter() - start) * 1000)
        time.sleep(0.003)
    times.sort()
    note('time: ' + name, None, 'median %.2f ms, 95%% under %.2f ms, longest %.1f ms' % (
        times[len(times) // 2], times[int(len(times) * .95)], times[-1]))


timing('GetWindowInfo', service.GetWindowInfo)
timing('OverviewActive', lambda: props.Get('org.gnome.Shell', 'OverviewActive'))
timing('GetWindowInfo while the overview opens and closes', service.GetWindowInfo,
       during=['Main.overview.show(); 0', 'Main.overview.hide(); 0', 'Main.overview.show(); 0'])
shell.js('Main.overview.hide(); 0')
with open(shell.log_path, errors='replace') as log:
    errors = [line for line in log if 'window-info@toshy' in line or 'GnomeWindowInfo' in line]
note('shell log lines about the extension', not errors, ''.join(errors[:4]))
shell.stop()

# --- 6. A distro upgrade across GNOME 45 with the old copy installed ---------------------------------------------
install_files(OTHER_COPY)
shell = Shell('wrong-copy')
time.sleep(2)
note('the copy for the other side of GNOME 45', shell.state() in (3, 4) and dbus_error(shell.info) in NO_OBJECT,
     'state %s (4 out of date, 3 error), call: %s' % (shell.state(), dbus_error(shell.info)))
install_files(COPY)
note('right copy put in place, same session', None, 'state %s' % shell.state())
shell.stop()
shell = Shell('right-copy-again')
state = wait_for(shell.state, 1, 10)
note('right copy after the next login', state == 1, 'state %s' % state)
shell.stop()
finish('full_test.json')

# End of file #
