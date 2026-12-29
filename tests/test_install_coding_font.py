"""
The installer's font step: it puts the downloaded font files in place and ends with the version
text stored in the font. A font whose version can't be read is still installed, without the line.
The download goes to a new private folder under '/tmp', which is gone after the step.
"""
__version__ = '20261229'

import os
import sys
import stat
import zipfile
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import setup_toshy as installer

VERSION = 'Version 20261228;Nerd Fonts 3.5.1;Fantasque Sans 1.8.1'
FOLDER = 'FantasqueSansMNoLig_Nerd_Font'


def font_bytes(*records):
    """A font file with a 'head' and a 'name' table; each record is (platform, text number, text)."""
    entries, strings = b'', b''
    for platform, text_number, text in records:
        encoded = text.encode('utf-16-be' if platform == 3 else 'latin-1')
        for value in (platform, 1, 0x409, text_number, len(encoded), len(strings)):
            entries += value.to_bytes(2, 'big')
        strings += encoded
    names = (b'\0\0' + len(records).to_bytes(2, 'big') + (6 + len(entries)).to_bytes(2, 'big')
                + entries + strings)
    head = b'head table, not read'
    first_table = 12 + 2 * 16
    tables = b''
    for tag, offset, length in ((b'head', first_table, len(head)),
                                (b'name', first_table + len(head), len(names))):
        tables += tag + bytes(4) + offset.to_bytes(4, 'big') + length.to_bytes(4, 'big')
    return b'\0\1\0\0' + (2).to_bytes(2, 'big') + bytes(6) + tables + head + names


GOOD_FONT = font_bytes((1, 5, 'Mac version'), (3, 1, 'Family name'), (3, 5, VERSION), (3, 6, 'Name-Regular'))


@pytest.fixture(autouse=True)
def skipped(monkeypatch):
    """The installer's list of skipped tasks, which its closing messages name."""
    tasks = []
    monkeypatch.setattr(installer, 'skipped_tasks_lst', tasks)
    return tasks


def test_reads_the_windows_version_text(tmp_path):
    font = tmp_path / 'good.ttf'
    font.write_bytes(GOOD_FONT)
    assert installer.read_font_version(str(font)) == VERSION


@pytest.mark.parametrize('data', [
    b'',
    b'<html>not a font</html>',
    font_bytes((3, 1, 'Family name'), (1, 5, 'Mac version')),
    font_bytes((3, 5, 'Version 1\x1b[31m')),
    GOOD_FONT[:14],
    GOOD_FONT[:70],
    GOOD_FONT[:12] + b'\xff' * 40,
    GOOD_FONT[:36] + b'\xff\xff\xff\xf0' + GOOD_FONT[40:],
], ids=['empty', 'text', 'no version', 'control characters', 'cut in the table list',
        'cut in the names', 'no known table', 'table outside the file'])
def test_unreadable_version_is_empty(tmp_path, data):
    font = tmp_path / 'bad.ttf'
    font.write_bytes(data)
    assert installer.read_font_version(str(font)) == ''


def test_missing_file_has_no_version(tmp_path):
    assert installer.read_font_version(str(tmp_path / 'missing.ttf')) == ''


@pytest.mark.parametrize('regular, version', [(GOOD_FONT, VERSION), (b'damaged', None)])
def test_font_step_ends_with_the_version(tmp_path, monkeypatch, capsys, regular, version, skipped):
    home, downloads = tmp_path / 'home', tmp_path / 'downloads'
    fonts = home / '.local' / 'share' / 'fonts'
    fonts.mkdir(parents=True)
    downloads.mkdir()
    folder_modes = []

    def run(command, **_options):
        if '-o' in command:
            folder = os.path.dirname(command[command.index('-o') + 1])
            assert os.path.dirname(folder) == str(downloads)
            folder_modes.append(stat.S_IMODE(os.stat(folder).st_mode))
            with zipfile.ZipFile(command[command.index('-o') + 1], 'w') as archive:
                archive.writestr(f'{FOLDER}/Name-Bold.ttf', font_bytes((3, 5, 'Bold version')))
                archive.writestr(f'{FOLDER}/Name-Regular.ttf', regular)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(installer, 'home_dir', str(home))
    monkeypatch.setattr(installer, 'shared_tmp_root', str(downloads))
    monkeypatch.setattr(installer.shutil, 'which', lambda name: f'/stand-in/{name}')
    monkeypatch.setattr(installer.subprocess, 'run', run)

    assert installer.install_coding_font() is True
    assert skipped == []

    assert folder_modes == [0o700]
    assert os.listdir(str(downloads)) == []
    assert (fonts / FOLDER / 'Name-Regular.ttf').read_bytes() == regular
    last_lines = capsys.readouterr().out.splitlines()[-2:]
    if version:
        assert last_lines == ['Font version line:', f"  '{version}'"]
    else:
        assert last_lines[-1] == '  Restart terminals/browsers to pick up the new font files.'


@pytest.mark.parametrize('statuses, outcomes', [
    ({'curl': 23}, 'curl status 23, wget not installed'),
    ({'curl': 6, 'wget': 4}, 'curl status 6, wget status 4'),
    ({'wget': 8}, 'curl not installed, wget status 8'),
])
def test_failed_download_names_what_was_tried(tmp_path, monkeypatch, capsys, statuses, outcomes, skipped):
    downloads = tmp_path / 'downloads'
    downloads.mkdir()

    def run(command, **_options):
        tool = os.path.basename(command[0])
        target = command[command.index('-o' if tool == 'curl' else '-O') + 1]
        with open(target, 'w') as partial_file:
            partial_file.write('cut off')
        return SimpleNamespace(returncode=statuses[tool])

    monkeypatch.setattr(installer, 'home_dir', str(tmp_path / 'home'))
    monkeypatch.setattr(installer, 'shared_tmp_root', str(downloads))
    monkeypatch.setattr(installer.shutil, 'which',
                        lambda name: f'/stand-in/{name}' if name in statuses else None)
    monkeypatch.setattr(installer.subprocess, 'run', run)

    assert installer.install_coding_font() is False
    assert skipped == ['the coding font']

    text = capsys.readouterr().out
    assert f'({outcomes})' in text and 'The font is optional.' in text
    assert os.listdir(str(downloads)) == []
    assert not (tmp_path / 'home').exists()


def test_a_bad_archive_is_skipped(tmp_path, monkeypatch, capsys, skipped):
    def run(command, **_options):
        with open(command[command.index('-o') + 1], 'w') as error_page:
            error_page.write('<html>not found</html>')
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(installer, 'shared_tmp_root', str(tmp_path))
    monkeypatch.setattr(installer.shutil, 'which', lambda name: f'/stand-in/{name}')
    monkeypatch.setattr(installer.subprocess, 'run', run)
    assert installer.install_coding_font() is False
    assert skipped == ['the coding font']
    installer.show_task_completed_msg(0)
    text = capsys.readouterr().out
    assert 'not a valid zip archive' in text and 'skipped: the coding font' in text
    assert 'Task completed successfully' not in text


def test_download_folder_goes_when_the_step_breaks_off(tmp_path, monkeypatch):
    def run(_command, **_options):
        raise KeyboardInterrupt

    monkeypatch.setattr(installer, 'shared_tmp_root', str(tmp_path))
    monkeypatch.setattr(installer.shutil, 'which', lambda name: f'/stand-in/{name}')
    monkeypatch.setattr(installer.subprocess, 'run', run)
    with pytest.raises(KeyboardInterrupt):
        installer.install_coding_font()
    assert os.listdir(str(tmp_path)) == []


def test_no_folder_for_the_download_is_a_message(tmp_path, monkeypatch, capsys, skipped):
    monkeypatch.setattr(installer, 'shared_tmp_root', str(tmp_path / 'not-there'))
    assert installer.install_coding_font() is False
    assert skipped == ['the coding font']
    text = capsys.readouterr().out
    assert 'Could not install the coding font' in text and 'not-there' in text
    assert 'The font is optional.' in text


def test_full_disk_while_unpacking_is_a_message(tmp_path, monkeypatch, capsys, skipped):
    downloads = tmp_path / 'downloads'
    downloads.mkdir()

    def run(command, **_options):
        with zipfile.ZipFile(command[command.index('-o') + 1], 'w') as archive:
            archive.writestr(f'{FOLDER}/{FOLDER}-Regular.ttf', GOOD_FONT)
        return SimpleNamespace(returncode=0)

    def full_disk(*_arguments, **_options):
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(installer, 'home_dir', str(tmp_path / 'home'))
    monkeypatch.setattr(installer, 'shared_tmp_root', str(downloads))
    monkeypatch.setattr(installer.shutil, 'which', lambda name: f'/stand-in/{name}')
    monkeypatch.setattr(installer.subprocess, 'run', run)
    monkeypatch.setattr(installer.zipfile.ZipFile, 'extractall', full_disk)

    assert installer.install_coding_font() is False
    assert skipped == ['the coding font']

    text = capsys.readouterr().out
    assert 'Could not install the coding font' in text and 'No space left on device' in text
    assert os.listdir(str(downloads)) == []
    assert os.listdir(str(tmp_path / 'home' / '.local' / 'share' / 'fonts')) == []


@pytest.mark.parametrize('tasks, font_advice, command_advice', [
    (['the coding font'], True, False),
    (['the Toshy KWin script', 'refreshing the font cache'], False, True),
    (['the Toshy KWin script', 'the coding font', 'another step'], True, True),
    ([], False, False),
])
def test_closing_advice_fits_what_was_skipped(capsys, skipped, tasks, font_advice, command_advice):
    skipped.extend(tasks)
    installer.print_install_finished_lines('>', 'The end.')
    text = capsys.readouterr().out
    assert ("'./setup_toshy.py install-font'" in text) is font_advice
    assert ('missing commands named above' in text) is command_advice
    assert ('install complete' in text) is not bool(tasks)
    assert text.rstrip().endswith('The end.')


# End of file #
