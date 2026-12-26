#!/usr/bin/env python3
"""
toshy_common/shortcut_detect/__main__.py

Generic detection check CLI (toshy-detector-check): dispatches to the
registered detection schemes' report functions. Run bare for a numbered
menu, pass a scheme name to run one directly, or --all for every scheme
(useful for pasting complete diagnostics into issue reports).

Adding a future detection scheme means one entry in _SCHEMES_LST here
plus a run_report() function in the feature package's __main__.
"""
__version__ = '20261213'

import os
import sys
import argparse


# (key, menu label) in menu order. Feature modules are imported lazily so
# a problem in one scheme cannot break checking the others.
_SCHEMES_LST = [
    ('screenshots',     'Screenshot shortcuts'),
    ('spotlight-input', 'Spotlight / input source switching'),
]


def _run_scheme(scheme_key: str, env_ctx) -> int:
    if scheme_key == 'screenshots':
        from toshy_common.screenshots.__main__ import run_report
        return run_report(env_ctx)
    elif scheme_key == 'spotlight-input':
        from toshy_common.spotlight_input.__main__ import run_report
        return run_report(env_ctx)
    print(f'Unknown detection scheme: {scheme_key}')
    return 1


def _detect_environment() -> 'EnvironmentContext':
    from toshy_common.env_context import detect_environment
    return detect_environment()


def _menu_choice() -> 'list[str]':
    """Interactive numbered menu; returns the chosen scheme key(s)."""
    print()
    print('Toshy shortcut detection check')
    print()
    for idx, (_, label_str) in enumerate(_SCHEMES_LST, start=1):
        print(f'  {idx}) {label_str}')
    print(f'  a) All of the above')
    print()
    try:
        choice_str = input('Check which detection scheme? ').strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        sys.exit(1)

    if choice_str == 'a':
        return [key for key, _ in _SCHEMES_LST]
    try:
        choice_idx = int(choice_str)
        return [_SCHEMES_LST[choice_idx - 1][0]]
    except (ValueError, IndexError):
        print(f'Not a valid choice: {choice_str!r}')
        sys.exit(1)


def main() -> int:
    prog_str = os.environ.get('TOSHY_LAUNCHER_NAME') or 'python3 -m toshy_common.shortcut_detect'
    scheme_keys_lst = [key for key, _ in _SCHEMES_LST]
    parser = argparse.ArgumentParser(
        prog=prog_str,
        description='Show detected native shortcuts and the keymaps Toshy '
                    'would build from them, per detection scheme.')
    parser.add_argument('--version', action='version',
                        version=f'{prog_str} version {__version__}')
    parser.add_argument('scheme', nargs='?', choices=scheme_keys_lst, default=None,
                        help='detection scheme to check (omit for a menu)')
    parser.add_argument('--all', action='store_true', dest='run_all',
                        help='run every detection scheme')
    args = parser.parse_args()

    # The report always shows the environment detected on this machine.
    env_ctx = _detect_environment()

    if args.run_all:
        # Identify the tool version in the full dump, since --all output
        # is what lands in issue reports.
        print(f'\n{prog_str} version {__version__} (--all)')
        chosen_keys_lst = scheme_keys_lst
    elif args.scheme is not None:
        chosen_keys_lst = [args.scheme]
    else:
        chosen_keys_lst = _menu_choice()

    rc = 0
    for idx, scheme_key in enumerate(chosen_keys_lst):
        if idx:
            print()
            print('=' * 78)
        rc |= _run_scheme(scheme_key, env_ctx)
    return rc


if __name__ == '__main__':
    from toshy_common.stdio_fence import harden_stdio
    harden_stdio()  # first, before any output: no message can raise UnicodeEncodeError
    sys.exit(main())

# End of file #
