# Keymaps for more apps

Toshy's config has shortcuts for many apps, but not for all. This folder has ready-made ones for some more. Each page holds one block of text that you copy into your own config file.

"Tried" says whether the shortcuts were used in the running app; the page has the details. The others were only read from the app's source code or its help pages, so check that they do what the page says.

| App | What it changes | Tried |
|---|---|---|
| [Evince](evince.md) | Document properties, back and forward | yes |
| [Geany](geany.md) | Preferences, redo, replace, go to line | yes |
| [KDE apps](kde-apps.md): Okular, Gwenview, digiKam, KDevelop, Elisa | Settings; find next and go to line in KDevelop | partly |
| [LibreOffice find and replace](libreoffice.md) | Find and replace in Writer, Calc, Impress and Draw | partly |
| [Mousepad](mousepad.md) | Redo, replace, go to line, new document | yes |
| [Pluma](pluma.md) | Replace, go to line | yes |
| [qBittorrent](qbittorrent.md) | Options | yes |
| [Slack](slack.md) | Back and forward in history | no |
| [VLC](vlc.md) | Preferences | yes |
| [Zed](zed.md) | Find next, go to line, tabs, cursors, code actions, selection | no |

Cmd+Arrow in LibreOffice Calc is now part of Toshy's own config, so a "LibreOffice Calc" block you pasted earlier can be deleted.

Key names are those of an Apple keyboard. On a PC keyboard, use the keys in the same places: Cmd is the key next to the space bar, then Option, then Control.

## How to add one

You need the normal Toshy config and a current Toshy. The blocks do not work in the "barebones" config.

1. Make a copy of your config file, in case something goes wrong:

   ```sh
   cp ~/.config/toshy/toshy_config.py ~/toshy_config_copy.py
   ```

2. Open the page of the app here and press the copy button in the corner of the gray block.
3. Open `~/.config/toshy/toshy_config.py` in a text editor.
4. Search for `SLICE_MARK_END: user_apps`. You find a line like this:

   ```
   ###  SLICE_MARK_END: user_apps  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE
   ```

5. Paste the block on an empty line right above it. Start at the left edge and leave the spaces inside the block as they are. Do not change the marker lines. What stands between the `user_apps` start and end lines is kept when you reinstall Toshy.
6. Save the file and restart Toshy:

   ```sh
   toshy-services-restart
   ```

   On a system without `systemd`, use this instead:

   ```sh
   toshy-config-restart
   ```

7. Go to the app and try the shortcuts.

You can add as many blocks as you like, one below the other. Add each one only once.

## If it does not work

**No shortcuts work anywhere.** The config file probably has a mistake in it, often a part of the block that was not copied. Run `toshy-debug` in a terminal to see the message, press Ctrl+C to end it, correct the file and restart Toshy as above. Or take the block out again.

**Only the new shortcuts do nothing.** The app may report another name (its "app class") than the one in the block. Click on the app's window, hold Shift, Option and Cmd, and press the I key twice quickly. A window opens with the app class at the top. In the block, the name is in the line with `matchProps(clas=`, between `^` and `$`. Put yours there; capital letters do not matter. If there are several names with `|` between them, add yours to the list and keep the others. The block for the KDE apps has two such lines. [This Wiki article](https://github.com/RedBearAK/toshy/wiki/Toshifying-a-New-Linux-Application) tells more about app classes and about writing your own keymaps.

**The app does something else.** You or your distro may have changed the app's own shortcuts. The blocks expect the app's defaults.

## How to remove one

Delete the block from the config file, from its first line with `###` to its last line with `(ctx) )`, and restart Toshy as above. If you made no other changes since, you can also put the copy back:

```sh
cp ~/toshy_config_copy.py ~/.config/toshy/toshy_config.py
```

## What a block must not do

If you change a block or write a new one:

- Leave the shortcuts alone that mean the same everywhere: Cmd+Z, X, C, V, A, S, W, Q and Tab. Your block comes before Toshy's own shortcuts and replaces them in that app.
- Name the app exactly. A name that is too general, such as `.*`, changes shortcuts in other apps too.
- Do not use a keymap name or a `usr_is_...` name twice.
- On the left side, `RC` is Cmd, `Super` is Control and `Alt` is Option. On the right side, write the shortcut the app itself expects, where `C` is Ctrl.

A keymap that works well for you is welcome as an issue or a pull request, one page per app.
