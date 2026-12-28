from typing import TYPE_CHECKING
if TYPE_CHECKING: from toshy_config import *    # Never run. It tells your editor which names there are.

# Your own keymaps and modmaps. Updates leave this file alone. After an edit: toshy-services-restart
# Keep devices_api() and the keyboard types in 'toshy_config.py'.

keymap("Currency character overlay", {
    C("RAlt-Key_4"):            UC(0x00A3),                     # £ British Pound currency symbol
    C("RAlt-Key_5"):            UC(0x20AC),                     # € Euro currency symbol
}, when = lambda _: True)
