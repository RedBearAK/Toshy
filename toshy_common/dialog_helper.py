#!/usr/bin/env python3
"""
toshy_common/dialog_helper.py

One way for Toshy's Python code to show a simple dialog through an external tool
('zenity', 'qarma', 'kdialog' or 'xmessage'), so a desktop without GTK still gets one.

    result = show_dialog(KIND_WARNING, 'Toshy XKB Warning', text, width=450,
                         icon_name='toshy_app_icon_rainbow')
    if not result.dialog_started:
        ...     # fall back to a notification or a log line

What it does:

  - Picks the tool for each call, from DIALOG_TOOL_ORDER, by what is installed: the first
    executable found on PATH that is not known to be broken. A tool of the zenity family is
    probed with '--help-info' (bounded by PROBE_TIMEOUT_S) to learn whether it takes
    '--icon=' (zenity 4) or '--icon-name=' (zenity 3, qarma); the answer is kept per program
    file. A zenity-family tool (zenity-gtk, zenity, qarma) that cannot be executed (exec
    fails, status 126 or 127) is skipped until its file changes: its dialog would fail the
    same way. Only those tools are probed; a kdialog or xmessage that cannot be started is
    reported as a failed start, and the next tool is not tried. A probe that runs out of time or is
    killed by a signal says less: the tool is used without its icon for that call (as main
    did), nothing is kept, and a later call asks again. The same
    probe tells whether qarma takes '--selectable-labels' (without it qarma's text cannot be
    selected, while zenity's can).
  - The program decides its family, not its name: a 'zenity' or 'zenity-gtk' that is really
    qarma (a link, or a distro's replacement package) is treated as qarma, with qarma's
    arguments. It is known by its '--help-info' answer (which names qarma, as in its
    'QARMA ONLY!' notes) or by being the same file as the 'qarma' found on PATH. An empty or
    unreadable answer keeps the family the name gives.
  - Builds each tool's own argument list, always as a list, never through a shell. Each
    caller value sits in a single '--option=value' argument (or after its option), so a
    title or text that starts with '-' is never read as an option.
  - Markup. With markup=True the text is the Pango subset the config has always used ('<b>',
    '<i>', '<tt>', real newlines), and any value from outside (a window title, an app class,
    a device name) must go through escape_markup() first. The text is turned into what each
    tool reads: Pango for zenity, HTML with '<br>' for qarma and kdialog, plain text for
    xmessage. For kdialog, spaces that its message box would collapse (at the start of a
    line, after a tag, after another space) become '&nbsp;', and the window gets a size
    estimated from the text ('--geometry'), since without it kdialog puts the text in a
    small scroll area and cuts long lines. With markup=False the text is shown as written:
    escaped for zenity, sent with '--no-markup' to qarma, escaped and wrapped in '<qt>' for
    kdialog (whose message box otherwise guesses rich text from the first tag).
  - Backslashes. zenity and kdialog read '\\n' and other backslash sequences in their text;
    the helper doubles each backslash for them, so a title such as 'C:\\users' shows as is.
  - Bounds. Titles, texts and values are cut to fixed lengths; lone surrogates, NUL and other
    control characters are replaced; an argument the system cannot encode is made ASCII.
  - Detached (the default): the dialog is started in the calling thread (one fork and exec,
    so it exists even if the caller exits next), and a daemon thread reaps it and logs how it
    ended. The call does no probe and never waits: a tool not probed yet is used without its
    icon this time while a daemon thread probes it for the next call. Blocking
    (detached=False) waits at most wait_timeout_s, then kills the tool.
  - Starts each tool (dialog and probe) under its own name: the program file found on PATH
    is executed, and the program sees 'qarma', not '/usr/bin/qarma', as its argv[0].
  - It never raises: every outcome is a DialogResult whose status says what happened
    ('no_tool' when nothing usable is installed, so the caller can fall back as before).

The module needs only the standard library and 'toshy_common.logger', so the installer can
import it before the Toshy venv exists.
"""

__version__ = '20261222'

import os
import html
import shutil
import threading
import subprocess
import unicodedata

from toshy_common.logger import debug, error
from toshy_common.dialog_helper_rgx import markup_tag_rgx


KIND_INFO                   = 'info'
KIND_WARNING                = 'warning'
DIALOG_KINDS                = (KIND_INFO, KIND_WARNING)

# What a tool in DIALOG_TOOL_ORDER is used for.
ANY_TEXT                    = 'any_text'            # plain and markup text
PLAIN_TEXT_ONLY             = 'plain_text_only'     # skipped for markup=True

# The order tools are tried in: the first one installed and usable shows the dialog.
#
# The zenity family comes first: it shows the context-info dialog (markup, no wrapping,
# selectable text, the Toshy icon). 'zenity-gtk' (the real zenity where 'zenity' may be another
# program) is first, then 'zenity', then 'qarma', the Qt clone. Zenity comes before qarma on
# purpose, unlike the config's old order (zenity-gtk, qarma, zenity): on a KDE desktop with
# both, zenity 4.2 shows the context dialog as written, while qarma 1.1.1 wraps it despite
# '--no-wrap', collapses runs of spaces and ignores '--title'.
#
# 'kdialog' comes after them on the owner's own word, from the comments in the config where
# it was taken out of the context dialog:
#   "DISABLING KDIALOG BECAUSE IT KIND OF SUCKS QUITE A BIT COMPARED TO ZENITY/QARMA"
#   "DONE: Figured out that Kdialog does not support custom icons at all!"
# and it was demoted to the second choice in the KWin kickstart script. On a desktop without
# the zenity family it shows every dialog, the markup context dialog included: the helper
# keeps the spaces its message box would collapse ('&nbsp;') and sizes its window to the
# text ('--geometry'), so the text shows aligned, without the small scroll area that cut long
# lines. Its icon shows in the title bar only.
#
# 'xmessage' (X11 or Xwayland only, plain text, no icon) is the last resort.
DIALOG_TOOL_ORDER           = (
    ('zenity-gtk',  ANY_TEXT),
    ('zenity',      ANY_TEXT),
    ('qarma',       ANY_TEXT),
    ('kdialog',     ANY_TEXT),
    ('xmessage',    ANY_TEXT),
)

# How each tool's arguments are built.
TOOL_FAMILIES               = {
    'zenity-gtk':   'zenity',
    'zenity':       'zenity',
    'qarma':        'qarma',
    'kdialog':      'kdialog',
    'xmessage':     'xmessage',
}

# Exit statuses that only mean the user closed the dialog (or its own timeout ran out).
DISMISS_STATUSES            = {
    'zenity':       (0, 1, 5),
    'qarma':        (0, 1, 5),
    'kdialog':      (0, 1, 2),
    'xmessage':     (0,),
}

# Exit statuses of a program that could not be run at all (from the shell convention, and
# what the dynamic loader gives for a missing library).
CANNOT_RUN_STATUSES         = (126, 127)

PROBE_TIMEOUT_S             = 3         # one '--help-info' probe
PROBE_OUTPUT_LIMIT          = 65536     # characters of probe output looked at
MAX_WAIT_TIMEOUT_S          = 600       # longest wait a blocking call may ask for
MAX_DISPLAY_TIMEOUT_S       = 3600      # longest '--timeout' passed to a tool
MAX_SIZE_HINT               = 10000     # largest width or height hint passed on
MAX_TITLE_CHARS             = 200
MAX_TEXT_CHARS              = 20000     # after escaping at most ~120 KB: under 128 KiB/arg
                                        # (kdialog's '&nbsp;' is 6 characters for a space)
MAX_VALUE_CHARS             = 300       # one outside value in escape_markup()
ELLIPSIS                    = '...'
REPLACEMENT_CHAR            = '?'       # encodable in every locale

STATUS_LAUNCHED             = 'launched'        # detached: started, outcome logged later
STATUS_CLOSED               = 'closed'          # blocking: closed by the user
STATUS_EXITED_NONZERO       = 'exited_nonzero'  # blocking: ended with an error status
STATUS_KILLED               = 'killed'          # blocking: ended by a signal
STATUS_TIMED_OUT            = 'timed_out'       # blocking: still open at the limit, killed
STATUS_NO_TOOL              = 'no_tool'         # no usable dialog tool installed
STATUS_FAILED               = 'failed'          # could not be started, or bad arguments
STARTED_STATUSES            = (STATUS_LAUNCHED, STATUS_CLOSED, STATUS_EXITED_NONZERO,
                                STATUS_KILLED, STATUS_TIMED_OUT)

# kdialog markup dialogs: the window size passed as '--geometry WxH', estimated from the text.
# Without '--geometry' kdialog shows the text in a small fixed scroll area and cuts long
# lines. The figures come from one measured case (kdialog 26.12, Fedora 45 KDE, Wayland,
# default font): the context text, 29 lines counting the closing tag's line, longest line
# 52 characters, fit in 640x600 and still scrolled at 600x560; these figures give 672x660
# for it. They are generous per character and per line (monospace at the default size is
# about 8 px by 17 px), so a somewhat larger font fits too. The caps bound the estimate for a
# very long text; they do not promise a window that fits a small screen (760 px plus a title
# bar is more than 1280x800 less panels leaves). At the cap the window manager may clamp the
# window to the screen, and kdialog then scrolls its text.
KDIALOG_PX_PER_CHAR         = 11        # per character of the longest line (wide: 2)
KDIALOG_WIDTH_EXTRA_PX      = 100       # icon column, margins, frame
KDIALOG_PX_PER_LINE         = 20
KDIALOG_HEIGHT_EXTRA_PX     = 80        # button row, margins
KDIALOG_MIN_WIDTH_PX        = 400
KDIALOG_MIN_HEIGHT_PX       = 200
KDIALOG_MAX_WIDTH_PX        = 1200
KDIALOG_MAX_HEIGHT_PX       = 760
NBSP_ENTITY                 = '&nbsp;'

ICON_OPTION_ICON            = '--icon='
ICON_OPTION_ICON_NAME       = '--icon-name='
SELECTABLE_OPTION           = '--selectable-labels'    # qarma: text can be selected
# Found (any case) in qarma's '--help-info' answer ('QARMA ONLY!' beside its own options), and
# not in zenity's (3.x and 4.x): a 'zenity' that answers with it is qarma.
QARMA_HELP_MARKER           = 'qarma'

# The probe results, by program file: (path, device, inode, size, mtime) -> ProbeAnswer.
# Shared by every thread; read and written under the lock.
_probe_cache                = {}
_probe_cache_lock           = threading.Lock()
_probes_running             = set()


class ProbeAnswer:
    """What the '--help-info' probe of a zenity-family program showed: whether it can be
    used, the icon option it takes ('--icon=', '--icon-name=' or None), whether it lists
    '--selectable-labels' (qarma), and whether it named itself qarma (QARMA_HELP_MARKER)."""

    def __init__(self, usable, icon_option=None, takes_selectable=False, names_qarma=False):
        self.usable             = usable
        self.icon_option        = icon_option
        self.takes_selectable   = takes_selectable
        self.names_qarma        = names_qarma


NOT_PROBED_ANSWER           = ProbeAnswer(True)     # while no answer is kept: no icon
UNUSABLE_ANSWER             = ProbeAnswer(False)


class DialogTool:
    """One installed dialog tool: its name in DIALOG_TOOL_ORDER, its path, its family and,
    for the zenity family, what its probe showed."""

    def __init__(self, name, path, family, icon_option=None, takes_selectable=False):
        self.name               = name
        self.path               = path
        self.family             = family
        self.icon_option        = icon_option
        self.takes_selectable   = takes_selectable

    def __repr__(self):
        return (f"DialogTool(name='{self.name}', path='{self.path}', "
                f"family='{self.family}', icon_option='{self.icon_option}')")


class DialogResult:
    """What became of one show_dialog() call. 'status' is one of the STATUS_ values;
    'dialog_started' is False only for STATUS_NO_TOOL and STATUS_FAILED, the cases where a
    caller falls back to its notification or log line."""

    def __init__(self, status, tool=None, argv=None, returncode=None, detail=''):
        self.status         = status
        self.tool           = tool
        self.argv           = list(argv) if argv else []
        self.returncode     = returncode
        self.detail         = detail

    @property
    def dialog_started(self):
        return self.status in STARTED_STATUSES

    def __repr__(self):
        tool_name = self.tool.name if self.tool else None
        return (f"DialogResult(status='{self.status}', tool='{tool_name}', "
                f"returncode={self.returncode}, detail='{self.detail}')")


###################################################################################################
##  Text

def _as_text(value):
    """Any value as a str, never raising (None becomes 'None', as in an f-string)."""
    if isinstance(value, str):
        return value
    try:
        return str(value)
    except Exception:
        return REPLACEMENT_CHAR


def _cut(text, limit):
    if len(text) <= limit:
        return text
    return text[:max(0, limit - len(ELLIPSIS))] + ELLIPSIS


def _visible_control(char):
    """A control character as a visible escape ('\\n', '\\x1b'), for a single value."""
    named = {'\n': '\\n', '\r': '\\r', '\t': '\\t'}
    if char in named:
        return named[char]
    return f'\\x{ord(char):02x}'


def _is_control(char):
    code = ord(char)
    return code < 0x20 or 0x7f <= code < 0xa0


def _is_surrogate(char):
    return 0xd800 <= ord(char) <= 0xdfff


def escape_markup(value, limit=MAX_VALUE_CHARS):
    """One value from outside Toshy (a window title, an app class, a device name), made safe
    to put into markup text for show_dialog(markup=True): cut to 'limit' characters, lone
    surrogates replaced, control characters (newline, escape, NUL) written as visible
    escapes, and '&', '<' and '>' escaped. Never raises."""
    text = _cut(_as_text(value), limit)
    out_chars = []
    for char in text:
        if _is_surrogate(char):
            out_chars.append(REPLACEMENT_CHAR)
        elif _is_control(char):
            out_chars.append(_visible_control(char))
        else:
            out_chars.append(char)
    text = ''.join(out_chars)
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _clean_text(text, keep_newlines):
    """Caller text with lone surrogates and control characters replaced (newlines and tabs
    kept where keep_newlines), so no argument carries NUL or bytes the tool can't decode."""
    out_chars = []
    for char in text:
        if _is_surrogate(char):
            out_chars.append(REPLACEMENT_CHAR)
        elif char in '\n\t' and keep_newlines:
            out_chars.append(char)
        elif char == '\r' and keep_newlines:
            continue
        elif _is_control(char):
            out_chars.append(' ' if char in '\n\t\r' else REPLACEMENT_CHAR)
        else:
            out_chars.append(char)
    return ''.join(out_chars)


def _escape_plain(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def markup_to_plain(text):
    """Markup text (tags, escaped values) as plain text: tags removed, entities read."""
    return html.unescape(markup_tag_rgx.sub('', text))


def _spaces_kept_in_segment(segment, keep_next):
    """One stretch of text between tags with each space that follows a line start, a tag
    or another space (or a tab) written as '&nbsp;'. keep_next says whether a space at the
    start of the segment is such a space. Returns (text, keep_next for what follows)."""
    out_chars = []
    for char in segment:
        if char == ' ' and keep_next:
            out_chars.append(NBSP_ENTITY)
        else:
            out_chars.append(char)
        keep_next = char in ' \t\n'
    return ''.join(out_chars), keep_next


def keep_spaces_for_kdialog(markup_text):
    """Markup text (escaped, cleaned) with the spaces kdialog's message box would collapse
    written as '&nbsp;': a space at the start of a line, directly after a tag, or after
    another space. A single space between words stays a space. Only text between tags is
    changed, never a tag itself, and '&nbsp;' holds no '<', '>' or backslash, so no value
    can break out of its place through it."""
    parts = []
    keep_next = True                # a line starts here
    position = 0
    for tag_match in markup_tag_rgx.finditer(markup_text):
        segment, keep_next = _spaces_kept_in_segment(
            markup_text[position:tag_match.start()], keep_next)
        parts.append(segment)
        parts.append(tag_match.group(0))
        keep_next = True            # a space right after a tag
        position = tag_match.end()
    segment, _keep_next = _spaces_kept_in_segment(markup_text[position:], keep_next)
    parts.append(segment)
    return ''.join(parts)


def _display_columns(line):
    """Columns a line takes in a monospace font: wide and fullwidth characters count 2."""
    return sum(2 if unicodedata.east_asian_width(char) in ('W', 'F') else 1 for char in line)


def kdialog_window_size(markup_text):
    """(width, height) in pixels for a kdialog markup dialog showing this text: from its
    number of lines and its longest line once tags are removed, with the KDIALOG_ figures,
    kept between the floor and the cap. Looks at MAX_TEXT_CHARS characters at most."""
    lines = markup_to_plain(_as_text(markup_text)[:MAX_TEXT_CHARS]).split('\n')
    longest = max(_display_columns(line) for line in lines)
    width = KDIALOG_WIDTH_EXTRA_PX + KDIALOG_PX_PER_CHAR * longest
    height = KDIALOG_HEIGHT_EXTRA_PX + KDIALOG_PX_PER_LINE * len(lines)
    width = max(KDIALOG_MIN_WIDTH_PX, min(KDIALOG_MAX_WIDTH_PX, width))
    height = max(KDIALOG_MIN_HEIGHT_PX, min(KDIALOG_MAX_HEIGHT_PX, height))
    return width, height


def _encodable(argument):
    """The argument if the system can encode it for a command line, else an ASCII copy."""
    try:
        os.fsencode(argument)
        return argument
    except Exception:
        return argument.encode('ascii', 'replace').decode('ascii')


###################################################################################################
##  Tools

def _file_key(path):
    try:
        file_stat = os.stat(path)
    except OSError:
        return None
    return (path, file_stat.st_dev, file_stat.st_ino, file_stat.st_size, file_stat.st_mtime_ns)


def _named_command(argv):
    """(executable, args) for starting argv: the program file argv[0] (the file that was found
    and probed) is executed as given, made absolute so a 'cwd' cannot turn it into another
    file, while the program sees only its own name as argv[0]. Qt tools (qarma) take their
    application name from argv[0]: started by a full path, qarma first shows a box of its
    own about a settings file next to it ('/usr/bin/qarmarc' not writable) and titles the
    dialog with the path."""
    executable = os.path.abspath(argv[0])
    program_name = os.path.basename(executable) or executable
    return executable, [program_name] + list(argv[1:])


def _run_probe(path):
    """Run '<path> --help-info', bounded. Returns (ProbeAnswer, keep): keep is False when the
    answer says nothing about the program file (the probe ran out of time, e.g. under load
    at login), so the next call asks again instead of reading a stale verdict."""
    try:
        executable, args = _named_command([path, '--help-info'])
        completed = subprocess.run( args, executable=executable,
                                    stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL,
                                    timeout=PROBE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        # Slow, not broken: use it without its icon now (as the config did while it
        # waited), keep nothing, and ask again on a later call.
        error(f"Dialog tool '{path}' did not answer '--help-info' within "
                f"{PROBE_TIMEOUT_S} s; using it without its icon for now.")
        return ProbeAnswer(True), False
    except Exception as probe_err:
        # Cannot be started (missing, not executable, not a program): kept for this file.
        error(f"Dialog tool '{path}' could not be run: {probe_err}")
        return UNUSABLE_ANSWER, True
    returncode = completed.returncode
    if returncode < 0:
        # Killed by a signal: maybe a crash, maybe an outside kill (memory, logout). Used
        # without its icon, as main did, and nothing is kept.
        error(f"Dialog tool '{path}' was ended by signal {-returncode} on '--help-info'; "
                f"using it without its icon for now.")
        return ProbeAnswer(True), False
    if returncode in CANNOT_RUN_STATUSES:
        # Cannot be executed (missing loader or library, bad interpreter): its dialog
        # fails the same way. Kept for this file; a changed file is probed again.
        error(f"Dialog tool '{path}' cannot run (status {returncode} on '--help-info'); "
                f"not using it.")
        return UNUSABLE_ANSWER, True
    if returncode != 0:
        # The config has always used the tool then, without an icon.
        debug(f"Dialog tool '{path}' gave status {returncode} for '--help-info'; "
                f"using it without an icon.")
        return ProbeAnswer(True), True
    help_text = (completed.stdout or b'')[:PROBE_OUTPUT_LIMIT].decode('utf-8', 'replace')
    icon_option = None
    if ICON_OPTION_ICON in help_text:
        icon_option = ICON_OPTION_ICON
    elif ICON_OPTION_ICON_NAME in help_text:
        icon_option = ICON_OPTION_ICON_NAME
    names_qarma = QARMA_HELP_MARKER in help_text.lower()
    return ProbeAnswer(True, icon_option, SELECTABLE_OPTION in help_text, names_qarma), True


def probe_tool(path):
    """Probe a zenity-family program (once per program file when the answer is kept; later
    calls read the cache). Blocks for at most PROBE_TIMEOUT_S. Returns a ProbeAnswer."""
    file_key = _file_key(path)
    if file_key is None:
        return UNUSABLE_ANSWER
    with _probe_cache_lock:
        if file_key in _probe_cache:
            return _probe_cache[file_key]
    probe_answer, keep = _run_probe(path)
    if keep:
        with _probe_cache_lock:
            _probe_cache[file_key] = probe_answer
    return probe_answer


def _cached_probe(path):
    """The cached probe answer for this program file, or None when not probed yet."""
    file_key = _file_key(path)
    if file_key is None:
        return UNUSABLE_ANSWER
    with _probe_cache_lock:
        return _probe_cache.get(file_key)


def _probe_in_background(path):
    """Start one daemon thread to probe 'path' unless one is already running for it."""
    with _probe_cache_lock:
        if path in _probes_running:
            return
        _probes_running.add(path)

    def _probe_and_forget():
        try:
            probe_tool(path)
        except Exception as probe_err:
            error(f"Dialog tool probe of '{path}' failed: {probe_err}")
        finally:
            with _probe_cache_lock:
                _probes_running.discard(path)

    try:
        threading.Thread(target=_probe_and_forget, daemon=True).start()
    except Exception as thread_err:
        error(f"Dialog tool probe of '{path}' could not start: {thread_err}")
        with _probe_cache_lock:
            _probes_running.discard(path)


def _same_file_as_qarma(tool_path):
    """True when tool_path is the same program file as the 'qarma' found on PATH (a link
    'zenity -> qarma', or a hard link). False when there is no qarma or anything fails."""
    try:
        qarma_path = shutil.which('qarma')
        if not qarma_path or not tool_path:
            return False
        if os.path.realpath(tool_path) == os.path.realpath(qarma_path):
            return True
        return os.path.samefile(tool_path, qarma_path)
    except Exception:
        return False


def _tool_family(tool_name, tool_path, answer):
    """The family of the program found under tool_name: the name's family, except that a
    zenity-named program that is really qarma (its probe answer names qarma, or it is the
    same file as the installed qarma) is family 'qarma'. answer may be None (not probed)."""
    family = TOOL_FAMILIES.get(tool_name)
    if family != 'zenity':
        return family
    if answer is not None and answer.usable and answer.names_qarma:
        return 'qarma'
    if _same_file_as_qarma(tool_path):
        return 'qarma'
    return family


def tool_is_qarma(tool_path):
    """True when the zenity-family program at tool_path is qarma, by the same signals the
    dialogs use (its name, the probe answer kept for it, the same file as the installed
    qarma). Does not probe: call prepare_dialog_tools() first. False for None or on any
    failure. For the config's older name 'zenity_is_qarma'."""
    try:
        if not tool_path:
            return False
        tool_name = os.path.basename(tool_path)
        if tool_name not in TOOL_FAMILIES:
            tool_name = 'zenity'
        return _tool_family(tool_name, tool_path, _cached_probe(tool_path)) == 'qarma'
    except Exception as check_err:
        error(f"Dialog tool '{tool_path}' could not be checked: {check_err}")
        return False


def find_dialog_tool(markup=False, tool_order=None, may_probe=True):
    """The first usable tool in tool_order (default DIALOG_TOOL_ORDER), or None.
    may_probe=False never waits: a zenity-family tool not probed yet is taken without an
    icon option, and a daemon thread probes it for the next call."""
    order = DIALOG_TOOL_ORDER if tool_order is None else tool_order
    for tool_name, text_rule in order:
        if markup and text_rule == PLAIN_TEXT_ONLY:
            continue
        family = TOOL_FAMILIES.get(tool_name)
        if family is None:
            continue
        tool_path = shutil.which(tool_name)
        if not tool_path or not os.path.isfile(tool_path):
            continue
        answer = NOT_PROBED_ANSWER
        if family in ('zenity', 'qarma'):
            if may_probe:
                answer = probe_tool(tool_path)
            else:
                answer = _cached_probe(tool_path)
                if answer is None:
                    _probe_in_background(tool_path)
                    answer = NOT_PROBED_ANSWER
            if not answer.usable:
                continue
            family = _tool_family(tool_name, tool_path, answer)
        return DialogTool(tool_name, tool_path, family, answer.icon_option,
                            answer.takes_selectable)
    return None


def prepare_dialog_tools(tool_order=None):
    """Probe every installed zenity-family tool now (each bounded by PROBE_TIMEOUT_S), so
    later detached calls find the answers cached. For config load time, where the config
    probed zenity before. Returns the tool a markup dialog would use, or None."""
    try:
        order = DIALOG_TOOL_ORDER if tool_order is None else tool_order
        for tool_name, _text_rule in order:
            if TOOL_FAMILIES.get(tool_name) in ('zenity', 'qarma'):
                tool_path = shutil.which(tool_name)
                if tool_path and os.path.isfile(tool_path):
                    probe_tool(tool_path)
        # Read what the probes above kept; a tool whose probe ran out of time is probed
        # again in the background, not a second time here.
        return find_dialog_tool(markup=True, tool_order=order, may_probe=False)
    except Exception as prepare_err:
        error(f"Dialog tools could not be checked: {prepare_err}")
        return None


def legacy_zenity_names(icon_name):
    """The config's older names (zenity_cmd, zenity_is_qarma, zenity_icon_option), for user
    code that may still read them: the first of 'zenity-gtk', 'zenity', 'qarma' on PATH,
    whether that program is qarma (tool_is_qarma(), so a 'zenity' that is qarma says True),
    and its icon argument. Call after prepare_dialog_tools(); no probe here. Never raises."""
    zenity_cmd = None
    try:
        for tool_name in ('zenity-gtk', 'zenity', 'qarma'):
            zenity_cmd = shutil.which(tool_name)
            if zenity_cmd:
                break
        is_qarma = tool_is_qarma(zenity_cmd)
        if is_qarma and os.path.basename(zenity_cmd) != 'qarma':
            debug(f"Dialog tool '{zenity_cmd}' is qarma under the name "
                    f"'{os.path.basename(zenity_cmd)}'; using qarma's arguments.")
        return zenity_cmd, is_qarma, zenity_icon_option(zenity_cmd, icon_name)
    except Exception as names_err:
        error(f"Dialog tool names could not be set: {names_err}")
        return zenity_cmd, False, None


def zenity_icon_option(tool_path, icon_name):
    """The '--icon=NAME' or '--icon-name=NAME' argument a zenity-family program at tool_path
    takes, from the answer prepare_dialog_tools() kept (no probe here), or None. For older
    config code that reads it."""
    try:
        if not tool_path:
            return None
        answer = _cached_probe(tool_path)
        if answer is not None and answer.usable and answer.icon_option:
            return answer.icon_option + icon_name
    except Exception as probe_err:
        error(f"Dialog tool '{tool_path}' could not be checked: {probe_err}")
    return None


###################################################################################################
##  Arguments

def _positive_int(value, limit, name):
    """value as an int in 1..limit, or None (bools and other types give None). A value over
    the limit is capped, and the cap is logged."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 1:
        return None
    if value > limit:
        debug(f"Dialog {name} {value} capped at {limit}.")
        return limit
    return value


def _icon_name_ok(icon_name):
    if not isinstance(icon_name, str) or not icon_name or len(icon_name) > 128:
        return False
    if icon_name[0] in '-+':
        return False
    return all(ord(char) < 128 and (char.isalnum() or char in '._-') for char in icon_name)


def build_dialog_args(tool, kind, title, text, markup=False, width=None, height=None,
                        icon_name=None, no_wrap=False, display_timeout_s=None):
    """The argument list (tool path first) that shows this dialog with this tool. Raises
    ValueError for a kind it does not know; show_dialog() turns that into STATUS_FAILED."""
    if kind not in DIALOG_KINDS:
        raise ValueError(f"unknown dialog kind '{kind}'")

    title = _cut(_clean_text(_as_text(title), keep_newlines=False), MAX_TITLE_CHARS)
    text = _clean_text(_as_text(text), keep_newlines=True)
    if markup and len(text) > MAX_TEXT_CHARS:
        # A cut could split a tag: show it as plain text instead.
        text = markup_to_plain(text)
        markup = False
    text = _cut(text, MAX_TEXT_CHARS)

    width = _positive_int(width, MAX_SIZE_HINT, 'width')
    height = _positive_int(height, MAX_SIZE_HINT, 'height')
    display_timeout_s = _positive_int(display_timeout_s, MAX_DISPLAY_TIMEOUT_S,
                                        'display timeout (s)')
    if icon_name is not None and not _icon_name_ok(icon_name):
        debug(f"Dialog icon name not used: '{escape_markup(icon_name)}'")
        icon_name = None

    family = tool.family
    argv = [tool.path]

    if family in ('zenity', 'qarma'):
        argv.append('--info' if kind == KIND_INFO else '--warning')
        if no_wrap:
            argv.append('--no-wrap')
        if icon_name and tool.icon_option:
            argv.append(tool.icon_option + icon_name)
        argv.append('--title=' + title)
        if family == 'qarma' and tool.takes_selectable:
            argv.append(SELECTABLE_OPTION)      # zenity's text is selectable as it is
        if family == 'zenity':
            # zenity reads backslash sequences in the text ('\n', octal); Pango reads markup.
            shown_text = text if markup else _escape_plain(text)
            shown_text = shown_text.replace('\\', '\\\\')
        elif markup:
            # qarma shows HTML: a line break is '<br>'.
            shown_text = text.replace('\n', '<br>')
        else:
            argv.append('--no-markup')      # qarma reads it only before '--text'
            shown_text = text
        argv.append('--text=' + shown_text)
        if width:
            argv.append(f'--width={width}')
        if height:
            argv.append(f'--height={height}')
        if display_timeout_s:
            argv.append(f'--timeout={display_timeout_s}')

    elif family == 'kdialog':
        geometry = None
        if markup:
            # Keep the spaces the message box would collapse, and size the window to the
            # text, which otherwise sits in a small scroll area with long lines cut.
            shown_text = keep_spaces_for_kdialog(text)
            geometry = '{}x{}'.format(*kdialog_window_size(text))
        else:
            shown_text = _escape_plain(text)
        # Force rich text (a message box otherwise guesses from the first tag), '<br>' for
        # line breaks, and double backslashes (kdialog reads '\n' and '\\').
        shown_text = '<qt>' + shown_text.replace('\n', '<br>') + '</qt>'
        shown_text = shown_text.replace('\\', '\\\\')
        argv.append('--title=' + title)
        if icon_name:
            argv.append('--icon=' + icon_name)
        if geometry:
            argv += ['--geometry', geometry]    # as tested: two arguments, digits only
        argv.append(('--msgbox=' if kind == KIND_INFO else '--sorry=') + shown_text)
        if display_timeout_s:
            debug("Dialog tool 'kdialog' has no timeout; the dialog stays until closed.")

    elif family == 'xmessage':
        shown_text = markup_to_plain(text) if markup else text
        if not shown_text:
            shown_text = ' '
        if shown_text[0] in '-+':
            # The X toolkit reads an argument starting with '-' or '+' as an option.
            shown_text = ' ' + shown_text
        argv += ['-title', title or ' ']
        if display_timeout_s:
            argv += ['-timeout', str(display_timeout_s)]
        argv.append(shown_text)

    else:
        raise ValueError(f"unknown dialog tool family '{family}'")

    return [_encodable(argument) for argument in argv]


###################################################################################################
##  Showing

def _exit_report(tool, returncode):
    """Log how a dialog tool ended (from the reaper thread of a detached dialog, or after a
    blocking one)."""
    if returncode is None:
        error(f"Dialog tool '{tool.name}' ended in a way that could not be read.")
    elif returncode < 0:
        error(f"Dialog tool '{tool.name}' was ended by signal {-returncode}.")
    elif returncode in DISMISS_STATUSES.get(tool.family, (0,)):
        debug(f"Dialog tool '{tool.name}' closed (status {returncode}).")
    else:
        error(f"Dialog tool '{tool.name}' exited with status {returncode}.")


def _start_detached(tool, argv, cwd):
    """Start argv now, in the calling thread: one fork and exec, no wait, so the dialog
    exists even when the caller exits right after (the installer). A daemon thread then
    reaps it and logs how it ended; nothing there can raise into the caller. The child is
    started as main's Popen and launch_detached started theirs: same session and process
    group as the caller, stdin, stdout and stderr on DEVNULL. Returns (started, reason)."""
    try:
        executable, args = _named_command(argv)
        child = subprocess.Popen(args, executable=executable, cwd=cwd,
                                    stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
    except Exception as start_err:
        return False, str(start_err)

    def _reap_and_report():
        returncode = None
        try:
            returncode = child.wait()
        except Exception:
            returncode = None
        try:
            _exit_report(tool, returncode)
        except Exception:
            pass

    try:
        threading.Thread(target=_reap_and_report, daemon=True).start()
    except Exception as thread_err:
        # The dialog runs; it stays unreaped until the caller exits, as main's Popen did.
        error(f"Dialog tool '{tool.name}' started, but its exit cannot be watched: "
                f"{thread_err}")
    return True, ''


def show_dialog(kind, title, text, markup=False, width=None, height=None, icon_name=None,
                no_wrap=False, display_timeout_s=None, detached=True, wait_timeout_s=None,
                cwd=None, tool_order=None):
    """Show a dialog with the first usable tool in tool_order (default DIALOG_TOOL_ORDER).

    kind:               KIND_INFO or KIND_WARNING.
    markup:             text is Pango-subset markup with outside values escaped by
                        escape_markup(); otherwise it is shown as written.
    width, height:      size hints for the zenity family (whole pixels). A kdialog
                        markup dialog gets a size estimated from its text instead.
    icon_name:          an icon theme name, used where the tool takes one.
    no_wrap:            no line wrapping (zenity family).
    display_timeout_s:  the tool closes the dialog itself after this many seconds, where it
                        can (zenity family, xmessage).
    detached:           True (default): start it in this thread (a fork and exec) and return
                        at once, never waiting and never probing. False: wait for it, at
                        most wait_timeout_s (required).
    cwd:                working folder for the tool (zenity finds a named icon there).

    Never raises. Returns a DialogResult."""
    tool = None
    argv = []
    try:
        if detached is False:
            wait_limit = _positive_int(wait_timeout_s, MAX_WAIT_TIMEOUT_S, 'wait timeout (s)')
            if wait_limit is None:
                error(f"Dialog '{escape_markup(title)}' not shown: a blocking dialog needs "
                        f"a wait timeout.")
                return DialogResult(STATUS_FAILED, detail='blocking call without a timeout')

        tool = find_dialog_tool(markup=markup, tool_order=tool_order,
                                may_probe=(detached is False))
        if tool is None:
            debug(f"No dialog tool for '{escape_markup(title)}'.")
            return DialogResult(STATUS_NO_TOOL, detail='no dialog tool installed')

        argv = build_dialog_args(tool, kind, title, text, markup=markup, width=width,
                                    height=height, icon_name=icon_name, no_wrap=no_wrap,
                                    display_timeout_s=display_timeout_s)

        if cwd is not None and not os.path.isdir(cwd):
            debug(f"Dialog folder not found, using none: '{escape_markup(cwd)}'")
            cwd = None

        if detached is not False:
            started, reason = _start_detached(tool, argv, cwd)
            if not started:
                error(f"Dialog tool '{tool.name}' could not be started: {reason}")
                return DialogResult(STATUS_FAILED, tool, argv, detail=reason)
            return DialogResult(STATUS_LAUNCHED, tool, argv)

        try:
            executable, args = _named_command(argv)
            completed = subprocess.run( args, executable=executable, cwd=cwd,
                                        stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL,
                                        timeout=wait_limit)
        except subprocess.TimeoutExpired:
            # subprocess.run() has killed and reaped the tool.
            error(f"Dialog tool '{tool.name}' still open after {wait_limit} s; closed it.")
            return DialogResult(STATUS_TIMED_OUT, tool, argv,
                                detail=f'still open after {wait_limit} s')
        returncode = completed.returncode
        _exit_report(tool, returncode)
        if returncode < 0:
            return DialogResult(STATUS_KILLED, tool, argv, returncode,
                                detail=f'signal {-returncode}')
        if returncode in DISMISS_STATUSES.get(tool.family, (0,)):
            return DialogResult(STATUS_CLOSED, tool, argv, returncode)
        return DialogResult(STATUS_EXITED_NONZERO, tool, argv, returncode,
                            detail=f'status {returncode}')

    except Exception as show_err:
        tool_name = tool.name if tool else None
        error(f"Dialog could not be shown (tool '{tool_name}'): {show_err}")
        return DialogResult(STATUS_FAILED, tool, argv, detail=str(show_err))


# End of file #
