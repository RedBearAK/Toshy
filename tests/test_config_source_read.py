#!/usr/bin/env python3
"""
tests/test_config_source_read.py

Checks how 'setup_toshy.py' reads an existing Toshy config ('~/.config/toshy/toshy_config.py')
before an install replaces it, and what it carries over. The keymapper compiles the config's
bytes as UTF-8, joined to a header line of its own (eval_config() in its 'cli.py'), so a coding
line never takes effect. read_config_source() therefore never interprets the encoding and
never refuses a file it can read: it decodes UTF-8 with 'surrogateescape' and
write_config_text() writes the same bytes back, NUL included. backup_toshy_config() then
gives, as a warning, the first position of bytes that are not valid UTF-8 and of null bytes;
after the merge (which reports the slices it wrote), report_carried_bytes() says whether the
written customizations hold some, with what the keymapper does then (refused on Python 3.14
and later, and before that unless only in comments; a null byte refused anywhere), or that
they need no action, and names customizations that hold some but had no place in the new
config. A leading byte order mark is dropped with a note.

Each row of the table builds a scratch home with a config file, runs backup_toshy_config()
with the installer pointed at it, then merges the carried slices into the shipped default
config and writes it with write_config_text(), as install_toshy_files() does. It asserts:
  - the slices equal those that main's reader (text mode, UTF-8) gets, for files main could
    read, and the slice bytes given by the row otherwise;
  - the written config's bytes;
  - the backup holds the original bytes;
  - the level and words of both reports;
  - whether the result compiles the way the keymapper compiles it (its header line joined to
    the bytes).

The installer is imported through 'tests/test_runtime_link_state.py', which restores the
environment, print(), sys.path and sys.prefix around the import.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261213'

import io
import os
import sys
import glob
import atexit
import random
import re
import shutil
import tempfile
import contextlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from tests import test_runtime_link_state as link_cases

installer = link_cases.installer

# The installer creates its settings object only under "__main__"; the functions under test
# read it as the module global 'cnfg'.
if not hasattr(installer, 'cnfg'):
    installer.cnfg = installer.InstallerSettings()

DEFAULT_CONFIG_PATH = os.path.join(SHIPPED_DIR, 'default-toshy-config', 'toshy_config.py')
BAREBONES_CONFIG_PATH = os.path.join(SHIPPED_DIR, 'default-toshy-config', 'toshy_config_barebones.py')

SLICE_START = b'###  SLICE_MARK_START: %s  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE'
SLICE_END = b'###  SLICE_MARK_END: %s  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE'

USER_APPS_UTF8 = "dialog_titles_extra = ['Café', 'Ñandú', '€uro']".encode('utf-8')
API_BYTES = b'throttle_delays(key_pre_delay_ms=12)'
UTF8_WORDS = 'bytes that are not valid UTF-8'
NUL_WORDS = 'null bytes'
INSIDE_WORDS = 'Customizations carried into the new config hold'
OUTSIDE_WORDS = 'need no action'
CARRIED_HEADING = 'About the customizations of the existing config file:'
REFUSAL_WORDS = {
    'bytes that are not valid UTF-8': 'refuses such a config on Python 3.14 and later, and on earlier',
    'null bytes': 'refuses a config with a null byte anywhere in it',
}
DROPPED_WORDS = 'has no place for them, so they were not carried over'
MARK_WORDS = 'byte order mark'


def keymapper_header(config_path):
    """The line the keymapper puts before the config's bytes ('cli.py', _gen_config_header())."""
    return bytes("import re;from xwaykeyz.config_api import *;"
                 f"__config__ = '{config_path}';", 'utf-8')


def config_bytes(user_apps=USER_APPS_UTF8, head=b'', tail=b'# tail of the file',
                 line_end=b'\n', api=API_BYTES):
    """A small config: head lines, a version line, the slices 'user_apps' and 'keymapper_api'
    with the given bodies, a tail, each line ending with line_end."""
    config_lines = ([head] if head else []) + [
        b"__version__ = '20261101'",
        SLICE_START % b'user_apps', user_apps, SLICE_END % b'user_apps',
        SLICE_START % b'keymapper_api', api, SLICE_END % b'keymapper_api',
        tail]
    return line_end.join(config_lines) + line_end


def _run_row(config_bytes=None, config_kind='file'):
    """Run backup_toshy_config() on a scratch home whose config is a file holding config_bytes,
    a folder, a dangling link, or a file of mode 000 ('no-mode'); then merge and write the new config as install_toshy_files()
    does. Returns a dict of what happened."""
    scratch_path = tempfile.mkdtemp(prefix='toshy-cfg-read-test-')
    saved = (installer.home_dir, installer.cnfg.toshy_dir_path, installer.cnfg.db_file_path,
             installer.cnfg.existing_cfg_data, installer.cnfg.existing_cfg_slices,
             installer.cnfg.barebones_config, installer.cnfg.backup_succeeded,
             installer.error, installer.warn)
    message_lines = []
    try:
        home_path = os.path.join(scratch_path, 'home')
        toshy_dir = os.path.join(home_path, '.config', 'toshy')
        os.makedirs(toshy_dir)
        config_path = os.path.join(toshy_dir, 'toshy_config.py')
        if config_kind == 'folder':
            os.makedirs(os.path.join(config_path, 'inner'))
        elif config_kind == 'dangling':
            os.symlink(os.path.join(scratch_path, 'gone.py'), config_path)
        else:
            with open(config_path, 'wb') as config_file:
                config_file.write(config_bytes)
            if config_kind == 'no-mode':
                os.chmod(config_path, 0)
        installer.home_dir = home_path
        installer.cnfg.toshy_dir_path = toshy_dir
        installer.cnfg.db_file_path = os.path.join(toshy_dir, 'no-such-prefs.sqlite')
        installer.cnfg.existing_cfg_data = None
        installer.cnfg.existing_cfg_slices = None
        installer.cnfg.barebones_config = False
        installer.cnfg.backup_succeeded = False
        installer.error = lambda msg='', *args, **kwargs: message_lines.append(('error', str(msg)))
        installer.warn = lambda msg='', *args, **kwargs: message_lines.append(('warning', str(msg)))
        printed = io.StringIO()
        exit_code = None
        with contextlib.redirect_stdout(printed):
            try:
                installer.backup_toshy_config()
            except SystemExit as exit_err:
                exit_code = exit_err.code
        result = {'exit_code': exit_code, 'printed': printed.getvalue(),
                  'messages': message_lines, 'config_path': config_path,
                  'slices': installer.cnfg.existing_cfg_slices,
                  'backup_succeeded': installer.cnfg.backup_succeeded}
        backups = glob.glob(os.path.join(home_path, '.config', 'toshy_config_backups',
                                         'toshy_*', 'toshy_config.py'))
        result['backup_bytes'] = None
        if len(backups) == 1 and os.path.isfile(backups[0]) and not os.path.islink(backups[0]):
            with open(backups[0], 'rb') as backup_file:
                result['backup_bytes'] = backup_file.read()
        result['merged_bytes'] = None
        merged_names = []
        if result['slices'] is not None:
            with open(DEFAULT_CONFIG_PATH, 'r', encoding='UTF-8') as default_file:
                merged_text = installer.merge_slices(default_file.read(), result['slices'],
                                                     merged_names)
            new_path = os.path.join(scratch_path, 'new_toshy_config.py')
            installer.write_config_text(new_path, merged_text)
            with open(new_path, 'rb') as new_file:
                result['merged_bytes'] = new_file.read()
        # As install_toshy_files() does after writing the new config.
        installer.report_carried_bytes(merged_names)
        result['barebones_config'] = installer.cnfg.barebones_config
        return result
    finally:
        if config_kind == 'no-mode':
            os.chmod(config_path, 0o644)
        (installer.home_dir, installer.cnfg.toshy_dir_path, installer.cnfg.db_file_path,
         installer.cnfg.existing_cfg_data, installer.cnfg.existing_cfg_slices,
         installer.cnfg.barebones_config, installer.cnfg.backup_succeeded,
         installer.error, installer.warn) = saved
        shutil.rmtree(scratch_path, ignore_errors=True)


def _compiles(source_bytes):
    try:
        compile(source_bytes, 'probe', 'exec')
        return True
    except (SyntaxError, ValueError):
        return False


def _main_slices(source_bytes):
    """The slices main's reader gets (text mode, UTF-8, universal newlines), or None when main
    could not read the file (it raised UnicodeDecodeError)."""
    try:
        main_text = source_bytes.decode('utf-8')
    except UnicodeDecodeError:
        return None
    main_text = main_text.replace('\r\n', '\n').replace('\r', '\n')
    saved_barebones = installer.cnfg.barebones_config
    try:
        installer.cnfg.barebones_config = False
        with contextlib.redirect_stdout(io.StringIO()):
            return installer.extract_slices(main_text)
    finally:
        installer.cnfg.barebones_config = saved_barebones


def _slice_bytes_dict(user_apps, api=API_BYTES):
    return {'user_apps': b'\n' + user_apps + b'\n', 'keymapper_api': b'\n' + api + b'\n'}


def _expected_merged_bytes(slice_bytes):
    """The default config with each slice replaced by the given bytes, as the new config must
    be written."""
    with open(DEFAULT_CONFIG_PATH, 'r', encoding='UTF-8') as default_file:
        default_text = default_file.read()
    slice_texts = {slice_name: slice_value.decode('utf-8', 'surrogateescape')
                   for slice_name, slice_value in slice_bytes.items()}
    return installer.merge_slices(default_text, slice_texts).encode('utf-8', 'surrogateescape')


def _check_row(row_name, source_bytes, slice_bytes, loads, report_items=(), mark_note=False,
               dropped_note=False):
    """Run one row and assert its outcome.
    slice_bytes: the bytes each carried slice must hold (line ends as '\\n').
    loads: whether the new config compiles the way the keymapper compiles it.
    report_items: (words of the kind, words of where) for each kind the warning must name, in
    order; none means no warning. mark_note: the byte order mark note is expected.
    dropped_note: the note about a customization that had no place in the new config."""
    result = _run_row(source_bytes)
    assert result['exit_code'] is None, f'{row_name}: exited {result["exit_code"]}'
    assert result['backup_succeeded'], f'{row_name}: backup not done'
    assert result['backup_bytes'] == source_bytes, f'{row_name}: backup bytes differ'
    carried_bytes = {slice_name: slice_text.encode('utf-8', 'surrogateescape')
                     for slice_name, slice_text in (result['slices'] or {}).items()}
    assert carried_bytes == slice_bytes, f'{row_name}: slices {carried_bytes!r}'
    main_slices = _main_slices(source_bytes)
    if main_slices is not None:
        assert result['slices'] == main_slices, f'{row_name}: slices differ from main {main_slices!r}'
    assert result['merged_bytes'] == _expected_merged_bytes(slice_bytes), (
        f'{row_name}: the new config bytes differ')
    header = keymapper_header(result['config_path'])
    assert _compiles(header + result['merged_bytes']) == loads, f'{row_name}: loads != {loads}'
    message_levels = {message_level for message_level, _ in result['messages']}
    warning_text = '\n'.join(message_text for _, message_text in result['messages'])
    before_backup, _, after_backup = result['printed'].partition('Backup completed to')
    assert 'The existing config file' not in before_backup, f'{row_name}: report before the backup'
    if report_items:
        assert message_levels == {'warning'}, f'{row_name}: levels {message_levels}'
        assert 'The original is kept in the backup' in warning_text, warning_text
        # The positions come after the backup; what was carried, after the merge.
        position_text, _, carried_text = warning_text.partition(CARRIED_HEADING)
        assert carried_text, f'{row_name}: no report after the merge: {warning_text!r}'
        kind_offsets = []
        for kind_words, where_words in report_items:
            assert f'It holds {kind_words}; the first is at' in position_text, (
                f'{row_name}: {kind_words!r} position not in {position_text!r}')
            # One block per kind, each starting with the line that says whether it was carried.
            kind_blocks = re.split(r'\n(?=(?:Customizations carried|No customization carried))',
                                   carried_text.strip())
            kind_parts = [block for block in kind_blocks if kind_words in block]
            assert len(kind_parts) == 1, f'{row_name}: {kind_words!r} in {kind_blocks!r}'
            kind_part = kind_parts[0]
            kind_offsets.append(carried_text.find(kind_part))
            assert where_words in kind_part, f'{row_name}: {where_words!r} not in {kind_part!r}'
            assert (REFUSAL_WORDS[kind_words] in kind_part) == (where_words == INSIDE_WORDS), (
                f'{row_name}: {kind_part!r}')
        assert kind_offsets == sorted(kind_offsets), f'{row_name}: kinds out of order'
        if len(report_items) == 1:
            other_words = NUL_WORDS if report_items[0][0] == UTF8_WORDS else UTF8_WORDS
            assert other_words not in warning_text, f'{row_name}: {warning_text!r}'
        assert (MARK_WORDS in warning_text) == mark_note, f'{row_name}: {warning_text!r}'
        assert (DROPPED_WORDS in carried_text) == dropped_note, f'{row_name}: {carried_text!r}'
    else:
        assert not message_levels, f'{row_name}: unexpected messages {result["messages"]}'
        assert ('The existing config file' in after_backup) == mark_note, (
            f'{row_name}: {result["printed"]!r}')
        assert (MARK_WORDS in after_backup) == mark_note, f'{row_name}: {result["printed"]!r}'
    return result


LATIN1_APPS = USER_APPS_UTF8.decode('utf-8').encode('latin-1', 'replace')


def test_utf8_line_ends_and_mark():
    """UTF-8 with LF, CRLF, CR-only and mixed line ends, and with a byte order mark (a note):
    carried as main carries them, and the new config loads."""
    for row_name, line_end in (('LF', b'\n'), ('CRLF', b'\r\n'), ('CR', b'\r')):
        _check_row(row_name, config_bytes(line_end=line_end),
                   _slice_bytes_dict(USER_APPS_UTF8), loads=True)
    mixed_bytes = config_bytes(head=b'# one\r\n# two\r# three', tail=b'# end\r\n# last')
    _check_row('mixed', mixed_bytes, _slice_bytes_dict(USER_APPS_UTF8), loads=True)
    _check_row('mark', b'\xef\xbb\xbf' + config_bytes(), _slice_bytes_dict(USER_APPS_UTF8),
               loads=True, mark_note=True)
    return True


def test_coding_lines_are_ignored():
    """A coding line of any kind (a text codec, an unknown name, a non-text codec, utf-16,
    utf-8-sig) on a UTF-8 file: ignored, carried as main carries it, and the new config loads."""
    for codec_name in (b'latin-1', b'klingon-8', b'rot13', b'utf-16', b'utf-8-sig', b'koi8-r'):
        for head in (b'# -*- coding: ' + codec_name + b' -*-',
                     b'#!/usr/bin/env python3\n# vim: set fileencoding=' + codec_name + b' :'):
            _check_row(f'{codec_name!r} coding line', config_bytes(head=head),
                       _slice_bytes_dict(USER_APPS_UTF8), loads=True)
    return True


def test_bytes_that_are_not_utf8():
    """Bytes that are not valid UTF-8, under any coding line: carried byte for byte. Inside a
    customization the keymapper refuses the new config (said as a fact); elsewhere they are
    not in the new config (said to need no action)."""
    for head in (b'', b'# -*- coding: latin-1 -*-', b'# coding: cp1252',
                 b'#!/x\n# -*- coding: rot13 -*-', b'# coding: utf-16', b'# coding: koi8-r',
                 b'# coding: cp037', b'# coding: shift_jis', b'# coding: klingon-8'):
        _check_row(f'latin-1 slice, head {head!r}', config_bytes(user_apps=LATIN1_APPS, head=head),
                   _slice_bytes_dict(LATIN1_APPS), loads=False,
                   report_items=[(UTF8_WORDS, INSIDE_WORDS)])
    _check_row('bad byte at the start', b'\xff' + config_bytes(),
               _slice_bytes_dict(USER_APPS_UTF8), loads=True,
               report_items=[(UTF8_WORDS, OUTSIDE_WORDS)])
    _check_row('bad byte at the end', config_bytes(tail=b'# tail \xe9t\xe9'),
               _slice_bytes_dict(USER_APPS_UTF8), loads=True,
               report_items=[(UTF8_WORDS, OUTSIDE_WORDS)])
    irregular_bytes = config_bytes(head=b'# h\xc3', tail=b'# t\xed\xa0\x80 \x80\x80\n# more \xf8')
    _check_row('bad bytes at three irregular places', irregular_bytes,
               _slice_bytes_dict(USER_APPS_UTF8), loads=True,
               report_items=[(UTF8_WORDS, OUTSIDE_WORDS)])
    surrogate_apps = b"x = ['\xed\xb2\x80', 'ok']"
    _check_row('a UTF-8-encoded surrogate in a slice', config_bytes(user_apps=surrogate_apps),
               _slice_bytes_dict(surrogate_apps), loads=False,
               report_items=[(UTF8_WORDS, INSIDE_WORDS)])
    _check_row('mark plus a bad byte in a slice',
               b'\xef\xbb\xbf' + config_bytes(user_apps=LATIN1_APPS),
               _slice_bytes_dict(LATIN1_APPS), loads=False,
               report_items=[(UTF8_WORDS, INSIDE_WORDS)], mark_note=True)
    cr_bytes = config_bytes(user_apps=LATIN1_APPS, line_end=b'\r',
                            head=b'#!/x\r# c\r# -*- coding: latin-1 -*-')
    _check_row('CR-only, coding-looking line 3, latin-1 in a slice', cr_bytes,
               _slice_bytes_dict(LATIN1_APPS), loads=False,
               report_items=[(UTF8_WORDS, INSIDE_WORDS)])
    cookie_cr_bytes = config_bytes(user_apps=LATIN1_APPS, line_end=b'\r',
                                   head=b'# -*- coding: latin-1 -*-')
    _check_row('CR-only, coding line 1, latin-1 in a slice', cookie_cr_bytes,
               _slice_bytes_dict(LATIN1_APPS), loads=False,
               report_items=[(UTF8_WORDS, INSIDE_WORDS)])
    return True


def test_bad_byte_in_a_comment_and_in_an_unknown_slice():
    """A byte that is not valid UTF-8 only in a comment inside a customization: carried, and
    the keymapper's compile takes it before Python 3.14 only (the warning says so). In a
    customization that the new config has no place for: not written, said once, and the
    new config loads."""
    comment_apps = b"# caf\xe9 note\nx = ['ok']"
    _check_row('bad byte in a comment in a slice', config_bytes(user_apps=comment_apps),
               _slice_bytes_dict(comment_apps), loads=sys.version_info < (3, 14),
               report_items=[(UTF8_WORDS, INSIDE_WORDS)])
    own_slice = (SLICE_START % b'my_own_slice') + b'\n' + LATIN1_APPS + b'\n' + (
        SLICE_END % b'my_own_slice')
    own_slice_bytes = config_bytes(tail=own_slice + b'\n# tail of the file')
    expected_slices = _slice_bytes_dict(USER_APPS_UTF8)
    expected_slices['my_own_slice'] = b'\n' + LATIN1_APPS + b'\n'
    _check_row('bad byte in a slice the new config lacks', own_slice_bytes, expected_slices,
               loads=True, report_items=[(UTF8_WORDS, OUTSIDE_WORDS)], dropped_note=True)
    return True


def test_null_bytes():
    """A null byte in a trailing comment: slices carried as on main, the new config loads, and
    the warning says it needs no action. Inside a slice: carried, and the keymapper refuses.
    With bytes that are not UTF-8 too: both kinds named, each once."""
    _check_row('null byte in a trailing comment', config_bytes(tail=b'# tail \0 end'),
               _slice_bytes_dict(USER_APPS_UTF8), loads=True,
               report_items=[(NUL_WORDS, OUTSIDE_WORDS)])
    nul_apps = b"x = ['Ca\0fe', 'ok']"
    _check_row('null byte in a slice', config_bytes(user_apps=nul_apps),
               _slice_bytes_dict(nul_apps), loads=False, report_items=[(NUL_WORDS, INSIDE_WORDS)])
    both_bytes = config_bytes(user_apps=LATIN1_APPS, tail=b'# \0 one\n# \0 two')
    _check_row('both kinds', both_bytes, _slice_bytes_dict(LATIN1_APPS), loads=False,
               report_items=[(UTF8_WORDS, INSIDE_WORDS), (NUL_WORDS, OUTSIDE_WORDS)])
    return True


def test_barebones_with_trailing_null_byte():
    """The shipped barebones config with a trailing comment holding a null byte keeps its type
    and its six slices, as on main."""
    with open(BAREBONES_CONFIG_PATH, 'rb') as barebones_file:
        source_bytes = barebones_file.read() + b'\n# trailing note\0\n'
    result = _run_row(source_bytes)
    assert result['barebones_config'] is True, result['barebones_config']
    assert result['slices'] == _main_slices(source_bytes), result['slices']
    assert len(result['slices']) == 6, sorted(result['slices'])
    assert result['backup_bytes'] == source_bytes
    return True


def test_positions_count_python_line_ends():
    """The first bad byte's line and column, with LF, CRLF, CR-only and mixed line ends and the
    byte at irregular places."""
    position_rows = [
        (b'ab\xffc\n', 'line 1, column 3'),
        (b'one\ntwo\nthree \xe9\n', 'line 3, column 7'),
        (b'one\r\ntwo\r\n\r\nfour\x80', 'line 4, column 5'),
        (b'one\rtwo\rthree\rfour\rfive \xfe', 'line 5, column 6'),
        (b'a\r\nbb\rccc\ndddd\r\n\re\xc3', 'line 6, column 2'),
        (b'\xef\xbb\xbfx\ny\xff', 'line 2, column 2'),
        (b'\r\r\n\n\r\x00', 'line 5, column 1'),
    ]
    for source_bytes, position_words in position_rows:
        config_text, read_problem, _ = installer.read_config_source(_write_scratch(source_bytes))
        assert read_problem is None
        report_text = ' '.join(installer.config_byte_report(config_text))
        assert f'is at {position_words} ' in report_text, f'{source_bytes!r}: {report_text!r}'
    return True


SCRATCH_DIR = tempfile.mkdtemp(prefix='toshy-cfg-read-test-')
atexit.register(shutil.rmtree, SCRATCH_DIR, True)


def _write_scratch(source_bytes):
    scratch_path = os.path.join(SCRATCH_DIR, 'config.py')
    with open(scratch_path, 'wb') as scratch_file:
        scratch_file.write(source_bytes)
    return scratch_path


def test_reader_is_lossless():
    """No content makes the read fail, and writing the text back gives the bytes read, with
    line ends made LF and a leading byte order mark dropped: seeded random bytes of several
    lengths, every single byte value, and fixed awkward shapes."""
    random_gen = random.Random(20261213)
    samples = [bytes([byte_value]) for byte_value in range(256)]
    samples += [b'', b'\0', b'\xef\xbb\xbf', b'\xed\xb2\x80', b'\r\r\n\n', b'\xc3\r\n\xa9']
    for sample_len in (1, 2, 3, 7, 40, 401, 4096):
        samples += [bytes(random_gen.randrange(256) for _ in range(sample_len)) for _ in range(9)]
    for source_bytes in samples:
        config_text, read_problem, mark_dropped = installer.read_config_source(
            _write_scratch(source_bytes))
        assert config_text is not None and read_problem is None, source_bytes[:40]
        written_path = os.path.join(SCRATCH_DIR, 'written.py')
        installer.write_config_text(written_path, config_text)
        with open(written_path, 'rb') as written_file:
            written_bytes = written_file.read()
        expected_bytes = source_bytes.replace(b'\r\n', b'\n').replace(b'\r', b'\n')
        if mark_dropped:
            assert expected_bytes.startswith(b'\xef\xbb\xbf')
            expected_bytes = expected_bytes[3:]
        assert written_bytes == expected_bytes, source_bytes[:40]
    return True


def test_cannot_be_read():
    """An empty file is carried as main carries it. A folder or a dangling link in the config's
    place is not read (the existing isfile() check). A file of mode 000 (when not root) is the
    one case where the reader returns no text, with the reason; the backup then stops at the
    copy of the folder, as on main."""
    _check_row('empty file', b'', {}, loads=True)
    for config_kind in ('folder', 'dangling'):
        result = _run_row(config_kind=config_kind)
        assert result['slices'] is None, f'{config_kind}: {result["slices"]!r}'
    if os.geteuid() != 0:
        no_mode_path = _write_scratch(config_bytes())
        os.chmod(no_mode_path, 0)
        try:
            config_text, read_problem, _ = installer.read_config_source(no_mode_path)
        finally:
            os.chmod(no_mode_path, 0o644)
        assert config_text is None, config_text
        assert 'could not be read' in read_problem and 'Permission denied' in read_problem
        result = _run_row(config_bytes(), config_kind='no-mode')
        assert result['slices'] is None and result['exit_code'] == 1, result
        assert 'Failed to copy directory' in result['printed'], result['printed']
    return True


def main() -> int:
    test_fns = [
        test_utf8_line_ends_and_mark,
        test_coding_lines_are_ignored,
        test_bytes_that_are_not_utf8,
        test_null_bytes,
        test_bad_byte_in_a_comment_and_in_an_unknown_slice,
        test_barebones_with_trailing_null_byte,
        test_positions_count_python_line_ends,
        test_reader_is_lossless,
        test_cannot_be_read,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
