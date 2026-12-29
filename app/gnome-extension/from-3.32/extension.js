// Toshy Window Info: tells the Toshy keymapper which window has the focus.
// This copy is for GNOME 3.32 to 44 and is finished: these releases don't change any more.
// GNOME 45 and later load ES modules, which need the other copy.

/* exported init */

const {Gio, GLib, Shell} = imports.gi;

const Main = imports.ui.main;

// The same text in both copies from here to "end of common part"; a test compares them.

const OBJECT_PATH = '/app/toshy/GnomeWindowInfo';

const INTERFACE_XML = `
<node>
    <interface name="app.toshy.GnomeWindowInfo">
        <method name="GetWindowInfo">
            <arg type="a{sv}" direction="out" name="info"/>
        </method>
        <property name="InterfaceVersion" type="u" access="read"/>
        <property name="Capabilities" type="as" access="read"/>
    </interface>
</node>`;

// Parsed once and kept for the whole session. GJS has GLib build a lookup table for each parsed
// interface, found by its memory address, and never releases it. Parsed again at each unlock, a
// new one can get the address of an old one, and GLib then answers "No such method".
const INTERFACE_INFO = Gio.DBusInterfaceInfo.new_for_xml(INTERFACE_XML);

class WindowInfoService {
    get InterfaceVersion() {
        return 1;
    }

    // The keys GetWindowInfo() can answer with. A later version adds names here, it never
    // changes or drops one, so Toshy can ask for a name and not compare version numbers.
    get Capabilities() {
        return ['class', 'title', 'keyboard'];
    }

    // One call per key press, so it reads what is needed and nothing else.
    GetWindowInfo() {
        // null is no focused window; undefined is a GNOME without this property, which is an error.
        // An error of this kind only goes to the caller. GJS would log any other with its stack,
        // and that with every key press.
        const window = global.display.focus_window;
        if (window === undefined) {
            throw new Gio.DBusError({
                code: Gio.DBusError.FAILED,
                message: 'global.display.focus_window is gone',
            });
        }

        const info = {};
        this._add(info, 'class', () => window ? window.get_wm_class() : '');
        this._add(info, 'title', () => window ? window.get_title() : '');
        this._add(info, 'keyboard', () => this._keyboardOwner());
        return info;
    }

    // Each value is read on its own: when a GNOME release drops one call, or a window has a
    // title that is not valid text, the other values still arrive and that key is missing.
    _add(info, key, read) {
        try {
            info[key] = new GLib.Variant('s', read() || '');
        } catch (e) {
            // No log line here, it would repeat with every key press.
        }
    }

    // Who gets the next key press. The shell keeps naming the last focused window while its own
    // overview, dialogs and menus have the keyboard, so the window alone is not the answer.
    _keyboardOwner() {
        switch (Main.actionMode) {
        case undefined:
            return '';      // this release has no such value: Toshy then goes by the window
        case Shell.ActionMode.NORMAL:
            return this._shellPartHasFocus() ? 'notification' : 'window';
        case Shell.ActionMode.OVERVIEW:
            return 'overview';
        case Shell.ActionMode.SYSTEM_MODAL:
            return 'dialog';
        case Shell.ActionMode.POPUP:
            return 'menu';
        default:
            return 'shell';
        }
    }

    // A focused notification has no mode of its own. Nor have the top bar after Ctrl+Alt+Tab and
    // the "is not responding" dialog, which count as one here. GNOME asks the same value for each
    // key press: while a part of the shell has the key focus, no window gets the key. A part that
    // is not on the screen doesn't count: GNOME 51 leaves the focus on the closed overview when
    // there is no window.
    _shellPartHasFocus() {
        const part = global.stage.key_focus;
        return !!part && part.mapped;
    }
}

// End of common part.

class ToshyWindowInfoExtension {
    enable() {
        this._exported = Gio.DBusExportedObject.wrapJSObject(INTERFACE_INFO, new WindowInfoService());
        this._exported.export(Gio.DBus.session, OBJECT_PATH);
    }

    disable() {
        // Not there when enable() failed.
        if (this._exported)
            this._exported.unexport();
        this._exported = null;
    }
}

function init() {
    return new ToshyWindowInfoExtension();
}

// End of file //
