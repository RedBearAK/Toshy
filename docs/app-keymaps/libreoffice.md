# LibreOffice find and replace

For Writer, Calc, Impress and Draw.

| You press | It does | Without this keymap |
|---|---|---|
| Cmd+Option+F | Opens Find and Replace | Nothing |

```python
###  LibreOffice find and replace  ###
usr_is_libreoffice_replace      = matchProps(clas="^libreoffice-(writer|calc|impress|draw)$")
keymap("User app: LibreOffice find and replace", {
    C("RC-Alt-f"):              C("C-h"),                       # Find and replace
}, when = lambda ctx:
    cnfg.screen_has_focus and
    ctx_ovl_macos_globals and
    usr_is_libreoffice_replace(ctx) )
```

Do not use this one if LibreOffice runs in German: there Cmd+Option+F already works, and Ctrl+H does something else.

Tried in the app: partly: Calc and Impress yes, on Fedora 45 with KDE Plasma; Writer and Draw no.  
Shortcuts taken from: LibreOffice's own shortcut file (`Accelerators.xcu`).

[How to use this](README.md#how-to-add-one)
