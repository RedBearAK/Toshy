#!/usr/bin/env python3
"""
tests/test_wayland_dbus_service_values.py

Checks that the COSMIC and wlroots D-Bus services only ever answer GetActiveWindow with strings,
and do not keep a closed or unknown window as the answer. Each service script is loaded with stub
modules in place of dbus, GLib, pywayland, the xwaykeyz logger, the generated protocol modules and
the environment check, so no compositor, bus or pywayland is needed; the Wayland event handlers are
then called directly with the values a compositor (or a pywayland decoder) might hand them: str,
None, bytes with invalid UTF-8, a number. The write of the process name to '/proc/self/comm' and the
signal handlers are suppressed while a service loads.

Runnable standalone (accumulates a score in main) and collectable by pytest (each test asserts and
returns a bool).
"""
__version__ = '20261223'

import os
import sys
import types
import struct
import signal
import builtins
import importlib.util
import importlib.machinery

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from toshy_common.env_context import EnvironmentContext
from toshy_common import env_context as real_env_context

WLROOTS_PATH = os.path.join(SHIPPED_DIR, 'wlroots-dbus-service', 'toshy_wlroots_dbus_service.py')
COSMIC_PATH = os.path.join(SHIPPED_DIR, 'cosmic-dbus-service', 'toshy_cosmic_dbus_service.py')

ACTIVATED_STATE = struct.pack('I', 2)       # 'activated' is 2 in both protocols
MAXIMIZED_STATE = struct.pack('I', 0)
MINIMIZED_STATE = struct.pack('I', 1)


def _report(label_str: str, ok: bool) -> bool:
    print(f"  [{'ok  ' if ok else 'FAIL'}] {label_str}")
    return ok


def _finish(name_str: str, results_lst: 'list[bool]') -> bool:
    all_ok = all(results_lst)
    assert all_ok, f'{name_str}: {results_lst.count(False)} check(s) failed'
    return all_ok


def _module(name, **attributes):
    module = types.ModuleType(name)
    module.__dict__.update(attributes)
    return module


class _StubDBusObject:
    def __init__(self, *args, **kwargs):
        pass


class _StubEnvironmentInfo:
    def get_env_info(self):
        return {'SESSION_TYPE': 'wayland', 'DESKTOP_ENV': 'cosmic'}


def _stub_detect_environment():
    return EnvironmentContext(**_StubEnvironmentInfo().get_env_info())


class _StubHandle:
    """A Wayland proxy as the services use it: hashable, with a dispatcher table."""

    def __init__(self, label):
        self.label = label
        self.dispatcher = {}

    def __repr__(self):
        return f'<handle {self.label}>'


def _state_enum():
    activated = types.SimpleNamespace(value=2)
    return types.SimpleNamespace(state=types.SimpleNamespace(activated=activated))


def _stub_modules():
    handle_class = _state_enum()
    protocol_names = {
        'protocols.wlr_foreign_toplevel_management_unstable_v1.zwlr_foreign_toplevel_manager_v1': dict(
            ZwlrForeignToplevelManagerV1=object, ZwlrForeignToplevelManagerV1Proxy=object,
            ZwlrForeignToplevelHandleV1=handle_class),
        'protocols.cosmic_toplevel_info_unstable_v1.zcosmic_toplevel_info_v1': dict(
            ZcosmicToplevelInfoV1=object, ZcosmicToplevelInfoV1Proxy=object, ZcosmicToplevelHandleV1=handle_class),
        'protocols.ext_foreign_toplevel_list_v1.ext_foreign_toplevel_list_v1': dict(
            ExtForeignToplevelListV1=object, ExtForeignToplevelListV1Proxy=object, ExtForeignToplevelHandleV1=object),
    }
    modules = {
        'dbus': _module('dbus', SessionBus=lambda: None),
        'dbus.service': _module('dbus.service', Object=_StubDBusObject, BusName=lambda *a, **k: None,
                                method=lambda *a, **k: (lambda func: func)),
        'dbus.mainloop': _module('dbus.mainloop'),
        'dbus.mainloop.glib': _module('dbus.mainloop.glib', DBusGMainLoop=lambda **k: None),
        'dbus.exceptions': _module('dbus.exceptions', DBusException=Exception),
        'gi': _module('gi'),
        'gi.repository': _module('gi.repository', GLib=types.SimpleNamespace()),
        'pywayland': _module('pywayland'),
        'pywayland.client': _module('pywayland.client', Display=object),
        'xwaykeyz': _module('xwaykeyz'),
        'xwaykeyz.lib': _module('xwaykeyz.lib'),
        'xwaykeyz.lib.logger': _module('xwaykeyz.lib.logger', VERBOSE=False,
                                       debug=lambda *a, **k: None, error=lambda *a, **k: None),
        # The real names the companion gate imports, with detection replaced
        'toshy_common.env_context': _module('toshy_common.env_context',
                                            detect_environment=_stub_detect_environment,
                                            NONE_DETECTED=real_env_context.NONE_DETECTED,
                                            OwnProcessSnapshot=real_env_context.OwnProcessSnapshot,
                                            window_mgr_identified=real_env_context.window_mgr_identified),
    }
    for full_name, attributes in protocol_names.items():
        parts = full_name.split('.')
        for depth in range(1, len(parts)):
            modules.setdefault('.'.join(parts[:depth]), _module('.'.join(parts[:depth])))
        modules[full_name] = _module(full_name, **attributes)
    for name, module in modules.items():     # 'import dbus.service' then 'dbus.service.Object' needs the link
        parent, _, child = name.rpartition('.')
        if parent in modules:
            setattr(modules[parent], child, module)
    return modules


def _load_service(path, module_name):
    stubs = _stub_modules()
    saved_modules = {name: sys.modules.get(name) for name in stubs}
    saved_open, saved_signal, saved_path = builtins.open, signal.signal, list(sys.path)

    def open_without_comm(file, *args, **kwargs):
        if file == '/proc/self/comm':
            return saved_open(os.devnull, *args, **kwargs)
        return saved_open(file, *args, **kwargs)

    sys.modules.update(stubs)
    builtins.open = open_without_comm
    signal.signal = lambda *args: None
    try:
        loader = importlib.machinery.SourceFileLoader(module_name, path)
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        return module
    finally:
        builtins.open, signal.signal = saved_open, saved_signal
        sys.path[:] = saved_path
        for name, previous in saved_modules.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


wlroots = _load_service(WLROOTS_PATH, 'toshy_wlroots_dbus_service_under_test')
cosmic = _load_service(COSMIC_PATH, 'toshy_cosmic_dbus_service_under_test')


def _answer(service, client):
    service.wl_client = client
    return service.DBUS_Object(None, None, None).GetActiveWindow()


def _all_text(answer):
    return all(type(value) is str for value in answer.values())


def test_wlroots_values() -> bool:
    service = wlroots
    no_class, no_title = service.ERR_NO_WLR_APP_CLASS, service.ERR_NO_WLR_WDW_TITLE
    client = service.WaylandClient()
    alpha, bravo = _StubHandle('alpha'), _StubHandle('bravo')
    client.handle_toplevel_event(None, alpha)
    client.handle_app_id_change(alpha, 'alphaterm')
    client.handle_title_change(alpha, 'Alpha window')
    client.handle_state_change(alpha, ACTIVATED_STATE)
    first = _answer(service, client)
    client.handle_toplevel_event(None, bravo)
    client.handle_app_id_change(bravo, b'bad\xffclass')
    client.handle_title_change(bravo, None)
    client.handle_state_change(bravo, ACTIVATED_STATE)
    odd = _answer(service, client)
    client.handle_title_change(bravo, 7)
    number = _answer(service, client)
    stored_text = all(type(value) is str for info in client.wdw_handles_dct.values() for value in info.values())
    client.handle_window_closed(alpha)
    after_other_closed = _answer(service, client)
    client.handle_window_closed(bravo)
    after_active_closed = _answer(service, client)
    late_title_for_closed = client.handle_title_change(bravo, 'Late title') or _answer(service, client)
    client.active_app_class, client.active_wdw_title = None, b'raw\xfe'
    raw_state = _answer(service, client)
    # Losing activation: three windows, a fresh client
    placeholders = {'app_id': no_class, 'title': no_title}
    switch_client = service.WaylandClient()
    charlie, delta, echo = _StubHandle('charlie'), _StubHandle('delta'), _StubHandle('echo')
    for handle, app_id, title in ((charlie, 'charlieterm', 'Charlie window'),
                                  (delta, 'deltaedit', 'Delta notes'), (echo, 'echoview', 'Echo image')):
        switch_client.handle_toplevel_event(None, handle)
        switch_client.handle_app_id_change(handle, app_id)
        switch_client.handle_title_change(handle, title)
    switch_client.handle_state_change(charlie, MAXIMIZED_STATE + ACTIVATED_STATE)
    charlie_active = _answer(service, switch_client)
    switch_client.handle_state_change(charlie, b'')
    empty_for_active = _answer(service, switch_client)
    empty_cleared_handle = switch_client.active_handle is None
    switch_client.handle_state_change(delta, ACTIVATED_STATE)
    delta_active = _answer(service, switch_client)
    switch_client.handle_state_change(echo, b'')
    empty_for_other = _answer(service, switch_client)
    switch_client.handle_state_change(delta, MINIMIZED_STATE)
    minimized_active = _answer(service, switch_client)
    minimized_cleared_handle = switch_client.active_handle is None
    switch_client.handle_state_change(echo, ACTIVATED_STATE)
    switch_client.handle_state_change(charlie, ACTIVATED_STATE)
    switch_client.handle_state_change(echo, MAXIMIZED_STATE)
    late_deactivation = _answer(service, switch_client)
    late_kept_handle = switch_client.active_handle is charlie
    switch_client.handle_state_change(charlie, MAXIMIZED_STATE)
    maximized_active = _answer(service, switch_client)
    maximized_cleared_handle = switch_client.active_handle is None
    switch_client.handle_state_change(charlie, ACTIVATED_STATE + MAXIMIZED_STATE)
    reactivated = _answer(service, switch_client)
    results_lst = [
        _report('a good window is reported', first == {'app_id': 'alphaterm', 'title': 'Alpha window'}),
        _report('bytes with invalid UTF-8 and None become text and the placeholder',
                odd == {'app_id': 'bad\ufffdclass', 'title': no_title}),
        _report('a number as title becomes its text', number['title'] == '7'),
        _report('every stored app_id and title is a str', stored_text),
        _report('closing another window keeps the answer', after_other_closed == number),
        _report('closing the active window gives the placeholders, not the closed window',
                after_active_closed == {'app_id': no_class, 'title': no_title} and client.active_handle is None),
        _report('a late title for the closed window does not become the answer',
                late_title_for_closed == {'app_id': no_class, 'title': no_title}),
        _report('GetActiveWindow turns None and bytes in the active values into text',
                raw_state == {'app_id': no_class, 'title': 'raw\ufffd'}),
        _report('every answer is all str', all(_all_text(answer) for answer in
                (first, odd, number, after_other_closed, after_active_closed, raw_state))),
        _report('a window activated with maximized is reported',
                charlie_active == {'app_id': 'charlieterm', 'title': 'Charlie window'}),
        _report('an empty state array for the active window gives the placeholders',
                empty_for_active == placeholders and empty_cleared_handle),
        _report('an empty state array for another window keeps the answer',
                delta_active == {'app_id': 'deltaedit', 'title': 'Delta notes'} and empty_for_other == delta_active),
        _report('minimized without activated for the active window gives the placeholders',
                minimized_active == placeholders and minimized_cleared_handle),
        _report('a late deactivation of the old window keeps the newly activated one',
                late_deactivation == charlie_active and late_kept_handle),
        _report('maximized without activated for the active window gives the placeholders',
                maximized_active == placeholders and maximized_cleared_handle),
        _report('a window activated again after losing activation is reported',
                reactivated == charlie_active and switch_client.active_handle is charlie),
    ]
    return _finish('test_wlroots_values', results_lst)


class _StubCosmicManager:
    def get_cosmic_toplevel(self, foreign_handle):
        return _StubHandle(f'cosmic {foreign_handle.label}')


def _cosmic_window(client, label):
    foreign = _StubHandle(label)
    client.handle_toplevel_event_v2(None, foreign)
    cosmic_handle = next(key for key, value in client.cosmic_to_foreign_map.items() if value is foreign)
    return foreign, cosmic_handle


def test_cosmic_values() -> bool:
    service = cosmic
    no_class, no_title = service.ERR_NO_COSMIC_APP_CLASS, service.ERR_NO_COSMIC_WDW_TITLE
    client = service.WaylandClient()
    client.cosmic_protocol_ver = 2
    client.cosmic_toplvl_mgr = _StubCosmicManager()
    alpha, alpha_cosmic = _cosmic_window(client, 'alpha')
    client.handle_state_change(alpha_cosmic, ACTIVATED_STATE)
    before_names = _answer(service, client)
    client.handle_app_id_change(alpha, 'alphaterm')
    client.handle_title_change(alpha, 'Alpha window')
    first = _answer(service, client)
    bravo, bravo_cosmic = _cosmic_window(client, 'bravo')
    client.handle_app_id_change(bravo, None)
    client.handle_title_change(bravo, b'Caf\xe9 title')
    client.handle_state_change(bravo_cosmic, ACTIVATED_STATE)
    odd = _answer(service, client)
    client.handle_state_change(bravo_cosmic, MAXIMIZED_STATE)
    not_activated = _answer(service, client)
    not_activated_handle = client.active_foreign_handle
    stored_text = all(type(info[key]) is str for info in client.wdw_handles_dct.values()
                      for key in ('app_id', 'title'))
    client.handle_state_change(bravo_cosmic, ACTIVATED_STATE)
    bravo_again = _answer(service, client)
    unknown_error = ''
    try:
        client.handle_state_change(_StubHandle('unknown cosmic'), ACTIVATED_STATE)
    except Exception as error:
        unknown_error = f'{type(error).__name__}: {error}'
    unknown = _answer(service, client)
    client.handle_state_change(alpha_cosmic, ACTIVATED_STATE)
    back_to_alpha = _answer(service, client)
    client.handle_window_closed(bravo)
    after_other_closed = _answer(service, client)
    client.handle_window_closed(alpha)
    after_active_closed = _answer(service, client)
    client.active_app_class, client.active_wdw_title = None, b'raw\xfe'
    raw_state = _answer(service, client)
    # Losing activation: three windows, a fresh client
    placeholders = {'app_id': no_class, 'title': no_title}
    switch_client = service.WaylandClient()
    switch_client.cosmic_protocol_ver = 3
    switch_client.cosmic_toplvl_mgr = _StubCosmicManager()
    windows = {}
    for label, app_id, title in (('charlie', 'charlieterm', 'Charlie window'),
                                 ('delta', 'deltaedit', 'Delta notes'), ('echo', 'echoview', 'Echo image')):
        windows[label] = _cosmic_window(switch_client, label)
        switch_client.handle_app_id_change(windows[label][0], app_id)
        switch_client.handle_title_change(windows[label][0], title)
    (charlie, charlie_cosmic), (_, delta_cosmic), (_, echo_cosmic) = (
        windows['charlie'], windows['delta'], windows['echo'])
    switch_client.handle_state_change(charlie_cosmic, MAXIMIZED_STATE + ACTIVATED_STATE)
    charlie_active = _answer(service, switch_client)
    switch_client.handle_state_change(charlie_cosmic, b'')
    empty_for_active = _answer(service, switch_client)
    empty_cleared_handle = switch_client.active_foreign_handle is None
    switch_client.handle_state_change(delta_cosmic, ACTIVATED_STATE)
    delta_active = _answer(service, switch_client)
    switch_client.handle_state_change(echo_cosmic, b'')
    empty_for_other = _answer(service, switch_client)
    switch_client.handle_state_change(delta_cosmic, MINIMIZED_STATE)
    minimized_active = _answer(service, switch_client)
    minimized_cleared_handle = switch_client.active_foreign_handle is None
    switch_client.handle_state_change(echo_cosmic, ACTIVATED_STATE)
    switch_client.handle_state_change(charlie_cosmic, ACTIVATED_STATE)
    switch_client.handle_state_change(echo_cosmic, MAXIMIZED_STATE)
    late_deactivation = _answer(service, switch_client)
    late_kept_handle = switch_client.active_foreign_handle is charlie
    switch_client.handle_state_change(charlie_cosmic, MAXIMIZED_STATE)
    maximized_active = _answer(service, switch_client)
    maximized_cleared_handle = switch_client.active_foreign_handle is None
    switch_client.handle_state_change(charlie_cosmic, ACTIVATED_STATE + MAXIMIZED_STATE)
    reactivated = _answer(service, switch_client)
    reactivated_handle = switch_client.active_foreign_handle
    odd_length_errors = []
    for odd_bytes in (ACTIVATED_STATE[:3], MINIMIZED_STATE + b'\x02'):
        try:
            switch_client.handle_state_change(charlie_cosmic, odd_bytes)
        except Exception as error:
            odd_length_errors.append(f'{type(error).__name__}: {error}')
    odd_length = _answer(service, switch_client)
    odd_length_handle = switch_client.active_foreign_handle
    # Protocol version 1: one handle per window, the key of 'wdw_handles_dct'
    version_one_client = service.WaylandClient()
    version_one_client.cosmic_protocol_ver = 1
    foxtrot, golf, hotel = _StubHandle('foxtrot'), _StubHandle('golf'), _StubHandle('hotel')
    for handle, app_id, title in ((foxtrot, 'foxtrotmail', 'Foxtrot inbox'),
                                  (golf, 'golfcalc', b'Golf \xffsheet'), (hotel, 'hotelplay', 'Hotel video')):
        version_one_client.handle_toplevel_event_v1(None, handle)
        version_one_client.handle_app_id_change(handle, app_id)
        version_one_client.handle_title_change(handle, title)
    hooked_state = golf.dispatcher.get('state') == version_one_client.handle_state_change
    version_one_client.handle_state_change(foxtrot, ACTIVATED_STATE)
    one_foxtrot = _answer(service, version_one_client)
    one_foxtrot_handle = version_one_client.active_foreign_handle
    version_one_client.handle_state_change(golf, MAXIMIZED_STATE + ACTIVATED_STATE)
    one_golf = _answer(service, version_one_client)
    version_one_client.handle_state_change(golf, MINIMIZED_STATE)
    one_deactivated = _answer(service, version_one_client)
    one_deactivated_handle = version_one_client.active_foreign_handle
    version_one_client.handle_state_change(hotel, ACTIVATED_STATE)
    version_one_client.handle_window_closed(golf)
    one_other_closed = _answer(service, version_one_client)
    version_one_client.handle_window_closed(hotel)
    one_active_closed = _answer(service, version_one_client)
    one_closed_handle = version_one_client.active_foreign_handle
    results_lst = [
        _report('activated before app_id and title arrive: the placeholders, not None',
                before_names == {'app_id': no_class, 'title': no_title}),
        _report('app_id and title arriving afterwards update the answer',
                first == {'app_id': 'alphaterm', 'title': 'Alpha window'}),
        _report('None and bytes with invalid UTF-8 become the placeholder and text',
                odd == {'app_id': no_class, 'title': 'Caf\ufffd title'}),
        _report('maximized without activated for the active window gives the placeholders',
                not_activated == {'app_id': no_class, 'title': no_title} and not_activated_handle is None),
        _report('every stored app_id and title is a str', stored_text),
        _report('the window activated again after losing activation is reported', bravo_again == odd),
        _report('an unknown handle activated raises nothing', unknown_error == ''),
        _report('an unknown handle activated gives the placeholders, not the previous window',
                unknown == {'app_id': no_class, 'title': no_title}),
        _report('a known window activated again is reported', back_to_alpha == first),
        _report('closing another window keeps the answer', after_other_closed == first),
        _report('closing the active window gives the placeholders, not the closed window',
                after_active_closed == {'app_id': no_class, 'title': no_title}
                and client.active_foreign_handle is None),
        _report('GetActiveWindow turns None and bytes in the active values into text',
                raw_state == {'app_id': no_class, 'title': 'raw\ufffd'}),
        _report('every answer is all str', all(_all_text(answer) for answer in
                (before_names, first, odd, unknown, back_to_alpha, after_active_closed, raw_state))),
        _report('a window activated with maximized is reported',
                charlie_active == {'app_id': 'charlieterm', 'title': 'Charlie window'}),
        _report('an empty state array for the active window gives the placeholders',
                empty_for_active == placeholders and empty_cleared_handle),
        _report('an empty state array for another window keeps the answer',
                delta_active == {'app_id': 'deltaedit', 'title': 'Delta notes'} and empty_for_other == delta_active),
        _report('minimized without activated for the active window gives the placeholders',
                minimized_active == placeholders and minimized_cleared_handle),
        _report('a late deactivation of the old window keeps the newly activated one',
                late_deactivation == charlie_active and late_kept_handle),
        _report('maximized without activated for the active window gives the placeholders (second window set)',
                maximized_active == placeholders and maximized_cleared_handle),
        _report('a window activated again after losing activation is reported',
                reactivated == charlie_active and reactivated_handle is charlie),
        _report('state arrays of three and five bytes raise nothing', odd_length_errors == []),
        _report('state arrays of three and five bytes leave the answer unchanged',
                odd_length == charlie_active and odd_length_handle is charlie),
        _report('version 1: the state event is hooked to the handler', hooked_state),
        _report('version 1: an activated window is reported',
                one_foxtrot == {'app_id': 'foxtrotmail', 'title': 'Foxtrot inbox'}
                and one_foxtrot_handle is foxtrot),
        _report('version 1: another window activated with maximized is reported',
                one_golf == {'app_id': 'golfcalc', 'title': 'Golf \ufffdsheet'}),
        _report('version 1: minimized without activated for the active window gives the placeholders',
                one_deactivated == placeholders and one_deactivated_handle is None),
        _report('version 1: closing another window keeps the answer',
                one_other_closed == {'app_id': 'hotelplay', 'title': 'Hotel video'}),
        _report('version 1: closing the active window gives the placeholders',
                one_active_closed == placeholders and one_closed_handle is None),
    ]
    if unknown_error:
        print(f'    unknown handle raised: {unknown_error}')
    for odd_length_error in odd_length_errors:
        print(f'    a state array of invalid length raised: {odd_length_error}')
    return _finish('test_cosmic_values', results_lst)


def main() -> int:
    tests_lst = [
        test_wlroots_values,
        test_cosmic_values,
    ]
    results_lst = []
    for test in tests_lst:
        print(f'{test.__name__}:')
        try:
            results_lst.append(test())
        except AssertionError as error:
            print(f'  {error}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of File #
