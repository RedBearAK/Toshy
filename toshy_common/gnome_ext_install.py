__version__ = '20261219'

# Asks GNOME Shell to install the shell extensions Toshy uses, through the shell's own D-Bus
# interface 'org.gnome.Shell.Extensions' on the session bus: the method 'InstallRemoteExtension'
# that the browser connector and Extension Manager use. The shell fetches the release for its own
# version from extensions.gnome.org, shows its "Install Extension" dialog, and on Install unpacks,
# loads and enables the extension at once, on Wayland as on X11, with no logout.
#
# The installer runs this before any venv exists, on the system Python, so it keeps to the standard
# library and to Python 3.6 syntax. D-Bus is reached with the 'gdbus' command from GLib: GNOME Shell
# is built on GLib, the installer already counts on 'gdbus' as the D-Bus tool present on every
# distro family (see the checklist above 'pkg_groups_map' in 'setup_toshy.py'), while dbus-python
# exists only inside the venv made later, and 'busctl' only on systemd distros.
#
# What the shell answers is the only source of truth: nothing is called installed or enabled until
# 'GetExtensionInfo' reports the extension in the state ACTIVE after the call. Every call has a
# deadline; the one that waits for the user's click prints what it waits for and how the wait ends,
# and repeats a status line while it goes on.
#
# Facts this relies on (GNOME Shell sources, tags 3.28.0 to 49.0):
# - 'InstallRemoteExtension(s uuid) -> s' exists in every version from 3.28; it answers 'successful'
#   or 'cancelled', or a D-Bus error (download, unpack or enable failure, installs not allowed).
# - 'EnableExtension(s uuid) -> b' exists from 3.34 on; older shells answer UnknownMethod.
# - 'ListExtensions() -> a{sa{sv}}' and 'GetExtensionInfo(s uuid) -> a{sv}' (empty for an unknown
#   UUID); the info's 'state' is a double: 1 ENABLED/ACTIVE, 2 DISABLED/INACTIVE, 3 ERROR,
#   4 OUT_OF_DATE, 5 DOWNLOADING, 6 INITIALIZED, 7 and 8 the transitions, 99 UNINSTALLED. Newer
#   shells add 'enabled' (b), whether the user has it switched on whatever its state.
# - The shell does not check that a release suits its version before the dialog, and
#   extensions.gnome.org answers with its nearest release even for a version none supports; such a
#   release ends up unpacked in the state OUT_OF_DATE, and the call answers with an enable error.

import os
import shutil
import subprocess
import time

from subprocess import DEVNULL, PIPE


SHELL_BUS_NAME              = 'org.gnome.Shell'
SHELL_OBJECT_PATH           = '/org/gnome/Shell'
EXTENSIONS_IFACE            = 'org.gnome.Shell.Extensions'

# The window context extensions the keymapper can use on GNOME Wayland (any one is enough; all
# that suit the running GNOME are installed), in the order of the README.
WINDOW_CONTEXT_EXTENSIONS   = (
    ('xremap@k0kubun.com',                  'Xremap'),
    ('window-calls-extended@hseliger.eu',   'Window Calls Extended'),
    ('focused-window-dbus@flexagoon.com',   'Focused Window D-Bus'),
)

# The tray icon extension installed when no known one is present.
TRAY_EXTENSION              = ('appindicatorsupport@rgcjonas.gmail.com',
                                'AppIndicator and KStatusNotifierItem Support')

# Tray icon extensions that show the Toshy icon; a distro's own copy comes before the others.
KNOWN_TRAY_EXTENSIONS       = (
    'appindicatorsupport@rgcjonas.gmail.com',
    'ubuntu-appindicators@ubuntu.com',
    'zorin-appindicator@zorinos.com',
    'TopIcons@phocean.net',
    'top-icons-redux@pop-planet.info',
    'trayIconsReloaded@selfmade.pl',
)

STATE_ACTIVE                = 1
STATE_INACTIVE              = 2
STATE_OUT_OF_DATE           = 4
STATE_INITIALIZED           = 6
STATE_WORDS                 = {
    1: 'active', 2: 'disabled', 3: 'error', 4: 'out of date', 5: 'downloading',
    6: 'initialized', 7: 'disabling', 8: 'enabling', 99: 'uninstalled',
}

QUICK_CALL_SECONDS          = 10        # a call that answers at once (state, enable, version)
DIALOG_WAIT_SECONDS         = 120       # how long the install dialog waits for the user's click
STATUS_EVERY_SECONDS        = 15        # status line interval during that wait
DEADLINE_MARGIN_SECONDS     = 5         # gdbus has its own timeout; this one stops a stuck gdbus


# ---------------------------------------------------------------------------------------------
# GVariant text, as 'gdbus call' prints its answer (g_variant_print with type annotations)
# ---------------------------------------------------------------------------------------------

class GVariantTextError(ValueError):
    """The text is not GVariant text this reader understands."""


# Words that annotate the type of the value after them ('uint32 5', 'objectpath '/a'').
_TYPE_KEYWORDS = ('boolean', 'byte', 'int16', 'uint16', 'int32', 'uint32', 'int64', 'uint64',
                    'handle', 'double', 'string', 'objectpath', 'signature')

_WORD_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.+-')

_SIMPLE_ESCAPES = {'a': '\a', 'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t', 'v': '\v'}


def parse_gvariant_text(text: 'str'):
    """The Python value of one GVariant in text form: a tuple, list, dict, str, int, float, bool
    or None ('nothing'). Variants are unwrapped, bytestrings come back as str. Raises
    GVariantTextError on anything else, or on text left over after the value."""
    reader = _GVariantReader(text)
    value = reader.read_value()
    if reader.peek() != '':
        raise GVariantTextError(f'unexpected text at {reader.pos}')
    return value


class _GVariantReader:

    def __init__(self, text: 'str'):
        self.text = text
        self.pos = 0

    def peek(self) -> 'str':
        while self.pos < len(self.text) and self.text[self.pos].isspace():
            self.pos += 1
        return self.text[self.pos] if self.pos < len(self.text) else ''

    def expect(self, char: 'str'):
        if self.peek() != char:
            raise GVariantTextError(f"expected '{char}' at {self.pos}")
        self.pos += 1

    def read_value(self):
        char = self.peek()
        if char == '':
            raise GVariantTextError('unexpected end of text')
        if char == '(':
            return self.read_sequence('(', ')', tuple)
        if char == '[':
            return self.read_sequence('[', ']', list)
        if char == '{':
            return self.read_dict()
        if char == '<':
            self.pos += 1
            value = self.read_value()
            self.expect('>')
            return value
        if char in '\'"':
            return self.read_string()
        if char == '@':
            # '@a{sv} {}': a type string, then whitespace, then the value
            while self.pos < len(self.text) and not self.text[self.pos].isspace():
                self.pos += 1
            return self.read_value()
        if char == 'b' and self.text[self.pos + 1:self.pos + 2] in ("'", '"'):
            self.pos += 1
            return self.read_string()
        word = self.read_word()
        if word in _TYPE_KEYWORDS:
            return self.read_value()
        if word == 'true':
            return True
        if word == 'false':
            return False
        if word == 'nothing':
            return None
        if word == 'just':
            return self.read_value()
        try:
            return int(word, 0)
        except ValueError:
            pass
        try:
            return int(word)        # '010': int(word, 0) refuses a leading zero
        except ValueError:
            pass
        try:
            return float(word)
        except ValueError:
            raise GVariantTextError(f"unknown word '{word}'")

    def read_word(self) -> 'str':
        start = self.pos
        while self.pos < len(self.text) and self.text[self.pos] in _WORD_CHARS:
            self.pos += 1
        if self.pos == start:
            raise GVariantTextError(f"unexpected '{self.text[self.pos]}' at {self.pos}")
        return self.text[start:self.pos]

    def read_sequence(self, opener: 'str', closer: 'str', kind):
        self.expect(opener)
        items = []
        if self.peek() == closer:
            self.pos += 1
            return kind(items)
        while True:
            items.append(self.read_value())
            char = self.peek()
            if char == ',':
                self.pos += 1
                if self.peek() == closer:       # '(x,)'
                    self.pos += 1
                    return kind(items)
            elif char == closer:
                self.pos += 1
                return kind(items)
            else:
                raise GVariantTextError(f"expected ',' or '{closer}' at {self.pos}")

    def read_dict(self):
        self.expect('{')
        result = {}
        if self.peek() == '}':
            self.pos += 1
            return result
        while True:
            key = self.read_value()
            char = self.peek()
            if char == ',' and not result:
                # a lone dict entry, '{key, value}'
                self.pos += 1
                value = self.read_value()
                self.expect('}')
                return (key, value)
            self.expect(':')
            try:
                result[key] = self.read_value()
            except TypeError:
                raise GVariantTextError(f'a dict key that is not a plain value at {self.pos}')
            char = self.peek()
            if char == ',':
                self.pos += 1
            elif char == '}':
                self.pos += 1
                return result
            else:
                raise GVariantTextError(f"expected ',' or '}}' at {self.pos}")

    def read_string(self) -> 'str':
        quote = self.text[self.pos]
        self.pos += 1
        parts = []
        while True:
            if self.pos >= len(self.text):
                raise GVariantTextError('string without its closing quote')
            char = self.text[self.pos]
            if char == quote:
                self.pos += 1
                return ''.join(parts)
            if char != '\\':
                parts.append(char)
                self.pos += 1
                continue
            escaped = self.text[self.pos + 1:self.pos + 2]
            if escaped in ('u', 'U'):
                width = 4 if escaped == 'u' else 8
                digits = self.text[self.pos + 2:self.pos + 2 + width]
                try:
                    parts.append(chr(int(digits, 16)))
                except ValueError:
                    raise GVariantTextError(f'bad \\{escaped} escape at {self.pos}')
                self.pos += 2 + width
            elif escaped == '':
                raise GVariantTextError('string ends in a backslash')
            else:
                parts.append(_SIMPLE_ESCAPES.get(escaped, escaped))
                self.pos += 2


# ---------------------------------------------------------------------------------------------
# Calls to GNOME Shell through 'gdbus'
# ---------------------------------------------------------------------------------------------

class CallResult:
    """What one 'gdbus call' came back with. 'value' is the parsed answer (a tuple) when 'ok'.
    'timed_out' when the deadline passed. 'error_name' is the D-Bus error name, when there is one;
    'error_text' the message, for the user."""

    def __init__(self, ok=False, value=None, timed_out=False, error_name='', error_text=''):
        self.ok = ok
        self.value = value
        self.timed_out = timed_out
        self.error_name = error_name
        self.error_text = error_text

    @property
    def unknown_method(self) -> 'bool':
        return self.error_name in ('org.freedesktop.DBus.Error.UnknownMethod',
                                    'org.freedesktop.DBus.Error.UnknownInterface')

    @property
    def first_value(self):
        if self.ok and isinstance(self.value, tuple) and self.value:
            return self.value[0]
        return None


def gdbus_env() -> 'dict':
    """The environment for 'gdbus': untranslated messages, so a timeout reads the same in every
    locale. The session bus address and runtime folder stay as they are."""
    env = dict(os.environ)
    env['LC_ALL'] = 'C'
    return env


def run_quick(cmd_lst: 'list', deadline_s: 'float'):
    """Run a command that should answer at once. Returns (exit status, stdout bytes, stderr bytes);
    the status is None when the deadline passed or the command could not start."""
    try:
        proc = subprocess.run(cmd_lst, stdin=DEVNULL, stdout=PIPE, stderr=PIPE,
                                timeout=deadline_s, env=gdbus_env())
    except subprocess.TimeoutExpired:
        return None, b'', b'deadline passed'
    except OSError as os_err:
        return None, b'', str(os_err).encode('utf-8', 'replace')
    return proc.returncode, proc.stdout, proc.stderr


def run_waiting(cmd_lst: 'list', deadline_s: 'float', on_wait, status_every_s=STATUS_EVERY_SECONDS):
    """Run a command that waits for the user, calling on_wait(seconds waited) every
    'status_every_s' seconds until it exits or the deadline passes (then it is stopped). Returns
    what run_quick() returns."""
    try:
        proc = subprocess.Popen(cmd_lst, stdin=DEVNULL, stdout=PIPE, stderr=PIPE, env=gdbus_env())
    except OSError as os_err:
        return None, b'', str(os_err).encode('utf-8', 'replace')
    started = time.monotonic()
    next_status = status_every_s
    while True:
        waited = time.monotonic() - started
        if waited >= deadline_s:
            proc.kill()
            proc.communicate()
            return None, b'', b'deadline passed'
        try:
            proc.wait(timeout=min(1.0, status_every_s / 4.0, max(0.05, deadline_s - waited)))
            break
        except subprocess.TimeoutExpired:
            pass
        waited = time.monotonic() - started
        if waited >= next_status and waited < deadline_s:
            on_wait(int(waited))
            next_status += status_every_s
    stdout, stderr = proc.communicate()
    return proc.returncode, stdout, stderr


def _result_from_run(returncode, stdout: 'bytes', stderr: 'bytes', timeout_s, elapsed_s) -> 'CallResult':
    out_text = stdout.decode('utf-8', 'replace').strip()
    err_text = stderr.decode('utf-8', 'replace').strip()
    if returncode == 0:
        try:
            return CallResult(ok=True, value=parse_gvariant_text(out_text))
        except GVariantTextError as parse_err:
            return CallResult(error_text=f"could not read the answer '{out_text[:200]}': {parse_err}")
    # 'Error: GDBus.Error:org.freedesktop.DBus.Error.ServiceUnknown: The name ... was not provided'
    message = err_text.splitlines()[0] if err_text else f'exit status {returncode}'
    if message.startswith('Error: '):
        message = message[len('Error: '):]
    error_name = ''
    if message.startswith('GDBus.Error:'):
        error_name, _, rest = message[len('GDBus.Error:'):].partition(':')
        message = rest.strip() or error_name
    deadline_passed = returncode is None and err_text == 'deadline passed'
    timed_out = (deadline_passed or message == 'Timeout was reached'
                    or (returncode is not None and not error_name and elapsed_s >= timeout_s))
    return CallResult(timed_out=timed_out, error_name=error_name, error_text=message)


def _quoted_arg(text: 'str') -> 'str':
    """A string argument for 'gdbus call', in GVariant text form (gdbus parses its arguments)."""
    if "'" in text or '\\' in text:
        raise ValueError(f'unexpected character in {text!r}')
    return f"'{text}'"


class ShellExtensionsBus:
    """GNOME Shell's 'org.gnome.Shell.Extensions' interface, called with 'gdbus'. The two runner
    functions can be replaced (tests); they take and return what run_quick() and run_waiting() do."""

    def __init__(self, gdbus_path: 'str', quick_runner=run_quick, waiting_runner=run_waiting):
        self.gdbus_path = gdbus_path
        self.quick_runner = quick_runner
        self.waiting_runner = waiting_runner

    def command(self, method: 'str', args: 'list', timeout_s: 'int') -> 'list':
        return [self.gdbus_path, 'call', '--session', '--dest', SHELL_BUS_NAME,
                '--object-path', SHELL_OBJECT_PATH, '--timeout', str(timeout_s),
                '--method', method] + args

    def call(self, method: 'str', args=(), timeout_s=QUICK_CALL_SECONDS) -> 'CallResult':
        cmd_lst = self.command(method, list(args), timeout_s)
        started = time.monotonic()
        returncode, stdout, stderr = self.quick_runner(cmd_lst, timeout_s + DEADLINE_MARGIN_SECONDS)
        return _result_from_run(returncode, stdout, stderr, timeout_s, time.monotonic() - started)

    def shell_version(self) -> 'CallResult':
        return self.call('org.freedesktop.DBus.Properties.Get',
                            [_quoted_arg(EXTENSIONS_IFACE), _quoted_arg('ShellVersion')])

    def list_extensions(self) -> 'CallResult':
        return self.call(f'{EXTENSIONS_IFACE}.ListExtensions')

    def extension_info(self, uuid: 'str') -> 'CallResult':
        return self.call(f'{EXTENSIONS_IFACE}.GetExtensionInfo', [_quoted_arg(uuid)])

    def enable_extension(self, uuid: 'str') -> 'CallResult':
        return self.call(f'{EXTENSIONS_IFACE}.EnableExtension', [_quoted_arg(uuid)])

    def install_remote(self, uuid: 'str', wait_s: 'int', on_wait) -> 'CallResult':
        cmd_lst = self.command(f'{EXTENSIONS_IFACE}.InstallRemoteExtension', [_quoted_arg(uuid)], wait_s)
        started = time.monotonic()
        returncode, stdout, stderr = self.waiting_runner(cmd_lst, wait_s + DEADLINE_MARGIN_SECONDS, on_wait)
        return _result_from_run(returncode, stdout, stderr, wait_s, time.monotonic() - started)


# ---------------------------------------------------------------------------------------------
# Compatibility, from extensions.gnome.org
# ---------------------------------------------------------------------------------------------
#
# The shell asks extensions.gnome.org for 'extension-info/?uuid=...&shell_version=...' when the
# install method is called, but does not check the answer against its version, and the site answers
# with its nearest release even for a version none supports. So before showing a dialog, the step
# makes that same request itself, sending nothing but the UUID and the shell version, and reads
# 'shell_version_map'. Its answer is untrusted input: anything unexpected means "could not be read",
# and the dialog is shown anyway (the state check after the call still reports the truth).

EGO_HOST                    = 'extensions.gnome.org'
EGO_INFO_URL                = f'https://{EGO_HOST}/extension-info/'
EGO_DEADLINE_SECONDS        = 6         # the whole request, connection to last byte
EGO_MAX_ANSWER_BYTES        = 256 * 1024
EGO_READ_CHUNK_BYTES        = 16 * 1024

COMPATIBLE                  = 'compatible'
NOT_COMPATIBLE              = 'not-compatible'
COMPAT_UNKNOWN              = 'unknown'


def version_parts(version: 'str'):
    """('49', '') for '49.1' or '49.alpha', ('3', '38') for '3.38.4': the parts that the shell
    compares (the major from 40 on, major and minor before). None for a string with no number."""
    parts = version.strip().split('.') if isinstance(version, str) else []
    if not parts or not parts[0].isdigit():
        return None
    if int(parts[0]) >= 40:
        return (parts[0], '')
    if len(parts) < 2 or not parts[1].isdigit():
        return None
    return (parts[0], parts[1])


def map_supports(version_map: 'dict', shell_version: 'str') -> 'bool':
    """True when a key of e.g.o's 'shell_version_map' names the running shell's version: the
    same major from 40 on ('49' or '49.beta' for 49.2), the same major.minor before ('3.38')."""
    running = version_parts(shell_version)
    if running is None:
        return False
    for key in version_map:
        key_parts = version_parts(key) if isinstance(key, str) else None
        if key_parts is not None and key_parts == running:
            return True
    return False


def ego_open(url: 'str', timeout_s: 'float'):
    """Open an HTTPS URL with certificate checking, urllib's default headers and no proxy
    changes. The caller reads and closes the response."""
    import ssl
    import urllib.request
    context = ssl.create_default_context()
    return urllib.request.urlopen(url, timeout=timeout_s, context=context)


def check_compatibility(uuid: 'str', shell_version: 'str', opener=ego_open,
                        deadline_s=EGO_DEADLINE_SECONDS):
    """Ask extensions.gnome.org whether a release of the extension supports the shell version.
    Returns (verdict, detail): COMPATIBLE, NOT_COMPATIBLE, or COMPAT_UNKNOWN with the reason.

    The limit holds for the whole request, name lookup included: the request runs in a daemon
    thread, and when it has not finished within 'deadline_s' the verdict is COMPAT_UNKNOWN at
    once. A request still running then is left to end on its own (or with the process); it only
    ever writes to its own result box, which nobody reads any more, and prints nothing."""
    import threading
    result_box = {}

    def ask():
        try:
            result_box['verdict'] = _ask_ego(uuid, shell_version, opener, deadline_s)
        except BaseException as ask_err:    # handed to the caller, so a thread never prints it
            result_box['error'] = ask_err

    worker = threading.Thread(target=ask, name='toshy-ego-precheck', daemon=True)
    worker.start()
    worker.join(deadline_s)
    if worker.is_alive():
        return COMPAT_UNKNOWN, f'no full answer within {deadline_s} s'
    if 'error' in result_box:
        raise result_box['error']
    return result_box['verdict']


def _ask_ego(uuid: 'str', shell_version: 'str', opener, deadline_s):
    """The request of check_compatibility(), without its whole-request limit."""
    import urllib.parse
    query = urllib.parse.urlencode([('uuid', uuid), ('shell_version', shell_version)])
    url = f'{EGO_INFO_URL}?{query}'
    started = time.monotonic()
    try:
        response = opener(url, deadline_s)
        try:
            final_url = urllib.parse.urlsplit(response.geturl())
            if final_url.scheme != 'https' or final_url.hostname != EGO_HOST:
                return COMPAT_UNKNOWN, 'the answer came from another site'
            chunks = []
            received = 0
            while True:
                if time.monotonic() - started > deadline_s:
                    return COMPAT_UNKNOWN, f'no full answer within {deadline_s} s'
                chunk = response.read(EGO_READ_CHUNK_BYTES)
                if not chunk:
                    break
                received += len(chunk)
                if received > EGO_MAX_ANSWER_BYTES:
                    return COMPAT_UNKNOWN, f'the answer is larger than {EGO_MAX_ANSWER_BYTES} bytes'
                chunks.append(chunk)
        finally:
            response.close()
    except Exception as req_err:        # urllib, ssl, socket and HTTP errors all mean "unknown"
        return COMPAT_UNKNOWN, f'the request failed ({type(req_err).__name__}: {req_err})'
    try:
        return verdict_from_answer(b''.join(chunks), uuid, shell_version)
    except (RecursionError, ValueError) as shape_err:
        # Nesting too deep for the JSON reader, a number too long for int() (Python 3.11 and
        # later refuse over 4300 digits), a digit int() does not take ('²'): all untrusted shapes.
        return COMPAT_UNKNOWN, f'the answer could not be read ({type(shape_err).__name__})'


def verdict_from_answer(body: 'bytes', uuid: 'str', shell_version: 'str'):
    """The verdict from the bytes of e.g.o's answer. May raise RecursionError or ValueError on
    an untrusted shape; _ask_ego() turns those into COMPAT_UNKNOWN."""
    import json
    try:
        answer = json.loads(body.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        return COMPAT_UNKNOWN, 'the answer is not JSON'
    if not isinstance(answer, dict):
        return COMPAT_UNKNOWN, 'the answer is not a JSON object'
    if answer.get('uuid') != uuid:
        return COMPAT_UNKNOWN, 'the answer is about another extension'
    version_map = answer.get('shell_version_map')
    if not isinstance(version_map, dict) or not version_map:
        return COMPAT_UNKNOWN, "the answer has no 'shell_version_map'"
    if not all(isinstance(release, dict) for release in version_map.values()):
        return COMPAT_UNKNOWN, "the answer's 'shell_version_map' is not in the expected form"
    if map_supports(version_map, shell_version):
        return COMPATIBLE, ''
    return NOT_COMPATIBLE, ''


# ---------------------------------------------------------------------------------------------
# The install step
# ---------------------------------------------------------------------------------------------

def state_of(info) -> 'int':
    """The 'state' of an extension info dict as an int, or 0 when it has none."""
    if not isinstance(info, dict):
        return 0
    state = info.get('state')
    if isinstance(state, bool) or not isinstance(state, (int, float)):
        return 0
    return int(state)


def is_switched_off(info) -> 'bool':
    """True when the user (or nobody yet) has the extension switched off, so enabling it is the
    fix. Newer shells say so in 'enabled'; older ones only by the state."""
    enabled = info.get('enabled') if isinstance(info, dict) else None
    if isinstance(enabled, bool):
        return not enabled
    return state_of(info) in (STATE_INACTIVE, STATE_INITIALIZED)


def state_text(info) -> 'str':
    """The state in words, with the shell's error text when it has one."""
    state = state_of(info)
    words = STATE_WORDS.get(state, f'state {state}')
    error_text = info.get('error') if isinstance(info, dict) else None
    if isinstance(error_text, str) and error_text.strip():
        return f"{words}: {error_text.strip()}"
    return words


class StepReport:
    """What the step did. 'ran' is False when it was skipped ('skip_reason' says why); then the
    caller falls back to its own checks. 'outcomes' maps each UUID handled to a word."""

    def __init__(self):
        self.ran = False
        self.skip_reason = ''
        self.shell_version = ''
        self.outcomes = {}
        self.window_context_active = False
        self.tray_active = False


class _Step:

    def __init__(self, bus: 'ShellExtensionsBus', out, wait_s: 'int', report: 'StepReport'):
        self.bus = bus
        self.out = out
        self.wait_s = wait_s
        self.report = report
        self.stop_reason = ''           # set when no more dialogs should be shown
        self.compat = {}                # UUID -> verdict of check_compatibility()

    def current_info(self, uuid: 'str') -> 'dict':
        result = self.bus.extension_info(uuid)
        info = result.first_value
        return info if isinstance(info, dict) else {}

    def ensure(self, uuid: 'str', name: 'str', info) -> 'str':
        """Make sure one extension is installed and enabled. Returns the outcome word:
        'active', 'enabled', 'installed', or a word for what stopped it."""
        label = f"'{name}' ('{uuid}')"
        if isinstance(info, dict) and info:
            state = state_of(info)
            if state == STATE_ACTIVE:
                self.out(f"  {label} is installed and enabled.")
                return 'active'
            if is_switched_off(info):
                return self.enable(uuid, label)
            self.out(f"  {label} is installed and switched on, but not running "
                        f"(state: {state_text(info)}).")
            if state == STATE_OUT_OF_DATE:
                self.out(f"  The installed release does not support GNOME Shell "
                            f"{self.report.shell_version}. Extension Manager can update it.")
            return 'not-running'
        if self.stop_reason:
            self.out(f"  Not asking for {label}: {self.stop_reason}.")
            return 'not-asked'
        if self.compat.get(uuid) == NOT_COMPATIBLE:
            self.out(f"  {label} is not installed. No release of it on {EGO_HOST} supports GNOME "
                        f"Shell {self.report.shell_version}, so no dialog was shown for it.")
            return 'not-compatible'
        return self.install(uuid, name, label)

    def enable(self, uuid: 'str', label: 'str') -> 'str':
        self.out(f"  {label} is installed but disabled. Asking GNOME Shell to enable it...")
        result = self.bus.enable_extension(uuid)
        if result.unknown_method:
            self.out("  This GNOME Shell has no method to enable it from here. "
                        "Enable it in the Extensions app.")
            return 'disabled'
        info = self.current_info(uuid)
        if state_of(info) == STATE_ACTIVE:
            self.out(f"  Enabled: {label}.")
            return 'enabled'
        if result.timed_out:
            self.out(f"  GNOME Shell did not answer within {QUICK_CALL_SECONDS} s.")
        elif not result.ok:
            self.out(f"  GNOME Shell answered with an error: {result.error_text}")
        self.out(f"  It is not running (state: {state_text(info) if info else 'not found'}).")
        return 'not-running'

    def install(self, uuid: 'str', name: 'str', label: 'str') -> 'str':
        self.out(f"  {label} is not installed. Asking GNOME Shell to install it.")
        self.out(f"  GNOME Shell shows its \"Install Extension\" dialog for '{name}' now: "
                    f"click Install to add it, or Cancel to skip it.")
        self.out(f"  Waiting for your answer in that dialog. The wait ends when you click Install "
                    f"or Cancel, or after {self.wait_s} s.")

        def on_wait(waited_s):
            left_s = max(0, self.wait_s - waited_s)
            self.out(f"  Still waiting for your answer in GNOME Shell's dialog for '{name}' "
                        f"({left_s} s left)...")

        result = self.bus.install_remote(uuid, self.wait_s, on_wait)
        if result.unknown_method:
            self.stop_reason = 'this GNOME Shell has no method to install extensions from here'
            self.out(f"  Not installed: {self.stop_reason}.")
            return 'no-method'

        info = self.current_info(uuid)
        state = state_of(info)
        answer = result.first_value

        if state == STATE_ACTIVE:
            if answer != 'successful':
                self.out(f"  GNOME Shell's answer was not 'successful', but {label} is running now.")
            self.out(f"  Installed and enabled: {label}.")
            return 'installed'
        if result.ok and answer == 'cancelled':
            self.out(f"  Not installed: the dialog for '{name}' was cancelled.")
            return 'cancelled'
        if result.timed_out:
            self.stop_reason = f"the dialog for '{name}' got no answer"
            self.out(f"  No answer within {self.wait_s} s, so '{name}' is not installed. If the "
                        f"dialog is still open, clicking Install there still installs it.")
            return 'no-answer'
        if result.ok:
            self.out(f"  GNOME Shell answered '{answer}', but {label} is not running "
                        f"(state: {state_text(info) if info else 'not found'}).")
            return 'not-running'
        self.out(f"  Not installed: GNOME Shell answered with an error: {result.error_text}")
        if state == STATE_OUT_OF_DATE:
            self.out(f"  Its newest release does not support GNOME Shell {self.report.shell_version} "
                        f"yet. GNOME Shell can update it once the author publishes one.")
            return 'out-of-date'
        return 'failed'


def install_gnome_extensions(session_type: 'str', out=print, bus=None,
                                wait_s=DIALOG_WAIT_SECONDS, compat_checker=check_compatibility,
                                which=shutil.which) -> 'StepReport':
    """Ask GNOME Shell to install the window context extensions and a tray icon extension that
    are missing, and to enable those that are installed but disabled. Prints what it does with
    'out'. Never raises for a missing tool or bus; the report says whether it ran."""
    report = StepReport()

    def skip(reason):
        report.skip_reason = reason
        out(f"Not asking GNOME Shell to install extensions: {reason}.")
        return report

    if bus is None:
        gdbus_path = which('gdbus')
        if not gdbus_path:
            return skip("the 'gdbus' command (from GLib) was not found")
        bus = ShellExtensionsBus(gdbus_path)

    version_result = bus.shell_version()
    shell_version = version_result.first_value
    if not isinstance(shell_version, str):
        if version_result.timed_out:
            return skip(f'no answer from the session bus within {QUICK_CALL_SECONDS} s')
        if version_result.error_name == 'org.freedesktop.DBus.Error.ServiceUnknown':
            return skip('GNOME Shell is not running on this session bus')
        return skip(f'GNOME Shell could not be reached on the session bus '
                    f'({version_result.error_text or "no version in its answer"})')
    report.shell_version = shell_version

    listing = bus.list_extensions().first_value
    if not isinstance(listing, dict):
        return skip('GNOME Shell did not list its extensions')
    report.ran = True

    step = _Step(bus, out, wait_s, report)
    out(f"Checking the GNOME Shell extensions Toshy uses (GNOME Shell {shell_version}).")
    if session_type != 'wayland':
        out("  (Toshy needs the window context extensions in a Wayland session. They are "
            "installed now so that a Wayland login works too.)")

    active_tray = [uuid for uuid in KNOWN_TRAY_EXTENSIONS if state_of(listing.get(uuid)) == STATE_ACTIVE]
    present_tray = [uuid for uuid in KNOWN_TRAY_EXTENSIONS if isinstance(listing.get(uuid), dict)
                                                            and listing.get(uuid)]
    if active_tray:
        tray_uuid = active_tray[0]
    elif present_tray:
        tray_uuid = present_tray[0]
    else:
        tray_uuid = TRAY_EXTENSION[0]
    tray_info = listing.get(tray_uuid)
    tray_name = TRAY_EXTENSION[1] if tray_uuid == TRAY_EXTENSION[0] else tray_uuid
    if isinstance(tray_info, dict) and isinstance(tray_info.get('name'), str) and tray_info['name']:
        tray_name = tray_info['name']

    # The pre-check, for the extensions that would get a dialog
    missing = [(uuid, name) for uuid, name in WINDOW_CONTEXT_EXTENSIONS
                if not (isinstance(listing.get(uuid), dict) and listing.get(uuid))]
    if not (isinstance(tray_info, dict) and tray_info):
        missing.append((tray_uuid, tray_name))
    if missing and not which('unzip'):
        # Every shell version unpacks the download with the 'unzip' command; without it each
        # dialog's Install button ends in an error.
        step.stop_reason = "GNOME Shell needs the 'unzip' command to install extensions"
        out(f"  The 'unzip' command was not found, and GNOME Shell needs it to install extensions. "
            f"Once 'unzip' is installed, run the Toshy installer again and it will offer the missing "
            f"extensions that have a release for this GNOME version (when this run is the 'install' "
            f"command, it installs 'unzip' later on, with the native packages).")
    elif missing:
        out(f"Asking {EGO_HOST} which of the missing extensions support GNOME Shell {shell_version} "
            f"(the request sends only each extension's UUID and the shell version; "
            f"up to {EGO_DEADLINE_SECONDS} s each)...")
        for uuid, name in missing:
            verdict, detail = compat_checker(uuid, shell_version)
            step.compat[uuid] = verdict
            if verdict == COMPAT_UNKNOWN:
                out(f"  Could not read whether '{name}' supports GNOME Shell {shell_version}: "
                    f"{detail}. GNOME Shell's dialog is shown for it anyway.")

    out("Window context extensions (Toshy needs one of them on GNOME Wayland):")
    for uuid, name in WINDOW_CONTEXT_EXTENSIONS:
        report.outcomes[uuid] = step.ensure(uuid, name, listing.get(uuid))

    out("Tray icon extension (shows the Toshy icon in the top bar):")
    report.outcomes[tray_uuid] = step.ensure(tray_uuid, tray_name, tray_info)

    running = ('active', 'enabled', 'installed')
    report.window_context_active = any(report.outcomes.get(uuid) in running
                                        for uuid, _name in WINDOW_CONTEXT_EXTENSIONS)
    report.tray_active = report.outcomes.get(tray_uuid) in running
    return report


# End of file #
