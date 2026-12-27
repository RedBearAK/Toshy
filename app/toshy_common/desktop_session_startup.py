__version__ = '20261226'

# Toshy's start at login through antiX's 'desktop-session'.
#
# antiX's session manager ('desktop-session', package 'desktop-session-antix') does not run
# XDG autostart entries unless 'LOAD_XDG_AUTOSTART="true"' is set in its config, and antiX
# ships it set to "false". It runs the user's own shell script '~/.desktop-session/startup'
# instead (copied from '/etc/skel' when the account is made). So on such a system the XDG
# entry 'Toshy_Config_Autostart.desktop' never runs, and Toshy adds one marked block to that
# script that runs the same command, 'toshy-idempotent-autostart', in the background.
#
# The script belongs to the user, so this module:
#   - changes only the block between its own marker lines, and creates no file or folder;
#   - adds no block when the script already starts Toshy on a line of the user's own, or when
#     'LOAD_XDG_AUTOSTART' is "true" (the XDG entry then starts Toshy; two starts at the same
#     moment could both find no keymapper running and start two);
#   - leaves a symbolic link, a file the user may not write and a file it cannot read as text
#     alone, and says what to add by hand;
#   - writes only when the content changes, keeps a one-time copy of the original beside it,
#     reads the file again right before writing, and writes through a temporary file in the
#     same folder that replaces the script, with the script's mode.

import os
import stat
import tempfile


STARTUP_FOLDER_NAME     = '.desktop-session'
STARTUP_FILE_NAME       = 'startup'
USER_CONF_FILE_NAME     = 'desktop-session.conf'
MAIN_CONF_PATH          = '/etc/desktop-session/desktop-session.conf'
MAIN_STARTUP_PATH       = '/etc/desktop-session/startup'
BACKUP_SUFFIX           = '.before-toshy'

# A line is a marker when it starts with one of these (after leading spaces), so that a block
# written by another Toshy version, with other words after them, is still found and replaced.
BLOCK_BEGIN_PREFIX      = '# >>> Toshy autostart'
BLOCK_END_PREFIX        = '# <<< Toshy autostart'

BLOCK_LINES = [
    f'{BLOCK_BEGIN_PREFIX} (added by the Toshy installer, removed by its uninstaller) >>>',
    '"$HOME/.local/bin/toshy-idempotent-autostart" &',
    f'{BLOCK_END_PREFIX} <<<',
]

# Commands that start Toshy, looked for on the user's own lines outside the block
TOSHY_START_COMMANDS    = ('toshy-idempotent-autostart', 'toshy-config-start')

# Outcomes of sync_startup_block()
ADDED       = 'added'           # block added
REPLACED    = 'replaced'        # a different Toshy block replaced
REMOVED     = 'removed'         # block removed
UNCHANGED   = 'unchanged'       # the file already was as wanted: nothing written
ABSENT      = 'absent'          # no startup script: nothing to do
REFUSED     = 'refused'         # the file is left alone, the message says why

_MAX_ATTEMPTS = 3               # times the file may change under us before we give up


def startup_file_path(home_dir: 'str') -> 'str':
    return os.path.join(home_dir, STARTUP_FOLDER_NAME, STARTUP_FILE_NAME)


def _conf_value(conf_path: 'str', key: 'str') -> 'str | None':
    """The value the last 'key=value' assignment of a config file that desktop-session sources
    as a bash script gives 'key', or None when there is none or the file cannot be read. Read
    the way bash reads a simple assignment: no space before or after '=', the value quoted or
    up to the first space."""
    try:
        with open(conf_path, 'r', encoding='utf-8', errors='replace') as conf_file:
            conf_lines = conf_file.read().splitlines()
    except OSError:
        return None
    found_value = None
    for line in conf_lines:
        name, equals_sign, value = line.lstrip().partition('=')
        if not equals_sign or name != key:
            continue
        if value[:1] in ('"', "'") and value[0] in value[1:]:
            value = value[1:value.index(value[0], 1)]
        elif value[:1].isspace():
            value = ''
        else:
            value = value.split()[0] if value.split() else ''
        found_value = value
    return found_value


def desktop_session_setting(home_dir: 'str', key: 'str',
                            main_conf_path: 'str | None' = None) -> 'str | None':
    """The value desktop-session uses for 'key': it sources the system config, then the
    user's, so the last assignment in the user's file wins."""
    main_conf_path = MAIN_CONF_PATH if main_conf_path is None else main_conf_path
    user_conf_path = os.path.join(home_dir, STARTUP_FOLDER_NAME, USER_CONF_FILE_NAME)
    user_value = _conf_value(user_conf_path, key)
    return user_value if user_value is not None else _conf_value(main_conf_path, key)


def startup_file_is_ignored(home_dir: 'str', main_conf_path: 'str | None' = None) -> 'bool':
    """Whether desktop-session is set to run neither the startup script nor XDG autostart
    entries, so that nothing it reads starts Toshy."""
    return (desktop_session_setting(home_dir, 'LOAD_XDG_AUTOSTART', main_conf_path) != 'true'
            and desktop_session_setting(home_dir, 'LOAD_STARTUP_FILE', main_conf_path) == 'false')


def _is_marker(line: 'str', prefix: 'str') -> 'bool':
    return line.strip().startswith(prefix)


def _split_blocks(lines: 'list[str]'):
    """(lines without the Toshy blocks, index of the first block or None, a problem or '')."""
    kept_lines = []
    first_block_at = None
    in_block = False
    for line in lines:
        if not in_block and _is_marker(line, BLOCK_BEGIN_PREFIX):
            in_block = True
            if first_block_at is None:
                first_block_at = len(kept_lines)
            continue
        if in_block:
            if _is_marker(line, BLOCK_END_PREFIX):
                in_block = False
            elif _is_marker(line, BLOCK_BEGIN_PREFIX):
                return None, None, 'a Toshy block starts inside another one'
            continue
        if _is_marker(line, BLOCK_END_PREFIX):
            return None, None, 'a Toshy block end line has no start line'
        kept_lines.append(line)
    if in_block:
        return None, None, 'a Toshy block has no end line'
    return kept_lines, first_block_at, ''


def _own_toshy_start_line(lines: 'list[str]') -> 'str':
    """The first line of the user's own (not a comment) that runs a Toshy start command."""
    for line in lines:
        code = line.strip()
        if code.startswith('#'):
            continue
        if any(command in code for command in TOSHY_START_COMMANDS):
            return code
    return ''


def _plan(text: 'str', want_block: 'bool'):
    """(new text or None, outcome, note) for the script's 'text'."""
    lines = text.splitlines(keepends=True)
    kept_lines, first_block_at, problem = _split_blocks(lines)
    if problem:
        return None, REFUSED, problem
    had_block = first_block_at is not None

    note = ''
    if want_block:
        own_line = _own_toshy_start_line(kept_lines)
        if own_line:
            want_block = False
            note = f"the script already starts Toshy on a line of its own: '{own_line}'"

    if not want_block:
        new_text = ''.join(kept_lines)
        return new_text, (REMOVED if had_block else UNCHANGED), note

    # The block takes the line ending of the script's first line, and goes where the old
    # block was or else right after the '#!' line (or at the top when there is none).
    first_line = lines[0] if lines else ''
    newline = '\r\n' if first_line.endswith('\r\n') else '\n'
    block = ''.join(line + newline for line in BLOCK_LINES)
    if had_block:
        insert_at = first_block_at
    elif first_line.startswith('#!'):
        if not first_line.endswith('\n'):
            return None, REFUSED, "the '#!' line is the whole file, with no line end"
        insert_at = 1
    else:
        insert_at = 0
    new_text = ''.join(kept_lines[:insert_at]) + block + ''.join(kept_lines[insert_at:])
    if new_text == text:
        return new_text, UNCHANGED, note
    return new_text, (REPLACED if had_block else ADDED), note


def _read_text(path: 'str') -> 'str':
    with open(path, 'rb') as script_file:
        return script_file.read().decode('utf-8', errors='surrogateescape')


def _write_backup(path: 'str', text: 'str', mode: 'int'):
    """Keep the script as it was before Toshy first changed it, once."""
    backup_path = path + BACKUP_SUFFIX
    if os.path.lexists(backup_path):
        return
    backup_fd = os.open(backup_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, stat.S_IMODE(mode))
    with os.fdopen(backup_fd, 'wb') as backup_file:
        backup_file.write(text.encode('utf-8', errors='surrogateescape'))


def _replace_file(path: 'str', text: 'str', mode: 'int'):
    folder = os.path.dirname(path)
    temp_fd, temp_path = tempfile.mkstemp(dir=folder, prefix=f'.{STARTUP_FILE_NAME}.toshy-')
    try:
        with os.fdopen(temp_fd, 'wb') as temp_file:
            temp_file.write(text.encode('utf-8', errors='surrogateescape'))
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.chmod(temp_path, stat.S_IMODE(mode))
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def sync_startup_block(want_block: 'bool', home_dir: 'str',
                        main_conf_path: 'str | None' = None) -> 'tuple[str, str]':
    """Add or remove Toshy's block in '~/.desktop-session/startup'.
    'want_block' is the "Autostart Toshy" preference (False on uninstall).
    Returns (outcome, message), the outcome one of the module's outcome words."""
    path = startup_file_path(home_dir)
    by_hand = f"To start Toshy at login, add this line to it by hand: {BLOCK_LINES[1]}"

    if not os.path.lexists(path):
        # Without the user's script, desktop-session runs the system one, which is not ours to
        # change; antiX makes the user's script only when the account is made (from '/etc/skel').
        if want_block and os.path.isdir(os.path.dirname(path)):
            return REFUSED, (f"No '{path}': desktop-session runs '{MAIN_STARTUP_PATH}' for this "
                                f"user, which Toshy does not change. To start Toshy at login, "
                                f"copy it to '{path}' and add this line: {BLOCK_LINES[1]}")
        return ABSENT, f"No '{path}' (antiX desktop-session startup script): nothing to change."
    if os.path.islink(path):
        return REFUSED, (f"'{path}' is a symbolic link. Toshy does not change it. "
                            + (by_hand if want_block else "Remove any Toshy block by hand."))

    setting_note = ''
    if want_block and desktop_session_setting(home_dir, 'LOAD_XDG_AUTOSTART',
                                                main_conf_path) == 'true':
        want_block = False
        setting_note = ("desktop-session has LOAD_XDG_AUTOSTART=\"true\", so Toshy's "
                        "XDG autostart entry starts Toshy")
    elif want_block and startup_file_is_ignored(home_dir, main_conf_path):
        setting_note = ("desktop-session has LOAD_STARTUP_FILE=\"false\" and does not run "
                        "this script, so Toshy will not start at login until that is \"true\"")

    for _attempt in range(_MAX_ATTEMPTS):
        try:
            file_stat = os.stat(path)
            if not stat.S_ISREG(file_stat.st_mode):
                return REFUSED, f"'{path}' is not a regular file. Toshy does not change it."
            text = _read_text(path)
        except OSError as os_err:
            return REFUSED, f"Could not read '{path}': {os_err}"

        new_text, outcome, note = _plan(text, want_block)
        note = '; '.join(part for part in (setting_note, note) if part)
        if outcome == REFUSED:
            return REFUSED, (f"'{path}' was left as it is: {note}. "
                                + (by_hand if want_block else "Remove any Toshy block by hand."))
        if new_text == text:
            return UNCHANGED, (f"'{path}' needs no change" + (f" ({note})." if note else "."))
        if not os.access(path, os.W_OK):
            return REFUSED, (f"'{path}' is not writable for this user. Toshy does not change it. "
                                + (by_hand if want_block else "Remove the Toshy block by hand."))

        # Read once more right before writing: if the file changed since it was read, plan
        # again from what is there now.
        try:
            if _read_text(path) != text:
                continue
            _write_backup(path, text, file_stat.st_mode)
            _replace_file(path, new_text, file_stat.st_mode)
        except OSError as os_err:
            return REFUSED, f"Could not update '{path}': {os_err}"
        words = {   ADDED:      'Added the Toshy autostart block to',
                    REPLACED:   'Replaced the Toshy autostart block in',
                    REMOVED:    'Removed the Toshy autostart block from'}[outcome]
        return outcome, f"{words} '{path}'" + (f" ({note})." if note else ".")

    return REFUSED, f"'{path}' kept changing while Toshy read it. It was left as it is."


# End of file #
