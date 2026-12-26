#!/usr/bin/env python3
"""
Read and edit COSMIC's keyboard settings file ('xkb_config' of the compositor).

toshy_common/cosmic_xkb_config.py

COSMIC keeps the compositor's keyboard settings as one RON value per file:

    (
        rules: "",
        model: "pc105",
        layout: "us",
        variant: "",
        options: Some("lv3:ralt_switch,compose:rctrl"),
        repeat_delay: 600,
        repeat_rate: 25,
    )

Pop!_OS's installer ('distinst') writes 'compose:rctrl' into it for every new user, which takes
Right Ctrl, the key Toshy uses as the virtual Cmd key. 'remove_xkb_option()' takes one option
out of the 'options' value and leaves every other byte of the file as it was.

Standard library only: the installer imports this before any venv exists.
"""

__version__ = '20261221'

import os


COMPOSE_RCTRL_OPTION            = 'compose:rctrl'

# Where the compositor's file lives, below the user's config folder and below each data folder
COSMIC_COMP_XKB_REL_PATH        = os.path.join('cosmic', 'com.system76.CosmicComp', 'v1', 'xkb_config')

# Results of remove_xkb_option()
RESULT_REMOVED                  = 'removed'         # the option was there; new text returned
RESULT_NOT_PRESENT              = 'not_present'     # a list of options without it
RESULT_NO_OPTIONS               = 'no_options'      # 'options: None' or no 'options' field
RESULT_UNEXPECTED               = 'unexpected'      # not the shape this code knows


class XkbConfigShapeError(ValueError):
    """The text is not one RON struct with at most one well-formed 'options' field."""


def _skip_blank_and_comments(text: 'str', pos: 'int') -> 'int':
    """Position of the first character at or after 'pos' that is not white space or a RON
    comment ('// ...' to the end of the line, '/* ... */', which RON lets nest)."""
    while pos < len(text):
        char = text[pos]
        if char in ' \t\r\n':
            pos += 1
        elif text.startswith('//', pos):
            end = text.find('\n', pos)
            pos = len(text) if end < 0 else end + 1
        elif text.startswith('/*', pos):
            depth = 0
            while pos < len(text):
                if text.startswith('/*', pos):
                    depth += 1
                    pos += 2
                elif text.startswith('*/', pos):
                    depth -= 1
                    pos += 2
                    if depth == 0:
                        break
                else:
                    pos += 1
            if depth != 0:
                raise XkbConfigShapeError('a comment that is not closed')
        else:
            break
    return pos


def _string_end(text: 'str', pos: 'int') -> 'int':
    """'pos' is at an opening double quote: the position just after the closing one."""
    pos += 1
    while pos < len(text):
        if text[pos] == '\\':
            pos += 2
            continue
        if text[pos] == '"':
            return pos + 1
        pos += 1
    raise XkbConfigShapeError('a string that is not closed')


def _is_ident_char(char: 'str') -> 'bool':
    return char.isalnum() or char == '_'


def find_options_value(text: 'str') -> 'tuple':
    """Find the 'options' field of the struct in 'text'. Returns (start, end) of its value
    ('None' or 'Some("...")'), or None when the struct has no 'options' field. Raises
    XkbConfigShapeError when the text is not one parenthesised struct (with an optional
    name before it) or has more than one 'options' field."""
    pos = _skip_blank_and_comments(text, 0)
    if pos >= len(text):
        raise XkbConfigShapeError('an empty file')
    # An optional struct name ('XkbConfig(...)'), then the opening parenthesis
    name_end = pos
    while name_end < len(text) and _is_ident_char(text[name_end]):
        name_end += 1
    pos = _skip_blank_and_comments(text, name_end)
    if pos >= len(text) or text[pos] != '(':
        raise XkbConfigShapeError('no "(" opening the settings')
    depth = 0
    found = []
    expect_key = False
    while pos < len(text):
        pos = _skip_blank_and_comments(text, pos)
        if pos >= len(text):
            break
        char = text[pos]
        if char == '"':
            pos = _string_end(text, pos)
            expect_key = False
            continue
        if char in '([{':
            depth += 1
            pos += 1
            expect_key = depth == 1
            continue
        if char in ')]}':
            depth -= 1
            pos += 1
            if depth == 0:
                break
            expect_key = False
            continue
        if char == ',':
            pos += 1
            expect_key = depth == 1
            continue
        if _is_ident_char(char):
            word_end = pos
            while word_end < len(text) and _is_ident_char(text[word_end]):
                word_end += 1
            word = text[pos:word_end]
            after_word = _skip_blank_and_comments(text, word_end)
            is_key = (expect_key and after_word < len(text) and text[after_word] == ':'
                        and not text.startswith('::', after_word))
            if is_key and word == 'options':
                value_start = _skip_blank_and_comments(text, after_word + 1)
                found.append((value_start, _options_value_end(text, value_start)))
            pos = after_word + 1 if is_key else word_end
            expect_key = False
            continue
        pos += 1
        expect_key = False
    if depth != 0:
        raise XkbConfigShapeError('parentheses that do not match')
    rest = _skip_blank_and_comments(text, pos)
    if rest < len(text):
        raise XkbConfigShapeError(f"text after the settings: '{text[rest:rest + 40]}'")
    if len(found) > 1:
        raise XkbConfigShapeError(f"{len(found)} 'options' fields")
    return found[0] if found else None


def _options_value_end(text: 'str', pos: 'int') -> 'int':
    """End of the 'options' value starting at 'pos': 'None' or 'Some(' + one plain string +
    ')'. Anything else (a raw string, an escape sequence) raises XkbConfigShapeError."""
    if text.startswith('None', pos) and not _is_ident_char(text[pos + 4:pos + 5] or ' '):
        return pos + 4
    if not text.startswith('Some', pos):
        raise XkbConfigShapeError(f"an 'options' value that is not None or Some(\"...\"): "
                                    f"'{text[pos:pos + 40]}'")
    inner = _skip_blank_and_comments(text, pos + 4)
    if inner >= len(text) or text[inner] != '(':
        raise XkbConfigShapeError("'Some' without '(' in the 'options' value")
    quote = _skip_blank_and_comments(text, inner + 1)
    if quote >= len(text) or text[quote] != '"':
        raise XkbConfigShapeError("an 'options' value that is not one string")
    string_end = _string_end(text, quote)
    if '\\' in text[quote:string_end]:
        raise XkbConfigShapeError("an escape sequence in the 'options' string")
    close = _skip_blank_and_comments(text, string_end)
    if close >= len(text) or text[close] != ')':
        raise XkbConfigShapeError("no ')' closing the 'options' value")
    return close + 1


def options_list(text: 'str') -> 'list':
    """The XKB options in the file's 'options' value, blanks around each removed (an empty
    list for 'None' or no field). Raises XkbConfigShapeError like find_options_value()."""
    span = find_options_value(text)
    if span is None:
        return []
    value = text[span[0]:span[1]]
    if value == 'None':
        return []
    string_start = value.index('"') + 1
    string_text = value[string_start:value.rindex('"')]
    return [item.strip() for item in string_text.split(',') if item.strip()]


def remove_xkb_option(text: 'str', option: 'str' = COMPOSE_RCTRL_OPTION) -> 'tuple':
    """Take every 'option' out of the 'options' value of COSMIC's 'xkb_config' text.

    Returns (result, new_text, detail): result is one of RESULT_REMOVED (new_text is the
    changed text), RESULT_NOT_PRESENT, RESULT_NO_OPTIONS or RESULT_UNEXPECTED (new_text is
    None for these three; detail says what was found). Only the 'options' value changes: the
    other options keep their text and order, and when none is left the value becomes 'None'."""
    try:
        span = find_options_value(text)
    except XkbConfigShapeError as shape_err:
        return RESULT_UNEXPECTED, None, str(shape_err)
    if span is None:
        return RESULT_NO_OPTIONS, None, "no 'options' field"
    start, end = span
    value = text[start:end]
    if value == 'None':
        return RESULT_NO_OPTIONS, None, "'options: None'"
    string_start = start + value.index('"') + 1
    string_end = start + value.rindex('"')
    items = text[string_start:string_end].split(',')
    kept = [item for item in items if item.strip() != option]
    if len(kept) == len(items):
        return RESULT_NOT_PRESENT, None, f"options '{text[string_start:string_end]}'"
    if any(item.strip() for item in kept):
        new_text = text[:string_start] + ','.join(kept) + text[string_end:]
    else:
        new_text = text[:start] + 'None' + text[end:]
    return RESULT_REMOVED, new_text, f"options '{text[string_start:string_end]}'"


def default_xkb_config_paths(environ=None, home=None) -> 'list':
    """The files COSMIC reads its default settings from while the user has no file of their
    own, in its order (cosmic-config's 'find_data_file'): below '$XDG_DATA_HOME' (else
    '~/.local/share'), then below each folder of '$XDG_DATA_DIRS' (else '/usr/local/share' and
    '/usr/share'); relative folders are skipped, as the XDG rules say. The first one that exists
    applies. The copy Pop!_OS's installer puts in '/etc/cosmic' is not among them: the session's
    compositor does not read it."""
    environ = os.environ if environ is None else environ
    data_home = environ.get('XDG_DATA_HOME', '')
    if not os.path.isabs(data_home):
        data_home = os.path.join(home or os.path.expanduser('~'), '.local', 'share')
    data_dirs = [folder for folder in (environ.get('XDG_DATA_DIRS', '') or '').split(':')
                    if os.path.isabs(folder)]
    if not data_dirs:
        data_dirs = ['/usr/local/share', '/usr/share']
    return [os.path.join(folder, COSMIC_COMP_XKB_REL_PATH) for folder in [data_home] + data_dirs]


def user_xkb_config_path(environ=None, home=None) -> 'str':
    """The user's file, as COSMIC finds it: below '$XDG_CONFIG_HOME' when that is an absolute
    path, else below '~/.config'."""
    environ = os.environ if environ is None else environ
    config_home = environ.get('XDG_CONFIG_HOME', '')
    if not os.path.isabs(config_home):
        config_home = os.path.join(home or os.path.expanduser('~'), '.config')
    return os.path.join(config_home, COSMIC_COMP_XKB_REL_PATH)

# End of file #
