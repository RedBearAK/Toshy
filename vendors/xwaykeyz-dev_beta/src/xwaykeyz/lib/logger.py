import sys

VERBOSE = False
FLUSH = False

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


def debug(*args, ctx="DD"):
    if not VERBOSE:
        return

    # allow blank lines without context
    if len(args) == 0 or (len(args) == 1 and args[0] == ""):
        print("", flush=FLUSH)
        return
    print(f"({ctx})", *args, flush=FLUSH)


def warn(*args, ctx="WW"):
    print(f"({ctx})", *args, flush=FLUSH)


def error(*args, ctx="EE"):
    print(f"({ctx})", *args, flush=FLUSH)


def log(*args, ctx="--"):
    print(f"({ctx})", *args, flush=FLUSH)


def info(*args, ctx="--"):
    log(*args, ctx=ctx)
