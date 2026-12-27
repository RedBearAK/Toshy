# Repo location: toshy/nix/tests/nixos-plasma.nix
#
# NixOS VM test, the flake check "nixos-plasma" (x86_64-linux, needs KVM): boots a NixOS guest
# with Plasma 6 on Wayland, runs "install-user-files" in the user's session, and presses keys
# on the guest's emulated keyboard to see that they arrive remapped. See "The NixOS VM test"
# in nix/README.md.
#
# Home Manager itself is not part of the test: it would have to become an input of the flake,
# and so land in the lock file of everybody who uses the flake. Instead the flake's own
# homeModules.toshy is evaluated with a small stand-in for Home Manager's 'home.file' option,
# and the guest makes the links that the module asks for. So the module decides the path and
# the target of the runtime link; how Home Manager puts links in place is not covered.

{ self, pkgs }:

let
  inherit (pkgs) lib;

  userName = "alice";
  userHome = "/home/${userName}";

  homeModuleEval = lib.evalModules {
    modules = [
      self.homeModules.toshy
      {
        options.home.file = lib.mkOption {
          type = lib.types.attrsOf (lib.types.submodule {
            options.source = lib.mkOption { type = lib.types.path; };
          });
        };
        config._module.args.pkgs = pkgs;
        config.services.toshy.enable = true;
        # A shell file in the read-only store, as Home Manager's 'programs.bash' leaves it
        config.home.file.".bashrc".source = pkgs.writeText "toshy-test-bashrc" ''
          # A shell file managed from outside the home folder
          PS1='$ '
        '';
      }
    ];
  };
  homeFiles = homeModuleEval.config.home.file;

  # The Toshy folder to install from. A flake source carries no '.git', so the commit that the
  # installer compares with the runtime's is written into an otherwise empty repository. Nix
  # may name no commit (uncommitted changes, or a lock file that it had to make up for the
  # run): then the runtime records "unknown", and the installer says that it did not compare.
  makeCheckout = pkgs.writeShellScript "toshy-test-make-checkout" ''
    set -eu
    cp -r --no-preserve=ownership ${self} "$HOME/toshy"
    chmod -R u+w "$HOME/toshy"
    ${lib.optionalString (self ? rev) ''
      git init --quiet "$HOME/toshy"
      printf '%s\n' ${self.rev} > "$HOME/toshy/.git/HEAD"
    ''}
  '';

  # Exits with 0 when another program has grabbed each keyboard of the guest (its emulated PS/2
  # and virtio keyboards), else says why not. A device that is grabbed refuses a second grab.
  keyboardsGrabbed = pkgs.writeText "toshy-test-keyboards-grabbed.py" ''
    import sys
    import errno
    import evdev

    paths = evdev.list_devices()
    if not paths:
        sys.exit("No input device can be opened")
    keyboards = 0
    for path in paths:
        device = evdev.InputDevice(path)
        key_codes = device.capabilities().get(evdev.ecodes.EV_KEY, [])
        if evdev.ecodes.KEY_A not in key_codes or "XWayKeyz" in device.name:
            continue
        keyboards += 1
        try:
            device.grab()
        except OSError as grab_err:
            if grab_err.errno != errno.EBUSY:
                raise
            print(f"Grabbed: '{device.name}'")
        else:
            sys.exit(f"Not grabbed: '{device.name}'")
    if not keyboards:
        sys.exit("No keyboard found")
  '';

  revisionLine =
    if self ? rev then
      "The runtime and this folder are both at Toshy revision '${lib.substring 0 12 self.rev}'."
    else
      "Revisions not compared:";
in
pkgs.testers.runNixOSTest {
  name = "toshy-nixos-plasma";

  # Seconds for the whole test, a brake for a guest that hangs
  globalTimeout = 30 * 60;

  nodes.machine = {
    imports = [ self.nixosModules.toshy ];

    services.toshy = {
      enable = true;
      users = [ userName ];
    };

    users.users.${userName} = {
      isNormalUser = true;
      uid = 1000;
      password = "toshy";
    };

    services.desktopManager.plasma6.enable = true;
    services.displayManager = {
      plasma-login-manager.enable = true;
      autoLogin = {
        enable = true;
        user = userName;
      };
    };
    # The locker would take the keyboard after five minutes without input
    environment.etc."xdg/kscreenlockerrc".text = ''
      [Daemon]
      Autolock=false
    '';

    environment.systemPackages = [ pkgs.git ];

    systemd.user.tmpfiles.users.${userName}.rules = lib.mapAttrsToList
      (path: file: "L %h/${path} - - - - ${file.source}")
      homeFiles;

    virtualisation = {
      cores = 4;
      memorySize = 4096;
      # No way out to the internet, also when Nix builds without its sandbox
      restrictNetwork = true;
    };
  };

  testScript = ''
    import datetime as dt
    import shlex

    HOME = "${userHome}"
    LINE = "one two three"
    ACTIVE_WINDOW = (
        "busctl --user --auto-start=no call org.toshy.Plasma /org/toshy/Plasma"
        " org.toshy.Plasma GetActiveWindow"
    )


    def as_user(command: str) -> str:
        """The command line that runs 'command' as the test user, next to the user's session"""
        script = f"export XDG_RUNTIME_DIR=/run/user/1000; {command}"
        return f"su - ${userName} -c {shlex.quote(script)}"


    def wait_for(what: str, command: str, seconds: int = 60) -> str:
        """Waits until 'command' succeeds as the user; a failure says what was waited for"""
        try:
            return machine.wait_until_succeeds(
                as_user(command), timeout=dt.timedelta(seconds=seconds)
            )
        except Exception as error:
            machine.screenshot("failure")
            print(machine.execute(as_user(f"{command}; {ACTIVE_WINDOW}"))[1])
            print(machine.execute(f"tail -n 40 {HOME}/install.log")[1])
            print(
                machine.execute(as_user("journalctl --user -b --no-pager -n 80 -u 'toshy-*'"))[1]
            )
            raise Exception(f"Gave up after {seconds} s, waiting for: {what}") from error


    def expect(what: str, found: str, wanted: str) -> None:
        print(f"{what}: {found!r}")
        if found != wanted:
            machine.screenshot("failure")
            raise Exception(f"{what}: wanted {wanted!r}, found {found!r}")


    def open_window(unit: str, command: str, title: str) -> None:
        """Starts a program in the session; returns when Toshy sees its window as the active one"""
        machine.succeed(as_user(f"systemd-run --user --collect --unit={unit} -- {command}"))
        wait_for(
            f"the window '{title}' to be the active one for Toshy's KWin service",
            f"{ACTIVE_WINDOW} | grep -F {shlex.quote(title)}",
        )


    def edit_line(file_name: str, save_key: str) -> str:
        """In KWrite: Cmd+Right (Alt on a PC keyboard) at the start of a line, then an X; the
        saved file shows where the cursor was"""
        path = f"{HOME}/{file_name}"
        machine.succeed(as_user(f"printf %s '{LINE}' > {path}"))
        open_window("test-editor", f"kwrite {path}", file_name)
        machine.send_key("alt-right")
        machine.send_chars("X")
        machine.send_key(save_key)
        wait_for(f"KWrite to save '{path}'", f"grep X {path}")
        return machine.succeed(f"cat {path}")


    def paste_in_terminal(file_name: str) -> str:
        """In Konsole: Cmd+V, Enter and Ctrl+D into a waiting 'cat', which writes what it got"""
        path = f"{HOME}/{file_name}"
        open_window("test-terminal", f"konsole -e sh -c 'cat > {path}'", "org.kde.konsole")
        wait_for("'cat' to run in Konsole", "pgrep -x cat")
        machine.send_key("alt-v")
        machine.send_key("ret")
        machine.send_key("ctrl-d")
        wait_for("Ctrl+D to end 'cat' in Konsole", "! pgrep -x cat")
        return machine.succeed(f"cat {path}")


    def close_window(unit: str) -> None:
        machine.succeed(as_user(f"systemctl --user stop {unit}"))


    with subtest("The Plasma session starts, with the links in place"):
        wait_for("the Plasma shell", "systemctl --user is-active plasma-plasmashell", 300)
        expect(
            "The runtime link of the home module",
            machine.succeed(f"readlink {HOME}/.local/state/toshy/runtime").strip(),
            "${self.packages.${pkgs.stdenv.hostPlatform.system}.toshy-runtime}",
        )
        bashrc_before = machine.succeed(f"readlink {HOME}/.bashrc; sha256sum {HOME}/.bashrc")

    with subtest("install-user-files runs in a terminal of the session"):
        machine.succeed(as_user("${makeCheckout}"))
        machine.succeed(as_user("systemd-run --user --collect --unit=test-install -- konsole"))
        # Toshy cannot name the active window yet: the terminal has the keyboard once a typed
        # command has run in one. Until then the keys go to the desktop, where Plasma's KRunner
        # opens and runs the command too, but not on a terminal ('test -t 0').
        for _ in range(30):
            machine.send_chars("test -t 0 && touch typed\n")
            if machine.execute(f"sleep 2; test -e {HOME}/typed")[0] == 0:
                break
        wait_for("a command typed in Konsole to run", "test -e typed", 5)
        machine.send_chars(
            "script -qefc 'bash toshy/nix/install-user-files.sh' install.log; echo $? > status\n"
        )
        wait_for(
            "the installer's question about the KWin script",
            "grep -F 'grouped window switching? [Y/n]' install.log || test -e status",
            120,
        )
        machine.send_chars("y\n")
        wait_for("the installer to end", "test -s status", 300)
        print(machine.succeed(f"cat {HOME}/install.log"))
        expect("Exit status of the installer", machine.succeed(f"cat {HOME}/status").strip(), "0")
        machine.succeed(f"grep -F 'Toshy user-files setup complete.' {HOME}/install.log")
        revision_line = shlex.quote("${revisionLine}")
        machine.succeed(f"grep -F {revision_line} {HOME}/install.log")

    with subtest("A shell file linked into the store is left as it was"):
        expect(
            "Link and content of '~/.bashrc'",
            machine.succeed(f"readlink {HOME}/.bashrc; sha256sum {HOME}/.bashrc"),
            bashrc_before,
        )

    with subtest("The services run and the keymapper holds the keyboard"):
        for service in ["toshy-session-monitor", "toshy-kwin-dbus", "toshy-config"]:
            wait_for(f"the service '{service}'", f"systemctl --user is-active {service}")
        # The look at the keyboards tries to grab them itself, so not while the keymapper starts
        wait_for(
            "the keymapper to report that it is ready",
            "journalctl --user -b -u toshy-config | grep -F 'Ready to process input.'",
        )
        print(
            wait_for(
                "the keymapper to grab every keyboard",
                f"{HOME}/.local/state/toshy/runtime/bin/python ${keyboardsGrabbed}",
            )
        )
        close_window("test-install")

    with subtest("Cmd+Right and Cmd+S work in an app"):
        expect("Edited with Toshy", edit_line("with-toshy.txt", "alt-s"), f"{LINE}X\n")

    with subtest("Cmd+C in an app and Cmd+V in a terminal, which needs other keys"):
        machine.send_key("shift-alt-left")
        machine.send_key("alt-c")
        expect("Pasted with Toshy", paste_in_terminal("with-toshy.out"), f"{LINE}X\n")
        close_window("test-editor")

    with subtest("Control: the same presses with the keymapper stopped"):
        machine.succeed(as_user("systemctl --user stop toshy-config"))
        expect("Edited without Toshy", edit_line("no-toshy.txt", "ctrl-s"), f"X{LINE}\n")
        expect("Pasted without Toshy", paste_in_terminal("no-toshy.out"), "\x1bv\n")
  '';
}

# End of file #
