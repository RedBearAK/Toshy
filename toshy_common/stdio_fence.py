__version__ = '20261213'

# Keeps the process's own stdout and stderr from raising UnicodeEncodeError.
#
# A string from outside the program (an environment value such as XDG_STATE_HOME, a path, a file's content,
# a process's command line, a compositor's reply, or exception text that embeds one of those) can hold bytes
# that are not valid UTF-8. Python carries them as lone surrogates, and print() or a logger writing to a
# UTF-8 stdout with the default 'strict' error handler then raises, which ends the program on a log line.
# Under the C/POSIX locale Python already uses 'surrogateescape' on stdout, which is why this hides in many
# containers; under a normal UTF-8 locale it raises.
#
# harden_stdio() is the fence every message goes through: each Toshy program calls it first thing, and it
# sets the error handler of sys.stdout and sys.stderr to 'backslashreplace', so such a string prints as
# '\udcff' instead of raising. The encoding is kept. A stream that cannot raise already is left alone.
#
# What it does not cover: values passed to subprocess arguments and file APIs round-trip through
# surrogateescape and never needed it; files a program opens itself, D-Bus strings and GUI labels are other
# sinks with their own rules; a strict encode done by hand would still raise.
#
# The installer imports this from the source tree before any venv exists, so it must keep to the standard
# library and parse and run under Python 3.6.

import io
import sys

# Handlers that cannot raise on an unencodable character; 'surrogateescape' is not one of them (it raises
# on a surrogate outside U+DC80..U+DCFF, and on any non-ASCII text under Python 3.6's ASCII C locale).
NON_RAISING_HANDLERS = ('backslashreplace', 'replace', 'ignore', 'namereplace', 'xmlcharrefreplace')


def _harden_stream(name):
    stream = getattr(sys, name, None)
    original = getattr(sys, '__' + name + '__', None)
    # None: started without one (a GUI from a launcher). Not the original object: replaced by someone
    # else (pytest's capture, a GUI's own redirect), and that replacement is not ours to change.
    if stream is None or stream is not original:
        return
    if not isinstance(stream, io.TextIOWrapper) or stream.closed:
        return
    if stream.errors in NON_RAISING_HANDLERS:
        return
    if hasattr(stream, 'reconfigure'):   # Python 3.7 and later
        stream.reconfigure(errors='backslashreplace')
        return
    # Python 3.6: no reconfigure(), so a new wrapper is built around the same buffer, with the same
    # encoding and buffering. The old wrapper is detached first, so it cannot close the shared buffer when
    # it is collected; sys.__stdout__ or sys.__stderr__ is pointed at the new one as well.
    encoding, line_buffering = stream.encoding, stream.line_buffering
    stream.flush()
    replacement = io.TextIOWrapper(stream.detach(), encoding=encoding, errors='backslashreplace',
                                   line_buffering=line_buffering)
    setattr(sys, name, replacement)
    setattr(sys, '__' + name + '__', replacement)


def harden_stdio():
    """Set the error handler of sys.stdout and sys.stderr to 'backslashreplace' unless the stream cannot
    raise already. Safe to call more than once, and with streams that are missing, closed or replaced."""
    for name in ('stdout', 'stderr'):
        try:
            _harden_stream(name)
        except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
            pass   # an odd stream stays as it was; the program must still start


# End of file #
