#!/usr/bin/env python3
"""
toshy_common/dialog_helper_rgx.py

Regex patterns for 'toshy_common/dialog_helper.py', isolated in a dedicated module per
project convention.
"""

import re


__version__ = '20261222'


# One markup tag ('<b>', '</tt>', '<span foreground="red">'), for turning the markup text
# of a dialog into plain text for a tool that shows no markup ('xmessage'). Values in the
# text were escaped with escape_markup(), so a '<' left in the text always opens a tag.
markup_tag_rgx = re.compile(r'<[^<>]*>')


# End of file #
