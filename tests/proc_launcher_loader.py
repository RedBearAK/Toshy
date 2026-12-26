#!/usr/bin/env python3
"""
tests/proc_launcher_loader.py

Loads the real 'toshy_common.proc_launcher', also where the keymapper is not installed.

    from tests import proc_launcher_loader      # before the first 'toshy_common' import

'proc_launcher' takes error() from the keymapper's logger. A test file run as a plain script,
with a Python that has no keymapper, could not import it, nor the packages that use it
('shortcut_detect', 'screenshots', 'spotlight_input'). Only in that case Toshy's own logger
stands in for the keymapper's while 'proc_launcher' is imported, and is taken out of
sys.modules again right after. Every test file then gets the one real module, whatever the
order the files are loaded in; tests/test_shared_modules_real.py checks that.

A test in which something would be launched replaces launch_detached() in the module that
calls it, for the length of that test.
"""
__version__ = '20261225'

import sys
import types
import importlib.util

from toshy_common import logger


def _load():
    if importlib.util.find_spec('xwaykeyz') is not None:
        import toshy_common.proc_launcher       # noqa: F401
        return
    stand_ins = {'xwaykeyz': types.ModuleType('xwaykeyz'),
                 'xwaykeyz.lib': types.ModuleType('xwaykeyz.lib'),
                 'xwaykeyz.lib.logger': logger}
    sys.modules.update(stand_ins)
    try:
        import toshy_common.proc_launcher       # noqa: F401
    finally:
        for name in stand_ins:
            sys.modules.pop(name, None)


if 'toshy_common.proc_launcher' not in sys.modules:
    _load()

# End of file #
