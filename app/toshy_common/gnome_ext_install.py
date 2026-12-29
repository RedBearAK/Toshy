__version__ = '20261229'

# Asks GNOME Shell to install the shell extensions Toshy uses, through the shell's own D-Bus
# interface 'org.gnome.Shell.Extensions' on the session bus: the method 'InstallRemoteExtension'
# that the browser connector and Extension Manager use. The shell fetches the release for its own
# version from extensions.gnome.org, shows its "Install Extension" dialog, and on Install unpacks,
# loads and enables the extension at once, on Wayland as on X11, with no logout.
#
# Toshy has a window context extension of its own ('gnome_own_extension.py', which uses the calls and
# the GVariant reader here). GNOME Shell starts that one only at a login. Until then one of the others
# can do its work: this step gets one for that time (the 'bridge'). Once Toshy's own runs, this step
# leaves the window context extensions alone and takes care only of the tray icon.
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
# The step looks first, then asks, then acts. Looking is read-only: the shell's version, its main
# switch and its list of extensions, and a line on which ones run. When that leaves something to
# switch on or install, the caller's 'confirm' function shows the user what will happen and returns
# the answer; only then does the step check for 'unzip', ask extensions.gnome.org and call anything
# that changes the shell. A shell where one of each kind already runs gets no question.
#
# Facts this relies on (GNOME Shell sources, tags 3.28.0 to 49.0):
# - 'InstallRemoteExtension(s uuid) -> s' exists in every version from 3.28; it answers 'successful'
#   or 'cancelled', or a D-Bus error (download, unpack or enable failure, installs not allowed).
# - 'EnableExtension(s uuid) -> b' exists from 3.34 on; older shells answer UnknownMethod.
# - 'ListExtensions() -> a{sa{sv}}' and 'GetExtensionInfo(s uuid) -> a{sv}' (empty for an unknown
#   UUID); the info's 'state' is a double: 1 ENABLED/ACTIVE, 2 DISABLED/INACTIVE, 3 ERROR,
#   4 OUT_OF_DATE, 5 DOWNLOADING, 6 INITIALIZED, 7 and 8 the transitions, 99 UNINSTALLED. Newer
#   shells add 'enabled' (b), whether the user has it switched on whatever its state.
# - The property 'UserExtensionsEnabled' (b) exists from 3.36 on: false when the Extensions app's
#   main switch is off (the 'disable-user-extensions' setting). Then an install or enable still
#   answers 'successful' or true, but nothing runs.
# - Before 51.1 the shell unpacks a download with the 'unzip' command found on its PATH (NixOS
#   patches in the full store path); 51.1 and later unpack with gnome-autoar.
# - The shell does not check that a release suits its version before the dialog, and
#   extensions.gnome.org answers with its nearest release even for a version none supports; such a
#   release ends up unpacked in the state OUT_OF_DATE, and the call answers with an enable error.

import math
import os
import shutil
import subprocess
import time

from subprocess import DEVNULL, PIPE


SHELL_BUS_NAME              = 'org.gnome.Shell'
SHELL_OBJECT_PATH           = '/org/gnome/Shell'
EXTENSIONS_IFACE            = 'org.gnome.Shell.Extensions'

# The window context extensions of others that the keymapper can use on GNOME Wayland, in the order of
# the README, for the time until the login that starts Toshy's own extension, and for a GNOME version
# that Toshy's own does not know.
# One running is enough: the step offers them in this order only when none of them runs, and stops
# once one does.
WINDOW_CONTEXT_EXTENSIONS   = (
    ('xremap@k0kubun.com',                  'Xremap'),
    ('window-calls-extended@hseliger.eu',   'Window Calls Extended'),
    ('focused-window-dbus@flexagoon.com',   'Focused Window D-Bus'),
)

# The tray icon extension offered when no known one runs or can be made to run by enabling it.
TRAY_EXTENSION              = ('appindicatorsupport@rgcjonas.gmail.com',
                                'AppIndicator and KStatusNotifierItem Support')

# Tray icon extensions that show the Toshy icon. One running is enough; when none runs, the
# installed ones that are disabled are enabled in this order until one runs.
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
STATE_ERROR                 = 3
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
SETTLE_CHECKS               = 6         # after a 'successful' answer, how often a state that is not
SETTLE_EVERY_SECONDS        = 0.5       #   final yet is read again, and how far apart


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
        except (GVariantTextError, RecursionError) as parse_err:
            # RecursionError: containers nested deeper than the reader's recursion can follow
            reason = parse_err if isinstance(parse_err, GVariantTextError) else 'nested too deeply'
            return CallResult(error_text=f"could not read the answer '{out_text[:200]}': {reason}")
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

    def user_extensions_enabled(self) -> 'CallResult':
        return self.call('org.freedesktop.DBus.Properties.Get',
                            [_quoted_arg(EXTENSIONS_IFACE), _quoted_arg('UserExtensionsEnabled')])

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


class RedirectRefused(OSError):
    """A redirect to another scheme or host, refused before it was followed."""


def ego_open(url: 'str', timeout_s: 'float', allowed_scheme='https', allowed_host=EGO_HOST):
    """Open an HTTPS URL with certificate checking, urllib's default headers and no proxy
    changes. A redirect is followed only when it leads to the same scheme and host ('allowed_scheme'
    and 'allowed_host'; tests change them for a local server); any other raises RedirectRefused
    before a request is sent there. The caller reads and closes the response."""
    import ssl
    import urllib.parse
    import urllib.request

    class SameSiteRedirects(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            target = urllib.parse.urlsplit(newurl)
            if target.scheme != allowed_scheme or target.hostname != allowed_host:
                fp.close()
                raise RedirectRefused(f"refused a redirect to another site ('{newurl[:200]}')")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    context = ssl.create_default_context()
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), SameSiteRedirects())
    return opener.open(url, timeout=timeout_s)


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
    """The 'state' of an extension info dict as an int, or 0 when it has none or it is not a
    finite number (the GVariant reader takes 'nan' and 'inf' as doubles)."""
    if not isinstance(info, dict):
        return 0
    state = info.get('state')
    if isinstance(state, bool) or not isinstance(state, (int, float)):
        return 0
    if isinstance(state, float) and not math.isfinite(state):
        return 0
    return int(state)


def is_switched_off(info) -> 'bool':
    """True when the user (or nobody yet) has the extension switched off, so enabling it is the
    fix. Newer shells say so in 'enabled'; older ones only by the state."""
    enabled = info.get('enabled') if isinstance(info, dict) else None
    if isinstance(enabled, bool):
        return not enabled
    return state_of(info) in (STATE_INACTIVE, STATE_INITIALIZED)


def can_switch_on(info) -> 'bool':
    """True when switching the installed extension on is what the step does for it: listed, not
    running, switched off, and not unable to run (error, out of date). The look before the
    acknowledgement and _Step.ensure() both go by this."""
    if not isinstance(info, dict) or not info:
        return False
    state = state_of(info)
    if state in (STATE_ACTIVE, STATE_ERROR, STATE_OUT_OF_DATE):
        return False
    return is_switched_off(info)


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
    caller falls back to its own checks. 'outcomes' maps each UUID handled to a word. 'declined'
    is True when the user chose to leave the extensions as they are at the acknowledgement; then
    'ran' is True, nothing was changed, 'outcomes' is empty, and the two '_active' values say
    what the look found running. 'window_context_names' names the window context extensions that
    run, for a message."""

    def __init__(self):
        self.ran = False
        self.declined = False
        self.skip_reason = ''
        self.shell_version = ''
        self.outcomes = {}
        self.window_context_active = False
        self.window_context_names = []
        self.tray_active = False


class _Step:

    def __init__(self, bus: 'ShellExtensionsBus', out, wait_s: 'int', report: 'StepReport',
                    compat_checker, which, sleep, unzip_by_full_path=False):
        self.bus = bus
        self.out = out
        self.wait_s = wait_s
        self.report = report
        self.compat_checker = compat_checker
        self.which = which
        self.sleep = sleep
        self.unzip_by_full_path = unzip_by_full_path
        self.stop_reason = ''           # set when no more dialogs should be shown
        self.halt_reason = ''           # set when nothing more should be enabled or installed
        self.unzip_checked = False
        self.compat = {}                # UUID -> verdict of check_compatibility()

    def check_unzip(self):
        """Before the first dialog: a shell before 51.1 unpacks the download with the 'unzip'
        command; without it each dialog's Install button ends in an error, so none is shown. Not
        checked where the shell does not look for it on its PATH (51.1 and later, NixOS)."""
        if self.unzip_checked:
            return
        self.unzip_checked = True
        if self.unzip_by_full_path or not unpacks_with_unzip(self.report.shell_version):
            return
        if self.which('unzip'):
            return
        self.stop_reason = "GNOME Shell needs the 'unzip' command to install extensions"
        self.out("  The 'unzip' command was not found, and GNOME Shell needs it to install extensions. "
                    "Once 'unzip' is installed, run the Toshy installer again and it will offer the "
                    "missing extensions that have a release for this GNOME version (when this run is "
                    "the 'install' command, it installs 'unzip' later on, with the native packages).")

    def precheck(self, uuid: 'str', name: 'str') -> 'str':
        """Ask extensions.gnome.org about one extension, right before its dialog would be shown."""
        version = self.report.shell_version
        self.out(f"  Asking {EGO_HOST} whether '{name}' has a release for GNOME Shell {version} "
                    f"(the request sends only its UUID and the shell version; up to "
                    f"{EGO_DEADLINE_SECONDS} s)...")
        verdict, detail = self.compat_checker(uuid, version)
        self.compat[uuid] = verdict
        if verdict == COMPAT_UNKNOWN:
            self.out(f"  Could not read whether '{name}' supports GNOME Shell {version}: "
                        f"{detail}. GNOME Shell's dialog is shown for it anyway.")
        return verdict

    def current_info(self, uuid: 'str') -> 'dict':
        result = self.bus.extension_info(uuid)
        info = result.first_value
        return info if isinstance(info, dict) else {}

    def settled_info(self, uuid: 'str', name: 'str') -> 'dict':
        """The info after a call the shell answered as successful but whose extension is not
        running yet: the shell may still be loading it, so a state that is not final is read again
        a few times before it counts."""
        info = self.current_info(uuid)
        if state_of(info) in (STATE_ACTIVE, STATE_ERROR, STATE_OUT_OF_DATE):
            return info
        wait_s = SETTLE_CHECKS * SETTLE_EVERY_SECONDS
        self.out(f"  Waiting up to {wait_s:g} s for GNOME Shell to start '{name}'...")
        for _check in range(SETTLE_CHECKS):
            self.sleep(SETTLE_EVERY_SECONDS)
            info = self.current_info(uuid)
            if state_of(info) in (STATE_ACTIVE, STATE_ERROR, STATE_OUT_OF_DATE):
                break
        return info

    def halt(self, name: 'str', reported: 'str'):
        """After a call the shell answered as successful whose extension still does not run, and
        not for a reason of its own (error, out of date): something in the shell keeps extensions
        from running, so nothing more is tried."""
        self.halt_reason = f"GNOME Shell reported '{name}' as {reported}, but it is not running"
        self.stop_reason = self.halt_reason
        self.out("  So no more extensions are enabled or asked for in this run. If extensions are "
                    "switched off in GNOME (the main switch in the Extensions app, or the "
                    "'disable-user-extensions' setting), switch them on and run the installer again.")

    def ensure(self, uuid: 'str', name: 'str', info) -> 'str':
        """Make sure one extension is installed and enabled. Returns the outcome word:
        'active', 'enabled', 'installed', or a word for what stopped it. An installed one that
        cannot run (out of date, error) is reported, not enabled and not installed again."""
        label = f"'{name}' ('{uuid}')"
        if isinstance(info, dict) and info:
            state = state_of(info)
            if state == STATE_ACTIVE:
                self.out(f"  {label} is installed and enabled.")
                return 'active'
            if can_switch_on(info):
                if self.halt_reason:
                    self.out(f"  Not enabling {label}: {self.halt_reason}.")
                    return 'not-asked'
                return self.enable(uuid, name, label)
            switch_words = 'switched off' if is_switched_off(info) else 'switched on'
            self.out(f"  {label} is installed and {switch_words}, but not running "
                        f"(state: {state_text(info)}).")
            if state == STATE_OUT_OF_DATE:
                self.out(f"  The installed release does not support GNOME Shell "
                            f"{self.report.shell_version}. If its author has published a release "
                            f"that does, Extension Manager or {EGO_HOST} can install it.")
            return 'not-running'
        return self.offer(uuid, name, label)

    def offer(self, uuid: 'str', name: 'str', label: 'str', reinstall=False) -> 'str':
        """Ask GNOME Shell to install an extension, with its dialog, unless something stops it.
        'reinstall' when an installed copy cannot run: the shell installs its release over it."""
        if not self.stop_reason:
            self.check_unzip()
        if self.stop_reason:
            self.out(f"  Not asking for {label}: {self.stop_reason}.")
            return 'not-asked'
        if self.precheck(uuid, name) == NOT_COMPATIBLE:
            status = 'cannot run here' if reinstall else 'is not installed'
            self.out(f"  {label} {status}. No release of it on {EGO_HOST} supports GNOME "
                        f"Shell {self.report.shell_version}, so no dialog was shown for it.")
            return 'not-compatible'
        return self.install(uuid, name, label, reinstall)

    def enable(self, uuid: 'str', name: 'str', label: 'str') -> 'str':
        self.out(f"  {label} is installed but disabled. Asking GNOME Shell to enable it...")
        result = self.bus.enable_extension(uuid)
        if result.unknown_method:
            self.out("  This GNOME Shell has no method to enable it from here. "
                        "Enable it in the Extensions app.")
            return 'disabled'
        answered_true = result.ok and result.first_value is True
        info = self.settled_info(uuid, name) if answered_true else self.current_info(uuid)
        if state_of(info) == STATE_ACTIVE:
            self.out(f"  Enabled: {label}.")
            return 'enabled'
        if result.timed_out:
            self.out(f"  GNOME Shell did not answer within {QUICK_CALL_SECONDS} s.")
        elif not result.ok:
            self.out(f"  GNOME Shell answered with an error: {result.error_text}")
        self.out(f"  It is not running (state: {state_text(info) if info else 'not found'}).")
        if answered_true and state_of(info) not in (STATE_ERROR, STATE_OUT_OF_DATE):
            self.halt(name, 'enabled')
        return 'not-running'

    def install(self, uuid: 'str', name: 'str', label: 'str', reinstall=False) -> 'str':
        if reinstall:
            self.out(f"  Asking GNOME Shell to install the release of {label} for GNOME Shell "
                        f"{self.report.shell_version} over the installed one, which cannot run.")
        else:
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

        answer = result.first_value
        if result.ok and answer == 'successful':
            info = self.settled_info(uuid, name)
        else:
            info = self.current_info(uuid)
        state = state_of(info)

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
            if answer == 'successful' and state not in (STATE_ERROR, STATE_OUT_OF_DATE):
                self.halt(name, 'installed')
            return 'not-running'
        self.out(f"  Not installed: GNOME Shell answered with an error: {result.error_text}")
        if state == STATE_OUT_OF_DATE:
            self.out(f"  Its newest release does not support GNOME Shell {self.report.shell_version} "
                        f"yet. GNOME Shell can update it once the author publishes one.")
            return 'out-of-date'
        return 'failed'


def version_number(text: 'str'):
    """The int of a version part made of 1 to 6 ASCII digits, else None ('²', '٤' and a
    5000-digit run are not version numbers)."""
    if 0 < len(text) <= 6 and all(char in '0123456789' for char in text):
        return int(text)
    return None


def unpacks_with_unzip(shell_version: 'str') -> 'bool':
    """True when this GNOME Shell version unpacks a download with the 'unzip' command (before
    51.1; 51.1 and later use gnome-autoar). True too when the version cannot be read."""
    parts = shell_version.strip().split('.') if isinstance(shell_version, str) else []
    major = version_number(parts[0]) if parts else None
    if major is None:
        return True
    if major != 51:
        return major < 51
    minor = version_number(parts[1]) if len(parts) > 1 else None
    return not (minor is not None and minor >= 1)


RUNNING_OUTCOMES            = ('active', 'enabled', 'installed')
# What 'env_context.detect_own_session()' answers when the installer has a display of its own
# and does not run over ssh; any other answer means nobody could see a dialog.
OWN_SESSION_LOCAL_DISPLAY   = 'local_display'
OWN_SESSION_OVER_SSH        = 'over_ssh'


def is_present(info) -> 'bool':
    """True when the shell listed the extension (an info dict that is not empty)."""
    return isinstance(info, dict) and bool(info)


KIND_WINDOW_CONTEXT         = 'window context'
KIND_TRAY                   = 'tray icon'


class StepPlan:
    """What the step would change in the shell, worked out from the listing alone, before the
    user is asked. Each list holds (kind, name) pairs, the kind being KIND_WINDOW_CONTEXT or
    KIND_TRAY. 'switch_on': the installed extension that would be switched on first, for a kind
    none of which runs. 'install': the extension GNOME Shell would be asked to install first, for
    a kind with nothing to switch on. 'install_if_needed': for a kind with something to switch
    on, the extension that would be offered if that does not end up running. Whether an install
    shows a dialog in the end depends on 'unzip' and on extensions.gnome.org, which are looked at
    only after the user's answer, so the plan does not say."""

    def __init__(self):
        self.switch_on = []
        self.install = []
        self.install_if_needed = []

    def is_empty(self) -> 'bool':
        return not self.switch_on and not self.install


def window_context_running(listing: 'dict') -> 'list':
    """(UUID, name) of each window context extension the listing shows running, in list order."""
    return [(uuid, name) for uuid, name in WINDOW_CONTEXT_EXTENSIONS
            if is_present(listing.get(uuid)) and state_of(listing.get(uuid)) == STATE_ACTIVE]


def tray_running(listing: 'dict') -> 'list':
    """UUID of each known tray icon extension the listing shows running, in list order."""
    return [uuid for uuid in KNOWN_TRAY_EXTENSIONS
            if is_present(listing.get(uuid)) and state_of(listing.get(uuid)) == STATE_ACTIVE]


def plan_changes(listing: 'dict', window_context=True) -> 'StepPlan':
    """The plan for the listing: the same rules install_gnome_extensions() acts by, applied to
    what the shell listed, without calling anything. 'window_context' False: for the tray icon only."""
    plan = StepPlan()
    if window_context and not window_context_running(listing):
        switch = [name for uuid, name in WINDOW_CONTEXT_EXTENSIONS if can_switch_on(listing.get(uuid))]
        missing = [name for uuid, name in WINDOW_CONTEXT_EXTENSIONS if not is_present(listing.get(uuid))]
        if switch:
            plan.switch_on.append((KIND_WINDOW_CONTEXT, switch[0]))
            if missing:
                plan.install_if_needed.append((KIND_WINDOW_CONTEXT, missing[0]))
        elif missing:
            plan.install.append((KIND_WINDOW_CONTEXT, missing[0]))
    if not tray_running(listing):
        switch = [tray_name(uuid, listing.get(uuid)) for uuid in KNOWN_TRAY_EXTENSIONS
                    if can_switch_on(listing.get(uuid))]
        offer_info = listing.get(TRAY_EXTENSION[0])
        # Offered when it is missing, or over its installed copy when that one cannot run (as in
        # install_gnome_extensions(); one that is switched off is switched on, not offered)
        offered = not is_present(offer_info) or state_of(offer_info) in (STATE_ERROR, STATE_OUT_OF_DATE)
        offer = [(KIND_TRAY, tray_name(TRAY_EXTENSION[0], offer_info))] if offered else []
        if switch:
            plan.switch_on.append((KIND_TRAY, switch[0]))
            plan.install_if_needed.extend(offer)
        else:
            plan.install.extend(offer)
    return plan


# The oldest GNOME version that one of WINDOW_CONTEXT_EXTENSIONS has a release for
OLDEST_OTHERS_VERSION       = (3, 36)


def bridge_possible(shell_version: 'str', listing: 'dict') -> 'bool':
    """Whether one of the window context extensions could run until the login that starts Toshy's own:
    an installed one that can be switched on, or a GNOME version that is not too old for all of them.
    Whether there is a release for a new GNOME version is known only to extensions.gnome.org."""
    if any(can_switch_on(listing.get(uuid)) for uuid, _name in WINDOW_CONTEXT_EXTENSIONS):
        return True
    numbers = [version_number(part) for part in shell_version.strip().split('.')[:2]]
    return None in numbers or tuple(numbers) >= OLDEST_OTHERS_VERSION


def _window_context_part(step: '_Step', listing: 'dict', report: 'StepReport', out, bridge: 'bool'):
    """The acting part of install_gnome_extensions() for the window context extensions."""
    # Window context: one running is enough. When one of them runs, the others are left exactly as
    # they are (one the user switched off stays off). When none runs, the installed ones are
    # enabled in the order of WINDOW_CONTEXT_EXTENSIONS until one runs; only when none of them
    # runs are the missing ones offered, in that order, until one runs.
    if bridge:
        out("Window context extensions (one of them is enough until Toshy's own starts at the next login):")
    else:
        out("Window context extensions (Toshy needs one of them running on GNOME Wayland):")
    installed_wc = [(uuid, name) for uuid, name in WINDOW_CONTEXT_EXTENSIONS if is_present(listing.get(uuid))]
    missing_wc = [(uuid, name) for uuid, name in WINDOW_CONTEXT_EXTENSIONS if not is_present(listing.get(uuid))]
    active_wc = [(uuid, name) for uuid, name in installed_wc if state_of(listing.get(uuid)) == STATE_ACTIVE]
    running_name = ''
    left_alone = []
    if active_wc:
        for uuid, name in active_wc:
            report.outcomes[uuid] = step.ensure(uuid, name, listing.get(uuid))
        running_name = active_wc[0][1]
        left_alone = [(uuid, name) for uuid, name in installed_wc if (uuid, name) not in active_wc]
    else:
        for index, (uuid, name) in enumerate(installed_wc):
            report.outcomes[uuid] = step.ensure(uuid, name, listing.get(uuid))
            if report.outcomes[uuid] in RUNNING_OUTCOMES:
                running_name = name
                left_alone = installed_wc[index + 1:]
                break
    for uuid, name in left_alone:
        report.outcomes[uuid] = 'left-alone'
        out(f"  Leaving '{name}' ('{uuid}') as it is ({state_text(listing.get(uuid))}): "
            f"'{running_name}' is running, and Toshy needs only one window context extension.")
    not_needed = missing_wc if running_name else []
    if not running_name:
        for index, (uuid, name) in enumerate(missing_wc):
            report.outcomes[uuid] = step.ensure(uuid, name, None)
            if report.outcomes[uuid] in RUNNING_OUTCOMES:
                running_name = name
                not_needed = missing_wc[index + 1:]
                break
    if not_needed:
        names = ', '.join(f"'{name}'" for _uuid, name in not_needed)
        out(f"  Not asking for {names}: '{running_name}' is running, and Toshy needs only one "
            f"window context extension.")


def install_gnome_extensions(session_type: 'str', own_session: 'str', confirm, out=print, bus=None,
                                wait_s=DIALOG_WAIT_SECONDS, compat_checker=check_compatibility,
                                which=shutil.which, sleep=time.sleep,
                                unzip_by_full_path=False, window_context=True,
                                bridge=False) -> 'StepReport':
    """Make sure one window context extension and one tray icon extension run. When one of a
    kind runs, the others of that kind are left as they are; when none runs, the installed ones
    that are disabled are enabled in order until one runs, and then GNOME Shell is asked to install
    a missing one, with its dialog. Prints what it does with 'out'. 'session_type' is the detected
    session type, for the note on X11; 'own_session' is the answer of
    'env_context.detect_own_session()': unless it is 'local_display' (the installer has a display
    of its own and does not run over ssh), nothing is done to the shell, as nobody could answer a
    dialog. Nothing is done either when the shell says its extensions are switched off. Never
    raises for a missing tool or bus; the report says whether it ran. 'sleep' is time.sleep()
    (tests replace it). 'unzip_by_full_path' is True where the distro's GNOME Shell calls 'unzip'
    by its full path, so the 'unzip' on PATH does not matter (NixOS; the installer knows the
    distro). 'window_context' is False where none of the window context extensions here is needed,
    as Toshy's own runs: then they are neither shown nor changed. 'bridge' is True when one is
    needed only until the login that starts Toshy's own; on a GNOME that is too old for all of them
    that is the same as 'window_context' False.

    First it only looks: the shell's version, its main switch and its list of extensions, and
    prints which ones run. When that leaves something to switch on or install, it calls
    'confirm(switch_on, install, install_if_needed)' with the lists of a StepPlan, before any
    call that changes the shell, the 'unzip' check or the request to extensions.gnome.org; only
    a return of True goes ahead. Anything else leaves the shell as it is ('declined' in the
    report). With nothing to change, 'confirm' is not called. After a True answer the list is read
    again (the first one is kept when that fails), and the step acts on the list as it is then:
    with nothing left to change it says so and changes nothing, without asking again."""
    report = StepReport()

    def skip(reason):
        report.skip_reason = reason
        out(f"Not asking GNOME Shell to install extensions: {reason}.")
        return report

    if own_session != OWN_SESSION_LOCAL_DISPLAY:
        # Over ssh or on a TTY the session bus can still lead to the desktop's shell, whose
        # dialogs would then wait on a screen nobody here is looking at.
        if own_session == OWN_SESSION_OVER_SSH:
            seen = "the installer is running over ssh ('SSH_CONNECTION', 'SSH_CLIENT' or 'SSH_TTY' is set)"
        else:
            seen = ("the installer has no display of its own (neither 'WAYLAND_DISPLAY' nor 'DISPLAY' "
                    "is set, as on a TTY)")
        return skip(f"{seen}, so nobody here could answer GNOME Shell's dialogs. To get them, run "
                    f"the installer again from a terminal inside the GNOME session")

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

    # The Extensions app's main switch: when it is off, an install or enable still answers as
    # successful but nothing runs. Shells before 3.36 have no such property; then the step goes
    # on, and a 'successful' answer for an extension that does not run stops it (_Step.halt()).
    if bus.user_extensions_enabled().first_value is False:
        return skip("extensions are switched off in GNOME (the main switch in the Extensions app, or "
                    "the 'disable-user-extensions' setting). Switch them on and run the installer "
                    "again to get the extensions Toshy uses")

    listing = bus.list_extensions().first_value
    if not isinstance(listing, dict):
        return skip('GNOME Shell did not list its extensions')
    report.ran = True

    out(f"Checking the GNOME Shell extensions Toshy uses (GNOME Shell {shell_version}).")
    if bridge and not bridge_possible(shell_version, listing):
        window_context = False      # so that the user is not asked about something that cannot be had
    if window_context and session_type != 'wayland':
        out("  (Toshy needs a window context extension only in a Wayland session. One is offered "
            "now so that a Wayland login works too.)")
    running_wc = [name for _uuid, name in window_context_running(listing)]
    running_tray = [tray_name(uuid, listing.get(uuid)) for uuid in tray_running(listing)]
    if window_context:
        out(f"  Window context extension running: {quoted_names(running_wc) or 'none'}.")
    out(f"  Tray icon extension running: {quoted_names(running_tray) or 'none'}.")

    # Nothing is changed in the shell before the user has read what will happen and said so
    plan = plan_changes(listing, window_context)
    if not plan.is_empty():
        answer = confirm(list(plan.switch_on), list(plan.install), list(plan.install_if_needed))
        if answer is not True:
            report.declined = True
            report.window_context_active = bool(running_wc)
            report.window_context_names = running_wc
            report.tray_active = bool(running_tray)
            out("Leaving the GNOME Shell extensions as they are. To get them later, run the "
                "installer again.")
            return report
        # The prompt can wait for minutes, while the user may switch on or install an extension
        # in the Extensions app: act on the list as it is now (the first one when it cannot be read)
        fresh_listing = bus.list_extensions().first_value
        if isinstance(fresh_listing, dict):
            listing = fresh_listing
            if plan_changes(listing, window_context).is_empty():
                report.window_context_names = [name for _uuid, name in window_context_running(listing)]
                report.window_context_active = bool(report.window_context_names)
                report.tray_active = bool(tray_running(listing))
                if report.tray_active and (report.window_context_active or not window_context):
                    out("The extensions Toshy uses run now, so nothing is changed.")
                else:
                    out("The extensions changed while the question waited, and nothing is left to "
                        "switch on or install now, so nothing is changed.")
                return report

    step = _Step(bus, out, wait_s, report, compat_checker, which, sleep, unzip_by_full_path)

    if window_context:
        _window_context_part(step, listing, report, out, bridge)

    # Tray icon: one running is enough, and then nothing else is enabled or installed. When none
    # runs, the installed ones in KNOWN_TRAY_EXTENSIONS that are disabled are enabled in that order
    # until one runs; one that cannot run (out of date, error) does not count. When none ends up
    # running, TRAY_EXTENSION is offered with its dialog (over its installed copy when that one
    # cannot run; not when it is disabled and did not come up when enabled).
    out("Tray icon extension (shows the Toshy icon in the top bar):")
    present_tray = [uuid for uuid in KNOWN_TRAY_EXTENSIONS if is_present(listing.get(uuid))]
    active_tray = [uuid for uuid in present_tray if state_of(listing.get(uuid)) == STATE_ACTIVE]
    tray_active = False
    for uuid in (active_tray[:1] or present_tray):
        report.outcomes[uuid] = step.ensure(uuid, tray_name(uuid, listing.get(uuid)), listing.get(uuid))
        if report.outcomes[uuid] in RUNNING_OUTCOMES:
            tray_active = True
            break
    if not tray_active:
        offer_uuid = TRAY_EXTENSION[0]
        offer_info = listing.get(offer_uuid)
        offer_name = tray_name(offer_uuid, offer_info)
        if not is_present(offer_info):
            report.outcomes[offer_uuid] = step.ensure(offer_uuid, offer_name, None)
        elif state_of(offer_info) in (STATE_ERROR, STATE_OUT_OF_DATE):
            report.outcomes[offer_uuid] = step.offer(offer_uuid, offer_name,
                                                        f"'{offer_name}' ('{offer_uuid}')", reinstall=True)
        tray_active = report.outcomes.get(offer_uuid) in RUNNING_OUTCOMES

    if window_context:
        report.window_context_names = [name for uuid, name in WINDOW_CONTEXT_EXTENSIONS
                                        if report.outcomes.get(uuid) in RUNNING_OUTCOMES]
    else:
        report.window_context_names = running_wc
    report.window_context_active = bool(report.window_context_names)
    report.tray_active = tray_active
    return report


def quoted_names(names: 'list') -> 'str':
    """The names in single quotes, joined with commas; '' for an empty list."""
    return ', '.join(f"'{name}'" for name in names)


def tray_name(uuid: 'str', info) -> 'str':
    """The name the shell gives a tray icon extension, else the known name or the UUID."""
    if is_present(info) and isinstance(info.get('name'), str) and info['name'].strip():
        return info['name'].strip()
    return TRAY_EXTENSION[1] if uuid == TRAY_EXTENSION[0] else uuid


# End of file #
