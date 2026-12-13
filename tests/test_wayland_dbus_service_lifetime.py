#!/usr/bin/env python3
"""
tests/test_wayland_dbus_service_lifetime.py

Checks that the wlroots and COSMIC D-Bus services keep their window state equal to the compositor's
protocol objects: a closed window's handles are destroyed (once, in the order the protocols ask),
events queued behind 'closed' do not bring a window back, and a failure to destroy is logged with
the window's identity in a form that encodes under a strict UTF-8 logger.

The services are loaded with the stub modules of 'test_wayland_dbus_service_values.py' (no
compositor, bus or pywayland), each under its own module name so the logger can be replaced here
without touching the copies that file uses. Handlers are called directly with stub handles that
record their 'destroy' calls.

Runnable standalone and collectable by pytest (each test asserts and returns a bool).
"""
__version__ = '20261213'

import os
import sys

sys.dont_write_bytecode = True

REPO_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, REPO_DIR)

from tests.test_wayland_dbus_service_values import (
    ACTIVATED_STATE, MAXIMIZED_STATE, MINIMIZED_STATE, WLROOTS_PATH, COSMIC_PATH,
    _StubHandle, _load_service, _report, _finish, _answer,
)


class _StrictLog:
    """Logger stand-in that encodes each message strictly, as a UTF-8 terminal or journal would."""

    def __init__(self):
        self.messages = []

    def __call__(self, message, *args, **kwargs):
        message.encode('utf-8')
        self.messages.append(message)


class _RecordingHandle(_StubHandle):
    """A stub handle that records its 'destroy' calls in a list shared by the test."""

    def __init__(self, label, destroy_log, fail_with=None):
        super().__init__(label)
        self.destroy_log = destroy_log
        self.fail_with = fail_with

    def destroy(self):
        self.destroy_log.append(self.label)
        if self.fail_with is not None:
            raise self.fail_with


class _RecordingCosmicManager:
    def __init__(self, destroy_log):
        self.destroy_log = destroy_log
        self.requested = []

    def get_cosmic_toplevel(self, foreign_handle):
        self.requested.append(foreign_handle.label)
        return _RecordingHandle(f'cosmic {foreign_handle.label}', self.destroy_log)


class _StubInterface:
    """A generated interface class as the services use it: a name and the version it implements."""

    def __init__(self, name, version):
        self.name = name
        self.version = version


class _StubRegistry:
    """Records each bind and returns a stub proxy with a dispatcher table."""

    def __init__(self):
        self.binds = []

    def bind(self, id_, interface, version):
        self.binds.append((interface.name, version))
        return _StubHandle(f'{interface.name} v{version}')


class _StubDisplay:
    """Runs the queued callbacks on roundtrip(), as the events a compositor sends in reply would."""

    def __init__(self):
        self.pending = []
        self.roundtrips = 0

    def roundtrip(self):
        self.roundtrips += 1
        queued, self.pending = self.pending, []
        for callback in queued:
            callback()


def _without_kickstart(service):
    started = []
    service.subprocess = type('StubSubprocess', (), {
        'Popen': staticmethod(lambda *args, **kwargs: started.append(args)),
        'CalledProcessError': RuntimeError})
    return started


def _fresh(path, module_name):
    service = _load_service(path, module_name)
    service.error = _StrictLog()
    service.debug = _StrictLog()
    return service


def test_wlroots_destroy_on_closed() -> bool:
    service = _fresh(WLROOTS_PATH, 'toshy_wlroots_dbus_service_lifetime_test')
    placeholders = {'app_id': service.ERR_NO_WLR_APP_CLASS, 'title': service.ERR_NO_WLR_WDW_TITLE}
    destroyed = []
    client = service.WaylandClient()
    kilo, lima, mike, november = (_RecordingHandle(label, destroyed) for label in ('kilo', 'lima', 'mike', 'november'))
    oscar = _RecordingHandle('oscar', destroyed, fail_with=RuntimeError('proxy gone \udcff'))
    for handle, app_id, title in ((kilo, 'kiloterm', 'Kilo shell'), (lima, 'limaview', 'Lima photo'),
                                  (mike, 'mikemail', 'Mike inbox'), (november, 'novplayer', 'November song'),
                                  (oscar, b'oscar\xffapp', 'Oscar \udcfe title')):
        client.handle_toplevel_event(None, handle)
        client.handle_app_id_change(handle, app_id)
        client.handle_title_change(handle, title)
    client.handle_state_change(mike, ACTIVATED_STATE)
    client.handle_state_change(mike, b'')
    client.handle_state_change(kilo, MAXIMIZED_STATE + ACTIVATED_STATE)
    # lima is never activated and is closed twice by a misbehaving compositor, kilo closes while active
    client.handle_window_closed(lima)
    client.handle_window_closed(kilo)
    after_active_closed = _answer(service, client)
    client.handle_window_closed(lima)
    client.handle_state_change(november, ACTIVATED_STATE)
    november_active = _answer(service, client)
    # mike closes, then events already queued behind 'closed' are dispatched for it
    client.handle_window_closed(mike)
    client.handle_title_change(mike, 'Mike late title')
    client.handle_app_id_change(mike, 'mikemail-late')
    after_late_names = _answer(service, client)
    client.handle_state_change(mike, ACTIVATED_STATE)
    after_late_activated = _answer(service, client)
    late_left_no_active = client.active_handle is None
    errors_before_failure = list(service.error.messages)
    client.handle_state_change(oscar, ACTIVATED_STATE)
    client.handle_window_closed(oscar)
    failure_messages = service.error.messages[len(errors_before_failure):]
    results_lst = [
        _report('each closed handle is destroyed once, an open one not at all',
                sorted(destroyed) == ['kilo', 'lima', 'mike', 'oscar']),
        _report('closing the active window gives the placeholders', after_active_closed == placeholders),
        _report('a window activated after the closes is reported',
                november_active == {'app_id': 'novplayer', 'title': 'November song'}),
        _report('late title and app_id for a closed window do not bring back its entry',
                mike not in client.wdw_handles_dct and after_late_names == november_active),
        _report('a late activated state for a closed window gives the placeholders and no active handle',
                after_late_activated == placeholders and late_left_no_active),
        _report('nothing is logged as an error for closes and late events', errors_before_failure == []),
        _report('a destroy that raises still removes the window and clears the answer',
                oscar not in client.wdw_handles_dct and client.active_handle is None
                and _answer(service, client) == placeholders),
        _report('a destroy that raises is logged once, with app_id and title escaped',
                len(failure_messages) == 1 and "'oscar\\ufffdapp'" in failure_messages[0]
                and "'Oscar \\ufffd title'" in failure_messages[0] and "'proxy gone \\udcff'" in failure_messages[0]),
        _report('only the open window is left', list(client.wdw_handles_dct) == [november]),
    ]
    return _finish('test_wlroots_destroy_on_closed', results_lst)


def test_cosmic_destroy_on_closed() -> bool:
    service = _fresh(COSMIC_PATH, 'toshy_cosmic_dbus_service_lifetime_test')
    placeholders = {'app_id': service.ERR_NO_COSMIC_APP_CLASS, 'title': service.ERR_NO_COSMIC_WDW_TITLE}
    destroyed = []
    # Version 2: a foreign handle and a COSMIC extension handle per window
    client = service.WaylandClient()
    client.cosmic_protocol_ver = 2
    client.cosmic_toplvl_mgr = _RecordingCosmicManager(destroyed)
    windows = {}
    for label, app_id, title in (('papa', 'papaterm', 'Papa shell'), ('quebec', 'quebecdocs', 'Quebec draft'),
                                 ('romeo', 'romeocalc', 'Romeo sums'), ('sierra', 'sierrachat', 'Sierra room')):
        foreign = _RecordingHandle(label, destroyed)
        client.handle_toplevel_event_v2(None, foreign)
        client.handle_app_id_change(foreign, app_id)
        client.handle_title_change(foreign, title)
        cosmic_handle = client.wdw_handles_dct[foreign]['cosmic_handle']
        windows[label] = (foreign, cosmic_handle)
    client.handle_state_change(windows['romeo'][1], ACTIVATED_STATE)
    client.handle_window_closed(windows['quebec'][0])
    client.handle_window_closed(windows['romeo'][0])
    after_active_closed = _answer(service, client)
    client.handle_window_closed(windows['quebec'][0])
    client.handle_state_change(windows['sierra'][1], ACTIVATED_STATE)
    sierra_active = _answer(service, client)
    client.handle_window_closed(windows['papa'][0])
    client.handle_title_change(windows['papa'][0], 'Papa late title')
    client.handle_app_id_change(windows['papa'][0], 'papaterm-late')
    client.handle_state_change(windows['papa'][1], MINIMIZED_STATE)
    after_late = _answer(service, client)
    version_two_order = list(destroyed)
    version_two_left = (list(client.wdw_handles_dct) == [windows['sierra'][0]]
                        and list(client.cosmic_to_foreign_map) == [windows['sierra'][1]])
    # Version 1: one COSMIC handle per window, the key of the window list
    destroyed.clear()
    one_client = service.WaylandClient()
    one_client.cosmic_protocol_ver = 1
    tango, uniform, victor = (_RecordingHandle(label, destroyed) for label in ('tango', 'uniform', 'victor'))
    for handle, app_id, title in ((tango, 'tangoplay', 'Tango video'), (uniform, 'uniformedit', b'Uniform \xfenotes'),
                                  (victor, 'victorweb', 'Victor page')):
        one_client.handle_toplevel_event_v1(None, handle)
        one_client.handle_app_id_change(handle, app_id)
        one_client.handle_title_change(handle, title)
    one_client.handle_state_change(victor, ACTIVATED_STATE)
    one_client.handle_window_closed(victor)
    one_after_active_closed = _answer(service, one_client)
    one_client.handle_window_closed(tango)
    one_client.handle_window_closed(tango)
    one_client.handle_title_change(tango, 'Tango late title')
    results_lst = [
        _report('version 2: the COSMIC handle is destroyed before the foreign handle, once per window',
                version_two_order == ['cosmic quebec', 'quebec', 'cosmic romeo', 'romeo', 'cosmic papa', 'papa']),
        _report('version 2: closing the active window gives the placeholders', after_active_closed == placeholders),
        _report('version 2: a window activated after the closes is reported',
                sierra_active == {'app_id': 'sierrachat', 'title': 'Sierra room'}),
        _report('version 2: late events for a closed window change neither the answer nor the lists',
                after_late == sierra_active and version_two_left),
        _report('version 1: each closed handle is destroyed once', destroyed == ['victor', 'tango']),
        _report('version 1: closing the active window gives the placeholders', one_after_active_closed == placeholders),
        _report('version 1: a late title does not bring back a closed window',
                list(one_client.wdw_handles_dct) == [uniform]),
        _report('nothing is logged as an error', service.error.messages == []),
    ]
    return _finish('test_cosmic_destroy_on_closed', results_lst)


def test_bind_version_clamp() -> bool:
    wlroots = _fresh(WLROOTS_PATH, 'toshy_wlroots_dbus_service_clamp_test')
    wlroots.ZwlrForeignToplevelManagerV1 = _StubInterface('zwlr_foreign_toplevel_manager_v1', 3)
    _without_kickstart(wlroots)
    wlroots_bound = []
    for advertised in (2, 3, 5):
        client = wlroots.WaylandClient()
        registry = _StubRegistry()
        client.handle_registry_global(registry, 41, 'zwlr_foreign_toplevel_manager_v1', advertised)
        wlroots_bound.append(registry.binds)
    cosmic = _fresh(COSMIC_PATH, 'toshy_cosmic_dbus_service_clamp_test')
    cosmic.ZcosmicToplevelInfoV1 = _StubInterface('zcosmic_toplevel_info_v1', 2)
    cosmic.ExtForeignToplevelListV1 = _StubInterface('ext_foreign_toplevel_list_v1', 1)
    cosmic_bound, cosmic_versions = [], []
    for info_advertised, list_advertised in ((1, 1), (2, 1), (4, 3)):
        client = cosmic.WaylandClient()
        client.display = _StubDisplay()
        registry = _StubRegistry()
        client.handle_registry_global(registry, 7, 'ext_foreign_toplevel_list_v1', list_advertised)
        client.handle_registry_global(registry, 9, 'zcosmic_toplevel_info_v1', info_advertised)
        cosmic_bound.append(registry.binds)
        cosmic_versions.append(client.cosmic_protocol_ver)
    results_lst = [
        _report('wlroots: an advertised version below, equal to and above the module binds 2, 3 and 3',
                wlroots_bound == [[('zwlr_foreign_toplevel_manager_v1', 2)], [('zwlr_foreign_toplevel_manager_v1', 3)],
                                  [('zwlr_foreign_toplevel_manager_v1', 3)]]),
        _report('COSMIC: the info manager binds 1, 2 and 2 for advertised 1, 2 and 4',
                [binds[1] for binds in cosmic_bound] == [('zcosmic_toplevel_info_v1', 1), ('zcosmic_toplevel_info_v1', 2),
                                                         ('zcosmic_toplevel_info_v1', 2)]),
        _report('COSMIC: the foreign toplevel list binds 1 for advertised 1 and 3',
                [binds[0] for binds in cosmic_bound] == [('ext_foreign_toplevel_list_v1', 1)] * 3),
        _report('COSMIC: the protocol version the handlers follow is the bound one', cosmic_versions == [1, 2, 2]),
    ]
    return _finish('test_bind_version_clamp', results_lst)


def main():
    tests = [test_wlroots_destroy_on_closed, test_cosmic_destroy_on_closed, test_bind_version_clamp]
    passed = 0
    for test in tests:
        print(f'{test.__name__}:')
        try:
            passed += bool(test())
        except AssertionError as assert_err:
            print(f'  {assert_err}')
    print(f'{passed} of {len(tests)} tests passed')
    return 0 if passed == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
