import os
import sys

VERBOSE = False
FLUSH = False

# Names of the streams found dead ('stdout', 'stderr'): a pipe whose reader has gone (a desktop
# session's log pipe after logout), a closed terminal. The logger writes nothing more to them.
DEAD_STREAMS = set()

# Handlers that cannot raise on an unencodable character; 'surrogateescape' is not one of them (it raises
# on a surrogate outside U+DC80..U+DCFF).
NON_RAISING_HANDLERS = ("backslashreplace", "replace", "ignore", "namereplace", "xmlcharrefreplace")


def harden_stdio():
    """Keep print() and this logger from raising UnicodeEncodeError, whatever reaches a message.

    A window title, a compositor's reply, an environment value or a path can hold bytes that are not
    valid UTF-8; Python carries them as lone surrogates, and writing one to a UTF-8 stdout with the
    default 'strict' handler raises (under the C locale Python uses 'surrogateescape', so it hides there).
    This sets the error handler of sys.stdout and sys.stderr to 'backslashreplace', so such text prints
    as '\\udcff'; the encoding is kept. The keymapper calls it first thing in cli.main(). Streams that are
    missing, closed, not the original ones (replaced by pytest or a host program) or already unable to
    raise are left alone, and calling it again changes nothing.

    Not covered: values passed to subprocess or file APIs (they round-trip through surrogateescape),
    files the program opens itself, and a strict encode done by hand.
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None or stream is not getattr(sys, f"__{name}__", None):
            continue
        if getattr(stream, "errors", None) in NON_RAISING_HANDLERS or not hasattr(stream, "reconfigure"):
            continue
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, OSError, ValueError):
            pass   # an odd stream stays as it was; the keymapper must still start


def _retire_stream(name):
    """Stop writing to a dead stream and point its file descriptor at /dev/null.

    The logger skips the stream from then on, so a dead pipe costs nothing per key. Writes that do not
    come through the logger (a plain print(), a traceback, the flush at interpreter exit, which would
    turn exit status 0 into 120) then go to /dev/null instead of failing. Only the original stream's
    descriptor is redirected; a replaced stream (pytest, a host program) is only skipped.
    """
    DEAD_STREAMS.add(name)
    stream = getattr(sys, name, None)
    if stream is None or stream is not getattr(sys, f"__{name}__", None):
        return
    try:
        devnull_fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull_fd, stream.fileno())
        finally:
            os.close(devnull_fd)
        stream.flush()   # the text still held for the dead pipe goes to /dev/null now
    except (AttributeError, OSError, ValueError):
        pass   # nothing more to do; the logger skips the stream either way


def safe_print(*args, flush=False):
    """print() to stdout that does not raise into the caller when stdout is dead.

    On the first failed write the stream is retired (see _retire_stream) and later calls print nothing.
    A full non-blocking pipe drops the message and keeps the stream. The text is built before the
    write, so an argument that fails to format raises to the caller and leaves the stream in use
    (the same bytes as print(*args): one space between arguments, a newline at the end).
    UnicodeEncodeError still raises: harden_stdio() is the fence for that.
    """
    if "stdout" in DEAD_STREAMS:
        return
    text = " ".join(str(arg) for arg in args)
    try:
        print(text, flush=flush)
    except UnicodeError:
        raise
    except BlockingIOError:
        pass
    except (OSError, ValueError):
        _retire_stream("stdout")


def settle_streams():
    """Flush stdout and stderr before an exit, retiring either one that is dead, so the interpreter's
    own flush at exit cannot fail on a dead stream. A full non-blocking pipe is kept, and its flush
    at exit can still fail. Does not raise."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        try:
            stream.flush()
        except BlockingIOError:
            pass
        except (OSError, ValueError):
            _retire_stream(name)


def debug(*args, ctx="DD"):
    if not VERBOSE:
        return

    # allow blank lines without context
    if len(args) == 0 or (len(args) == 1 and args[0] == ""):
        safe_print("", flush=FLUSH)
        return
    safe_print(f"({ctx})", *args, flush=FLUSH)


def warn(*args, ctx="WW"):
    safe_print(f"({ctx})", *args, flush=FLUSH)


def error(*args, ctx="EE"):
    safe_print(f"({ctx})", *args, flush=FLUSH)


def log(*args, ctx="--"):
    safe_print(f"({ctx})", *args, flush=FLUSH)


def info(*args, ctx="--"):
    log(*args, ctx=ctx)


# End of file #
