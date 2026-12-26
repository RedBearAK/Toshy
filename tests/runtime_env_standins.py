#!/usr/bin/env python3
"""
tests/runtime_env_standins.py

What a test's stand-in for 'scripts/toshy-runtime-env.sh' needs from the real file: the lines
that set Toshy's folders, for the scripts that take them from there.
"""
__version__ = '20261225'

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

RUNTIME_ENV_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-runtime-env.sh')


def folder_lines():
    """The two lines of the real file that set TOSHY_CONFIG_FOLDER and TOSHY_PROGRAM_FOLDER"""
    with open(RUNTIME_ENV_PATH, encoding='utf-8') as runtime_env_file:
        lines = re.findall(r'^TOSHY_(?:CONFIG|PROGRAM)_FOLDER=.*\n', runtime_env_file.read(), re.M)
    assert len(lines) == 2, f"expected the two folder lines in '{RUNTIME_ENV_PATH}', found {lines}"
    return ''.join(lines)


# End of file #
