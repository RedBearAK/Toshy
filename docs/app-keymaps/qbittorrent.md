# qBittorrent

For the qBittorrent client.

| You press | It does | Without this keymap |
|---|---|---|
| Cmd+Comma | Opens the options | Nothing |

```python
###  qBittorrent  ###
usr_is_qbittorrent              = matchProps(clas="^(org.qbittorrent.)?qbittorrent$")
keymap("User app: qBittorrent", {
    C("RC-comma"):              C("Alt-o"),                     # Open options (preferences)
}, when = lambda ctx:
    cnfg.screen_has_focus and
    ctx_ovl_macos_globals and
    usr_is_qbittorrent(ctx) )
```

Tried in the app: yes, on Fedora 45 with KDE Plasma.  
Shortcuts taken from: the source of qBittorrent (`mainwindow.cpp`).

[How to use this](README.md#how-to-add-one)
