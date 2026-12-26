#!/usr/bin/env python3
"""
tests/test_env_listing_order.py

Checks that each listing of the detected environment shows the values in one order, with the
window manager directly below the session type. The listings are read from the source text, so
nothing is detected and no dialog opens.
"""
__version__ = '20261225'

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import file_named     # noqa: E402

LISTING_ORDER = ['DISTRO_ID', 'DISTRO_VER', 'VARIANT_ID', 'SESSION_TYPE',
                    'WINDOW_MGR', 'DESKTOP_ENV', 'DE_MAJ_VER']

# File, and how many listings it holds (the configs: the startup output and the dialog)
LISTING_FILES = {
    'toshy_common/env_context.py':                      1,
    'setup_toshy.py':                                   1,
    'default-toshy-config/toshy_config.py':             2,
    'default-toshy-config/toshy_config_barebones.py':   2,
}


def test_environment_listings_share_one_order():
    for file_name, listing_count in LISTING_FILES.items():
        with open(file_named(file_name), encoding='utf-8') as source_file:
            listings = source_file.read().split('sees this environment:')[1:]
        assert len(listings) == listing_count, (file_name, len(listings))
        for listing in listings:
            # The first name on each line that prints a value, up to the end of the listing
            shown = re.findall(r"^ +f['\"].*?\b([A-Z]+_[A-Z_]*[A-Z])\b", listing, re.MULTILINE)
            shown = [name for name in shown if name != 'DISTRO_NAME'][:len(LISTING_ORDER)]
            assert shown == LISTING_ORDER, (file_name, shown)


if __name__ == '__main__':
    test_environment_listings_share_one_order()
    print('PASS: the environment listings share one order')

# End of file #
