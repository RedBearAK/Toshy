/*
KWin Script Application Switcher
(C) 2022 Natalie Clarius <natalie_clarius@yahoo.de>
GNU General Public License v3.0

Fork maintained by RedBearAK:
https://github.com/RedBearAK/kwin-application-switcher
- One KWin script for KDE Plasma 5 and Plasma 6
- Windows of an app keep their relative stacking order when raised
- The activated window is raised last, so it keeps focus
- KWin is asked for an app's windows at each switch
*/

///////////////////////
// initialization
///////////////////////

// const debugMode = readConfig("debugMode", true);
const debugMode = readConfig("debugMode", false);

function debug(...args) {
    if (debugMode) { console.debug("applicationswitcher:", ...args); }
}

// print caught errors whether or not debug mode is on
function reportError(...args) {
    console.error("applicationswitcher:", ...args);
}

// print a problem with what KWin gives the script once, not again at every window switch
var reportedProblems = {};
function reportOnce(problem, ...args) {
    if (reportedProblems[problem]) return;
    reportedProblems[problem] = true;
    reportError(problem, ...args);
}

// wrap a caption or app name in single quotes so it stands apart in log messages
function quoted(value) { return "'" + value + "'"; }
debug("initializing");

// Detect KDE version
const isKDE6 = typeof workspace.windowList === 'function';

function isAppOnCurrentDesktopKDE6(window) {
    return window &&
    ((window.desktops && window.desktops.includes(workspace.currentDesktop)) ||
    (window.desktops && window.desktops.length === 0));
}

function isAppOnCurrentDesktopKDE5(window) {
    return window &&
    ((window.x11DesktopIds && window.x11DesktopIds.includes(workspace.currentDesktop)) ||
    (window.x11DesktopIds && window.x11DesktopIds.length === 0));
}

let activeWindow;
let windowList;
let connectWindowActivated;
let setActiveWindow;
let isAppOnCurrentDesktop;

// Set up aliases to abstract away the API differences between KDE 5 and KDE 6
if (isKDE6) {
    activeWindow                = () => workspace.activeWindow;
    windowList                  = () => workspace.windowList();
    connectWindowActivated      = (handler) => workspace.windowActivated.connect(handler);
    setActiveWindow             = (window) => { workspace.activeWindow = window; };
    isAppOnCurrentDesktop       = isAppOnCurrentDesktopKDE6;
} else {
    activeWindow                = () => workspace.activeClient;
    windowList                  = () => workspace.clientList();
    connectWindowActivated      = (handler) => workspace.clientActivated.connect(handler);
    setActiveWindow             = (window) => { workspace.activeClient = window; };
    isAppOnCurrentDesktop       = isAppOnCurrentDesktopKDE5;
}

///////////////////////
// special applications to ignore
///////////////////////

const ignoredApps = ["plasmashell", "org.kde.plasmashell", // desktop shell
                     "krunner", "org.kde.krunner", // KRunner
                     "kwin_wayland", // lock screen
                     "org.kde.ksmserver-logout-greeter", // logout screen
                     "ksplashqml" // login splash screen
                    ];


///////////////////////
// get application a window belongs to
///////////////////////

// "dolphin"
function getApp(current) {
    // KWin gives the focus to a modal dialog in place of its window, so the dialog counts as part of the
    // window's app even if its own class differs (a file dialog from a desktop portal)
    for (let depth = 0; depth < 10 && current && current.modal && current.transientFor; depth++) {
        current = current.transientFor;
    }
    if (!current) return "";
    let resourceClass = current.resourceClass;
    // Before Plasma 5.27 the class arrives as bytes (an ArrayBuffer), and String() gives their text there
    if (resourceClass && typeof resourceClass === 'object') {
        resourceClass = String(resourceClass);
        if (resourceClass.startsWith("[object")) resourceClass = null;
    }
    if (typeof resourceClass !== 'string') {
        reportOnce("a window class can't be read, its window is not grouped");
        return "";
    }
    return resourceClass.toLowerCase();
}


///////////////////////
// keep track of active application (to check whether app has been switched)
///////////////////////

// "dolphin"
var prevActiveApp = "";

// placeholder that matches no real app, so the next activation counts as a switch
const noActiveApp = "__KWIN_SCRIPT_INITIALIZING__";

// set previously active application for the initially active window;
// if there is none yet, use a placeholder that matches no real app
function initializePrevActiveApp() {
    try {
        const active = activeWindow();
        if (active) {
            let app = getApp(active);
            if (app && app !== "") {
                prevActiveApp = app;
                debug("initialized with active app:", quoted(prevActiveApp));
                return;
            }
        }
    } catch (err) {
        reportError("error getting active window during initialization:", err);
    }
    
    // Fallback: use sentinel value that won't match any real app
    prevActiveApp = noActiveApp;
    debug("no active window on startup, using sentinel");
}

// set previously active application for recently activated window
function setPrevActiveApp(current) {
    if (!current) return;
    prevActiveApp = getApp(current);
}

// get previously active application
function getPrevActiveApp() {
    return prevActiveApp;
}


///////////////////////
// find the windows of an application
///////////////////////

// X11 menus and tooltips are in the window list of Plasma 6 as well, but KWin does not manage them
// and never activates them. KWin 6.0 crashes when a script tries to. Special windows are docks, desktops,
// notifications, splash screens and the like. A window that is closing can still be in the list.
function canBeRaised(window) {
    return !!window && window.managed !== false && !window.specialWindow && !window.deleted;
}

function isAppOnCurrentActivity(window) {
    if (!window) return false;
    try {
        return (window.activities && window.activities.includes(workspace.currentActivity)) ||
                (window.activities && window.activities.length === 0);
    } catch (err) {
        reportOnce("error checking activity for window:", err);
        return false;
    }
}

function getFilterConditions(window) {
    try {
        if (window && !(window.activities && (isKDE6 ? window.desktops : window.x11DesktopIds))) {
            reportOnce("a window has no list of desktops or activities, it is not raised with its app");
        }
        return window && !window.minimized && 
                isAppOnCurrentDesktop(window) && isAppOnCurrentActivity(window);
    } catch (err) {
        reportOnce("error in filter conditions:", err);
        return false;
    }
}

// Return the other visible windows of the same application as the given window. KWin's list is read at each
// switch, because windows open, close and change their class (LibreOffice does when it opens a document).
function getSiblings(current) {
    const app = getApp(current);
    const siblings = [];
    try {
        const windows = windowList();
        if (!windows || typeof windows.length !== 'number') throw new TypeError("got " + quoted(windows));
        // Read the list by length and index: it is a real Array up to Qt 6.6, but from Qt 6.7 on
        // a list object for which Array.isArray() is false
        for (let index = 0; index < windows.length; index++) {
            const window = windows[index];
            if (window !== current && canBeRaised(window) && getApp(window) === app && getFilterConditions(window)) {
                siblings.push(window);
            }
        }
    } catch (err) {
        reportOnce("KWin's window list can't be read, windows are not raised with their app:", err);
    }
    return siblings;
}


///////////////////////
// main
///////////////////////

// Raising an app activates its windows, and KWin reports each of those like a switch by the user, on X11
// before Plasma 6.6 with a delay. So after a raise the script waits until the focus has been still for a
// moment, and only then looks at it again.
const settleTime = 150; // milliseconds
const maxRaisesInARow = 5; // two programs that keep taking the focus from each other would go on without end
const settling = new QTimer();
settling.singleShot = true;
settling.interval = settleTime;
settling.timeout.connect(onFocusSettled);
var raisesInARow = 0;

function isIgnored(window) {
    return window.specialWindow || ignoredApps.includes(getApp(window));
}

// when a window is activated, follow the focus, unless a raise is settling
function onWindowActivated(active) {
    try {
        if (!active) return;
        debug("---------");
        debug("activated", quoted(active.caption));
        if (isIgnored(active)) {
            debug("ignored");
            return;
        }
        if (!settling.active) {
            raisesInARow = 0;
            followFocus(active);
            return;
        }
        // Another app got the focus, so whichever has it in the end needs a raise, also the one raised last.
        // A modal dialog doesn't tell: KWin may have given it the focus in place of a raised window.
        if (!active.modal && getApp(active) !== getPrevActiveApp()) prevActiveApp = noActiveApp;
        settling.start();
    } catch (err) {
        reportError("error in onWindowActivated:", err);
    }
}

// when the focus has been still for a moment after a raise, see whether it is on another app by now
function onFocusSettled() {
    try {
        const active = activeWindow();
        if (active && !isIgnored(active)) followFocus(active);
    } catch (err) {
        reportError("error after a raise:", err);
    }
}

// if the window belongs to another application than the last one, auto-raise the application's other windows
function followFocus(active) {
    debug("app", quoted(getApp(active)));
    debug("previous app", quoted(getPrevActiveApp()));
    if (getApp(active) === getPrevActiveApp()) return;
    debug("app switched");
    setPrevActiveApp(active);

    if (!getApp(active)) return;

    // sort the app's other windows by stacking order so they keep their relative positions when raised
    const appWindows = getSiblings(active);
    if (appWindows.every(window => typeof window.stackingOrder === 'number')) {
        appWindows.sort((a, b) => a.stackingOrder - b.stackingOrder);
    } else {
        reportOnce("stackingOrder not available on all windows - raising in default order");
    }
    // The last raise decides focus: the activated window comes last
    appWindows.push(active);

    raisesInARow++;
    if (raisesInARow > maxRaisesInARow) {
        reportOnce("the focus keeps moving between apps, their windows are not raised until the next switch");
        prevActiveApp = noActiveApp;
        return;
    }

    settling.start();
    // auto-raise other windows of same application, by activating them: closing the active window
    // then moves the focus to the next one of the app. workspace.raiseWindow() does not do that.
    for (let window of appWindows) {
        try {
            debug("auto-raising", quoted(window.caption), "at stack position", window.stackingOrder);
            setActiveWindow(window);
        } catch (err) {
            reportError("error raising window", quoted(window.caption), ":", err);
        }
    }
    settling.start(); // the moment counts from the end of the raise
}

connectWindowActivated(onWindowActivated);

// record the application that is active when the script starts
try {
    initializePrevActiveApp();
} catch (err) {
    reportError("error during initialization:", err);
    // Set safe default
    prevActiveApp = noActiveApp;
}

debug("script initialization complete");

// End of file #
