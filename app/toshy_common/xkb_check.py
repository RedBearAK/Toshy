#!/usr/bin/env python3
"""
Check XKB options for settings that conflict with Toshy's modifier remapping.

toshy_common/xkb_check.py

Detects XKB options like 'compose:rctrl' that reassign modifier keys
Toshy depends on (especially RIGHT_CTRL, the virtual Cmd key), and layout
toggles that take the Shift key away from Toshy's Ctrl+Shift shortcuts.

Can be used as a library from the config file:

    from toshy_common.xkb_check import XKBOptionsCheck
    xkb_checker = XKBOptionsCheck()
    xkb_has_issues = xkb_checker.check_for_issues()

Or run standalone via the 'toshy-xkb-check' command for a detailed report.
"""

__version__ = '20261228'

import os
import shutil
import subprocess

from toshy_common import cosmic_xkb_config
from toshy_common.env_context import detect_environment

from toshy_common.xkb_check_patterns import (
    cosmic_xkb_options_rgx,
    etc_default_kb_options_rgx,
    gsettings_option_item_rgx,
    gsettings_xkb_options_rgx,
    option_ctrl_word_rgx,
    option_other_key_word_rgx,
    option_words_rgx,
)


# What a problematic XKB option does to the keys Toshy sends.
#
# HIGH severity: RIGHT_CTRL is the virtual Cmd key. Any reassignment
# breaks all GUI shortcut passthroughs (copy, paste, cut, undo, etc.)
#
# MEDIUM severity: LEFT_CTRL is the real Ctrl key, and what Toshy presses for an
# output with Ctrl while no Ctrl key is held. LEFT_SHIFT is what it presses for an
# output with Shift. A layout toggle on Ctrl + left Shift takes the Shift away: the
# terminal then gets Ctrl+C where Toshy sent Ctrl+Shift+C.

RIGHT_CTRL_ISSUE = {
    'severity':     'HIGH',
    'key_name':     'Right Ctrl',
    'toshy_role':   'virtual Cmd key (modifier passthroughs for GUI shortcuts)',
    'effect':       'Shortcuts like copy, paste, cut, select-all, and find WILL fail.',
}
LEFT_CTRL_ISSUE = {
    'severity':     'MEDIUM',
    'key_name':     'Left Ctrl',
    'toshy_role':   'real Ctrl key (terminal shortcuts and explicit Ctrl combos)',
    'effect':       ('Ctrl+Tab, moving and deleting by word, and Ctrl keys in terminals '
                        '(like Ctrl+C to interrupt) WILL fail.'),
}
CTRL_SHIFT_ISSUE = {
    'severity':     'MEDIUM',
    'key_name':     'Left Shift, while Ctrl is held',
    'toshy_role':   'shortcuts with Ctrl+Shift (copy and paste in terminals)',
    'effect':       'Copy and paste in many terminals WILL fail, and may switch the layout.',
}

# Options that take a Ctrl key away, with a name that does not say which one. All other
# options are judged by the words in their name, see 'issues_of_option()'.
UNTELLING_OPTIONS = {
    'altwin:ctrl_alt_win':              [RIGHT_CTRL_ISSUE, LEFT_CTRL_ISSUE],
    'grp:ctrl_select':                  [RIGHT_CTRL_ISSUE, LEFT_CTRL_ISSUE],
    'grp:lctrl_rctrl_switch':           [RIGHT_CTRL_ISSUE, LEFT_CTRL_ISSUE],
    'lv3:switch':                       [RIGHT_CTRL_ISSUE],
}

# Options that move Left Ctrl to Caps Lock. The key chosen as Ctrl works in terminals and
# with Tab, so they get a note and no warning: only what Toshy itself sends with Left Ctrl
# fails. (With the 'ctrl:swap_l...' options the chosen key may not give Ctrl under Toshy.)
CTRL_ON_CAPS_OPTIONS = [
    'ctrl:grouptoggle_capscontrol',
    'ctrl:hyper_capscontrol',
    'ctrl:swapcaps',
    'ctrl:swapcaps_and_switch_layout',
    'ctrl:swapcaps_hyper',
]


def _words_of_option(option: str) -> 'tuple[str, list[str]]':
    """The group of an option and the words of its name: ('grp', ['rctrl', 'toggle'])"""
    group, _colon, name = option.casefold().partition(':')
    return group.strip(), option_words_rgx.findall(name)


def is_key_combination(option: str) -> bool:
    """True for a layout switch on Ctrl together with another key, such as
    'grp:rctrl_rshift_toggle'. Each of the keys keeps its function when used alone."""
    group, words = _words_of_option(option)
    ctrl_words = [word for word in words if option_ctrl_word_rgx.fullmatch(word)]
    other_words = [word for word in words if option_other_key_word_rgx.fullmatch(word)]
    return group == 'grp' and len(ctrl_words) > 0 and len(ctrl_words + other_words) > 1


def issues_of_option(option: str) -> 'list[dict]':
    """Which keys that Toshy depends on lose their function through this XKB option.

    An unknown option that names a Ctrl key counts as taking it, unless its name says that
    another key is what changes ('ctrl:menu_rctrl': Menu becomes a Right Ctrl), that only
    the key's third level changes ('compose:rctrl-altgr'), or that it needs two keys."""
    group, words = _words_of_option(option)
    for known_option, issues in UNTELLING_OPTIONS.items():
        if (group, words) == _words_of_option(known_option):
            return list(issues)

    if is_key_combination(option):
        return [CTRL_SHIFT_ISSUE] if 'shift' in words or 'lshift' in words else []

    if group == 'compose' and 'altgr' in words:
        return []
    if words and option_other_key_word_rgx.fullmatch(words[0]):
        return []

    issues = []
    if 'rctrl' in words or 'rctl' in words:
        issues.append(RIGHT_CTRL_ISSUE)
    if 'lctrl' in words or 'lctl' in words:
        issues.append(LEFT_CTRL_ISSUE)
    return issues


def note_for_option(option: str) -> 'str | None':
    """The sentence 'toshy-xkb-check' prints about an option that is no issue, but that
    makes some shortcuts fail or switch the layout. None for all other options."""
    if issues_of_option(option):
        return None
    if _words_of_option(option) in [_words_of_option(known) for known in CTRL_ON_CAPS_OPTIONS]:
        return (f"The option '{option}' moves Left Ctrl to another key. Shortcuts for which Toshy "
                f"presses Left Ctrl itself, like Ctrl+Tab and moving by a word, will not work.")
    if is_key_combination(option):
        return (f"The option '{option}' switches the layout when its keys are held together. "
                f"A shortcut that holds the same keys may switch the layout instead.")
    return None


class XKBOptionsCheck:
    """Check the active XKB configuration for options that conflict with Toshy."""

    def __init__(self):
        self.env_ctx            = detect_environment()

        self.findings: 'list[dict]' = []
        self.notes: 'list[str]' = []
        # The files and commands that were read (each one, whether it held an issue or not)
        self.sources_read: 'list[str]' = []
        # Files that hold keyboard settings but could not be read (no result from them)
        self.sources_unreadable: 'list[str]' = []
        self.desktop_detected = self.env_ctx.DESKTOP_ENV not in (None, '', 'none_detected')
        # False when no desktop was detected and no X server answered (over ssh, on a text
        # console): the session's own keyboard settings were not checked.
        self.session_checked = True

    def check_for_issues(self) -> bool:
        """Primary method for config file usage. Returns True if issues found."""
        self.findings.clear()
        self.notes.clear()
        self.sources_read.clear()
        self.sources_unreadable = []

        self._check_etc_default_keyboard()

        if self.env_ctx.DESKTOP_ENV in ['cosmic']:
            self._check_cosmic_xkb_config()
        elif self.env_ctx.DESKTOP_ENV in ['gnome']:
            self._check_gnome_gsettings()
        elif self.env_ctx.DESKTOP_ENV in ['kde']:
            self._check_kde_kxkbrc()
        elif shutil.which('setxkbmap'):
            self._check_setxkbmap_query()
        else:
            self.notes.append(
                f"No XKB check available for this environment "
                f"(DE: '{self.env_ctx.DESKTOP_ENV}', session: '{self.env_ctx.SESSION_TYPE}'). "
                f"Could not find 'setxkbmap' command as fallback."
            )

        self.session_checked = self.desktop_detected or 'setxkbmap -query' in self.sources_read
        if not self.session_checked:
            # COSMIC keeps its keyboard settings in a file, which needs no session to be read
            self._check_cosmic_xkb_config()
            self.notes.append(
                "No desktop session was detected (over ssh, or on a text console?), so the "
                "desktop's own keyboard settings could not be checked. Run 'toshy-xkb-check' "
                "in a terminal inside the desktop session for a full check."
            )

        return len(self.findings) > 0

    def get_findings(self) -> 'list[dict]':
        """Return the detailed findings list for standalone report usage."""
        return list(self.findings)

    # ── Source-specific checks ──────────────────────────────────────────

    def _check_etc_default_keyboard(self):
        """Check /etc/default/keyboard for problematic XKBOPTIONS."""
        kb_path = '/etc/default/keyboard'
        if not os.path.isfile(kb_path):
            return

        try:
            with open(kb_path, 'r') as f:
                content = f.read()
        except OSError:
            return

        self.sources_read.append(kb_path)
        match = etc_default_kb_options_rgx.search(content)
        if not match:
            return

        options_str = match.group(1).strip()
        if options_str:
            self._analyze_options(options_str, kb_path)

    def _check_setxkbmap_query(self):
        """Check live XKB state via setxkbmap -query (X11 only)."""
        setxkbmap_cmd = shutil.which('setxkbmap')
        if not setxkbmap_cmd:
            return

        try:
            result = subprocess.run(
                [setxkbmap_cmd, '-query'],
                capture_output=True, text=True, timeout=5,
            )
        except (subprocess.TimeoutExpired, OSError):
            return

        if result.returncode != 0:
            return

        self.sources_read.append('setxkbmap -query')
        for line in result.stdout.splitlines():
            if line.strip().startswith('options:'):
                options_str = line.split(':', 1)[1].strip()
                if options_str:
                    self._analyze_options(options_str, 'setxkbmap -query')
                break

    def _check_cosmic_xkb_config(self):
        """Check COSMIC compositor's xkb_config file for problematic options: the user's own
        file, or while there is none, the default file COSMIC uses instead."""
        config_path = cosmic_xkb_config.user_xkb_config_path()
        if not os.path.lexists(config_path):
            config_path = next((path for path in cosmic_xkb_config.default_xkb_config_paths()
                                if os.path.isfile(path)), None)
        if config_path is None or not os.path.isfile(config_path):
            return

        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                content = f.read()
        except (OSError, UnicodeDecodeError) as read_err:
            self.sources_unreadable.append(config_path)
            self.notes.append(
                f"Could not read COSMIC's keyboard settings file '{config_path}': {read_err}"
            )
            return

        self.sources_read.append(config_path)

        match = cosmic_xkb_options_rgx.search(content)
        if not match:
            return

        options_str = match.group(1).strip()
        # COSMIC RON format may have leading/trailing commas or spaces
        options_str = options_str.strip(', ')
        if options_str:
            self._analyze_options(options_str, config_path)

    def _check_gnome_gsettings(self):
        """Check GNOME xkb-options via gsettings (GNOME Wayland sessions)."""
        gsettings_cmd = shutil.which('gsettings')
        if not gsettings_cmd:
            return

        try:
            result = subprocess.run(
                [gsettings_cmd, 'get',
                    'org.gnome.desktop.input-sources', 'xkb-options'],
                capture_output=True, text=True, timeout=5,
            )
        except (subprocess.TimeoutExpired, OSError):
            return

        if result.returncode != 0:
            return

        output = result.stdout.strip()
        self.sources_read.append('gsettings (GNOME)')

        # gsettings returns something like: ['compose:rctrl', 'grp:toggle']
        # or @as [] for empty
        if output == '@as []' or output == '[]':
            return

        list_match = gsettings_xkb_options_rgx.search(output)
        if not list_match:
            return

        items = gsettings_option_item_rgx.findall(list_match.group(1))
        if items:
            options_str = ','.join(items)
            self._analyze_options(options_str, 'gsettings (GNOME)')

    def _check_kde_kxkbrc(self):
        """Check KDE Plasma's kxkbrc for problematic XKB options."""
        home = os.path.expanduser('~')
        config_path = os.path.join(home, '.config', 'kxkbrc')
        if not os.path.isfile(config_path):
            return

        try:
            with open(config_path, 'r') as f:
                lines = f.readlines()
        except OSError:
            return

        self.sources_read.append(config_path)
        in_layout_section = False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith('['):
                in_layout_section = (stripped == '[Layout]')
                continue
            if in_layout_section and stripped.startswith('Options='):
                options_str = stripped.split('=', 1)[1].strip()
                if options_str:
                    self._analyze_options(options_str, config_path)
                break

    # ── Analysis ────────────────────────────────────────────────────────

    def _analyze_options(self, options_str: str, source: str):
        """Parse a comma-separated XKB options string for problematic entries."""
        options = [opt.strip() for opt in options_str.split(',') if opt.strip()]

        for option in options:
            for issue in issues_of_option(option):
                self.findings.append({'option': option, 'source': source, **issue})
            note = note_for_option(option)
            if note is not None and note not in self.notes:     # not again for a second source
                self.notes.append(note)

    def get_effects(self) -> 'list[str]':
        """What the user will notice: one sentence for each kind of issue found."""
        return list(dict.fromkeys(finding['effect'] for finding in self.findings))

    # ── Standalone report ───────────────────────────────────────────────

    def print_report(self):
        """Print a detailed human-readable report for standalone usage."""
        sep = '=' * 72
        thin_sep = '-' * 72

        print()
        print(sep)
        print('  Toshy XKB Options Check')
        print(sep)
        print()
        print(f'  Session type:     {self.env_ctx.SESSION_TYPE}')
        print(f'  Desktop env:      {self.env_ctx.DESKTOP_ENV}')
        print(f'  Window manager:   {self.env_ctx.WINDOW_MGR}')
        print()

        if not self.findings and (not self.session_checked or self.sources_unreadable):
            print("  Result: The desktop's keyboard settings could not be checked")
            if not self.session_checked:
                print('  (no desktop session detected; see the note below).')
            else:
                print('  (a settings file could not be read; see the note below).')
            print()
            if self.sources_read:
                print('  No problematic XKB options in what could be read here:')
                for source in self.sources_read:
                    print(f"    '{source}'")
            else:
                print('  Nothing else could be read here.')

        elif not self.findings:
            print('  Result: No problematic XKB options detected.')
            if not self.notes:
                print()
                print('  All modifier keys used by Toshy appear to have')
                print('  standard XKB assignments.')

        else:
            print(f'  Result: Found {len(self.findings)} issue(s)!')
            print()
            print(thin_sep)

            for i, finding in enumerate(self.findings, 1):
                print()
                print(f'  Issue #{i}')
                print(f'  Severity:     {finding["severity"]}')
                print(f'  XKB option:   {finding["option"]}')
                print(f'  Found in:     {finding["source"]}')
                print(f'  Affected key: {finding["key_name"]}')
                print(f'  Toshy usage:  {finding["toshy_role"]}')
                print(f'  Effect:       {finding["effect"]}')
                print()
                self._print_fix_guidance(finding)
                print()
                print(thin_sep)

            print()
            print('  To resolve these issues, remove or change the problematic')
            print('  XKB option(s) listed above. See the fix guidance for each')
            print('  issue for specific instructions.')

        if self.notes:
            print()
            print('  Notes:')
            print()
            for note in self.notes:
                print(f'    {note}')

        print()
        print(sep)
        print()

    def _print_fix_guidance(self, finding: dict):
        """Print source-specific fix instructions for a finding."""
        source = finding['source']
        option = finding['option']
        is_compose = option.casefold().startswith('compose:')

        if source == '/etc/default/keyboard':
            print(f'  Fix: Edit {source} and remove \'{option}\'')
            print(f'  from the XKBOPTIONS line. Then reboot or run:')
            print(f'    sudo dpkg-reconfigure keyboard-configuration')

        elif source == 'setxkbmap -query':
            print(f'  Fix: The option \'{option}\' is active in the X11 session.')
            print(f'  Check your desktop environment keyboard settings,')
            print(f'  ~/.Xmodmap, ~/.xprofile, or /etc/default/keyboard.')

        elif 'cosmic' in source.casefold() and 'CosmicComp' in source:
            if is_compose:
                print('  Fix: Open COSMIC Settings > Input devices > Keyboard >')
                print('  Special Character Entry, and change or disable the')
                print('  Compose key setting. Alternatively, edit the file directly:')
            else:
                print('  Fix: Edit this file:')
            print(f'    {source}')
            print(f'  Remove \'{option}\' from the options line, keeping the')
            print('  other options (with none left, write: options: None).')

        elif source == 'gsettings (GNOME)':
            print(f'  Fix: Open GNOME Settings > Keyboard, or run:')
            print(f'    gsettings reset org.gnome.desktop.input-sources xkb-options')
            if is_compose:
                print(f'  Or use GNOME Tweaks to change the Compose key setting.')

        elif 'kxkbrc' in source:
            print(f'  Fix: Open System Settings > Keyboard > Advanced')
            print(f'  (or Keybindings) and change or disable the')
            if is_compose:
                print(f'  Compose key under "Position of Compose Key".')
            else:
                print(f'  setting for this option.')
            print(f'  Alternatively, edit the file directly:')
            print(f'    {source}')
            print(f'  Remove the \'{option}\' from the Options= line')
            print(f'  under the [Layout] section.')

        else:
            print(f'  Fix: Check your desktop environment keyboard settings')
            print(f'  and remove the \'{option}\' XKB option.')


if __name__ == "__main__":
    from toshy_common.stdio_fence import harden_stdio
    harden_stdio()  # first, before any output: no message can raise UnicodeEncodeError
    checker = XKBOptionsCheck()
    checker.check_for_issues()
    checker.print_report()

# End of file #
