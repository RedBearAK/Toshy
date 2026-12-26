__version__ = '20261129'

# Workaround for two string decoding defects in pywayland, for the Toshy D-Bus services that read
# window information from a Wayland compositor (COSMIC and wlroots), and a helper that turns any
# value from a compositor into a string for D-Bus.
#
# pywayland 0.4.17 to 0.4.19 decode event strings in 'Message.c_to_arguments', which runs inside
# the cffi dispatcher callback. Two defects there raise, and the whole event is dropped, including
# the valid values in it (upstream issues flacjacket/pywayland#85 and #86):
# - a NULL 'allow-null' string raises, because the wl_argument union is tested for NULL instead
#   of its string pointer;
# - a string that is not valid UTF-8 raises, because it is decoded strictly. Such strings do
#   arrive: on sway 1.11 (wlroots 0.19.3) an invalid app ID from a native client, and an X11
#   window's Latin-1 'WM_NAME' through Xwayland, reach the client as raw bytes (an invalid title
#   from a native xdg client is rejected with a protocol error instead); cosmic-comp 1.11 was seen
#   to replace or convert such strings itself. Other compositors and versions were not measured,
#   so nothing here assumes how they behave.
# A dropped 'title' or 'app_id' event leaves the service answering with the old value.
#
# The probes below run a one-argument message through pywayland's own decoder, so each fix is
# switched on only when that defect is present, and a pywayland that has fixed it is left alone.
# The Polo window info helper on the 'polo-support' branch keeps its own self-contained copy of
# this code, because it may only load root-owned code.
#
# Nothing here imports pywayland at module level, so the module loads (and can be tested)
# without it.


def null_probe():
    pass


def null_string_decoding_broken(message_class, argument_class, argument_type, ffi):
    probe = message_class(null_probe, [argument_class(argument_type.String, nullable=True)], None)
    try:
        return probe.c_to_arguments(ffi.new('union wl_argument[]', 1)) != [None]
    except Exception:
        return True


INVALID_UTF8_PROBE = b'caf\xe9'   # Latin-1 'café', as an X11 'WM_NAME' may arrive through Xwayland


def invalid_utf8_decoding_broken(message_class, argument_class, argument_type, ffi):
    probe = message_class(null_probe, [argument_class(argument_type.String)], None)
    text = ffi.new('char[]', INVALID_UTF8_PROBE)
    slots = ffi.new('union wl_argument[]', 1)
    slots[0].s = text
    try:
        return probe.c_to_arguments(slots) != [INVALID_UTF8_PROBE.decode('utf-8', errors='replace')]
    except Exception:
        return True


def lenient_text_or_none(raw):
    """None when 'raw' is valid UTF-8 (pywayland's own decoder can take it), else the text with
    U+FFFD in place of each invalid sequence."""
    try:
        raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('utf-8', errors='replace')
    return None


# Only for a message with an affected string argument, the original decoder runs on a copy with an
# empty string in each such place, and None or the leniently decoded text is put back; every other
# message, every other argument type and every valid string go through pywayland's own code
# unchanged.
def install_string_decoding_workaround(message_class, string_type, ffi, fix_null=True, fix_invalid=True):
    original = message_class.c_to_arguments
    empty_string = ffi.new('char[]', b'')

    def c_to_arguments(self, args_ptr):
        replacements = {}
        for index, argument in enumerate(self.arguments):
            if argument.argument_type != string_type:
                continue
            pointer = args_ptr[index].s
            if pointer == ffi.NULL:
                if fix_null and argument.nullable:
                    replacements[index] = None
            elif fix_invalid:
                text = lenient_text_or_none(ffi.string(pointer))
                if text is not None:
                    replacements[index] = text
        if not replacements:
            return original(self, args_ptr)
        count = len(self.arguments)
        copy = ffi.new('union wl_argument[]', count)
        ffi.memmove(copy, args_ptr, ffi.sizeof('union wl_argument') * count)
        for index in replacements:
            copy[index].s = empty_string
        values = original(self, copy)
        if len(values) != count:
            raise RuntimeError(f"cannot place decoded strings back into message '{self.name}'")
        for index, value in replacements.items():
            values[index] = value
        return values

    message_class.c_to_arguments = c_to_arguments


class StringDecodingCheck:
    """What the start-up probe found in pywayland, and whether the workaround is active."""

    def __init__(self):
        self.pywayland_version = 'unknown'
        self.probe_error = ''
        self.null_broken = None
        self.invalid_broken = None
        self.installed = False
        self.works = None

    def run(self, message_class, argument_class, argument_type, ffi, apply_workaround=True):
        probe_args = (message_class, argument_class, argument_type, ffi)
        self.null_broken = null_string_decoding_broken(*probe_args)
        self.invalid_broken = invalid_utf8_decoding_broken(*probe_args)
        if (self.null_broken or self.invalid_broken) and apply_workaround:
            install_string_decoding_workaround(message_class, argument_type.String, ffi,
                                               fix_null=self.null_broken, fix_invalid=self.invalid_broken)
            self.installed = True
            self.works = not (null_string_decoding_broken(*probe_args)
                              or invalid_utf8_decoding_broken(*probe_args))
        return self

    def summary(self):
        prefix = f"pywayland '{self.pywayland_version}' string decoding:"
        if self.probe_error:
            return f"{prefix} could not be probed ('{self.probe_error}'), workaround not active"
        defects = []
        if self.null_broken:
            defects.append("'a NULL nullable string raises'")
        if self.invalid_broken:
            defects.append("'a string with invalid UTF-8 raises'")
        if not defects:
            return f"{prefix} no defects found, workaround not needed"
        found = f"{prefix} defects found: {', '.join(defects)}"
        if not self.installed:
            return f"{found}; workaround not active"
        if self.works:
            return f"{found}; workaround active"
        return f"{found}; workaround installed but the probe still fails, events with such strings may be dropped"


def check_and_fix_string_decoding(apply_workaround=True):
    """Probe the pywayland on the path, install the workaround for each defect found, and return
    the StringDecodingCheck (its summary() is the start-up log line). Never raises."""
    check = StringDecodingCheck()
    try:
        import pywayland
        from pywayland.protocol_core import message as message_module
        from pywayland import protocol_core
        check.pywayland_version = getattr(pywayland, '__version__', 'unknown')
        check.run(message_module.Message, protocol_core.Argument, protocol_core.ArgumentType,
                  pywayland.ffi, apply_workaround=apply_workaround)
    except Exception as probe_error:
        check.probe_error = f'{type(probe_error).__name__}: {probe_error}'
    return check


def text_or_placeholder(value, placeholder):
    """Always a str that D-Bus can send: None becomes 'placeholder', bytes are decoded with U+FFFD
    for invalid sequences, any other type goes through str(), and a str that cannot be encoded as
    UTF-8 (lone surrogates) gets its unencodable parts replaced."""
    if value is None:
        return placeholder
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode('utf-8', errors='replace')
    if not isinstance(value, str):
        try:
            value = str(value)
        except Exception:
            return placeholder
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        try:
            return value.encode('utf-8', errors='surrogateescape').decode('utf-8', errors='replace')
        except UnicodeEncodeError:
            return value.encode('utf-8', errors='replace').decode('utf-8')
    return value

# End of File #
