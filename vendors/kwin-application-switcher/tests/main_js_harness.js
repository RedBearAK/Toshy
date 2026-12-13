// Mock harness for package/contents/code/main.js of kwin-application-switcher.
// Usage: node main_js_harness.js <path to main.js>
"use strict";
const fs = require("fs");
const vm = require("vm");

const scriptPath = process.argv[2];
if (!scriptPath) { console.error("usage: node main_js_harness.js <path to main.js>"); process.exit(2); }
const source = fs.readFileSync(scriptPath, "utf8");

function makeWindow(name, resourceClass, stackingOrder, shape) {
    const window = { caption: name, resourceClass: resourceClass, minimized: false };
    if (stackingOrder !== undefined) window.stackingOrder = stackingOrder;
    if (shape === "kde6") { window.desktops = [1]; window.activities = []; }
    else { window.x11DesktopIds = [1]; window.activities = []; }
    return window;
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

    function assign(window) {
        record.assignments.push(window ? window.caption : String(window));
        if (throwOn && window === throwOn) throw new Error("mock setter failure for '" + window.caption + "'");
        current = window;
        if (reEmit) handlers.forEach(handler => handler(window));
    }
    const signal = { connect: handler => handlers.push(handler) };
    const removedHandlers = [];
    const removedSignal = { connect: handler => removedHandlers.push(handler) };
    const withRemoved = options.noRemovedSignal !== true;
    const workspace = { currentDesktop: 1, currentActivity: "mainActivity" };
    if (shape === "kde6") {
        workspace.windowList = () => windows;
        Object.defineProperty(workspace, "activeWindow", { get: () => current, set: assign });
        workspace.windowActivated = signal;
        if (withRemoved) workspace.windowRemoved = removedSignal;
    } else {
        workspace.clientList = () => windows;
        Object.defineProperty(workspace, "activeClient", { get: () => current, set: assign });
        workspace.clientActivated = signal;
        if (withRemoved) workspace.clientRemoved = removedSignal;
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
    });
    vm.runInContext(source, context, { filename: scriptPath });
    // Simulate KWin emitting the activation signal for a window the user chose.
    function activate(window) {
        current = window;
        handlers.forEach(handler => handler(window));
    }
    // Simulate KWin emitting the removal signal for a window that was closed.
    function remove(window) {
        const index = windows.indexOf(window);
        if (index !== -1) windows.splice(index, 1);
        removedHandlers.forEach(handler => handler(window));
    }
    return { record, activate, remove, context, handlerCount: () => handlers.length };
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
    const keyGone = !Object.prototype.hasOwnProperty.call(env.context.appGroups, "firefox");
    const newWindow = makeWindow("newWindow", "firefox", 3, "kde6");
    env.activate(newWindow);
    check("closedLastWindow", ["newWindow"], env.record.assignments,
        { ok: keyGone, why: "appGroups still has key 'firefox'" });
});

// Scenario 10: the workspace has no removal signal; the script still loads and works.
for (const shape of ["kde6", "kde5"]) {
    const name = "missingRemovedSignal " + shape;
    guarded(name, () => {
        const olderWindow = makeWindow("olderWindow", "firefox", 1, shape);
        const mainWindow = makeWindow("mainWindow", "firefox", 2, shape);
        const otherAppWindow = makeWindow("otherAppWindow", "konsole", 4, shape);
        const env = loadScript({ shape, noRemovedSignal: true, windows: [olderWindow, mainWindow, otherAppWindow],
            initialActive: otherAppWindow });
        env.activate(mainWindow);
        const prefixed = env.record.errors.filter(text => text.startsWith("applicationswitcher:"));
        check(name, ["olderWindow", "mainWindow"], env.record.assignments,
            { ok: prefixed.length === 1, why: "console.error calls with prefix: " + prefixed.length });
    });
}

// Scenario 11: the desktop checks return a falsy value for a null window.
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

// Scenario 12: captions and app names in log messages are wrapped in single quotes.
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

const failed = results.filter(pass => !pass).length;
console.log("summary: " + (results.length - failed) + " passed, " + failed + " failed");
process.exit(failed ? 1 : 0);

// End of File //
