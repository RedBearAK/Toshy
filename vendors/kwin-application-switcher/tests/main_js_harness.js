// Mock harness for package/contents/code/main.js of kwin-application-switcher.
// Usage: node main_js_harness.js <path to main.js>
"use strict";
const fs = require("fs");
const vm = require("vm");

const scriptPath = process.argv[2];
if (!scriptPath) { console.error("usage: node main_js_harness.js <path to main.js>"); process.exit(2); }
const source = fs.readFileSync(scriptPath, "utf8");

// Property types as KWin gives them to JavaScript, read in KWin 5.24, 5.27, 6.0, 6.6 and 6.8:
// Plasma 6 has a list of desktop objects, Plasma 5 an Array of desktop numbers; the activities are a
// list that is not an Array on both.
const mainDesktop = { name: "Desktop 1" };
const otherDesktop = { name: "Desktop 2" };
function makeWindow(name, resourceClass, stackingOrder, shape) {
    const window = { caption: name, resourceClass: resourceClass, minimized: false };
    if (stackingOrder !== undefined) window.stackingOrder = stackingOrder;
    if (shape === "kde6") window.desktops = listForms.sequence([mainDesktop]);
    else window.x11DesktopIds = [1];
    window.activities = listForms.sequence([]);
    return window;
}

// The forms in which KWin's window list reaches JavaScript. Qt decides this, not the Plasma version:
// - array: a real Array, up to Qt 6.6 (Plasma 5, and Plasma 6.0 and 6.1 on Qt 6.6)
// - sequence: Qt 6.7 and later; it has the methods of an Array, but Array.isArray() is false
// - lengthAndIndexes: the least the script needs; no KWin is known to return this
const listForms = {
    array: windows => windows.slice(),
    sequence: windows => fillList(Object.create(Array.prototype), windows),
    lengthAndIndexes: windows => fillList({}, windows),
};
function fillList(list, windows) {
    windows.forEach((window, index) => { list[index] = window; });
    Object.defineProperty(list, "length", { value: windows.length });
    return list;
}

// Build a fresh environment and load the script into its own vm context.
function loadScript(options) {
    const shape = options.shape;
    const reEmit = options.reEmit !== false;
    const record = { assignments: [], errors: [], debugs: [] };
    const handlers = [];
    let current = options.initialActive || null;
    const windows = options.windows || [];
    const throwOn = options.throwOn || null;
    // Time only passes in wait(). Things to come are kept in order: { due, run }
    let clock = 0;
    let echoesDue = 0;
    const pending = [];
    function later(due, run) {
        const entry = { due, run };
        pending.push(entry);
        pending.sort((one, other) => one.due - other.due);
        return entry;
    }
    function wait(milliseconds) {
        const end = clock + milliseconds;
        for (let steps = 0; pending.length > 0 && pending[0].due <= end; steps++) {
            if (steps > 5000) throw new Error("no end of events");
            const entry = pending.shift();
            clock = entry.due;
            entry.run();
        }
        clock = end;
    }
    // KWin's QTimer, as far as the script uses it: single shot only
    class MockTimer {
        constructor() {
            const ends = [];
            this.interval = 0;
            this.entry = null;
            this.timeout = { connect: handler => ends.push(handler) };
            this.ends = ends;
        }
        get active() { return this.entry !== null; }
        start() {
            if (this.singleShot !== true) throw new Error("the mock timer is single shot only");
            if (this.entry) pending.splice(pending.indexOf(this.entry), 1);
            this.entry = later(clock + this.interval, () => { this.entry = null; this.ends.forEach(end => end()); });
        }
    }
    const listForm = options.listForm || (options.shape === "kde6" ? "sequence" : "array");
    const listWindows = options.listWindows || (() => listForms[listForm](windows));

    // As KWin's Window::findModal(): the innermost modal dialog below a window, also through dialogs
    // that are not modal themselves.
    function findModal(owner) {
        for (const child of windows.filter(other => other.transientFor === owner)) {
            const modal = (child !== owner.transientFor && findModal(child)) || (child.modal ? child : null);
            if (modal) return modal;
        }
        return null;
    }
    // options.grabs: a program that moves the focus to another window as soon as one of its windows gets it
    function giveFocus(window) {
        current = window;
        handlers.forEach(handler => handler(window));
        if (options.grabs && options.grabs.has(window)) later(clock + 5, () => giveFocus(options.grabs.get(window)));
    }
    // options.echoDelay: KWin reports each activation by the script that much later than the one before, as
    // for X11 windows before Plasma 6.6. Otherwise it reports at once, and nothing for the active window.
    // options.groupMembers: windows that hand the focus to options.groupDialog, which names no parent window
    function assign(window) {
        record.assignments.push(window ? window.caption : String(window));
        if (throwOn && window === throwOn) throw new Error("mock setter failure for '" + window.caption + "'");
        clock += options.raiseTime || 0;
        const focused = ((options.groupMembers || []).includes(window) && options.groupDialog) || findModal(window) || window;
        if (options.echoDelay) {
            echoesDue = Math.max(echoesDue, clock) + options.echoDelay;
            later(echoesDue, () => { if (windows.includes(focused)) giveFocus(focused); });
        } else if (!reEmit) {
            current = focused;
        } else if (focused !== current) {
            giveFocus(focused);
        }
    }
    const signal = { connect: handler => handlers.push(handler) };
    const workspace = { currentDesktop: shape === "kde6" ? mainDesktop : 1, currentActivity: "mainActivity" };
    if (shape === "kde6") {
        workspace.windowList = listWindows;
        Object.defineProperty(workspace, "activeWindow", { get: () => current, set: assign });
        workspace.windowActivated = signal;
    } else {
        workspace.clientList = listWindows;
        Object.defineProperty(workspace, "activeClient", { get: () => current, set: assign });
        workspace.clientActivated = signal;
    }
    const consoleMock = {
        debug: (...args) => record.debugs.push(args.join(" ")),
        log: (...args) => record.debugs.push(args.join(" ")),
        warn: (...args) => record.errors.push(args.join(" ")),
        error: (...args) => record.errors.push(args.join(" ")),
    };
    const context = vm.createContext({
        readConfig: (key, fallback) => (key === "debugMode" ? !!options.debugMode : fallback),
        console: consoleMock,
        workspace: workspace,
        QTimer: MockTimer,
    });
    vm.runInContext(source, context, { filename: scriptPath });
    // Simulate the user choosing a window, long after the last raise or right now.
    function activate(window) {
        wait(1000);
        giveFocus(window);
    }
    // Simulate a new window, which may open without the focus.
    function open(window) {
        windows.push(window);
    }
    // Simulate a window being closed.
    function remove(window) {
        const index = windows.indexOf(window);
        if (index !== -1) windows.splice(index, 1);
    }
    return { record, wait, activate, activateNow: giveFocus, open, remove, context, handlerCount: () => handlers.length };
}

const results = [];
function check(name, expected, actual, extra) {
    const pass = JSON.stringify(expected) === JSON.stringify(actual) && (extra === undefined || extra.ok);
    let line = name + ": " + (pass ? "PASS" : "FAIL");
    if (!pass) {
        line += " expected [" + expected.join(", ") + "] actual [" + actual.join(", ") + "]";
        if (extra && !extra.ok) line += " (" + extra.why + ")";
    }
    console.log(line);
    results.push(pass);
}

function guarded(name, body) {
    try { body(); }
    catch (err) { console.log(name + ": FAIL exception escaped: " + err); results.push(false); }
}

// Scenario 1: a sibling stacked above the activated window, which sits in the middle of the stack.
function activatedNotTopmost(shape, reEmit) {
    const name = "activatedNotTopmost " + shape + (reEmit ? " re-emit" : " no-re-emit");
    guarded(name, () => {
        const olderWindow = makeWindow("olderWindow", "firefox", 1, shape);
        const mainWindow = makeWindow("mainWindow", "firefox", 2, shape);
        const upperWindow = makeWindow("upperWindow", "firefox", 5, shape);
        const otherAppWindow = makeWindow("otherAppWindow", "konsole", 4, shape);
        const env = loadScript({ shape, reEmit, windows: [olderWindow, mainWindow, upperWindow, otherAppWindow],
            initialActive: otherAppWindow });
        env.activate(mainWindow);
        check(name, ["olderWindow", "upperWindow", "mainWindow"], env.record.assignments);
    });
}
activatedNotTopmost("kde6", true);
activatedNotTopmost("kde5", true);
activatedNotTopmost("kde6", false);

// Scenario 2: activated window already topmost of its app.
guarded("alreadyTopmost", () => {
    const olderWindow = makeWindow("olderWindow", "firefox", 1, "kde6");
    const middleWindow = makeWindow("middleWindow", "firefox", 2, "kde6");
    const mainWindow = makeWindow("mainWindow", "firefox", 6, "kde6");
    const otherAppWindow = makeWindow("otherAppWindow", "konsole", 4, "kde6");
    const env = loadScript({ shape: "kde6", windows: [mainWindow, middleWindow, olderWindow, otherAppWindow],
        initialActive: otherAppWindow });
    env.activate(mainWindow);
    check("alreadyTopmost", ["olderWindow", "middleWindow", "mainWindow"], env.record.assignments);
});

// Scenario 3: no stackingOrder property on any window.
guarded("noStackingOrder", () => {
    const mainWindow = makeWindow("mainWindow", "firefox", undefined, "kde6");
    const olderWindow = makeWindow("olderWindow", "firefox", undefined, "kde6");
    const upperWindow = makeWindow("upperWindow", "firefox", undefined, "kde6");
    const otherAppWindow = makeWindow("otherAppWindow", "konsole", undefined, "kde6");
    const env = loadScript({ shape: "kde6", windows: [mainWindow, olderWindow, upperWindow, otherAppWindow],
        initialActive: otherAppWindow });
    env.activate(mainWindow);
    check("noStackingOrder", ["olderWindow", "upperWindow", "mainWindow"], env.record.assignments);
});

// Scenario 4: same app activated again, no app switch.
guarded("sameAppAgain", () => {
    const olderWindow = makeWindow("olderWindow", "firefox", 1, "kde6");
    const mainWindow = makeWindow("mainWindow", "firefox", 2, "kde6");
    const env = loadScript({ shape: "kde6", windows: [olderWindow, mainWindow], initialActive: olderWindow });
    env.activate(mainWindow);
    check("sameAppAgain", [], env.record.assignments);
});

// Scenario 5: ignored app activated.
guarded("ignoredApp", () => {
    const shellWindow = makeWindow("shellWindow", "plasmashell", 1, "kde6");
    const panelWindow = makeWindow("panelWindow", "plasmashell", 2, "kde6");
    const otherAppWindow = makeWindow("otherAppWindow", "konsole", 3, "kde6");
    const env = loadScript({ shape: "kde6", windows: [shellWindow, panelWindow, otherAppWindow],
        initialActive: otherAppWindow });
    env.activate(shellWindow);
    check("ignoredApp", [], env.record.assignments);
});

// Scenario 6: startup with no active window and an empty window list.
for (const shape of ["kde6", "kde5"]) {
    const name = "emptyStartup " + shape;
    guarded(name, () => {
        const env = loadScript({ shape, windows: [], initialActive: null });
        const mainWindow = makeWindow("mainWindow", "firefox", 1, shape);
        env.activate(mainWindow);
        check(name, ["mainWindow"], env.record.assignments,
            { ok: env.handlerCount() === 1, why: "handler count " + env.handlerCount() });
    });
}

// Scenario 7: a setter failure is reported via console.error with debugMode off.
guarded("errorVisible", () => {
    const olderWindow = makeWindow("olderWindow", "firefox", 1, "kde6");
    const mainWindow = makeWindow("mainWindow", "firefox", 2, "kde6");
    const upperWindow = makeWindow("upperWindow", "firefox", 5, "kde6");
    const otherAppWindow = makeWindow("otherAppWindow", "konsole", 4, "kde6");
    const env = loadScript({ shape: "kde6", debugMode: false, throwOn: olderWindow,
        windows: [olderWindow, mainWindow, upperWindow, otherAppWindow], initialActive: otherAppWindow });
    env.activate(mainWindow);
    const prefixed = env.record.errors.filter(text => text.startsWith("applicationswitcher:"));
    check("errorVisible", ["olderWindow", "upperWindow", "mainWindow"], env.record.assignments,
        { ok: prefixed.length >= 1, why: "console.error calls with prefix: " + prefixed.length });
});

// Scenario 8: a closed window is not raised when its app is activated again.
for (const shape of ["kde6", "kde5"]) {
    const name = "closedWindowNotRaised " + shape;
    guarded(name, () => {
        const olderWindow = makeWindow("olderWindow", "firefox", 1, shape);
        const closedWindow = makeWindow("closedWindow", "firefox", 2, shape);
        const mainWindow = makeWindow("mainWindow", "firefox", 3, shape);
        const otherAppWindow = makeWindow("otherAppWindow", "konsole", 4, shape);
        const env = loadScript({ shape, windows: [olderWindow, closedWindow, mainWindow, otherAppWindow],
            initialActive: mainWindow });
        env.remove(closedWindow);
        env.activate(otherAppWindow);
        env.record.assignments.length = 0;
        env.activate(mainWindow);
        check(name, ["olderWindow", "mainWindow"], env.record.assignments);
    });
}

// Scenario 9: an app's only window is closed, then a new window of that app arrives.
guarded("closedLastWindow", () => {
    const onlyWindow = makeWindow("onlyWindow", "firefox", 1, "kde6");
    const otherAppWindow = makeWindow("otherAppWindow", "konsole", 2, "kde6");
    const env = loadScript({ shape: "kde6", windows: [onlyWindow, otherAppWindow], initialActive: otherAppWindow });
    env.remove(onlyWindow);
    const newWindow = makeWindow("newWindow", "firefox", 3, "kde6");
    env.open(newWindow);
    env.activate(newWindow);
    check("closedLastWindow", ["newWindow"], env.record.assignments);
});

// Scenario 10: the desktop checks return a falsy value for a null window.
guarded("nullWindowDesktopCheck", () => {
    const env = loadScript({ shape: "kde6", windows: [] });
    const outcomes = [];
    for (const fnName of ["isAppOnCurrentDesktopKDE6", "isAppOnCurrentDesktopKDE5"]) {
        try { outcomes.push(fnName + "=" + (env.context[fnName](null) ? "truthy" : "falsy")); }
        catch (err) { outcomes.push(fnName + " threw " + err); }
    }
    check("nullWindowDesktopCheck",
        ["isAppOnCurrentDesktopKDE6=falsy", "isAppOnCurrentDesktopKDE5=falsy"], outcomes);
});

// Scenario 11: captions and app names in log messages are wrapped in single quotes.
guarded("quotedNames", () => {
    const brokenWindow = makeWindow("Broken Window", "someapp", 1, "kde6");
    const someWindow = makeWindow("Some Window", "someapp", 2, "kde6");
    const otherAppWindow = makeWindow("otherAppWindow", "konsole", 4, "kde6");
    const env = loadScript({ shape: "kde6", debugMode: true, throwOn: brokenWindow,
        windows: [brokenWindow, someWindow, otherAppWindow], initialActive: otherAppWindow });
    env.activate(someWindow);
    const outcomes = [
        "caption in debug=" + env.record.debugs.some(text => text === "applicationswitcher: activated 'Some Window'"),
        "app in debug=" + env.record.debugs.some(text => text === "applicationswitcher: app 'someapp'"),
        "caption in error=" + env.record.errors.some(text => text.includes("error raising window 'Broken Window'")),
    ];
    check("quotedNames", ["caption in debug=true", "app in debug=true", "caption in error=true"], outcomes);
});

// Scenario 12: windows that are open when the script loads are grouped, whatever form KWin's list has,
// and loading alone raises nothing.
for (const shape of ["kde6", "kde5"]) {
    for (const listForm of Object.keys(listForms)) {
        const name = "openBeforeLoad " + shape + " " + listForm;
        guarded(name, () => {
            const topWindow = makeWindow("topWindow", "firefox", 7, shape);
            const lowestWindow = makeWindow("lowestWindow", "firefox", 1, shape);
            const mainWindow = makeWindow("mainWindow", "firefox", 5, shape);
            const lowerWindow = makeWindow("lowerWindow", "Firefox", 2, shape);
            const otherAppWindow = makeWindow("otherAppWindow", "konsole", 8, shape);
            const lonelyWindow = makeWindow("lonelyWindow", "dolphin", 4, shape);
            const env = loadScript({ shape, listForm, initialActive: otherAppWindow,
                windows: [topWindow, lowestWindow, otherAppWindow, mainWindow, lonelyWindow, lowerWindow] });
            const raisedAtLoad = env.record.assignments.length;
            const problems = env.record.errors.length;
            env.activate(mainWindow);
            check(name, ["lowestWindow", "lowerWindow", "topWindow", "mainWindow"], env.record.assignments,
                { ok: raisedAtLoad === 0 && problems === 0,
                  why: "raised at load: " + raisedAtLoad + ", errors: " + env.record.errors.join(" / ") });
        });
    }
}

// Scenario 13: a window list the script cannot read is reported once with debugMode off, and the chosen window is
// activated alone.
for (const shape of ["kde6", "kde5"]) {
    const unusableLists = { missing: undefined, nothing: null, opaque: { objectName: "variant" } };
    for (const kind of Object.keys(unusableLists)) {
        const name = "unusableWindowList " + shape + " " + kind;
        guarded(name, () => {
            const mainWindow = makeWindow("mainWindow", "firefox", 3, shape);
            const siblingWindow = makeWindow("siblingWindow", "firefox", 1, shape);
            const otherAppWindow = makeWindow("otherAppWindow", "konsole", 2, shape);
            const env = loadScript({ shape, debugMode: false, listWindows: () => unusableLists[kind],
                initialActive: otherAppWindow });
            env.activate(siblingWindow);
            env.activate(otherAppWindow);
            env.record.assignments.length = 0;
            env.activate(mainWindow);
            const reports = env.record.errors.filter(text => text.startsWith("applicationswitcher: KWin's window list can't be read"));
            check(name, ["mainWindow"], env.record.assignments,
                { ok: reports.length === 1 && env.record.errors.length === 1, why: "reports: " + reports.length });
        });
    }
}

// Scenario 14: X11 menus and tooltips, which KWin lists but does not manage, are never raised, nor is a
// window that is closing.
for (const shape of ["kde6", "kde5"]) {
    const name = "unmanagedNotRaised " + shape;
    guarded(name, () => {
        const mainWindow = makeWindow("mainWindow", "firefox", 1, shape);
        const menuWindow = makeWindow("menuWindow", "firefox", 6, shape);
        const siblingWindow = makeWindow("siblingWindow", "firefox", 3, shape);
        const otherAppWindow = makeWindow("otherAppWindow", "konsole", 4, shape);
        const tooltipWindow = makeWindow("tooltipWindow", "firefox", 5, shape);
        for (const window of [mainWindow, siblingWindow, otherAppWindow]) window.managed = true;
        for (const window of [menuWindow, tooltipWindow]) window.managed = false;
        const closingWindow = makeWindow("closingWindow", "firefox", 2, shape);
        closingWindow.deleted = true;
        const env = loadScript({ shape, windows: [mainWindow, menuWindow, siblingWindow, closingWindow, otherAppWindow, tooltipWindow],
            initialActive: otherAppWindow });
        env.activate(mainWindow);
        check(name, ["siblingWindow", "mainWindow"], env.record.assignments);
    });
}

// Scenario 15: a window that changed its class while open is raised with the app it belongs to now, also if it has
// not had the focus since, and no longer with its old app.
// Raising it with its old app made KWin freeze: each raise looked like a switch to another app.
for (const shape of ["kde6", "kde5"]) {
    const name = "changedClass " + shape;
    guarded(name, () => {
        const mainWindow = makeWindow("mainWindow", "soffice", 1, shape);
        const changedWindow = makeWindow("changedWindow", "soffice", 5, shape);
        const siblingWindow = makeWindow("siblingWindow", "soffice", 2, shape);
        const otherAppWindow = makeWindow("otherAppWindow", "konsole", 4, shape);
        const env = loadScript({ shape, windows: [mainWindow, changedWindow, siblingWindow, otherAppWindow],
            initialActive: otherAppWindow });
        changedWindow.resourceClass = "libreoffice-writer";
        env.activate(mainWindow);
        env.activate(otherAppWindow);
        const documentWindow = makeWindow("documentWindow", "libreoffice-writer", 7, shape);
        env.open(documentWindow);
        env.activate(documentWindow);
        check(name, ["siblingWindow", "mainWindow", "otherAppWindow", "changedWindow", "documentWindow"], env.record.assignments,
            { ok: env.record.errors.length === 0, why: env.record.errors[0] });
    });
}

// Scenario 16: a modal dialog of another class counts as part of its window's app. KWin focuses the dialog
// when its window is raised, which must not look like a switch to another app.
for (const shape of ["kde6", "kde5"]) {
    const name = "foreignModalDialog " + shape;
    guarded(name, () => {
        const mainWindow = makeWindow("mainWindow", "firefox", 1, shape);
        const parentWindow = makeWindow("parentWindow", "firefox", 2, shape);
        const lastWindow = makeWindow("lastWindow", "firefox", 3, shape);
        const fileDialog = makeWindow("fileDialog", "portal-dialog", 5, shape);
        const otherAppWindow = makeWindow("otherAppWindow", "konsole", 4, shape);
        fileDialog.modal = true;
        fileDialog.transientFor = parentWindow;
        const env = loadScript({ shape, windows: [mainWindow, parentWindow, lastWindow, fileDialog, otherAppWindow],
            initialActive: otherAppWindow });
        env.activate(mainWindow);
        env.activate(otherAppWindow);
        env.activate(fileDialog);
        check(name, ["parentWindow", "lastWindow", "fileDialog", "mainWindow", "otherAppWindow",
            "mainWindow", "parentWindow", "lastWindow", "fileDialog"], env.record.assignments,
            { ok: env.record.errors.length === 0, why: env.record.errors[0] });
    });
}

// Scenario 17: dialogs that name each other as parent do not hang the script.
guarded("circularDialogs", () => {
    const firstDialog = makeWindow("firstDialog", "firefox", 1, "kde6");
    const secondDialog = makeWindow("secondDialog", "firefox", 2, "kde6");
    for (const dialog of [firstDialog, secondDialog]) dialog.modal = true;
    firstDialog.transientFor = secondDialog;
    secondDialog.transientFor = firstDialog;
    const env = loadScript({ shape: "kde6", reEmit: false, windows: [firstDialog, secondDialog] });
    env.activate(firstDialog);
    check("circularDialogs", ["secondDialog", "firstDialog"], env.record.assignments);
});

// Scenario 18: only windows on the current desktop and activity, or on all of them, are raised.
for (const shape of ["kde6", "kde5"]) {
    const name = "desktopsAndActivities " + shape;
    guarded(name, () => {
        const desktopList = desktops => shape === "kde6" ? listForms.sequence(desktops)
            : desktops.map(desktop => desktop === mainDesktop ? 1 : 2);
        const place = (window, desktops, activities) => {
            window[shape === "kde6" ? "desktops" : "x11DesktopIds"] = desktopList(desktops);
            window.activities = listForms.sequence(activities);
            return window;
        };
        const mainWindow = makeWindow("mainWindow", "firefox", 1, shape);
        const everywhere = place(makeWindow("everywhere", "firefox", 2, shape), [], []);
        const elsewhere = place(makeWindow("elsewhere", "firefox", 3, shape), [otherDesktop], []);
        const onBoth = place(makeWindow("onBoth", "firefox", 4, shape), [otherDesktop, mainDesktop], ["mainActivity"]);
        const otherActivity = place(makeWindow("otherActivity", "firefox", 5, shape), [mainDesktop], ["gaming"]);
        const otherAppWindow = makeWindow("otherAppWindow", "konsole", 6, shape);
        const env = loadScript({ shape, windows: [mainWindow, everywhere, elsewhere, onBoth, otherActivity, otherAppWindow],
            initialActive: otherAppWindow });
        env.activate(mainWindow);
        check(name, ["everywhere", "onBoth", "mainWindow"], env.record.assignments,
            { ok: env.record.errors.length === 0, why: env.record.errors[0] });
    });
}

// The window class as KWin before Plasma 5.27 gives it: an ArrayBuffer, whose text String() gives in Qt 5.
function classBytes(text) {
    const bytes = Uint8Array.from(Buffer.from(text)).buffer;
    Object.defineProperty(bytes, "toString", { value: () => text });
    return bytes;
}

// Scenario 19: a window class that arrives as bytes is read like a string.
guarded("classAsBytes", () => {
    const mainWindow = makeWindow("mainWindow", classBytes("org.kde.Dolphin"), 1, "kde5");
    const upperWindow = makeWindow("upperWindow", classBytes("org.kde.Dolphin"), 3, "kde5");
    const editorWindow = makeWindow("editorWindow", classBytes("org.kde.kate"), 2, "kde5");
    const otherAppWindow = makeWindow("otherAppWindow", classBytes("org.kde.konsole"), 4, "kde5");
    const env = loadScript({ shape: "kde5", windows: [mainWindow, upperWindow, editorWindow, otherAppWindow],
        initialActive: otherAppWindow });
    env.activate(mainWindow);
    check("classAsBytes", ["upperWindow", "mainWindow"], env.record.assignments,
        { ok: env.record.errors.length === 0, why: env.record.errors[0] });
});

// Scenario 20: a property the script can't read is reported with debugMode off, once and not at every switch.
const unreadableProperties = {
    "class missing": window => { delete window.resourceClass; },
    "class without text": window => { window.resourceClass = new ArrayBuffer(4); },
    "desktops missing": window => { delete window.desktops; },
    "desktops without includes": window => { window.desktops = { length: 1, 0: mainDesktop }; },
    "activities missing": window => { delete window.activities; },
    "activities without includes": window => { window.activities = { length: 0 }; },
    "stackingOrder missing": window => { delete window.stackingOrder; },
};
for (const problem of Object.keys(unreadableProperties)) {
    const name = "reportedOnce " + problem;
    guarded(name, () => {
        const oneWindow = makeWindow("oneWindow", "firefox", 1, "kde6");
        const nextWindow = makeWindow("nextWindow", "firefox", 2, "kde6");
        const otherAppWindow = makeWindow("otherAppWindow", "konsole", 3, "kde6");
        for (const window of [oneWindow, nextWindow]) unreadableProperties[problem](window);
        const env = loadScript({ shape: "kde6", debugMode: false, windows: [oneWindow, nextWindow, otherAppWindow],
            initialActive: otherAppWindow });
        for (const window of [oneWindow, otherAppWindow, nextWindow, oneWindow, otherAppWindow, oneWindow]) env.activate(window);
        const prefixed = env.record.errors.filter(text => text.startsWith("applicationswitcher: "));
        check(name, ["1 report"], [prefixed.length + " report" + (prefixed.length === 1 ? "" : "s: " + prefixed.join(" / "))]);
    });
}

// Scenario 21: ordinary situations print nothing: no active window, a window with an empty class.
for (const shape of ["kde6", "kde5"]) {
    const name = "ordinaryStaysQuiet " + shape;
    guarded(name, () => {
        const namelessWindow = makeWindow("namelessWindow", "", 1, shape);
        const mainWindow = makeWindow("mainWindow", "firefox", 2, shape);
        const env = loadScript({ shape, windows: [namelessWindow, mainWindow], initialActive: null });
        for (const window of [null, mainWindow, namelessWindow, null, mainWindow]) env.activate(window);
        check(name, ["mainWindow", "mainWindow"], env.record.assignments,
            { ok: env.record.errors.length === 0, why: env.record.errors[0] });
    });
}

// Scenario 22: a window that opened without the focus is raised with its app, a closed one or a menu is not,
// and opening a window raises nothing.
for (const shape of ["kde6", "kde5"]) {
    const name = "openedUnfocused " + shape;
    guarded(name, () => {
        const mainWindow = makeWindow("mainWindow", "firefox", 1, shape);
        const otherAppWindow = makeWindow("otherAppWindow", "konsole", 6, shape);
        const env = loadScript({ shape, windows: [mainWindow, otherAppWindow], initialActive: otherAppWindow });
        const backgroundWindow = makeWindow("backgroundWindow", "firefox", 5, shape);
        const closedWindow = makeWindow("closedWindow", "firefox", 4, shape);
        const menuWindow = makeWindow("menuWindow", "firefox", 7, shape);
        const lowerWindow = makeWindow("lowerWindow", "firefox", 2, shape);
        menuWindow.managed = false;
        for (const window of [backgroundWindow, closedWindow, menuWindow, lowerWindow]) env.open(window);
        const raisedOnOpening = env.record.assignments.length;
        env.remove(closedWindow);
        env.activate(mainWindow);
        check(name, ["lowerWindow", "backgroundWindow", "mainWindow"], env.record.assignments,
            { ok: raisedOnOpening === 0, why: "raised on opening: " + raisedOnOpening });
    });
}

// Scenario 23: a dock and a notification of an app are not raised with it, and activating one raises nothing.
for (const shape of ["kde6", "kde5"]) {
    const name = "specialWindows " + shape;
    guarded(name, () => {
        const olderWindow = makeWindow("olderWindow", "firefox", 1, shape);
        const mainWindow = makeWindow("mainWindow", "firefox", 3, shape);
        const dockWindow = makeWindow("dockWindow", "firefox", 6, shape);
        const noticeWindow = makeWindow("noticeWindow", "firefox", 7, shape);
        const otherAppWindow = makeWindow("otherAppWindow", "konsole", 5, shape);
        dockWindow.specialWindow = noticeWindow.specialWindow = true;
        const env = loadScript({ shape, windows: [olderWindow, dockWindow, mainWindow, otherAppWindow],
            initialActive: otherAppWindow });
        env.open(noticeWindow);
        env.activate(dockWindow);
        const raisedByDock = env.record.assignments.length;
        env.activate(mainWindow);
        check(name, ["olderWindow", "mainWindow"], env.record.assignments,
            { ok: raisedByDock === 0, why: "raised by the dock: " + raisedByDock });
    });
}

// The next scenarios are about the focus moving while a raise settles. The windows of three apps:
function threeApps(shape) {
    const all = {};
    for (const [caption, app, position] of [["olderWindow", "firefox", 1], ["terminalWindow", "konsole", 2],
        ["mainWindow", "firefox", 3], ["editorWindow", "kate", 4], ["secondTerminal", "konsole", 5],
        ["upperWindow", "firefox", 6]]) all[caption] = makeWindow(caption, app, position, shape);
    return all;
}
const firefoxRaise = ["olderWindow", "upperWindow", "mainWindow"];
const konsoleRaise = ["secondTerminal", "terminalWindow"];

// Scenario 24: KWin before Plasma 6.6 reports activated X11 windows late, one after the other. The reports of one
// app's raise arrive after the switch to the next app; each app is raised once more at most, not without end,
// also when raising takes longer than the script waits.
for (const [shape, raiseTime] of [["kde6", 0], ["kde5", 0], ["kde6", 70], ["kde5", 55]]) {
    const name = "lateReports " + shape + (raiseTime ? " slow" : "");
    guarded(name, () => {
        const all = threeApps(shape);
        const env = loadScript({ shape, windows: Object.values(all), initialActive: all.editorWindow,
            echoDelay: raiseTime ? 100 : 60, raiseTime });
        env.activate(all.mainWindow);
        env.wait(10);
        env.activateNow(all.terminalWindow);
        const atOnce = env.record.assignments.length;
        env.wait(5000);
        check(name, [...firefoxRaise, ...firefoxRaise], env.record.assignments,
            { ok: atOnce === 3 && env.record.errors.length === 0, why: "at once " + atOnce + ", " + env.record.errors[0] });
    });
}

// Scenario 25: the user switches on before the raise has settled. The app that has the focus in the end is raised
// after a moment, also when it is the one the user started with, or when an app with one window came between.
for (const shape of ["kde6", "kde5"]) {
    for (const [label, choices, expected] of [
        ["to another app", ["mainWindow", "terminalWindow"], [firefoxRaise, konsoleRaise]],
        ["and back", ["mainWindow", "terminalWindow", "mainWindow"], [firefoxRaise, firefoxRaise]],
        ["over a single window", ["mainWindow", "editorWindow", "upperWindow"], [firefoxRaise, ["olderWindow", "mainWindow", "upperWindow"]]],
        ["within the app", ["mainWindow", "upperWindow", "olderWindow"], [firefoxRaise]],
        ["three apps", ["terminalWindow", "mainWindow", "editorWindow"], [konsoleRaise, ["editorWindow"]]],
    ]) {
        const name = "quickSwitch " + label + " " + shape;
        guarded(name, () => {
            const all = threeApps(shape);
            const env = loadScript({ shape, windows: Object.values(all), initialActive: makeWindow("elsewhere", "vlc", 9, shape) });
            const counts = [];
            for (const caption of choices) { env.activateNow(all[caption]); env.wait(70); counts.push(env.record.assignments.length); }
            env.wait(60);
            const early = env.record.assignments.length;
            env.wait(40);
            const inTime = env.record.assignments.length;
            env.wait(3000);
            check(name, expected.flat(), env.record.assignments, { ok: early === expected[0].length &&
                inTime === expected.flat().length, why: "raised after 130 ms " + early + ", after 170 ms " + inTime });
        });
    }
}

// Scenario 26: the window chosen last is never reported, because it closed or a dialog opened over it.
// Switching away and back at once still raises the app, and a later raise is not affected.
for (const shape of ["kde6", "kde5"]) {
    for (const reason of ["closed", "dialog"]) {
        const name = "chosenNotReported " + reason + " " + shape;
        guarded(name, () => {
            const all = threeApps(shape);
            const env = loadScript({ shape, windows: Object.values(all), initialActive: all.editorWindow, echoDelay: 15 });
            env.activate(all.mainWindow);
            if (reason === "closed") {
                env.remove(all.mainWindow);
            } else {
                const newDialog = makeWindow("newDialog", "portal-dialog", 8, shape);
                newDialog.modal = true;
                newDialog.transientFor = all.mainWindow;
                env.open(newDialog);
            }
            env.wait(80);
            env.record.assignments.length = 0;
            env.activateNow(all.terminalWindow);
            env.wait(40);
            env.activateNow(all.upperWindow);
            env.wait(3000);
            const back = env.record.assignments.splice(0);
            env.activate(all.terminalWindow);
            env.wait(3000);
            const siblings = reason === "closed" ? ["olderWindow"] : ["olderWindow", "mainWindow", "newDialog"];
            check(name, [...siblings, "upperWindow", ...konsoleRaise], [...back, ...env.record.assignments]);
        });
    }
}

// Scenario 27: two programs take the focus from each other whenever a window of theirs is raised. After five
// raises the script stops and says so once; the next switch by the user works, also to the app left out last.
for (const shape of ["kde6", "kde5"]) {
    const name = "focusFight " + shape;
    guarded(name, () => {
        const all = threeApps(shape);
        const grabs = new Map([[all.upperWindow, all.terminalWindow], [all.secondTerminal, all.mainWindow]]);
        const env = loadScript({ shape, windows: Object.values(all), initialActive: all.editorWindow, grabs });
        const raises = [];
        for (const caption of ["mainWindow", "editorWindow", "mainWindow", "terminalWindow", "editorWindow"]) {
            env.record.assignments.length = 0;
            env.activate(all[caption]);
            env.wait(5000);
            raises.push(env.record.assignments.filter(raised => ["mainWindow", "terminalWindow", "editorWindow"].includes(raised)).length);
        }
        check(name, [5, 1, 5, 5, 1], raises, { ok: env.record.errors.length === 1, why: "reports " + env.record.errors.length });
    });
}

// Scenario 28: while the focus moves on faster than the script waits, nothing more is raised; once it rests,
// the app that has it is raised.
for (const shape of ["kde6", "kde5"]) {
    const name = "restlessFocus " + shape;
    guarded(name, () => {
        const all = threeApps(shape);
        const env = loadScript({ shape, windows: Object.values(all), initialActive: all.editorWindow });
        for (let round = 0; round < 12; round++) {
            for (const caption of ["upperWindow", "terminalWindow", "editorWindow", "terminalWindow"].slice(round % 3)) {
                env.activateNow(all[caption]);
                env.wait(110);
            }
        }
        env.activateNow(all.mainWindow);
        const during = env.record.assignments.length;
        env.wait(2000);
        check(name, ["olderWindow", "mainWindow", "upperWindow", ...firefoxRaise], env.record.assignments,
            { ok: during === 3 && env.record.errors.length === 0, why: "during " + during + ", " + env.record.errors[0] });
    });
}

// Scenario 29: when the focus is looked at again, no window has it, or one of an ignored app or a dock. Nothing is
// raised, and the next switch works.
for (const shape of ["kde6", "kde5"]) {
    for (const holder of ["nothing", "launcher", "dock"]) {
        const name = "settledOn " + holder + " " + shape;
        guarded(name, () => {
            const all = threeApps(shape);
            const holders = { nothing: null, launcher: makeWindow("launcher", "krunner", 8, shape), dock: makeWindow("dock", "kate", 9, shape) };
            holders.dock.specialWindow = true;
            const env = loadScript({ shape, windows: Object.values(all), initialActive: all.editorWindow });
            env.activateNow(all.terminalWindow);
            env.wait(50);
            env.activateNow(holders[holder]);
            env.wait(2000);
            const settled = env.record.assignments.length;
            env.activateNow(all.mainWindow);
            check(name, [...konsoleRaise, ...firefoxRaise], env.record.assignments,
                { ok: settled === 2 && env.record.errors.length === 0, why: "settled " + settled + ", " + env.record.errors[0] });
        });
    }
}

// Scenario 30: a modal dialog of another class takes the focus from raised windows and names no parent, or
// belongs to a dialog that is not modal. It doesn't count as a switch: one raise, no report. A question on a file
// dialog on a window counts with the window's app.
for (const shape of ["kde6", "kde5"]) {
    for (const echoDelay of [0, 40]) {
        const suffix = " " + shape + (echoDelay ? " late" : "");
        guarded("parentlessDialog" + suffix, () => {
            const all = threeApps(shape);
            const appDialog = makeWindow("appDialog", "portal-dialog", 8, shape);
            appDialog.modal = true;
            const env = loadScript({ shape, echoDelay, windows: [...Object.values(all), appDialog], initialActive: all.editorWindow,
                groupDialog: appDialog, groupMembers: [all.olderWindow, all.upperWindow] });
            env.activate(all.mainWindow);
            env.wait(5000);
            check("parentlessDialog" + suffix, firefoxRaise, env.record.assignments,
                { ok: env.record.errors.length === 0, why: env.record.errors[0] });
        });
        guarded("modalChain" + suffix, () => {
            const all = threeApps(shape);
            const fileDialog = makeWindow("fileDialog", "portal-dialog", 8, shape);
            const questionDialog = makeWindow("questionDialog", "portal-dialog", 9, shape);
            fileDialog.transientFor = all.upperWindow;
            questionDialog.transientFor = fileDialog;
            fileDialog.modal = questionDialog.modal = true;
            const env = loadScript({ shape, echoDelay, windows: [...Object.values(all), fileDialog, questionDialog],
                initialActive: all.editorWindow });
            env.activate(questionDialog);
            env.wait(5000);
            check("modalChain" + suffix, ["olderWindow", "mainWindow", "upperWindow", "fileDialog", "questionDialog"],
                env.record.assignments, { ok: env.record.errors.length === 0, why: env.record.errors[0] });
        });
        guarded("nestedDialog" + suffix, () => {
            const all = threeApps(shape);
            const fileDialog = makeWindow("fileDialog", "portal-dialog", 8, shape);
            const questionDialog = makeWindow("questionDialog", "portal-dialog", 9, shape);
            fileDialog.transientFor = all.upperWindow;
            questionDialog.transientFor = fileDialog;
            questionDialog.modal = true;
            const env = loadScript({ shape, echoDelay, windows: [...Object.values(all), fileDialog, questionDialog],
                initialActive: all.editorWindow });
            env.activate(all.mainWindow);
            env.wait(5000);
            check("nestedDialog" + suffix, firefoxRaise, env.record.assignments,
                { ok: env.record.errors.length === 0, why: env.record.errors[0] });
        });
    }
}

// Scenario 31: a window is activated again even if it is the only one of its app: with focus that follows the
// mouse, KWin itself doesn't raise it.
for (const shape of ["kde6", "kde5"]) {
    const name = "singleWindow " + shape;
    guarded(name, () => {
        const all = threeApps(shape);
        const env = loadScript({ shape, windows: Object.values(all), initialActive: all.mainWindow });
        env.activate(all.editorWindow);
        env.wait(2000);
        check(name, ["editorWindow"], env.record.assignments);
    });
}

// Scenario 32: a new window gets the focus and changes its class before the focus is looked at again, as LibreOffice
// does when it opens a document. It keeps the focus, and is raised with its new app from then on.
for (const shape of ["kde6", "kde5"]) {
    const name = "lateClass " + shape;
    guarded(name, () => {
        const all = threeApps(shape);
        const env = loadScript({ shape, windows: Object.values(all), initialActive: all.terminalWindow });
        const freshWindow = makeWindow("freshWindow", "firefox-starting", 9, shape);
        env.open(freshWindow);
        env.activateNow(freshWindow);
        env.wait(70);
        freshWindow.resourceClass = "firefox";
        env.wait(2000);
        const opened = env.record.assignments.splice(0);
        env.activate(all.editorWindow);
        env.activate(all.mainWindow);
        check(name, ["freshWindow", "olderWindow", "mainWindow", "upperWindow", "freshWindow",
            "editorWindow", "olderWindow", "upperWindow", "freshWindow", "mainWindow"], [...opened, ...env.record.assignments]);
    });
}

// Scenario 33: the chosen window is not among those to raise, because it still counts as minimized or as on another
// desktop, or because KWin's list doesn't have it yet. The raise ends with it all the same, so it keeps the focus.
for (const shape of ["kde6", "kde5"]) {
    for (const reason of ["minimized", "other desktop", "not listed"]) {
        const name = "chosenWindowLast " + reason + " " + shape;
        guarded(name, () => {
            const all = threeApps(shape);
            if (reason === "minimized") all.mainWindow.minimized = true;
            else if (reason === "not listed") all.mainWindow.stackingOrder = -1;
            else if (shape === "kde6") all.mainWindow.desktops = listForms.sequence([{ name: "elsewhere" }]);
            else all.mainWindow.x11DesktopIds = [2];
            const windows = Object.values(all).filter(window => reason !== "not listed" || window !== all.mainWindow);
            const env = loadScript({ shape, windows, initialActive: all.editorWindow });
            env.activate(all.mainWindow);
            env.wait(2000);
            check(name, firefoxRaise, env.record.assignments,
                { ok: env.record.errors.length === 0, why: env.record.errors[0] });
        });
    }
}

const failed = results.filter(pass => !pass).length;
console.log("summary: " + (results.length - failed) + " passed, " + failed + " failed");
process.exit(failed ? 1 : 0);

// End of File //
