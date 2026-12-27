# KDE apps

For Okular, Gwenview, digiKam, KDevelop and Elisa. The find shortcuts are only for Okular and KDevelop. KWrite has its own in Toshy already, and Kate most of them.

| You press | It does | Without this keymap |
|---|---|---|
| Cmd+Comma | Opens the settings | Nothing |
| Cmd+G | Finds the next match (Okular, KDevelop) | Opens Go to Page or Go to Line |
| Shift+Cmd+G | Finds the previous match (Okular, KDevelop) | Nothing |
| Control+G | Opens Go to Page or Go to Line (Okular, KDevelop) | Nothing in the app; KDE Plasma 6 opens its Grid View |

```python
###  KDE apps: preferences  ###
usr_is_kde_std_app              = matchProps(clas="^(org.kde.)?(okular|gwenview|digikam|kdevelop|elisa)$")
keymap("User app: KDE preferences", {
    C("RC-comma"):              C("Shift-C-comma"),             # Open preferences (Configure...)
}, when = lambda ctx:
    cnfg.screen_has_focus and
    ctx_ovl_macos_globals and
    usr_is_kde_std_app(ctx) )

###  KDE apps: find  ###
usr_is_kde_find_app             = matchProps(clas="^(org.kde.)?(okular|kdevelop)$")
keymap("User app: KDE find", {
    C("RC-g"):                  C("F3"),                        # Find next
    C("Shift-RC-g"):            C("Shift-F3"),                  # Find previous
    C("Super-g"):               C("C-g"),                       # Go to line, or go to page in Okular
}, when = lambda ctx:
    cnfg.screen_has_focus and
    ctx_ovl_macos_globals and
    usr_is_kde_find_app(ctx) )
```

Other KDE apps can be added to the first list if Ctrl+Shift+Comma opens their settings. Look before adding one to the second list: Ctrl+G and F3 do other things in some KDE apps.

Tried in the app: partly: Okular, Gwenview and Elisa yes, on Fedora 45 with KDE Plasma; digiKam and KDevelop no.  
Shortcuts taken from: KDE's list of standard shortcuts (`kstandardshortcut.cpp`) and the source of each app.

[How to use this](README.md#how-to-add-one)
