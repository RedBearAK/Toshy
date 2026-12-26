#!/usr/bin/env python3
__version__ = '20261222'

# Patterns for the replies of the D-Bus command line tools, as read by
# 'toshy_kwin_script_reload.py'. One pattern per tool and reply shape.

import re

# dbus-send --print-reply: the value line of a reply with one boolean or int32
DBUS_SEND_SCALAR_RGX        = re.compile(r'^\s*(boolean|int32)\s+(\S+)\s*$', re.MULTILINE)

# gdbus call: a reply tuple with one value, such as '(true,)' or '(-1,)'
GDBUS_SCALAR_RGX            = re.compile(r'^\(\s*(true|false|-?[0-9]+)\s*,\s*\)\s*$')

# qdbus: the bare value of a boolean or integer reply
QDBUS_SCALAR_RGX            = re.compile(r'^\s*(true|false|-?[0-9]+)\s*$')

# A script id from loadScript as the tools print it: ASCII digits with an optional minus
# (use with fullmatch; int() takes other digit forms and signs that KWin never sends)
SCRIPT_ID_RGX               = re.compile(r'-?[0-9]+')

# The 'resource_class' entry of the dictionary GetActiveWindow returns, per tool:
#   dbus-send --print-reply:    string "resource_class"
#                               variant             string "org.kde.konsole"
#   gdbus call:                 'resource_class': <'org.kde.konsole'>
#   qdbus:                      resource_class: org.kde.konsole
DBUS_SEND_CLASS_RGX         = re.compile(
    r'string "resource_class"\s*\n\s*variant\s+string "(?P<value>[^"\n]*)"')
GDBUS_CLASS_RGX             = re.compile(
    r"""'resource_class':\s*<(?P<quote>['"])(?P<value>.*?)(?P=quote)>""")
QDBUS_CLASS_RGX             = re.compile(r'^resource_class:\s?(?P<value>.*?)\s*$', re.MULTILINE)


# End of file #
