#!/usr/bin/env python3
"""
tests/test_start_notice_ready.py

How the start notice judges "ready" (ReadyJudge, parse_devices, is_keymapper in
'scripts/toshy-start-notice.py'), one observation per look, as the per-start watcher did:

  - the journal rule waits for the keymapper's own line for the current main process (a held
    key keeps the keyboard open for looks before it comes), and never says ready without it;
  - it falls back to the devices rule when a journal read fails, or after three looks that
    show no line of the process at all;
  - the devices rule: a device other than the keymapper's own virtual ones held on two looks
    in a row with the same process; its own virtual node does not count; with its virtual
    keyboard not listed it waits; with nothing held, ready after KEYBOARDLESS_LOOKS looks;
  - the keymapper is told by its command line, never by a substring of a folder name.
"""
__version__ = '20261222'

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import TESTS_DIR     # noqa: E402
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import start_notice_scenes as scenes     # noqa: E402

notice = scenes.notice

DEVICES_BASE = (
    'I: Bus=0003 Vendor=248a Product=8266 Version=0111\n'
    'N: Name="Telink Wireless Receiver"\n'
    'P: Phys=usb-0000:00:1a.7-4/input0\n'
    'H: Handlers=sysrq kbd leds event4\n'
    'B: EV=120013\n'
    '\n'
    'I: Bus=0003 Vendor=248a Product=8266 Version=0111\n'
    'N: Name="Telink Wireless Receiver Mouse"\n'
    'H: Handlers=mouse0 event1\n'
    'B: EV=17\n'
    '\n'
)
VIRTUAL_BLOCK = (
    'I: Bus=0003 Vendor=0001 Product=0001 Version=0001\n'
    'N: Name="XWayKeyz (virtual) Keyboard"\n'
    'P: Phys=py-evdev-uinput\n'
    'H: Handlers=sysrq kbd mouse1 event14 rfkill \n'
    'B: EV=200007\n'
    '\n'
    'I: Bus=0003 Vendor=0001 Product=0001 Version=0001\n'
    'N: Name="XWayKeyz (virtual) Pointer"\n'
    'H: Handlers=mouse2 event15\n'
    '\n'
)


def seen(pid=4377, keymapper=True, listed=True, inputs=1, journal_ready=None,
         journal_any=None):
    observation = {'pid': pid, 'keymapper': keymapper, 'listed': listed, 'inputs': inputs}
    if journal_ready is not None or journal_any is not None:
        observation['journal_ready'] = journal_ready
        observation['journal_any'] = journal_any
    return observation


def _first_ready(judge, observations):
    """The 1-based look at which the judge says ready, or None; and its log lines."""
    lines = []
    for number, observation in enumerate(observations, start=1):
        ready, said = judge.judge(observation)
        lines += said
        if ready:
            return number, lines
    return None, lines


def test_journal_rule_waits_for_the_line():
    # A held key: the keyboard is open (the devices rule would say ready) for looks before
    # the line comes. Ready only at the line.
    looks = ([seen(journal_ready=False, journal_any=True)] * 3
             + [seen(inputs=2, journal_ready=False, journal_any=True)]
             + [seen(journal_ready=False, journal_any=True)] * 2
             + [seen(journal_ready=True)])
    assert _first_ready(notice.ReadyJudge('journal'), looks) == (7, [])
    # A mouse only (no keyboard to grab): the line still decides.
    looks = [seen(inputs=1, journal_ready=False, journal_any=True)] * 2 + [seen(
        journal_ready=True)]
    assert _first_ready(notice.ReadyJudge('journal'), looks)[0] == 3


def test_journal_rule_never_ready_without_the_line():
    looks = [seen(journal_ready=False, journal_any=True)] * 60
    judge = notice.ReadyJudge('journal')
    assert _first_ready(judge, looks) == (None, []) and judge.rule == 'journal'


def test_journal_rule_falls_back():
    for failed_read in (seen(journal_ready=None), seen(journal_ready=False, journal_any=None)):
        judge = notice.ReadyJudge('journal')
        number, lines = _first_ready(judge, [failed_read, seen(), seen()])
        assert judge.rule == 'devices' and number == 2, failed_read
        assert lines == ["the journal could not be read; judging 'ready' by the devices rule."]
    # Silent: three looks with no line of the process at all, then the devices rule.
    judge = notice.ReadyJudge('journal')
    looks = [seen(journal_ready=False, journal_any=False)] * 4
    number, lines = _first_ready(judge, looks)
    assert number == 3 and judge.rule == 'devices'
    assert lines == ["the journal shows nothing of the keymapper's process '4377'; judging "
                     "'ready' by the devices rule."]
    # A line in between starts the silent count again.
    judge = notice.ReadyJudge('journal')
    looks = ([seen(journal_ready=False, journal_any=False)] * 2
             + [seen(journal_ready=False, journal_any=True)]
             + [seen(journal_ready=False, journal_any=False)] * 2)
    assert _first_ready(judge, looks) == (None, []) and judge.rule == 'journal'


def test_devices_rule_ready_at_the_right_look():
    looks = [seen(inputs=0),                    # its own node only
             seen(inputs=0),                    # its virtual twice
             seen(listed=False, inputs=1),      # not listed: wait (counts start again)
             seen(inputs=1),                    # first look
             seen(inputs=1),                    # second: ready
             seen(inputs=1)]
    assert _first_ready(notice.ReadyJudge('devices'), looks)[0] == 5
    # A new main process starts the count again.
    looks = [seen(pid=4377), seen(pid=4401), seen(pid=4401)]
    assert _first_ready(notice.ReadyJudge('devices'), looks)[0] == 3
    # Not the keymapper (the start script before its 'exec'): never.
    looks = [seen(keymapper=False)] * 12
    assert _first_ready(notice.ReadyJudge('devices'), looks)[0] is None
    # Nothing held at all: ready after KEYBOARDLESS_LOOKS looks with the same process.
    looks = [seen(inputs=0)] * 12
    assert _first_ready(notice.ReadyJudge('devices'), looks)[0] == notice.KEYBOARDLESS_LOOKS


def test_parse_devices_and_own_nodes():
    nodes, listed = notice.parse_devices(DEVICES_BASE + VIRTUAL_BLOCK)
    assert nodes == {'event14', 'event15'} and listed
    nodes, listed = notice.parse_devices(DEVICES_BASE)
    assert nodes == set() and not listed
    # A name that only starts like the virtual keyboard's is not it.
    nodes, listed = notice.parse_devices(
        'N: Name="XWayKeyz (virtual) Keyboard 2"\nH: Handlers=event21\n\n')
    assert nodes == {'event21'} and not listed


def test_keymapper_command_lines():
    cases = {
        'venv': (['/home/u/.config/toshy/.venv/bin/python3',
                  '/home/u/.config/toshy/.venv/bin/xwaykeyz', '-w', '-c', 'cfg'], True),
        'nix': (['/nix/store/a1b2c3-python3-3.14.10/bin/python3.14',
                 '/nix/store/d4e5f6-xwaykeyz-1.32.1/bin/.xwaykeyz-wrapped', '-w'], True),
        'bare': (['xwaykeyz', '-w', '-c', 'cfg'], True),
        'wrapped': (['/usr/bin/python3', '/opt/bin/xwaykeyz-wrapped', '-w'], True),
        'store folder only': (['/nix/store/d4e5f6-xwaykeyz-1.32.1/bin/python3', '-w'], False),
        'fifth argument': (['/usr/bin/python3', '-X', 'dev', '-c', 'xwaykeyz'], False),
        'similar': (['/usr/bin/python3', '/usr/bin/xwaykeyz2'], False),
        'start script': (['/bin/bash', '/home/u/.config/toshy/app/scripts/tshysvc-config'], False),
    }
    for name, (cmdline, expected) in cases.items():
        assert notice.is_keymapper(cmdline) == expected, name

# End of File #
