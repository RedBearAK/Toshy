/*
KWin Script Application Switcher
(C) 2022 Natalie Clarius <natalie_clarius@yahoo.de>
GNU General Public License v3.0

Fork maintained by RedBearAK:
https://github.com/RedBearAK/kwin-application-switcher
- One KWin script for KDE Plasma 5 and Plasma 6
- Windows of an app keep their relative stacking order when raised
- The activated window is raised last, so it keeps focus
- Closed windows are dropped from the app groups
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
let connectWindowRemoved;
let setActiveWindow;
let isAppOnCurrentDesktop;

// Set up aliases to abstract away the API differences between KDE 5 and KDE 6
if (isKDE6) {
    activeWindow                = () => workspace.activeWindow;
    windowList                  = () => workspace.windowList();
    connectWindowActivated      = (handler) => workspace.windowActivated.connect(handler);
    connectWindowRemoved        = (handler) => workspace.windowRemoved.connect(handler);
    setActiveWindow             = (window) => { workspace.activeWindow = window; };
    isAppOnCurrentDesktop       = isAppOnCurrentDesktopKDE6;
} else {
    activeWindow                = () => workspace.activeClient;
    windowList                  = () => workspace.clientList();
    connectWindowActivated      = (handler) => workspace.clientActivated.connect(handler);
    connectWindowRemoved        = (handler) => workspace.clientRemoved.connect(handler);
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
    if (!current || typeof current.resourceClass !== 'string') return "";
    return String(current.resourceClass).toLowerCase();
}


///////////////////////
// keep track of active application (to check whether app has been switched)
///////////////////////

// "dolphin"
var prevActiveApp = "";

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
    prevActiveApp = "__KWIN_SCRIPT_INITIALIZING__";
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
// keep track of windows belonging to same application in order of activation
///////////////////////

// {"dolphin": [oldest window, ..., most recent window], "konsole": ...}
var appGroups = {};

// compute app groups for initially present windows
try {
    let initialWindows = windowList();
    if (Array.isArray(initialWindows)) {
        initialWindows.forEach(window => updateAppGroups(window));
        debug("initialized", Object.keys(appGroups).length, "app groups");
    } else {
        debug("warning: windowList() did not return an array");
    }
} catch (err) {
    reportError("error initializing app groups:", err);
}

// update app groups with given window
function updateAppGroups(current) {
    if (!current) return;
    
    let app = getApp(current);
    if (!app) {
        debug("warning: window has no app identifier, skipping");
        return;
    }
    
    if (!appGroups[app]) {
        appGroups[app] = [];
    }
    
    // Ensure appGroups[app] is an array before filtering
    if (!Array.isArray(appGroups[app])) {
        debug("warning: appGroups[" + quoted(app) + "] is not an array, resetting");
        appGroups[app] = [];
    }
    
    appGroups[app] = appGroups[app].filter(window => window && window != current);
    appGroups[app].push(current);
    
    if (Array.isArray(appGroups[app])) {
        debug("updating app group", appGroups[app].map(window =>
            window && window.caption ? quoted(window.caption) : "undefined window"
        ));
    }
}

function isAppOnCurrentActivity(window) {
    if (!window) return false;
    try {
        return (window.activities && window.activities.includes(workspace.currentActivity)) ||
                (window.activities && window.activities.length === 0);
    } catch (err) {
        reportError("error checking activity for window:", err);
        return false;
    }
}

function getFilterConditions(window) {
    try {
        return window && !window.minimized && 
                isAppOnCurrentDesktop(window) && isAppOnCurrentActivity(window);
    } catch (err) {
        reportError("error in filter conditions:", err);
        return false;
    }
}

// return other visible windows of same application as given window
function getAppGroup(current) {
    if (!current) return [];

    let app = getApp(current);
    if (!app || !appGroups[app]) return [];

    let unfilteredAppGroup = appGroups[app];
    
    if (!Array.isArray(unfilteredAppGroup)) return [];
    
    debug("unfiltered app group", unfilteredAppGroup.map(window =>
        window && window.caption ? quoted(window.caption) : "undefined window"));

    let appGroup = unfilteredAppGroup.filter(getFilterConditions);

    debug("filtered app group", appGroup.map(window =>
        window && window.caption ? quoted(window.caption) : "undefined window"
    ));
    return appGroup;
}


///////////////////////
// main
///////////////////////

// when client is activated, auto-raise other windows of the same application
function onWindowActivated(active) {
    try {
        if (!active) return;
        debug("---------");
        debug("activated", quoted(active.caption));
        debug("app", quoted(getApp(active)));
        // abort if application is ignored
        if (ignoredApps.includes(getApp(active))) {
            debug("ignored");
            return;
        }
        updateAppGroups(active);

        // if application was switched
        debug("previous app", quoted(getPrevActiveApp()));
        if (getApp(active) != getPrevActiveApp()) {
            debug("app switched");
            setPrevActiveApp(active);
            
            // sort the app's windows by stacking order so they keep their relative positions when raised
            let appWindows = getAppGroup(active);
            
            // Guard: ensure we have an array with windows
            if (!Array.isArray(appWindows) || appWindows.length === 0) {
                debug("no app windows to raise");
                return;
            }
            
            // Guard: verify all windows have stackingOrder property before sorting
            let hasStackingOrder = appWindows.every(window => 
                window && typeof window.stackingOrder === 'number'
            );
            
            if (hasStackingOrder) {
                try {
                    // Sort by current stacking order (lower numbers = lower in stack)
                    appWindows.sort((a, b) => a.stackingOrder - b.stackingOrder);
                    debug("raising", appWindows.length, "windows in stacking order");
                } catch (err) {
                    reportError("error sorting by stacking order:", err, "- raising in default order");
                }
            } else {
                debug("stackingOrder not available on all windows - raising in default order");
            }
            
            // The last raise decides focus: raise the activated window last
            let activeIndex = appWindows.indexOf(active);
            if (activeIndex !== -1) {
                appWindows.splice(activeIndex, 1);
                appWindows.push(active);
            }

            // auto-raise other windows of same application
            for (let window of appWindows) {
                if (window) {
                    try {
                        if (hasStackingOrder) {
                            debug("auto-raising", quoted(window.caption), "at stack position", window.stackingOrder);
                        } else {
                            debug("auto-raising", quoted(window.caption));
                        }
                        setActiveWindow(window);
                    } catch (err) {
                        reportError("error raising window", quoted(window.caption), ":", err);
                    }
                }
            }
        }
    } catch (err) {
        reportError("error in onWindowActivated:", err);
    }
}

// when a window is closed, drop it from every app group
function onWindowRemoved(removed) {
    try {
        if (!removed) return;
        debug("removed", quoted(removed.caption));
        for (let app of Object.keys(appGroups)) {
            if (!Array.isArray(appGroups[app])) continue;
            appGroups[app] = appGroups[app].filter(window => window != removed);
            if (appGroups[app].length === 0) {
                delete appGroups[app];
            }
        }
    } catch (err) {
        reportError("error in onWindowRemoved:", err);
    }
}

connectWindowActivated(onWindowActivated);

try {
    connectWindowRemoved(onWindowRemoved);
} catch (err) {
    reportError("window-removed signal not available, closed windows will not be removed from the app groups:", err);
}

// record the application that is active when the script starts
try {
    initializePrevActiveApp();
} catch (err) {
    reportError("error during initialization:", err);
    // Set safe default
    prevActiveApp = "__KWIN_SCRIPT_INITIALIZING__";
}

debug("script initialization complete");

// End of file #
