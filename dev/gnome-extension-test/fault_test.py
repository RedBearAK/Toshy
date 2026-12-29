"""What a caller sees when the version list or the code no longer fits the running GNOME Shell. Every case is a changed
copy of the extension, installed from files, in a shell started for it."""
from shellrun import *

gsettings('set', 'org.gnome.shell', 'welcome-dialog-last-shown-version', '999')
enable_in_settings()
if parts[0] == '3':
    before, after = '3.30', '3.%d' % (int(parts[1]) + 2)
else:
    before, after = str(int(parts[0]) - 1), str(int(parts[0]) + 1)
if before == '39':
    before = '3.38'


def case(name, wanted_state, check, versions=None, code_change=None, quiet=False):
    install_files(COPY, versions, code_change)
    shell = Shell('fault')
    state = wait_for(shell.state, wanted_state, 6)
    if HEADLESS:
        shell.js('Main.overview.hide(); 0')
        wait_for(lambda: shell.js('Main.overview.visible'), False)
    answer = dbus_error(shell.info)
    note(name, state == wanted_state and check(answer), 'state %s, call: %s' % (state, answer))
    if quiet:
        for _call in range(20):
            dbus_error(shell.info)
        with open(shell.log_path, errors='replace') as log:
            lines = [line for line in log if 'GetWindowInfo' in line or 'focus_window' in line]
        note(name + ': no log lines per call', not lines, '%d lines after 21 calls %s' % (len(lines), ''.join(lines[:1])))
    alive = shell.js('1 + 1') == 2
    note(name + ': shell still works', alive)
    shell.stop()


# Before 40 the 'disable-extension-version-validation' setting is on by default: any list loads.
LISTED_ONLY = parts[0] != '3'
runs = lambda answer: '"keyboard": "window"' in answer
absent = lambda answer: answer in ('UnknownMethod', 'UnknownObject')
case('list ends one release before this one (pinned)', 4 if LISTED_ONLY else 1, absent if LISTED_ONLY else runs, versions=[before])
case('list with this release as its newest entry', 1, runs, versions=[before, RELEASE])
case('list with one release staged after this one', 1, runs, versions=[RELEASE, after])
case('only the next release listed', 4 if LISTED_ONLY else 1, absent if LISTED_ONLY else runs, versions=[after])

if MODERN:
    case('a shell module it imports is gone', 3, absent, code_change=('ui/main.js', 'ui/mainMoved.js'))
else:
    case('a shell module it imports is gone', 3, absent, code_change=('imports.ui.main;', 'imports.ui.mainMoved;'))
case('Main.actionMode is gone', 1, lambda a: '"keyboard": ""' in a and '"title"' in a,
     code_change=('switch (Main.actionMode)', 'switch (Main.actionModeGone)'))
case('the title call is gone', 1, lambda a: '"title"' not in a and '"class"' in a and '"keyboard"' in a,
     code_change=("window ? window.get_title() : ''", 'global.display.get_title_gone()'))
case('the focused window property is gone', 1, lambda a: a == 'Failed', quiet=True,
     code_change=('global.display.focus_window;', 'global.display.focus_window_gone;'))

# A native abort inside the call, by a signal from the shell to itself.
install_files(COPY, None, ('const info = {};', "const info = {}; GLib.spawn_command_line_sync('sh -c \"kill -ABRT $PPID\"');"))
shell = Shell('abort')
wait_for(shell.state, 1, 6)
answer = dbus_error(shell.info)
time.sleep(1)
note('native abort in the call: the shell is gone', shell.proc.poll() is not None, 'call: %s, exit %s' % (answer, shell.proc.poll()))
flag = os.path.exists(RUNTIME + '/gnome-shell-disable-extensions')
note('flag file that makes systemd switch all extensions off', None, 'present: %s' % flag)
shell.stop()
finish('fault_test.json')

# End of file #
