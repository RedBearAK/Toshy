#!/usr/bin/env python3
"""
tests/test_installer_centos_stream_8.py

On CentOS Stream 8 'setup_toshy.py' installs a Python newer than the system's 3.6, as on the
other RHEL 8 types. Unlike those it needs no more repos: its own have every package of the list.
A newer Python that is there already gets its missing packages, on every RHEL 8 and 9 type.

No package manager is run: 'subprocess.run' of the installer module is a recorder that knows
which packages 'dnf' would find.
"""
__version__ = '20261229'

import os
import sys
import types
import builtins

import pytest

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
import setup_toshy as installer     # noqa: E402
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix

DNF_INSTALL = ['sudo', 'dnf', 'install', '-y']
REPO_COMMANDS = {
    'centos': [],
    'almalinux': [DNF_INSTALL + ['epel-release'], ['sudo', 'dnf', 'makecache'], ['sudo', '/usr/bin/crb', 'enable']],
}


@pytest.fixture
def run_installer_step(monkeypatch):
    """Run one step of the installer on a stand-in system. Returns its commands and its 'cnfg'."""
    def run_step(step, distro_id, commands_there=(), dnf_pythons=(), repos=(),
                 major_version='8', running_python=(3, 6)):
        commands = []

        def fake_run(cmd_lst, check=False, **kwargs):
            commands.append(cmd_lst)
            pythons = [word.split('-')[0] for word in cmd_lst[4:5] if word.startswith('python3.')]
            failed = cmd_lst[:4] == DNF_INSTALL and pythons and pythons[0] not in dnf_pythons
            if failed and check:
                raise installer.subprocess.CalledProcessError(1, cmd_lst)
            return types.SimpleNamespace(returncode=1 if failed else 0)

        monkeypatch.setattr(installer, 'subprocess', types.SimpleNamespace(
            run=fake_run, CalledProcessError=installer.subprocess.CalledProcessError))
        monkeypatch.setattr(installer, 'shutil', types.SimpleNamespace(
            which=lambda cmd: f'/usr/bin/{cmd}' if cmd in ('dnf', *commands_there) else None))
        monkeypatch.setattr(installer, 'is_dnf_repo_enabled', lambda repo_name: repo_name in repos)
        monkeypatch.setattr(installer, 'env_ctx', installer.env_ctx.replace(
            DISTRO_ID=distro_id, distro_mjr_ver=major_version))
        monkeypatch.setattr(installer, 'py_interp_ver_tup', running_python)
        monkeypatch.setattr(installer, 'native_pkg_installer', installer.NativePackageInstaller(),
                            raising=False)
        monkeypatch.setattr(installer, 'call_attn_to_pwd_prompt_if_needed', lambda: None)
        monkeypatch.setattr(installer, 'show_task_completed_msg', lambda: None)
        monkeypatch.setattr(installer.PythonVenvQuirksHandler, 'should_pin_pygobject', lambda self: False)
        fake_cnfg = types.SimpleNamespace(
            priv_elev_cmd='sudo', systemctl_present=True, separator='', py_interp_ver_str='3.6',
            py_interp_path='/usr/bin/python3', venv_path='/nonexistent/toshy/.venv',
            venv_cmd_lst=['python', '-m', 'venv'], curr_py_rel_ver_mnr=11, curr_py_rel_ver_tup=(3, 11),
            pkgs_for_distro=list(installer.pkg_groups_map['rhel-based']))
        monkeypatch.setattr(installer, 'cnfg', fake_cnfg, raising=False)
        monkeypatch.setattr(installer, 'pip_pkgs', ['pillow', 'pygobject', 'evdev'])
        step()
        return commands, fake_cnfg
    return run_step


@pytest.mark.parametrize('distro_id', ['centos', 'almalinux'])
def test_fresh_system_gets_newer_python(run_installer_step, distro_id):
    commands, cnfg = run_installer_step(installer.PackageInstallDispatcher.install_on_dnf_distro, distro_id,
                                        dnf_pythons=('python3.12', 'python3.11', 'python3.8'))
    repo_commands = REPO_COMMANDS[distro_id]
    assert commands[:len(repo_commands)] == repo_commands
    # From the newest down to the first one that 'dnf' finds, then the packages of the list
    assert [cmd[4] for cmd in commands[len(repo_commands):-1]] == [f'python3.{minor}' for minor in range(17, 11, -1)]
    assert commands[-2][4:] == ['python3.12', 'python3.12-devel', 'python3.12-pip', 'python3.12-tkinter']
    assert (cnfg.py_interp_path, cnfg.py_interp_ver_str) == ('/usr/bin/python3.12', '3.12')
    # Python 3.6 packages must not come along with the newer ones
    assert 'libappindicator-gtk3' in commands[-1] and 'python3-dbus' in commands[-1]
    assert not {'python3-devel', 'python3-pip', 'python3-tkinter'} & set(commands[-1])


@pytest.mark.parametrize('distro_id, major_version', [('centos', '8'), ('almalinux', '8'), ('rocky', '9')])
@pytest.mark.parametrize('dnf_has_them', [True, False])
def test_python_that_is_there_gets_its_packages(run_installer_step, capsys, distro_id, major_version,
                                                dnf_has_them):
    commands, cnfg = run_installer_step(
        installer.PackageInstallDispatcher.install_on_dnf_distro, distro_id, major_version=major_version,
        commands_there=('python3.17', 'python3.9'), repos=('epel', 'powertools', 'crb'),
        dnf_pythons=('python3.17',) if dnf_has_them else ())
    installs = [cmd[4:] for cmd in commands if cmd[:4] == DNF_INSTALL]
    # A Python from elsewhere has no packages in the repos: a message, and the install goes on
    assert installs[:2] == [['python3.17-devel'], ['python3.17-tkinter']]
    assert len(installs) == 3 and 'gobject-introspection-devel' in installs[2], installs
    assert cnfg.py_interp_ver_str == '3.17'
    output = capsys.readouterr().out
    for pkg in ('python3.17-devel', 'python3.17-tkinter'):
        assert (f"Could not install '{pkg}'" in output) is not dnf_has_them


@pytest.mark.parametrize('distro_id', ['centos', 'almalinux'])
def test_venv_step_takes_newest_python_and_pins_pygobject(run_installer_step, distro_id):
    commands, cnfg = run_installer_step(installer.setup_python_vir_env, distro_id,
                                        commands_there=('python3.8', 'python3.12', 'python3.11'))
    assert commands == [cnfg.venv_cmd_lst]
    assert (cnfg.py_interp_path, cnfg.py_interp_ver_str) == ('/usr/bin/python3.12', '3.12')
    assert installer.pip_pkgs == ['pillow', 'pygobject<=3.44.1', 'evdev']


@pytest.mark.parametrize('distro_id, major_version', [('centos', '8'), ('almalinux', '8'), ('rhel', '9')])
def test_venv_step_stops_without_a_newer_python(run_installer_step, capsys, distro_id, major_version):
    with pytest.raises(SystemExit) as stopped:
        run_installer_step(installer.setup_python_vir_env, distro_id, major_version=major_version,
                           commands_there=('python3.6',))
    assert stopped.value.code == 1
    assert 'Did not find any appropriate Python interpreter version' in capsys.readouterr().out


def test_venv_step_keeps_a_running_python_that_is_new_enough(run_installer_step):
    commands, cnfg = run_installer_step(installer.setup_python_vir_env, 'almalinux', major_version='10',
                                        running_python=(3, 18))
    assert commands == [cnfg.venv_cmd_lst] and cnfg.py_interp_path == '/usr/bin/python3'


if __name__ == '__main__':
    sys.exit(pytest.main([os.path.abspath(__file__), '-v']))

# End of file #
