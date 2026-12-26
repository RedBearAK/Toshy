# Polo window-information provider

`toshy-window-info` tells Toshy which window has focus on the Polo compositor (MATE on Wayland).

Polo offers its window-information protocol `mate_appmenu_manager_v1` only to a program that Polo itself
starts from an autostart entry, that is a root-owned file run directly, that has only root-owned code
loaded, and whose name is on the GSettings list `org.mate.polo.session` `trusted-components`. Toshy's venv
is user-owned, so this small provider is installed root-owned and publishes the focused window in
`$XDG_RUNTIME_DIR/toshy-window-info/state.json`, which the Toshy Polo D-Bus service
(`polo-dbus-service/toshy_polo_dbus_service.py`) reads. It needs only the standard library and pywayland
(with cffi), which the installer copies into a root-owned site folder. File names here are relative to
the folder `app` in the repository, unless they start with a slash or with `tests/`.

Installed layout (the installer does this):

```
/usr/local/libexec/toshy-provider/toshy-window-info        the provider, root:root 0755
/usr/local/libexec/toshy-provider/protocols_scanner_0418/  generated modules, folder layout
/usr/local/libexec/toshy-provider/protocols_scanner_0419/  generated modules, single-file layout
/usr/local/lib/toshy-provider/site/                        root-owned copy of pywayland, cffi, pycparser
```

The provider finds the site folder relative to its own real path, never through an environment variable.
`toshy-window-info --version` prints its version; `toshy-window-info --check` shows, without connecting
to anything, which interpreter, site folder, pywayland and protocol set it would use.

## Protocol source

`mate-appmenu-v1.xml` is Polo's `protocol/mate-appmenu-v1.xml`, unchanged, from
https://github.com/KeremSoke/polo at commit `3fbba88695a6cfcfbbb8345bf70075b94663f6ce`
(sha256 `a9b621031c33a50973b525d48c3e6301eca8aa7a320d024afd8a141d7e72809f`). The protocol is proposed
upstream for MATE in mate-desktop/mate-desktop#727.

## Generated modules

Two sets, because pywayland's scanner changed its output in 0.4.19:

- `protocols_scanner_0418/`: written by the pywayland 0.4.18 scanner, one folder per protocol. It loads
  under pywayland 0.4.14 to 0.4.19.
- `protocols_scanner_0419/`: written by the pywayland 0.4.19 scanner, one file per protocol, using
  `Global[...]` and `Resource[...]`; it fails under pywayland 0.4.18 and older.

The provider prefers the set that matches the installed pywayland, judged by whether pywayland's classes
accept subscripts, and falls back to the other set. Each folder's `GENERATED_BY` names the scanner version
that wrote it. Do not edit the generated files. To regenerate them after a change to the XML:

```
dev/protocols/regen-polo-protocols.sh
```

It runs both pinned scanners in a throwaway Python container (podman, network access) and replaces the two
folders. Set `TOSHY_PODMAN_FLAGS` to pass global podman flags such as `--root` and `--runroot`.

## Tests

`tests/test_polo_provider.py` covers what needs no compositor (value conversion, the state file, the
choice of protocol set, the string decoding workaround for NULL strings and invalid UTF-8 with a fake
cffi). The reader's rule for a stale state file belongs to the D-Bus service
(`polo-dbus-service/toshy_polo_state.py`) and is covered by `tests/test_polo_dbus_service.py`.
