# LibreOffice Calc

Moves to the edge of the data with Cmd+Arrow, as Calc does on a Mac.

| You press | It does | Without this keymap |
|---|---|---|
| Cmd+Arrow | Jumps to the edge of the data | Left and Right go to the first column and the last used one, Up and Down to the first cell and the last used one |
| Shift+Cmd+Arrow | Selects to the edge of the data | Selects to those same places |

```python
###  LibreOffice Calc  ###
usr_is_libreoffice_calc         = matchProps(clas="^libreoffice-calc$")
keymap("User app: LibreOffice Calc", {
    C("RC-Left"):               C("C-Left"),                    # Go to left edge of data
    C("RC-Right"):              C("C-Right"),                   # Go to right edge of data
    C("RC-Up"):                 C("C-Up"),                      # Go to top edge of data
    C("RC-Down"):               C("C-Down"),                    # Go to bottom edge of data
    C("Shift-RC-Left"):         C("Shift-C-Left"),              # Select to left edge of data
    C("Shift-RC-Right"):        C("Shift-C-Right"),             # Select to right edge of data
    C("Shift-RC-Up"):           C("Shift-C-Up"),                # Select to top edge of data
    C("Shift-RC-Down"):         C("Shift-C-Down"),              # Select to bottom edge of data
}, when = lambda ctx:
    cnfg.screen_has_focus and
    ctx_ovl_macos_globals and
    usr_is_libreoffice_calc(ctx) )
```

While you edit the text of a cell (after F2 or a double-click), Cmd+Left and Cmd+Right move by one word instead of to the start or end of the text.

Tried in the app: yes, on Fedora 45 with KDE Plasma.  
Shortcuts taken from: LibreOffice's own shortcut file (`Accelerators.xcu`).

[How to use this](README.md#how-to-add-one)
