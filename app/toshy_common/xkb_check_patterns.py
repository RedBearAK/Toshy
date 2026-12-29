"""Regex patterns for toshy_common/xkb_check.py

toshy_common/xkb_check_patterns.py
"""

import re


# Pattern to extract XKB options from COSMIC's RON-format xkb_config file.
# Matches:  options: Some("compose:rctrl, grp:toggle")
# Captures the contents inside the quotes.
cosmic_xkb_options_rgx = re.compile(
    r'options\s*:\s*Some\(\s*"([^"]*)"\s*\)'
)

# Pattern to extract XKBOPTIONS value from /etc/default/keyboard.
# Matches:  XKBOPTIONS=compose:rctrl,ctrl:nocaps
# Also handles optional quoting (single or double).
etc_default_kb_options_rgx = re.compile(
    r'^XKBOPTIONS\s*=\s*["\']?([^"\'#\n]*)["\']?',
    re.MULTILINE,
)

# Pattern to extract xkb-options array from gsettings output.
# gsettings outputs like: ['compose:rctrl', 'grp:toggle']
# Capture the entire bracketed list contents.
gsettings_xkb_options_rgx = re.compile(
    r"\[([^\]]*)\]"
)

# Pattern to extract individual option strings from a gsettings list.
# Matches each quoted string like 'compose:rctrl' inside the brackets.
gsettings_option_item_rgx = re.compile(
    r"'([^']*)'"
)

# The words in the name of an XKB option, without a layout number at the end:
# 'swap_ralt_rctl' gives 'swap', 'ralt', 'rctl'; 'rctrl_toggle!2' gives 'rctrl', 'toggle'.
option_words_rgx = re.compile(r'[a-z][a-z0-9]*')

# Words that name a Ctrl key, or another key that can be held or pressed with it
option_ctrl_word_rgx = re.compile(r'[lr]?(?:ctrl|ctl)')
option_other_key_word_rgx = re.compile(r'[lr]?(?:shift|alt|win)|menu|caps|space')

# End of file #
