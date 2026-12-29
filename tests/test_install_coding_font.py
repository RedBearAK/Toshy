"""
The installer's font step: it puts the downloaded font files in place and ends with the version
text stored in the font. A font whose version can't be read is still installed, without the line.
"""
__version__ = '20261228'

import os
import sys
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
def test_font_step_ends_with_the_version(tmp_path, monkeypatch, capsys, regular, version):
    home, downloads = tmp_path / 'home', tmp_path / 'downloads'
    fonts = home / '.local' / 'share' / 'fonts'
    fonts.mkdir(parents=True)
    downloads.mkdir()

    def run(command, **_options):
        if '-o' in command:
            with zipfile.ZipFile(command[command.index('-o') + 1], 'w') as archive:
                archive.writestr(f'{FOLDER}/Name-Bold.ttf', font_bytes((3, 5, 'Bold version')))
                archive.writestr(f'{FOLDER}/Name-Regular.ttf', regular)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(installer, 'home_dir', str(home))
    monkeypatch.setattr(installer, 'installer_tmp_dir', lambda: str(downloads))
    monkeypatch.setattr(installer.shutil, 'which', lambda name: f'/stand-in/{name}')
    monkeypatch.setattr(installer.subprocess, 'run', run)

    installer.install_coding_font()

    assert (fonts / FOLDER / 'Name-Regular.ttf').read_bytes() == regular
    last_lines = capsys.readouterr().out.splitlines()[-2:]
    if version:
        assert last_lines == ['Font version line:', f"  '{version}'"]
    else:
        assert last_lines[-1] == '  Restart terminals/browsers to pick up the new font files.'
