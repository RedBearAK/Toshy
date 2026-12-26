#!/usr/bin/env python3
"""
toshy_common/shortcut_detect/sc_det_wm_binds_rgx.py

Compiled regex patterns for reading the key bindings of window managers
and compositors (Hyprland, i3, Sway, niri).

Patterns are kept in this dedicated module (imported into the consumer
modules) so that pattern editing never happens inside larger modules.
"""
__version__ = '20261225'

import re


# Window rules in front of a Hyprland 'exec' argument: '[float] kitty'.
_rgx_hypr_exec_rules        = re.compile(r'^\[[^\]]*\]\s*')

# i3/Sway config lines. A trailing backslash joins a line with the next.
_rgx_i3_line_join           = re.compile(r'\\\r?\n')
_rgx_i3_set                 = re.compile(r'^set\s+(\$\S+)\s+(.+)$')
_rgx_i3_bind                = re.compile(r'^bindsym\s+((?:--\S+\s+)*)([^\s{]\S*)\s+(.+)$')
_rgx_i3_bind_block          = re.compile(r'^bindsym\s+(?:--\S+\s+)*\{$')
_rgx_i3_unbind              = re.compile(r'^unbindsym\s+(?:--\S+\s+)*(\S+)$')
_rgx_i3_include             = re.compile(r'^include\s+(.+)$')
# One command of a binding; ';' and ',' separate them outside quotes.
_rgx_i3_command             = re.compile(r'''(?:"[^"]*"|'[^']*'|[^;,])+''')
_rgx_i3_exec                = re.compile(r'^exec(?:_always)?\s+(?:--no-startup-id\s+)?(.+)$')

# One token of a KDL v1 document, the language of niri's config.
_rgx_kdl_token              = re.compile(r'''
      (?P<space>        (?: [ \t\r\ufeff] | \\[ \t\r]*(?://[^\n]*)?\n )+ )
    | (?P<comment>      //[^\n]* | /\*.*?\*/ )
    | (?P<drop>         /- )
    | (?P<end>          [\n;] )
    | (?P<open>         \{ )
    | (?P<close>        \} )
    | r(?P<hashes>\#*)"(?P<raw>.*?)"(?P=hashes)
    | "(?P<string>      (?: [^"\\] | \\. )* )"
    | (?P<prop>         [^\s{}";=\\/]+= )
    | (?P<bare>         [^\s{}";=\\/]+ )
''', re.VERBOSE | re.DOTALL)

# A backslash escape inside a KDL string (the \u{...} form is left as is).
_rgx_kdl_escape             = re.compile(r'\\(.)', re.DOTALL)

# End of file #
