#!/usr/bin/env python3
"""
tests/test_versions_script_listing.py

Checks that 'scripts/toshy_versions.py' (the 'toshy-versions' command) lists the module
'toshy_common/cosmic_xkb_config.py' with the version the module carries.

The script runs as a child of the test's Python with HOME pointed at a scratch folder that
holds a small installed Toshy folder: 'toshy_common' with the modules the script imports
('__init__.py', 'stdio_fence.py') and the module it should list. Everything else of the
install is missing there, which the script reports per line and which the test ignores.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261223'

import os
import re
import sys
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, program_dir     # noqa: E402

VERSIONS_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'toshy_versions.py')
COPIED_MODULES = ['__init__.py', 'stdio_fence.py', 'cosmic_xkb_config.py']


def _module_version(module_name):
    """The raw '__version__' value of a module in the checkout's 'toshy_common'."""
    with open(os.path.join(SHIPPED_DIR, 'toshy_common', module_name), encoding='utf-8') as source:
        for line in source:
            found = re.match(r"""__version__\s*=\s*['"]([^'"]+)['"]""", line)
            if found:
                return found.group(1)
    raise AssertionError(f"no '__version__' in '{module_name}'")


def _run_versions_script(args):
    """Run the script against a scratch install; returns (exit status, stdout, stderr)."""
    scratch_dir = tempfile.mkdtemp(prefix='toshy-versions-listing-')
    try:
        home_dir = os.path.join(scratch_dir, 'home')
        common_dir = os.path.join(program_dir(os.path.join(home_dir, '.config', 'toshy')), 'toshy_common')
        os.makedirs(common_dir)
        for module_name in COPIED_MODULES:
            shutil.copy(os.path.join(SHIPPED_DIR, 'toshy_common', module_name), common_dir)
        child_env = dict(os.environ)
        child_env['HOME'] = home_dir
        child_env.pop('TOSHY_RUNTIME_DIR', None)
        result = subprocess.run([sys.executable, '-B', VERSIONS_SCRIPT] + args,
                                cwd=scratch_dir, env=child_env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        return result.returncode, result.stdout, result.stderr
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)


def test_cosmic_xkb_config_is_listed():
    raw_version = _module_version('cosmic_xkb_config.py')
    assert re.fullmatch(r'\d{8}', raw_version), raw_version
    shown_version = f'{raw_version[:4]}.{raw_version[4:6]}.{raw_version[6:]}'
    for args in ([], ['--all']):
        exit_status, out_text, err_text = _run_versions_script(args)
        assert exit_status == 0, (args, exit_status, err_text)
        listed = [line.split() for line in out_text.splitlines()
                    if line.strip().startswith('COSMIC XKB Config')]
        assert listed == [['COSMIC', 'XKB', 'Config', shown_version]], (args, out_text)
    return True


def main() -> int:
    test_fns = [
        test_cosmic_xkb_config_is_listed,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
