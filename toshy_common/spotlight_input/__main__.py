#!/usr/bin/env python3
"""
toshy_common/spotlight_input/__main__.py

CLI diagnostic for Spotlight/input-switching shortcut discovery:
    python3 -m toshy_common.spotlight_input
(the same report is part of 'toshy-detector-check').
Shows slot resolution and the literal keymaps for BOTH arrangements.
"""
__version__ = '20261225'

import os
import sys
import argparse

from toshy_common.shortcut_detect import RecordingAPI, print_keymap_records
from toshy_common.spotlight_input.spli_defaults import SLOT_NAMES
from toshy_common.spotlight_input.spli_keymaps import setup_spotlight_input_keymaps
from toshy_common.spotlight_input.spli_resolver import resolve_outputs


def _detect_environment() -> 'EnvironmentContext':
    from toshy_common.env_context import detect_environment
    return detect_environment()


class _FakeCnfg:
    swap_spotlight_and_input = False


class _ReprKeyAttr:
    """Renders as Key.<NAME> in the literal keymap output."""

    def __init__(self, name_str):
        self._name_str = name_str

    def __repr__(self):
        return f'Key.{self._name_str}'


class _FakeKey:
    """Stand-in for the xwaykeyz Key enum in the recording namespace."""

    def __getattr__(self, name_str):
        return _ReprKeyAttr(name_str)


def run_report(env_ctx) -> int:
    """Print the full detection report for one environment (env_ctx, an
    EnvironmentContext). Called by main() here and by the generic
    toshy-detector-check dispatcher (python3 -m toshy_common.shortcut_detect)."""
    print()
    print('Toshy Spotlight/input shortcut discovery')
    print(f"  Environment: DESKTOP_ENV={env_ctx.DESKTOP_ENV!r}  DE_MAJ_VER={env_ctx.DE_MAJ_VER!r}  "
            f"WINDOW_MGR={env_ctx.WINDOW_MGR!r}  DISTRO_ID={env_ctx.DISTRO_ID!r}  "
            f"SESSION_TYPE={env_ctx.SESSION_TYPE!r}")
    print()

    results_dct = resolve_outputs(env_ctx)
    print('Slot resolution:')
    print(f'  {"slot".ljust(22)} {"status".ljust(11)} {"source".ljust(18)} '
            f'{"combo".ljust(20)} raw')
    print('  ' + '-' * 88)
    for slot_name in SLOT_NAMES:
        result = results_dct[slot_name]
        print(f'  {slot_name.ljust(22)} {result.status.ljust(11)} '
                f'{(result.source or "-").ljust(18)} '
                f'{(result.combo or "-").ljust(20)} {result.raw or "-"}')

    print()
    print('Generated keymaps (literal; base when= supplied by the config,')
    print('each arrangement additionally gated on cnfg.swap_spotlight_and_input):')
    api = RecordingAPI()
    ns_dct = api.namespace(
        DESKTOP_ENV=env_ctx.DESKTOP_ENV, DE_MAJ_VER=env_ctx.DE_MAJ_VER,
        WINDOW_MGR=env_ctx.WINDOW_MGR, DISTRO_ID=env_ctx.DISTRO_ID,
        iEF2NT=lambda: 'iEF2NT()', bind='bind', cnfg=_FakeCnfg(),
        Key=_FakeKey())
    setup_spotlight_input_keymaps(ns_dct, results_dct=results_dct)
    print_keymap_records(api.registered_lst)
    print()
    return 0


def main() -> int:
    prog_str = os.environ.get('TOSHY_LAUNCHER_NAME') or 'python3 -m toshy_common.spotlight_input'
    parser = argparse.ArgumentParser(
        prog=prog_str,
        description='Show detected launcher and input-switching shortcuts '
                    'and the keymaps Toshy would build from them.')
    parser.parse_args()

    # The report always shows the environment detected on this machine.
    env_ctx = _detect_environment()

    return run_report(env_ctx)


if __name__ == '__main__':
    from toshy_common.stdio_fence import harden_stdio
    harden_stdio()  # first, before any output: no message can raise UnicodeEncodeError
    sys.exit(main())

# End of file #
