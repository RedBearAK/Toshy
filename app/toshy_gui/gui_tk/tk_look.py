"""
The look of the Tk preferences app: the "Sun Valley" theme, the fonts and the scaling.

toshy_gui/gui_tk/tk_look.py

Distances in the app are given in points ('8p'), so they grow with the text on a scaled screen.
The text is never made smaller to fit a screen. Where the screen is too narrow, the
content is in one column instead of two, and pages scroll where it is too short.
"""

__version__ = '20261226'

import os
import shutil
import subprocess
import tkinter as tk
import tkinter.font as tkfont

from tkinter import ttk

from toshy_common.logger import debug

POINTS_PER_INCH     = 72
USUAL_DPI           = 96

TEXT_SIZE           = 11
HEADING_SIZE        = 12


def xft_dpi() -> 'float':
    """The 'Xft.dpi' value that desktops set for scaled text, which Tk does not read. 0 if there
    is none."""
    if not shutil.which('xrdb'):
        return 0
    try:
        result = subprocess.run(['xrdb', '-query'], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=2)
        for line in result.stdout.decode('utf-8', errors='replace').splitlines():
            name, _colon, value = line.partition(':')
            if name.strip() == 'Xft.dpi':
                return float(value)
    except (OSError, ValueError, subprocess.SubprocessError) as query_err:
        debug(f"Could not read the text scaling: {query_err}")
    return 0


def wanted_scaling(current: 'float', dpi: 'float') -> 'float':
    """Pixels per point: Tk's own value or the desktop's, whichever is larger, and never less
    than usual. (Screens that report a low resolution would get tiny text.)"""
    return max(current, dpi / POINTS_PER_INCH, USUAL_DPI / POINTS_PER_INCH)


def apply_scaling(root: 'tk.Tk'):
    """To be called before fonts and widgets are made."""
    current     = float(root.tk.call('tk', 'scaling'))
    root.tk.call('tk', 'scaling', wanted_scaling(current, xft_dpi()))


def _patch_for_tk9(root: 'tk.Tk', sv_ttk):
    """Older versions of the theme insist on Tk 8.6. Let them load with Tk 9."""
    if not root.tk.eval('info patchlevel').startswith('9.'):
        return
    original_load_theme = sv_ttk._load_theme

    def patched_load_theme(style):
        if hasattr(style.master, '_sv_ttk_loaded'):
            return
        sv_ttk_dir = os.path.dirname(sv_ttk.__file__)
        with open(os.path.join(sv_ttk_dir, 'sv.tcl'), 'r', encoding='utf-8') as tcl_file:
            tcl_content = tcl_file.read()
        if 'package require Tk 8.6-' in tcl_content:
            original_load_theme(style)
            return
        tcl_content = tcl_content.replace('package require Tk 8.6', 'package require Tk 8.6-')
        tcl_content = tcl_content.replace('[file dirname [info script]]', f'"{sv_ttk_dir}"')
        style.tk.eval(tcl_content)
        style.master._sv_ttk_loaded = True

    sv_ttk._load_theme = patched_load_theme


class Look:
    """Fonts and theme of the window. Where the theme cannot be loaded (it needs Tk 8.6, and
    CentOS 7 has 8.5) the app has the plain look of Tk's own 'clam', and 'has_dark' is False."""

    def __init__(self, root: 'tk.Tk'):
        self.root           = root
        self.shown_dark     = None
        family              = tkfont.nametofont('TkDefaultFont').actual('family')
        self.text_font      = tkfont.Font(root, family=family, size=TEXT_SIZE)
        self.name_font      = tkfont.Font(root, family=family, size=TEXT_SIZE, weight='bold')
        self.heading_font   = tkfont.Font(root, family=family, size=HEADING_SIZE, weight='bold')
        try:
            import sv_ttk
            _patch_for_tk9(root, sv_ttk)
            sv_ttk.set_theme('dark', root)
            # The theme's fonts have sizes in pixels, which do not follow the scaling
            tkfont.nametofont('SunValleyBodyFont').configure(family=family, size=TEXT_SIZE)
            self.sv_ttk     = sv_ttk
        except (ImportError, OSError, tk.TclError) as theme_err:
            debug(f"The 'Sun Valley' theme cannot be used here: {theme_err}")
            self.sv_ttk     = None
            ttk.Style(root).theme_use('clam')
            ttk.Style(root).configure('.', font=self.text_font)
            root.tk_setPalette(background=ttk.Style(root).lookup('.', 'background'))
            self._configure_styles()
        self.has_dark       = self.sv_ttk is not None

    def set_dark(self, dark: 'bool'):
        if self.sv_ttk is None or self.shown_dark == dark:
            return
        self.sv_ttk.set_theme('dark' if dark else 'light', self.root)
        self.shown_dark     = dark
        self._configure_styles()

    def _configure_styles(self):
        """The app's own styles. Each theme has a separate set."""
        style = ttk.Style(self.root)
        style.configure('Name.TLabel', font=self.name_font)
        style.configure('Heading.TLabel', font=self.heading_font)

# End of file #
