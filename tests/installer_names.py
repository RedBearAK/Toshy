#!/usr/bin/env python3
"""
tests/installer_names.py

One place for the tests to reach the installer's names, whichever of its files holds them:
'setup_toshy.py' itself or a module split off from it (INSTALLER_PARTS).

    import setup_toshy as installer
    from tests.installer_names import whole_installer
    installer = whole_installer(installer)

Why a test needs it: a stand-in works only in the module that reads the name. The installer's
own steps read 'cnfg' in 'setup_toshy.py', a split-off module reads its own 'cnfg', and
replacing one of them leaves the other as it was. Through the object made here

  - reading a name finds it in whichever file has it,
  - setting a name sets it in every file that reads it,
  - deleting a name puts back what each file had at the start (or removes it),
  - setting a name that no file reads is an error, so a stand-in cannot be left behind
    unnoticed when the code it stood in for moves.

What the installer hands over to a split-off module when it runs (its set_up()) is in place
here from the start, but for 'cnfg', which exists only when the installer runs: a test sets it.

A test that replaces nothing a split-off module reads can use 'setup_toshy' directly.
"""
__version__ = '20261229'

import builtins
import importlib

# The modules split off from 'setup_toshy.py'.
INSTALLER_PARTS = ['toshy_installer.polo_helper', 'toshy_installer.cutefish_keyboard']

# Names that 'setup_toshy.py' creates only when it runs as a script.
SET_WHEN_RUN = ('cnfg', 'native_pkg_installer')

_MISSING = object()
_whole_installer = None


def _is_empty_place(value):
    """Whether 'value' only holds the place of a name the installer has not handed over yet."""
    return type(value).__name__ == 'NotHandedOver'


class WholeInstaller:
    """'setup_toshy' and its split-off modules, read and written as one (see above)."""

    def __init__(self, setup_module, part_modules):
        for part_module in part_modules:
            for name, value in list(vars(part_module).items()):
                if _is_empty_place(value) and name in vars(setup_module):
                    setattr(part_module, name, getattr(setup_module, name))
        # Past this class's own __setattr__(), which writes to the installer
        self.__dict__['_modules'] = [setup_module] + part_modules
        self.__dict__['_at_start'] = [dict(vars(module)) for module in self._modules]

    def _files_reading(self, name):
        """(module, its names at the start) for each file in which the name means something."""
        found = []
        for module, at_start in zip(self._modules, self._at_start):
            if (name in vars(module) or name in at_start or hasattr(builtins, name)
                    or (module is self._modules[0] and name in SET_WHEN_RUN)):
                found.append((module, at_start))
        if not found:
            raise AttributeError(f'no file of the installer has the name {name!r}')
        return found

    def __getattr__(self, name):
        for module in self._modules:
            value = vars(module).get(name, _MISSING)
            if value is not _MISSING and not _is_empty_place(value):
                return value
        raise AttributeError(f'no file of the installer has the name {name!r}')

    def __setattr__(self, name, value):
        for module, _at_start in self._files_reading(name):
            setattr(module, name, value)

    def __delattr__(self, name):
        for module, at_start in self._files_reading(name):
            if name in at_start:
                setattr(module, name, at_start[name])
            else:
                vars(module).pop(name, None)


def whole_installer(setup_module):
    """The one WholeInstaller of this test process, for the imported 'setup_toshy' module."""
    global _whole_installer
    if _whole_installer is None:
        part_modules = [importlib.import_module(part_name) for part_name in INSTALLER_PARTS]
        _whole_installer = WholeInstaller(setup_module, part_modules)
    return _whole_installer

# End of file #
