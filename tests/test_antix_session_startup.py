#!/usr/bin/env python3
"""
tests/test_antix_session_startup.py

Checks Toshy's block in antiX's desktop-session startup script ('~/.desktop-session/startup',
'toshy_common/desktop_session_startup.py'): antiX's session runs that script and, by default,
no XDG autostart entries, so Toshy adds one marked block that runs 'toshy-idempotent-autostart'.

Every case works in a home folder of its own under the test's temporary folder, with the
system config path given as a file there, so neither the real home nor the real '/etc' is
read or written. The cases: no folder, no script, antiX's own script (install, install again,
uninstall, compare bytes and mode with the original and the one-time backup), the block already
there, an older Toshy block, a line of the user's own that starts Toshy, CRLF line ends, no line
end at the end, no '#!' line, a '#!' line alone, a read-only script, a symbolic link, broken
markers, XDG autostart turned on (user config, system config, and the user's "false" over the
system's "true"), the startup script turned off, the file changing between the read and the
write, and the "Autostart Toshy" switch of 'toshy_common/autostart_manager.py'.

Runnable under pytest only (it uses the 'tmp_path' fixture).
"""
__version__ = '20261221'

import os
import sys
import stat
import types
import shutil
import subprocess

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import program_dir     # noqa: E402

import pytest

from toshy_common import desktop_session_startup as dss


# The top and the end of antiX 26.1's '/etc/skel/.desktop-session/startup' (package
# 'desktop-session-antix' 3.2.4), with a few lines of the middle left out
ANTIX_STARTUP = (
    '#!/bin/bash\n'
    '\n'
    '## Only use ONE (or neither)\n'
    '## Simple script to check for connectivity (NCA). \n'
    'network-check-antix &\n'
    '#network-readiness-state &\n'
    '\n'
    'export AFTER_SCALE_INFO="/dev/shm/ignore_autoscale"\n'
    '\n'
    '## Uncomment if using pipewire (you may need to install it).\n'
    'pipewire &\n'
    '\n'
    '## Create a bootchart image if bootchart was run\n'
    'test -e /etc/live/config/bootchart \\\n'
    '    && (sleep 6 && test -e /var/log/bootchart.tgz \\\n'
    '        && ! test -e ~/bootchart.png \\\n'
    '        && pybootchartgui)&\n'
    '\n'
    '## Used on live system only\n'
    '(sleep 5 && toram-eject) &\n'
)

BLOCK = ''.join(line + '\n' for line in dss.BLOCK_LINES)

OLDER_BLOCK = (
    '# >>> Toshy autostart (an older wording) >>>\n'
    '~/.local/bin/toshy-config-start >/dev/null 2>&1 &\n'
    '# <<< Toshy autostart (an older wording) <<<\n'
)


def _home(tmp_path, startup_text=None, mode=0o755, user_conf=None, main_conf=None):
    """A home folder with '.desktop-session/' and the given files; returns
    (home, startup path, main config path)."""
    home = tmp_path / 'home'
    folder = home / '.desktop-session'
    folder.mkdir(parents=True)
    startup = folder / 'startup'
    if startup_text is not None:
        startup.write_bytes(startup_text.encode('utf-8'))
        startup.chmod(mode)
    if user_conf is not None:
        (folder / 'desktop-session.conf').write_text(user_conf)
    main_conf_path = tmp_path / 'etc-desktop-session.conf'
    if main_conf is not None:
        main_conf_path.write_text(main_conf)
    return str(home), str(startup), str(main_conf_path)


def _sync(want_block, home, main_conf_path):
    return dss.sync_startup_block(want_block, home, main_conf_path)


def _read(path):
    with open(path, 'rb') as file_obj:
        return file_obj.read().decode('utf-8')


def _mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


def _round_trip(tmp_path, original_text, expected_with_block, mode=0o755):
    """Install twice, uninstall twice; the bytes and the mode are the original's at the end."""
    home, startup, main_conf = _home(tmp_path, original_text, mode)
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.ADDED, message
    assert _read(startup) == expected_with_block
    assert _mode(startup) == mode
    backup = startup + dss.BACKUP_SUFFIX
    assert _read(backup) == original_text and _mode(backup) == mode
    inode_after_install = os.stat(startup).st_ino

    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.UNCHANGED, message
    assert os.stat(startup).st_ino == inode_after_install       # not written again

    outcome, message = _sync(False, home, main_conf)
    assert outcome == dss.REMOVED, message
    assert _read(startup) == original_text
    assert _mode(startup) == mode
    assert _read(backup) == original_text                       # the backup is kept as it was

    outcome, message = _sync(False, home, main_conf)
    assert outcome == dss.UNCHANGED, message
    leftovers = sorted(os.listdir(os.path.dirname(startup)))
    assert leftovers == ['startup', 'startup' + dss.BACKUP_SUFFIX], leftovers
    return startup


def test_no_folder_and_no_script_create_nothing(tmp_path):
    home = tmp_path / 'home'
    home.mkdir()
    for want_block in (True, False):
        outcome, _message = _sync(want_block, str(home), str(tmp_path / 'none.conf'))
        assert outcome == dss.ABSENT
    assert os.listdir(home) == []

    # The folder without the script: desktop-session runs the system script, which is not
    # changed; the message says what to do, and nothing is created
    home, startup, main_conf = _home(tmp_path / 'second')
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.REFUSED and dss.MAIN_STARTUP_PATH in message, message
    outcome, _message = _sync(False, home, main_conf)
    assert outcome == dss.ABSENT
    assert not os.path.lexists(startup)
    assert os.listdir(os.path.dirname(startup)) == []


def test_antix_script_gets_the_block_after_the_shebang_and_loses_it_again(tmp_path):
    startup = _round_trip(tmp_path, ANTIX_STARTUP,
                            '#!/bin/bash\n' + BLOCK + ANTIX_STARTUP[len('#!/bin/bash\n'):])
    if shutil.which('bash'):
        # The script with the block is still valid bash (checked, not run)
        home, with_block, main_conf = _home(tmp_path / 'syntax', ANTIX_STARTUP)
        _sync(True, home, main_conf)
        subprocess.run(['bash', '-n', with_block], check=True)
    assert startup


def test_other_modes_are_kept(tmp_path):
    _round_trip(tmp_path, ANTIX_STARTUP,
                '#!/bin/bash\n' + BLOCK + ANTIX_STARTUP[len('#!/bin/bash\n'):], mode=0o700)


def test_block_already_there_is_left_alone(tmp_path):
    text = '#!/bin/bash\n' + BLOCK + 'volumeicon &\n'
    home, startup, main_conf = _home(tmp_path, text)
    inode_before = os.stat(startup).st_ino
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.UNCHANGED, message
    assert os.stat(startup).st_ino == inode_before
    assert not os.path.lexists(startup + dss.BACKUP_SUFFIX)


def test_older_toshy_block_is_replaced_where_it_is(tmp_path):
    text = '#!/bin/bash\nvolumeicon &\n' + OLDER_BLOCK + 'pipewire &\n'
    home, startup, main_conf = _home(tmp_path, text)
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.REPLACED, message
    assert _read(startup) == '#!/bin/bash\nvolumeicon &\n' + BLOCK + 'pipewire &\n'
    outcome, message = _sync(False, home, main_conf)
    assert outcome == dss.REMOVED, message
    assert _read(startup) == '#!/bin/bash\nvolumeicon &\npipewire &\n'


def test_users_own_toshy_line_gets_no_block(tmp_path):
    text = '#!/bin/bash\nvolumeicon &\n~/.local/bin/toshy-config-start &\n'
    home, startup, main_conf = _home(tmp_path, text)
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.UNCHANGED, message
    assert 'toshy-config-start' in message
    assert _read(startup) == text
    # ... and a block from before the user's line is taken out, so Toshy starts once
    home, startup, main_conf = _home(tmp_path / 'with-block', '#!/bin/bash\n' + BLOCK + text[12:])
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.REMOVED, message
    assert _read(startup) == text
    # A commented-out Toshy line does not count
    commented = '#!/bin/bash\n#toshy-config-start &\nvolumeicon &\n'
    _round_trip(tmp_path / 'commented', commented, '#!/bin/bash\n' + BLOCK + commented[12:])


def test_crlf_script_gets_crlf_block(tmp_path):
    text = '#!/bin/bash\r\nvolumeicon &\r\npipewire &\r\n'
    crlf_block = BLOCK.replace('\n', '\r\n')
    _round_trip(tmp_path, text, '#!/bin/bash\r\n' + crlf_block + 'volumeicon &\r\npipewire &\r\n')


def test_no_line_end_at_the_end(tmp_path):
    text = '#!/bin/sh\nvolumeicon &\nfbxkb-start &'
    _round_trip(tmp_path, text, '#!/bin/sh\n' + BLOCK + 'volumeicon &\nfbxkb-start &')


def test_no_shebang_puts_the_block_first(tmp_path):
    text = '# my startup\nvolumeicon &\n'
    _round_trip(tmp_path, text, BLOCK + text)


def test_shebang_alone_without_line_end_is_refused(tmp_path):
    home, startup, main_conf = _home(tmp_path, '#!/bin/bash')
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.REFUSED, message
    assert dss.BLOCK_LINES[1] in message
    assert _read(startup) == '#!/bin/bash'


@pytest.mark.skipif(os.geteuid() == 0, reason='root may write a read-only file')
def test_read_only_script_is_refused(tmp_path):
    home, startup, main_conf = _home(tmp_path, ANTIX_STARTUP, mode=0o555)
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.REFUSED, message
    assert 'not writable' in message and dss.BLOCK_LINES[1] in message
    assert _read(startup) == ANTIX_STARTUP and _mode(startup) == 0o555
    assert not os.path.lexists(startup + dss.BACKUP_SUFFIX)


def test_symlinked_script_is_refused(tmp_path):
    home, startup, main_conf = _home(tmp_path)
    target = tmp_path / 'dotfiles-startup'
    target.write_text(ANTIX_STARTUP)
    os.symlink(target, startup)
    for want_block in (True, False):
        outcome, message = _sync(want_block, home, main_conf)
        assert outcome == dss.REFUSED, message
        assert 'symbolic link' in message
    assert os.path.islink(startup) and target.read_text() == ANTIX_STARTUP
    assert os.listdir(os.path.dirname(startup)) == ['startup']


def test_broken_markers_are_refused(tmp_path):
    broken_texts = [
        '#!/bin/bash\n' + BLOCK.splitlines(keepends=True)[0] + 'volumeicon &\n',
        '#!/bin/bash\nvolumeicon &\n' + BLOCK.splitlines(keepends=True)[2],
        '#!/bin/bash\n' + BLOCK[:BLOCK.index('"')] + BLOCK + 'pipewire &\n',
    ]
    for index, text in enumerate(broken_texts):
        home, startup, main_conf = _home(tmp_path / f'case-{index}', text)
        for want_block in (True, False):
            outcome, message = _sync(want_block, home, main_conf)
            assert outcome == dss.REFUSED, (index, message)
        assert _read(startup) == text


def test_xdg_autostart_on_means_no_block(tmp_path):
    user_conf = 'SESSION_PROTECT="true"\nLOAD_XDG_AUTOSTART="false"\nLOAD_XDG_AUTOSTART="true"\n'
    home, startup, main_conf = _home(tmp_path, ANTIX_STARTUP, user_conf=user_conf)
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.UNCHANGED and 'LOAD_XDG_AUTOSTART' in message, message
    assert _read(startup) == ANTIX_STARTUP
    # A block from before the user turned XDG autostart on is taken out
    text = '#!/bin/bash\n' + BLOCK + 'volumeicon &\n'
    home, startup, main_conf = _home(tmp_path / 'with-block', text, user_conf=user_conf)
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.REMOVED, message
    assert _read(startup) == '#!/bin/bash\nvolumeicon &\n'


def test_xdg_setting_from_the_system_config_and_the_users_over_it(tmp_path):
    home, startup, main_conf = _home(tmp_path, ANTIX_STARTUP, user_conf='LOAD_CONKY="true"\n',
                                        main_conf="LOAD_XDG_AUTOSTART='true' # on for all\n")
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.UNCHANGED and 'LOAD_XDG_AUTOSTART' in message, message

    home, startup, main_conf = _home(tmp_path / 'user-off', ANTIX_STARTUP,
                                        user_conf='LOAD_XDG_AUTOSTART=false\n',
                                        main_conf='LOAD_XDG_AUTOSTART="true"\n')
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.ADDED, message

    # Not assignments of "true" to bash, each alone: a space before '=', a space after it, a
    # commented-out line, another name
    not_assignments = ['LOAD_XDG_AUTOSTART ="true"', 'LOAD_XDG_AUTOSTART= "true"',
                        '#LOAD_XDG_AUTOSTART="true"', 'LOAD_XDG_AUTOSTART_OLD="true"']
    for index, conf_line in enumerate(not_assignments):
        home, startup, main_conf = _home(tmp_path / f'not-assignment-{index}', ANTIX_STARTUP,
                                            user_conf=f'LOAD_CONKY="true"\n{conf_line}\n')
        outcome, message = _sync(True, home, main_conf)
        assert outcome == dss.ADDED, (conf_line, message)


def test_startup_file_turned_off_is_named(tmp_path):
    home, startup, main_conf = _home(tmp_path, ANTIX_STARTUP,
                                        user_conf='LOAD_STARTUP_FILE="false"\n')
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.ADDED and 'LOAD_STARTUP_FILE' in message, message


def test_file_changed_between_read_and_write_is_planned_again(tmp_path, monkeypatch):
    stale_text = '#!/bin/bash\nvolumeicon &\n'
    fresh_text = '#!/bin/bash\nvolumeicon &\nconky &\n'
    home, startup, main_conf = _home(tmp_path, fresh_text)
    real_read_text = dss._read_text
    reads = []

    def first_read_is_stale(path):
        reads.append(path)
        return stale_text if len(reads) == 1 else real_read_text(path)

    monkeypatch.setattr(dss, '_read_text', first_read_is_stale)
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.ADDED, message
    assert len(reads) == 4, reads           # read, read again (changed), read, read again
    assert _read(startup) == '#!/bin/bash\n' + BLOCK + 'volumeicon &\nconky &\n'
    assert _read(startup + dss.BACKUP_SUFFIX) == fresh_text


def test_existing_backup_is_not_replaced(tmp_path):
    home, startup, main_conf = _home(tmp_path, ANTIX_STARTUP)
    backup = startup + dss.BACKUP_SUFFIX
    with open(backup, 'w') as backup_file:
        backup_file.write('the first original\n')
    outcome, message = _sync(True, home, main_conf)
    assert outcome == dss.ADDED, message
    assert _read(backup) == 'the first original\n'


def test_autostart_switch_adds_and_removes_the_block(tmp_path, monkeypatch):
    from toshy_common import autostart_manager
    home, startup, main_conf = _home(tmp_path, ANTIX_STARTUP)
    monkeypatch.setattr(dss, 'MAIN_CONF_PATH', main_conf)
    monkeypatch.delenv('XDG_CONFIG_HOME', raising=False)     # it names another home's folder
    toshy_dir = os.path.join(home, '.config', 'toshy')
    runtime = types.SimpleNamespace(home_dir=home, config_dir=toshy_dir,
                                    program_dir=program_dir(toshy_dir))
    autostart_link = os.path.join(home, '.config', 'autostart', 'Toshy_Config_Autostart.desktop')

    autostart_manager.set_config_autostart(True, runtime)
    assert os.path.islink(autostart_link)
    assert BLOCK in _read(startup)

    autostart_manager.set_config_autostart(False, runtime)
    assert not os.path.lexists(autostart_link)
    assert _read(startup) == ANTIX_STARTUP


# End of file #
