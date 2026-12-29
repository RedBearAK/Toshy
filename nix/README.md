# Toshy with Nix: NixOS and other distros (EXPERIMENTAL)

This folder holds the Nix support for Toshy: the NixOS setup below, and Nix
with Home Manager on another distro (see "Nix on a non-NixOS distro").

Status: **experimental.** The NixOS setup was verified in a NixOS VM (Plasma 6,
Wayland): the keymapper with per-window context, the services, the tray icon,
the preferences app and the terminal commands. It has not been verified on
real NixOS hardware yet; the `nix-install` route for other distros has
been tested in containers, and on SteamOS in a virtual machine. Please
report successes and failures on the GitHub issue tracker, ideally with
build logs and the output of `toshy-versions` when you get far enough for
that to work.

For the full record of missteps and corrections made while building this
support (useful before touching these files), see `DEVELOPMENT_NOTES.md`
in this folder.

## How the pieces fit together

On NixOS, Toshy is split into three layers, each with a different owner:

1. **System layer** (NixOS module): udev rules, the uinput kernel module, and
   "input" group membership. Owned by your NixOS configuration.
2. **Runtime layer** (flake package + home-manager module): a Nix-built Python
   environment containing the `xwaykeyz` keymapper and all Toshy dependencies,
   linked at `~/.local/state/toshy/runtime`. Owned by Nix. Toshy's launcher
   scripts detect this link and use it instead of a Python venv.
3. **User-files layer** (Toshy's own installer): the config folder, terminal
   commands, desktop entries, and systemd user services. Owned by Toshy's
   `setup_toshy.py install-user-files` subcommand, which refuses to run until
   the runtime link exists.

## Setup

Add the flake to your system flake inputs, tracking the branch you want:

```nix
{
  inputs.toshy.url = "github:RedBearAK/toshy/main";   # or /dev_beta
}
```

In your NixOS configuration:

```nix
{
  imports = [ inputs.toshy.nixosModules.toshy ];

  services.toshy = {
    enable = true;
    users = [ "yourname" ];
  };
}
```

The module installs the same udev rules file the installer writes on other
distros, `70-toshy-keymapper-input.rules`. It gives the "input" group access
to input devices and `/dev/uinput` and tags them `uaccess`, so the user of the
active local session also gets access to them, as on other distros with
Toshy, even when not listed in `services.toshy.users`. The users listed there
are added to the "input" group, which keeps access working when their session
is not the active local one. A rebuild reloads the rules but does not apply
them to devices already present: the session access reaches those after the
next reboot, or at once with
`sudo udevadm trigger --subsystem-match=input --subsystem-match=misc`.

In your home-manager configuration:

```nix
{
  imports = [ inputs.toshy.homeModules.toshy ];

  services.toshy.enable = true;

  # Optional: use the dev_beta vendored keymapper instead of main:
  # services.toshy.runtimePackage =
  #   inputs.toshy.packages.${pkgs.stdenv.hostPlatform.system}.toshy-runtime-dev-beta;
}
```

Rebuild and switch both. If this is the first time the "input" group was
granted, log out and back in (or reboot) so your session picks it up.

Then install the user-level files from a checkout of this repo, using the
runtime that was just linked:

```
git clone https://github.com/RedBearAK/toshy.git
cd toshy
bash ./nix/install-user-files.sh
```

(This is a thin wrapper that runs `setup_toshy.py install-user-files` with
the linked runtime's Python; installer options like `--barebones-config`
pass straight through.)

The subcommand is interactive and is run manually on purpose. It performs the
same user-level setup as the normal installer: config folder (with backups and
preservation of your prior config edits and preferences database), terminal
commands, desktop entries, systemd user services, tray icon autostart, and
desktop tweaks.

## Starting from a fresh NixOS install (no flake yet)

The Setup section above assumes an existing system flake and Home Manager
configuration. A stock NixOS installation has neither. For that case, a
scaffold script in this folder generates a complete system flake that wraps
the stock `/etc/nixos/configuration.nix` and wires in everything above,
including Home Manager and flakes enablement. It runs unprivileged, writes
only into the current directory, and refuses to touch any existing file
(if `/etc/nixos/flake.nix` already exists, it points you at the Setup
section instead).

```
git clone https://github.com/RedBearAK/toshy.git
cd toshy
bash ./nix/nixos-scaffold.sh
```

Then follow the numbered steps it prints: review the generated file, copy
it into place with the printed `sudo cp` command, run the printed rebuild
command (the first flake-based rebuild enables flakes on the command line;
afterward the setting is baked in), log out and back in, and finish with
`install-user-files` from the same clone.

## Nix on a non-NixOS distro

On another distro with Nix and standalone Home Manager (for example an
image-based Fedora with a read-only `/usr`), the NixOS module does not apply.
The installer's `nix-install` command takes its place and installs the user
files in the same run. The order is fixed:

1. **Runtime layer** (Home Manager module, as in the Setup section above):
   enable `services.toshy` in your Home Manager configuration and apply it,
   which links the runtime at `~/.local/state/toshy/runtime`.
2. **System and user-files layers** (`nix-install`, once): the system steps
   of `install` (the uinput module and its load-at-boot file, the libinput
   quirk, the udev rules and your user in the "input" group, and on some
   distros the "systemd-journal" group, with sudo/doas/run0), then the user files as `install-user-files` installs
   them, then the closing message of `install`. On Fedora atomic and bootc
   images, where the "input" group lives only in `/usr/lib/group`, it copies
   the group's entry into `/etc/group` first, as the system's own `getent`
   reports it (so a Nix-built Python gives the same result as the system's).
   It then checks with `getent` and `id` that your user is really in the
   group, and stops if not.

```
git clone https://github.com/RedBearAK/toshy.git
cd toshy
home-manager switch
./setup_toshy.py nix-install
```

`nix-install` uses only the runtime link the Home Manager module creates. It
looks for it as Toshy's launchers do: at `$XDG_STATE_HOME/toshy/runtime` when
`XDG_STATE_HOME` is set to another folder, then at
`~/.local/state/toshy/runtime`, where the module writes it. The command
refuses when `TOSHY_RUNTIME_DIR` is set to a path that does not resolve to
the same place as the link.

The refusals (NixOS, the `TOSHY_RUNTIME_DIR` variable, a missing or broken
runtime link, a venv in `~/.config/toshy/.venv`) and the questions about the
user files (desktop checks, and the `--barebones-config` question over an
existing config) come before the admin question, and a run that stops there
changes nothing. A user
without sudo/doas/run0 rights is stopped at the admin question or at
elevation, still before any change. For a venv in the config folder, the
refusal prints a `mv` command that moves it out of the folder. Reboot when
the installer's closing message says to, so that the "input" group
membership takes effect.

This route installs no native packages and creates no venv. The installer
replaces PATH with the system folders when it starts, so its steps do not see
your Nix profile: the libinput quirk check needs `libinput` with its `quirks`
helper (`libinput-utils` on Fedora) in the image itself. Without it, the
first run still writes the quirk file but reports the step as failed; a
later run reports the quirk as already installed. The command
needs a `python3` from the distro; the runtime's own Python works too
(`~/.local/state/toshy/runtime/bin/python ./setup_toshy.py nix-install`).

While a runtime link exists at either of those places, the `install` command
refuses before asking anything.

### Updating or switching branch

On this route the runtime and the user files come from the same Toshy
revision, so an update goes through Home Manager first and then installs the
user files from a Toshy folder at the revision the new runtime was built from.
If you are switching branch, first set the `toshy` input in your Home Manager
flake to `github:RedBearAK/toshy/main` or `github:RedBearAK/toshy/dev_beta`.

The commands below can be pasted as one block: each runs only when the one
before it succeeded. They assume your Home Manager flake is at
`~/.config/home-manager` and your Toshy folder is `~/toshy`, a git checkout (as
the SteamOS steps below make it):

```
nix flake update toshy --refresh --flake ~/.config/home-manager &&
git -C ~/toshy fetch origin &&
home-manager switch &&
cd ~/toshy &&
git checkout --detach "$(cat ~/.local/state/toshy/runtime/share/toshy/source-revision)" &&
./setup_toshy.py nix-install
```

Without a Toshy checkout, use
`git clone https://github.com/RedBearAK/toshy.git ~/toshy &&` as the second
line. The fifth line reads the revision the new runtime records, so the folder
and the runtime match even when the branch moved during the update. Older Nix
versions (before 2.19) spell the first command
`nix flake lock --update-input toshy --refresh ~/.config/home-manager`.

If git refuses the checkout because of local changes in the Toshy folder,
commit or stash them (`git stash`) and run the commands again.

A runtime built from a source that records no revision (a `path:` input, or a
source with uncommitted changes, whose runtime records `unknown`) gives the
fifth line nothing to check out, so the block stops there after the switch.
For such a runtime, update the input and run `home-manager switch`, then run
`./setup_toshy.py nix-install` from that source's own folder; `toshy-reinstall`
prints these steps instead of the block when the current runtime records
`unknown`.

The switch and `nix-install` belong together: after `home-manager switch`
alone, the new runtime runs with the old user files until `nix-install` has
run from the matching folder.

`nix-install` needs sudo/doas/run0 rights for your user. Without them, end with
`./setup_toshy.py install-user-files` instead: it updates only the user files,
and the udev rules and the "input" group membership then need an admin.

Before it changes anything, `nix-install` (and `install-user-files`) compares
the revision the runtime records with the git commit of the folder it runs
from. When they differ, it stops, names both, and prints the commands that
bring the folder to the runtime's revision; `--allow-revision-mismatch` lets a
developer go on anyway, with a warning. When one side cannot be known (a folder
from a download, which records no revision, no `git`, or a runtime built from
uncommitted changes or a `path:` input, which records `unknown`), it prints a
"Revisions not compared" message and goes on. Uncommitted changes in a
checkout at the runtime's commit pass.

While the runtime link exists, `toshy-reinstall` does not run the bootstrap:
it stops before any download or question and prints these steps for the Toshy
folder it finds (`~/toshy`, or `~/toshy-checkout` when something else is at
`~/toshy`), along with the way back to the normal install (disable
`services.toshy` in Home Manager, `home-manager switch` so the link is removed,
then `toshy-reinstall` again).

## SteamOS

On SteamOS (the Steam Deck's system, in Desktop Mode), Toshy installs with Nix and
Home Manager, and `./setup_toshy.py install` stops with a pointer here. The normal
install would need the read-only system turned off, and the next SteamOS update
removes what it installed. On this route the Toshy runtime, the user files and the
services live in the home partition, which a SteamOS update keeps (`/nix` on SteamOS is
a folder of the home partition). `nix-install` also writes a few files in `/etc`, named
below. The read-only system stays as it is.

To get Toshy onto the device, clone it (`git` is on stock SteamOS):

```
git clone https://github.com/RedBearAK/toshy.git ~/toshy
cd ~/toshy
```

The bootstrap one-liner of the main README works too: after its questions it unpacks
Toshy under `~/Downloads/toshy_<date>_<time>/toshy`, the installer there stops with the
SteamOS steps (naming the scaffold in that folder), and the bootstrap then says that
the setup script stopped with instructions and where the folder is.

Start with the scaffold, from that folder:

```
bash ./nix/steamos-scaffold.sh
```

It writes `~/.config/home-manager/flake.nix` and `home.nix` with the Toshy input and
`services.toshy.enable = true`, but only when neither file exists. If you already have a
Home Manager configuration, it writes nothing and prints the lines to add. It never runs
sudo, never installs Nix and never applies the configuration: it prints those steps, in
this order:

1. Set a password for your user if you have not (`passwd`): SteamOS has none at
   first, and sudo needs one.
2. Install Nix for your user (single-user): `sudo chown -R $USER /nix` (sudo), then
   the official installer with `--no-daemon`.
3. Load Nix in the terminal and turn on flakes in `~/.config/nix/nix.conf`.
4. `nix run github:nix-community/home-manager -- switch`, which builds the runtime
   and links it.
5. `./setup_toshy.py nix-install`, which asks for the sudo password.

The first `nix-install` asks two questions in the Plasma desktop: whether to install a KWin
script for macOS-like grouped window switching (Enter installs it; later runs don't ask
this), and whether your user can run admin commands (answer `y`; the sudo password
follows). If its closing lines say that `~/.local/bin` is not in PATH in this session,
open a new terminal window for the `toshy-*` commands. Logging out is only the fallback,
and on SteamOS it leads to Game Mode.

Steps 2 and 5 are the ones that use sudo. The scaffold also prints the branch and revision of
the Toshy folder it runs from: the runtime (the flake's Toshy input) and the user files
(`nix-install` from that folder) must come from the same Toshy revision; `nix-install`
compares the two and stops with the commands to run when they differ. To update later,
see "Updating or switching branch" above, or run `toshy-reinstall`, which prints those
steps.

The generated flake follows `nixos-unstable` for nixpkgs (as Toshy's own flake does) and
Home Manager's `master` branch. Use `--dev-beta` for the `dev_beta` branch of Toshy.

Toshy runs only in Desktop Mode. In Game Mode its services stop (or do not start), and they
start again on their own when you return to Desktop Mode. Why it works that way, and what
keeping the keymapper running through Game Mode would take, is in
[`docs/gamescope-sessions.md`](../docs/gamescope-sessions.md).

On SteamOS, `nix-install` also writes `/etc/atomic-update.conf.d/toshy.conf`, SteamOS's
own way to keep named files of `/etc` across an update. It names the udev rules, the
`uinput` module file and the libinput quirk that `nix-install` writes. Toshy works
without them too: the "input" group membership is kept in `/etc/group`, and SteamOS's own
rules give the session user access to `/dev/uinput`. Removing the udev rules when
uninstalling removes the keep list as well.

To uninstall on SteamOS, run `./setup_toshy.py uninstall` from the Toshy folder. It
removes the services, commands and launchers, asks whether to remove the udev rules
(the keep list goes with them), and ends with a list of what it leaves: the Toshy lines
of the Home Manager configuration and the runtime in the Nix store, the files in `/etc`,
and the desktop changes of the install, each with the command or the setting to undo
it. It runs none of those itself.

Tested in a virtual machine of Valve's recovery image (SteamOS 3.8.14, then updated to
3.9.10, with Python going from 3.13 to 3.14), not on a Steam Deck. In that VM the
install used about 4 GB in `/nix` and took a few minutes, most of it the Home Manager
build. After the update Toshy started and remapped at the next login with no step
by hand. A fresh install by the steps above on SteamOS 3.9.10 (build 20261217.1),
also in a virtual machine, gave a working Toshy.

## Upgrading

The flake pins Toshy in `flake.lock` at the revision it first fetched, and
plain rebuilds never advance that pin (this is standard flake behavior, and
it is also what guarantees the runtime and user files can be kept on the
same revision). Updating is an explicit action.

**The easy way**: once Toshy is installed, run:

```
toshy-reinstall
```

On NixOS this advances the pinned `toshy` input to the current tip of the
branch it tracks, rebuilds the system (rebuilding the runtime), and
reinstalls the user files from the exact locked revision, keeping both
layers coupled. It asks once before it starts; `toshy-reinstall --standard` skips
that question. To follow another branch, change the `toshy` input in the flake
first (the choice between standard and custom on other distros does not apply).
Before the user files, it checks that the runtime the link leads to was built
from that revision (the runtime records it in `share/toshy/source-revision`).
With Home Manager as a NixOS module the rebuild builds that runtime, so the
check passes. A runtime that does not
come from the system flake (standalone Home Manager, whose own lock may hold
another revision) can differ: then the script stops before the user files
and prints the Home Manager steps and the command that installs the user
files by hand from the downloaded source, which stays in `/tmp` for it.
Running it again after the Home Manager update stops again if the branch
moved in between. It also stops when the revision file is there but cannot
be read, or is missing while the locked revision writes one. It compares only
when both sides name a commit: a runtime built from uncommitted changes or a
`path:` input records `unknown`, and a file that holds no commit hash, or a
locked revision from before the check, is reported in a short message and not
compared. A `toshy` input that locks no commit (a `path:` input, a dirty
checkout) cannot be refreshed this way, since the source is fetched by the
locked commit. With Nix on another distro it stops and prints the steps
under "Updating or switching branch" above.

**Manually**, the equivalent is:

```
sudo nix flake update toshy --flake /etc/nixos
sudo nixos-rebuild switch --flake /etc/nixos#<hostname>
```

(Older Nix versions spell the first command
`sudo nix flake lock --update-input toshy /etc/nixos`.)

Then rerun `install-user-files` from a source checkout of the same revision
the lock now records. If the runtime link is managed by standalone Home
Manager rather than the NixOS module, also run `home-manager switch` after
the flake update.

## The NixOS VM test

The flake check `nixos-plasma` (`nix/tests/nixos-plasma.nix`, x86_64-linux only)
boots a NixOS guest with Plasma 6 on Wayland and an automatic login, and:

- takes the system layer from this flake's NixOS module, and the runtime link's
  path and target from its home-manager module;
- runs `nix/install-user-files.sh` in Konsole, typing the command and the answer
  to its question;
- checks that a `~/.bashrc` linked into `/nix/store` is left as it was;
- checks that the services run and that the keymapper has grabbed the guest's
  keyboards;
- presses keys on the guest's emulated keyboard: Cmd+Right, Cmd+S and Cmd+C in
  KWrite, and Cmd+V in Konsole, where Toshy has to send other keys than in
  KWrite. With the keymapper stopped, the same Cmd+Right and Cmd+V must give
  other results.

It does not cover Home Manager itself (a stand-in takes its place, so that it
does not become an input of this flake), other desktops, X11, a second login,
the tray icon or the preferences app. The guest has no internet access.

It needs KVM, with a `/dev/kvm` that every user can read and write (mode 0666):
the guest runs as one of Nix's build users. From a clean clone (not a linked
worktree), on a machine without Nix, with podman:

```
podman run --rm --device /dev/kvm --security-opt label=disable \
    -v toshy-nixos-vm-test-nix:/nix -v "$PWD":/toshy:ro -w /toshy docker.io/nixos/nix \
    sh -c 'export NIX_CONFIG="experimental-features = nix-command flakes"
           nix flake lock --output-lock-file /tmp/toshy.lock &&
           nix flake check -L --reference-lock-file /tmp/toshy.lock'
```

The first run downloads about 3 GB and keeps it, about 10 GB unpacked, in the
podman volume `toshy-nixos-vm-test-nix`. The quoted lines are the test itself;
the rest only provides Nix. Each run takes the current `nixos-unstable`, so a
failure can come from a change there, and the volume grows over time (`podman
volume rm toshy-nixos-vm-test-nix` empties it).

Nix remembers a pass: the same commit with the same nixpkgs ends without
starting the guest. To run it again anyway, put this in place of the last
quoted line. It works only after such a pass; without one, Nix says that
outputs "are not valid", and the command above runs the guest:

```
nix build --rebuild --no-link -L --reference-lock-file /tmp/toshy.lock .#checks.x86_64-linux.nixos-plasma
```

The lock file is made outside the checkout because this repo carries none, and
Nix names no commit for a flake whose lock file it has to make up during the
run: the runtime would then record `unknown`, and the installer would have no
revisions to compare.

## Known weak points (iteration expected)

- **GI wrapping**: the runtime wraps its `bin` entries with `GI_TYPELIB_PATH`
  and `XDG_DATA_DIRS` so the tray icon (GTK3 + AyatanaAppIndicator3) and the
  GTK4/libadwaita preferences app can find their typelibs and schemas. This is
  the most likely area to need fixes on real systems (missing typelib
  packages, icon themes, schema paths).
- **Pinned overrides**: `python-xlib` 0.31 and `xkbcommon` 1.0.1 override the
  nixpkgs versions with older sdists. Verified against current nixpkgs: the
  `xkbcommon` 1.0.1 sdist contains the `ffi_build.py` and `pyproject.toml`
  the modern derivation's build steps expect, and `python-xlib`'s
  setuptools-scm build reads its version from sdist metadata. Still the most
  likely place for build failures if nixpkgs drifts again; report build logs.
- **`XDG_STATE_HOME`**: the home-manager module writes the runtime link at
  `~/.local/state/toshy/runtime` whatever `XDG_STATE_HOME` says. Toshy's
  launchers, services and installer look at `$XDG_STATE_HOME/toshy/runtime`
  first when `XDG_STATE_HOME` is set to an absolute path other than
  `~/.local/state`, and at `~/.local/state/toshy/runtime` second; the first
  place that has anything there (even a dangling link) is used. So a
  non-default `XDG_STATE_HOME` (for example Home Manager's `xdg.enable =
  true` with a custom `xdg.stateHome`) needs no hand-made link. A hand-made
  link at `$XDG_STATE_HOME/toshy/runtime` from an earlier version still
  works, as long as it points at the module's link and not at a
  `/nix/store` path (which keeps using the old runtime after the next
  update; the same goes for `TOSHY_RUNTIME_DIR`). To check both places:
  `ls -l ~/.local/state/toshy/runtime "$XDG_STATE_HOME/toshy/runtime"`.

## Troubleshooting

- For any rebuild (especially the first), `bash ./nix/nixos-rebuild-capture.sh`
  runs it with the experimental features enabled, keeps a full log, and on
  failure offers to send the log either straight to a listener on another
  machine (for example the VM host, with `nc -l 9999 > received.log` there)
  or to a public paste service that returns a short URL. Both help on VMs
  without working clipboard integration.

- `install-user-files` refuses with "No externally managed Python runtime":
  the home-manager module did not run or did not create the link. Check
  `ls -l ~/.local/state/toshy/runtime`.
- `install-user-files` refuses with "external runtime is configured but
  broken": the link exists but does not lead to a usable environment, which
  usually means a failed or garbage-collected build. Re-apply the
  home-manager configuration.
- Services start but the keymapper cannot open devices: group membership or
  udev rules are not active yet. Confirm the NixOS module is enabled, your
  user is in `services.toshy.users`, and you have logged out and back in
  since the first activation.

<!-- End of file -->
