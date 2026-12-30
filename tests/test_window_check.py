#!/usr/bin/env python3
"""
tests/test_window_check.py

Tests for 'toshy_common/window_check.py' (the 'toshy-window-check' command): that it follows the
focused window as Toshy's wlroots and COSMIC services do, that every window context method of the
keymapper has its words, what it advises for a compositor, and that a compositor that is missing,
silent or gone ends the command with a message. No real compositor is asked: the events come from
stand-in window handles, and the sockets are the test's own.

Runnable standalone (accumulates a score in main) and collectable by pytest.
"""
__version__ = '20261228'

import gc
import io
import os
import sys
import shutil
import struct
import socket
import tempfile
import weakref
import threading
import contextlib
import subprocess
import importlib.util

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from tests import test_wayland_dbus_service_values as services
from toshy_common import window_check
from toshy_common.env_context import EnvironmentContext
from toshy_common.window_check import COSMIC_INFO, COSMIC_METHOD, EXT_LIST, WLR_MANAGER, WLROOTS_METHOD

FOCUSED = struct.pack('I', 2)
MAXIMIZED = struct.pack('I', 0)

# (window, event, value), in an order that a compositor may send them in
EVENTS = [
    ('editor', 'toplevel', None), ('editor', 'state', FOCUSED), ('editor', 'app_id', 'org.edit'),
    ('editor', 'title', 'notes.txt'), ('mail', 'toplevel', None), ('mail', 'title', 'Inbox'),
    ('mail', 'state', MAXIMIZED + FOCUSED), ('editor', 'state', b''), ('mail', 'app_id', b'ma\xffil'),
    ('nameless', 'toplevel', None), ('nameless', 'state', FOCUSED), ('mail', 'title', 'Inbox (1)'),
    ('nameless', 'title', None), ('nameless', 'state', MAXIMIZED), ('editor', 'state', FOCUSED),
    ('editor', 'state', MAXIMIZED), ('editor', 'state', FOCUSED),
    ('mail', 'closed', None), ('mail', 'title', 'too late'),
    ('editor', 'title', 'tab\there'), ('mail', 'state', FOCUSED), ('editor', 'state', FOCUSED),
    ('editor', 'closed', None), ('nameless', 'state', FOCUSED),
]


class _Handle(services._StubHandle):
    destroyed = 0

    def destroy(self):
        self.destroyed += 1


class _CosmicInfo:
    """Gives each window the second handle, which has the 'state' event."""

    def __init__(self):
        self.state_handles = {}

    def get_cosmic_toplevel(self, handle):
        return self.state_handles.setdefault(handle.label, _Handle(f'cosmic {handle.label}'))


def _replay(on_toplevel, answer, cosmic_info=None):
    """The answer after each event."""
    handles, answers = {}, []
    for label, event, value in EVENTS:
        if event == 'toplevel':
            handles[label] = _Handle(label)
            on_toplevel(None, handles[label])
        else:
            source = handles[label]
            if event == 'state' and cosmic_info is not None:
                source = cosmic_info.state_handles[label]
            source.dispatcher[event](source, *([] if event == 'closed' else [value]))
        answers.append(answer())
    return answers, handles


def _tracker_answers(cosmic_info=None):
    tracker = window_check.WindowTracker(cosmic_info and cosmic_info.get_cosmic_toplevel)

    def answer():
        window = tracker.focused()
        return (window.app_id, window.title) if window else (None, None)

    answers, handles = _replay(tracker.on_toplevel, answer, cosmic_info)
    return answers, handles, tracker


def test_same_answers_as_the_services():
    service = services.wlroots
    client = service.WaylandClient()
    expected, _handles = _replay(client.handle_toplevel_event, lambda: tuple(
        None if text.startswith('ERR_') else text for text in (client.active_app_class, client.active_wdw_title)))
    answers, handles, tracker = _tracker_answers()
    assert answers == expected, list(zip(EVENTS, answers, expected))
    # The events do reach a named, a nameless and no window
    assert {('ma\ufffdil', 'Inbox'), ('org.edit', 'tab\there'), (None, None)} <= set(answers), answers
    assert [handles[label].destroyed for label in ('mail', 'editor', 'nameless')] == [1, 1, 0]
    assert len(tracker.windows) == 1

    service, info = services.cosmic, _CosmicInfo()
    client = service.WaylandClient()
    client.cosmic_protocol_ver, client.cosmic_toplvl_mgr = 2, info
    expected, _handles = _replay(client.handle_toplevel_event_v2, lambda: tuple(
        None if text.startswith('ERR_') else text for text in (client.active_app_class, client.active_wdw_title)),
        info)
    info = _CosmicInfo()
    answers, _handles, _tracker = _tracker_answers(info)
    assert answers == expected, list(zip(EVENTS, answers, expected))
    assert info.state_handles['mail'].destroyed == 1
    return True


def test_the_manager_is_kept():
    """pywayland's objects refer to themselves, and nothing in it keeps them."""
    manager = _Handle('manager')
    manager.itself = manager
    still_there = weakref.ref(manager)
    tracker = window_check.WindowTracker()
    tracker.follow(manager)
    del manager
    gc.collect()
    assert still_there() is not None and tracker.focused() is None
    return True


def test_text_is_exact_and_shows_hidden_characters():
    for text, shown in (('Ünï — it\'s "ok" \\d+', '\'Ünï — it\'s "ok" \\d+\''), ('', "''"), (None, '(none)'),
                        ('a\tb\x1b[31m\u200bc\xa0d', "'a\\tb\\x1b[31m\\u200bc\\xa0d'")):
        assert window_check.visible(text) == shown, (text, window_check.visible(text))
    return True


def test_window_titles_come_after_a_line_about_public_issues():
    class Compositor:
        def handle_events(self):
            raise window_check.StopAsked

    def follow(tracker):
        with contextlib.suppress(window_check.StopAsked):
            window_check.show_focused_window(Compositor(), tracker)

    _answers, _handles, tracker = _tracker_answers()
    window, = tracker.windows.values()
    window.title = 'Re: my secret'
    tracker.focused_handle, = tracker.windows
    for show in (window_check.print_windows, follow):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            show(tracker)
        warning, _gap, _heading, *shown = output.getvalue().split('\n')
        assert warning == window_check.PRIVACY_TEXT and 'public issue' in warning, output.getvalue()
        assert "'Re: my secret'" in ''.join(shown), output.getvalue()
    return True


def test_every_method_of_the_keymapper_has_its_words():
    try:
        from xwaykeyz.lib.window_context import WindowContextProviderInterface
    except ImportError:
        print('SKIP: xwaykeyz is not installed for this Python')
        return True
    methods = {window_check.keymapper_method(window_mgr) for session_type, window_mgr
                in WindowContextProviderInterface.get_all_supported_environments() if session_type == 'wayland'}
    # Toshy knows Cutefish's method before every keymapper release in use has it
    assert methods | {'Wl_Cutefish_WindowContext'} == set(window_check.METHOD_DESCRIPTIONS), methods
    assert window_check.keymapper_method('labwc') == WLROOTS_METHOD
    assert window_check.keymapper_method('cosmic-comp') == COSMIC_METHOD
    assert window_check.keymapper_method('obscurewm') is None
    return True


def test_which_protocol_is_followed():
    for offers, method, expected in (
            ({WLR_MANAGER: 3, EXT_LIST: 1}, None, WLR_MANAGER),
            ({COSMIC_INFO: 3, EXT_LIST: 1}, COSMIC_METHOD, COSMIC_INFO),
            ({COSMIC_INFO: 2, EXT_LIST: 1, WLR_MANAGER: 3}, COSMIC_METHOD, COSMIC_INFO),
            ({COSMIC_INFO: 2, EXT_LIST: 1, WLR_MANAGER: 3}, None, WLR_MANAGER),
            ({COSMIC_INFO: 1}, COSMIC_METHOD, COSMIC_INFO),
            ({COSMIC_INFO: 2}, COSMIC_METHOD, None),        # its windows come from the other protocol
            ({EXT_LIST: 1}, None, None),
            ({}, WLROOTS_METHOD, None)):
        assert window_check.usable_protocol(offers, method) == expected, (offers, method)
    return True


def test_verdict_and_the_settings_it_names():
    def judge(offers, method, desktop='obscure', window_mgr='obscurewm'):
        env_ctx = EnvironmentContext(SESSION_TYPE='wayland', DESKTOP_ENV=desktop, WINDOW_MGR=window_mgr)
        return window_check.verdict(env_ctx, offers, method)

    offered = {WLR_MANAGER: 3}
    for desktop, window_mgr, name in (('obscure', 'obscurewm', "'obscurewm'"),
                                        ('obscure', 'wm_unidentified_by_logic', "'obscure'"),
                                        ('none_detected', 'wm_unidentified_by_logic', None)):
        text, status = judge(offered, None, desktop, window_mgr)
        assert status == 0 and "OVERRIDE_WINDOW_MGR = 'wlroots'" in text, text
        assert ('wlroots_compositors' in text) == bool(name) and (name or '') in text, text
        assert 'unidentified' not in text and 'none_detected' not in text, text
    for offers, method, expected_status in ((offered, WLROOTS_METHOD, 0), ({}, 'Wl_KWin_WindowContext', 0),
                                            (offered, 'Wl_sway_WindowContext', 0), ({EXT_LIST: 1}, None, 1),
                                            ({}, WLROOTS_METHOD, 1), ({COSMIC_INFO: 2}, COSMIC_METHOD, 1)):
        text, status = judge(offers, method)
        assert status == expected_status, (offers, method, text)
        assert 'env_overrides' not in text, text
    return True


# Runs the command in a session it is told about, with short waits
COMMAND = """
import sys
sys.path.insert(0, sys.argv[1])
from toshy_common import window_check
from toshy_common.env_context import EnvironmentContext
window_check.ANSWER_LIMIT_SECS, window_check.ANSWER_NOTICE_SECS = 1.5, 0.3
window_check.detect_environment = lambda: EnvironmentContext(
    SESSION_TYPE=sys.argv[2], DESKTOP_ENV='obscure', WINDOW_MGR=sys.argv[3])
sys.exit(window_check.main(sys.argv[4:]))
"""


def _run_command(runtime_dir, session_type='wayland', window_mgr='obscurewm', **variables):
    run_env = {'PATH': '/usr/bin:/bin', 'HOME': runtime_dir, 'XDG_RUNTIME_DIR': runtime_dir,
                'PYTHONDONTWRITEBYTECODE': '1', **variables}
    options = ['--session'] if session_type == 'x11' else []        # the X server is not asked here
    result = subprocess.run([sys.executable, '-c', COMMAND, SHIPPED_DIR, session_type, window_mgr, *options],
                            cwd=runtime_dir, env=run_env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=30)
    assert 'Traceback' not in result.stderr, result.stderr
    return result.returncode, result.stdout, result.stderr


def test_no_compositor_to_ask():
    runtime_dir = tempfile.mkdtemp(prefix='toshy-wc-')
    try:
        status, _out, err = _run_command(runtime_dir)
        assert status == 2 and 'WAYLAND_DISPLAY' in err, err
        status, _out, err = _run_command(runtime_dir, WAYLAND_DISPLAY='wayland-gone')
        assert status == 2 and f"'{runtime_dir}/wayland-gone'" in err, err
        for session_type, window_mgr, expected in (('x11', 'openbox', 0), ('wayland', 'gamescope', 1)):
            status, _out, err = _run_command(runtime_dir, session_type, window_mgr, WAYLAND_DISPLAY='wayland-gone',
                                                DISPLAY=':77')
            assert (status, err) == (expected, ''), (session_type, window_mgr, err)
    finally:
        shutil.rmtree(runtime_dir)
    return True


def test_compositor_that_is_silent_or_hangs_up():
    if importlib.util.find_spec('pywayland') is None:
        print('SKIP: pywayland is not installed for this Python')
        return True
    runtime_dir = tempfile.mkdtemp(prefix='toshy-wc-')
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        listener.bind(os.path.join(runtime_dir, 'wayland-odd'))
        listener.listen(2)
        # Connections wait in the queue: nobody answers
        status, out, err = _run_command(runtime_dir, WAYLAND_DISPLAY='wayland-odd')
        assert status == 2 and 'Waiting for the compositor' in out and 'did not answer' in err, (out, err)
        listener.accept()[0].close()

        hang_up = threading.Thread(target=lambda: listener.accept()[0].close(), daemon=True)
        hang_up.start()
        status, _out, err = _run_command(runtime_dir, WAYLAND_DISPLAY='wayland-odd')
        assert status == 2 and 'closed the connection' in err, err
        hang_up.join(5)
    finally:
        listener.close()
        shutil.rmtree(runtime_dir)
    return True


def test_pywayland_that_cannot_receive_windows():
    old = {version: window_check.too_old_for_windows(version)
            for version in ('0.4.9', '0.4.17', '0.4.18', '0.4.19', '0.5', 'unknown')}
    assert [version for version in old if old[version]] == ['0.4.9', '0.4.17'], old
    return True


def main():
    tests = [
        test_same_answers_as_the_services,
        test_the_manager_is_kept,
        test_text_is_exact_and_shows_hidden_characters,
        test_window_titles_come_after_a_line_about_public_issues,
        test_every_method_of_the_keymapper_has_its_words,
        test_which_protocol_is_followed,
        test_verdict_and_the_settings_it_names,
        test_no_compositor_to_ask,
        test_compositor_that_is_silent_or_hangs_up,
        test_pywayland_that_cannot_receive_windows,
    ]
    passed = 0
    for test in tests:
        result = test()
        print(f"{'PASS' if result else 'FAIL'}: {test.__name__}")
        passed += bool(result)
    print(f'\n{passed}/{len(tests)} passed')
    return 0 if passed == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
