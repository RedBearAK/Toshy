__version__ = '20261220'

# Puts Toshy's folders first on PYTHONPATH without leaving an empty element in it.
#
# Python reads an empty PYTHONPATH element (a leading, trailing or doubled ':') as the current working
# directory, and every PYTHONPATH element comes before the standard library and site-packages on sys.path.
# The old way of building the value, f'{folder}:{existing}', ends in ':' when PYTHONPATH was unset, which
# is the normal case at login, so a file such as 'json.py' or 'subprocess.py' in whatever folder a program
# was started from would be imported in place of the real module, by the program and by every program it
# starts (they inherit the variable).
#
# Rule: the given folders come first, in the order given, then the existing elements in their order. Empty
# elements are dropped, and an element already on the list is not added again (the first copy is the one
# Python finds, so a later copy changes nothing). The shell launchers do the same with the function
# toshy_prepend_pythonpath in scripts/toshy-runtime-env.sh.
#
# The D-Bus services import this right after putting Toshy's folder on sys.path and before anything else
# from toshy_common, so it keeps to the standard library and has no side effects at import.

import os


def pythonpath_with_first(folders, existing):
    """
    Return a PYTHONPATH value with 'folders' first, then the elements of 'existing'.

    Args:
        folders: folders to put first (str or Path), in order
        existing: the current PYTHONPATH value, or None when unset

    Returns:
        str: the elements joined with ':', with no empty element and no element twice
    """
    elements = [str(folder) for folder in folders]
    if existing:
        elements.extend(existing.split(os.pathsep))
    kept = []
    seen = set()
    for element in elements:
        if element and element not in seen:
            seen.add(element)
            kept.append(element)
    return os.pathsep.join(kept)


def prepend_to_pythonpath(*folders):
    """Put 'folders' first on PYTHONPATH in os.environ, for this process's children."""
    os.environ['PYTHONPATH'] = pythonpath_with_first(folders, os.environ.get('PYTHONPATH'))


# End of file #
