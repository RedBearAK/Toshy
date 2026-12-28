/*
KWin Script Toshy D-Bus Notify Active Window - (With caption and class change detection)
(C) 2023-27 RedBearAK <64876997+RedBearAK@users.noreply.github.com>
GNU General Public License v3.0
*/

// const debugMode = readConfig("debugMode", true);
const debugMode = readConfig("debugMode", false);


function debug(...args) {
    if (debugMode) { console.debug("toshy-dbus-notifyactivewindow:", ...args); }
}

debug("Initializing");

// Detect KDE version
const isKDE6 = typeof workspace.windowList === 'function';

// Set up aliases just like the working app switcher script
let activeWindow;
let connectWindowActivated;
let connectWindowClosed;
if (isKDE6) {
    activeWindow = () => workspace.activeWindow;
    connectWindowActivated = (handler) => workspace.windowActivated.connect(handler);
    connectWindowClosed = (handler) => workspace.windowRemoved.connect(handler);
} else {
    activeWindow = () => workspace.activeClient;
    connectWindowActivated = (handler) => workspace.clientActivated.connect(handler);
    connectWindowClosed = (handler) => workspace.clientRemoved.connect(handler);
}

// Track which windows already have change listeners (caption, class) to avoid duplicates
let trackedWindows = new Set();
// Track the currently active window for caption and class changes
let currentActiveWindow = null;

function notifyActiveWindow(window) {
    // Silently skip DBus notification for null windows
    if (!window) return;

    var caption = window.hasOwnProperty('caption') ? window.caption : "UNDEF";
    var resourceClass = window.hasOwnProperty('resourceClass') ? window.resourceClass : "UNDEF";
    var resourceName = window.hasOwnProperty('resourceName') ? window.resourceName : "UNDEF";

    debug("Notifying DBus", "| Caption:", caption, "| Class:", resourceClass);

    callDBus(
        "org.toshy.Plasma",
        "/org/toshy/Plasma",
        "org.toshy.Plasma",
        "NotifyActiveWindow",
        caption,
        resourceClass,
        resourceName
    );
}

// Enhanced window activation handler
function onWindowActivated(window) {
    // Silently ignore null windows (task switcher, desktop focus, etc.)
    if (!window) return;
    
    debug("Window activated:", window.caption);
    notifyActiveWindow(window);
    
    // Update which window we're tracking for caption and class changes
    currentActiveWindow = window;
    
    // Set up caption and class change tracking for this window (only once per window)
    if (!trackedWindows.has(window)) {
        debug("Setting up caption and class tracking for:", window.caption);
        trackedWindows.add(window);

        const onWindowChanged = () => {
            // Only notify if this window is still the active one
            if (window === currentActiveWindow) {
                debug("Active window caption or class changed:", window.caption);
                notifyActiveWindow(window);
            } else {
                debug("Ignoring caption or class change from inactive window:", window.caption);
            }
        };
        if (window.captionChanged) window.captionChanged.connect(onWindowChanged);
        if (window.windowClassChanged) window.windowClassChanged.connect(onWindowChanged);
    }
}

// Clean up the Set when windows are closed
function onWindowClosed(window) {
    if (!window) return;
    
    if (trackedWindows.has(window)) {
        debug("Removing closed window from tracking:", window.caption || "unnamed");
        trackedWindows.delete(window);
        
        // Clear currentActiveWindow if it was the one that closed
        if (window === currentActiveWindow) {
            currentActiveWindow = null;
        }
    }
}

// Connect the main event handlers (an activation that carries a window also ends the
// load report timer)
connectWindowActivated((window) => {
    if (window) stopLoadReportTimer();
    onWindowActivated(window);
});
connectWindowClosed(onWindowClosed);

// Report the window that is already active when the script loads. Events alone leave the
// Toshy service without a window after the service restarts, until the user switches
// windows; Toshy reloads this script when its service starts, and this sends at once.
// The report is sent once, whatever the reply: when the service is not up yet, its own
// start reloads this script again. Only when no window is active at load (at login KWin
// loads scripts before any window), a timer looks every 'loadReportIntervalMs' for one,
// without any D-Bus call meanwhile, sends at the first one and stops for good, or stops
// after 'loadReportMaxTries' looks; an activation that carries a window also stops it.
// Where QTimer does not exist the activation events cover it.
const loadReportIntervalMs  = 500;
const loadReportMaxTries    = 20;
let loadReportTries         = 0;
let loadReportTimer         = null;

function stopLoadReportTimer() {
    if (loadReportTimer) {
        loadReportTimer.stop();
        loadReportTimer = null;
    }
}

// Sends through the activation handler (so it skips what the handler skips) when there is
// a window to report; true when it sent
function reportActiveWindowAtLoad() {
    const window = activeWindow();
    if (!window) return false;
    onWindowActivated(window);
    return true;
}

function onLoadReportTick() {
    loadReportTries += 1;
    if (reportActiveWindowAtLoad() || loadReportTries >= loadReportMaxTries) {
        stopLoadReportTimer();
    }
}

if (!reportActiveWindowAtLoad()) {
    try {
        loadReportTimer = new QTimer();
        loadReportTimer.singleShot = false;
        loadReportTimer.interval = loadReportIntervalMs;
        loadReportTimer.timeout.connect(onLoadReportTick);
        loadReportTimer.start();
    } catch (timerError) {
        loadReportTimer = null;
        debug("No QTimer, so no later load report:", timerError);
    }
}

debug("Script loaded");



/////////////////////////////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////////////////////////////



// /*
// KWin Script Toshy D-Bus Notify Active Window
// (C) 2023-24 RedBearAK <64876997+RedBearAK@users.noreply.github.com>
// GNU General Public License v3.0
// */

// const debugMode = readConfig("debugMode", true);
// function debug(...args) {
//     if (debugMode) { console.debug("toshy-dbus-notifyactivewindow:", ...args); }
// }
// debug("Initializing");

// // Detect KDE version
// const isKDE6 = typeof workspace.windowList === 'function';

// // Abstraction for connecting to window activation event
// let connectWindowActivated;
// if (isKDE6) {
//     // For KDE 6
//     connectWindowActivated = (handler) => workspace.windowActivated.connect(handler);
// } else {
//     // For KDE 5
//     connectWindowActivated = (handler) => workspace.clientActivated.connect(handler);
// }


// function notifyActiveWindow(window){
//     // Check if the window object is null (might be null when task switcher dialog has focus)
//     if (!window) {
//         debug("The window object is null");
//         return;
//     }

//     var caption         = window.hasOwnProperty('caption')          ? window.caption : "UNDEF";
//     var resourceClass   = window.hasOwnProperty('resourceClass')    ? window.resourceClass : "UNDEF";
//     var resourceName    = window.hasOwnProperty('resourceName')     ? window.resourceName : "UNDEF";

//     callDBus(
//         "org.toshy.Plasma",
//         "/org/toshy/Plasma",
//         "org.toshy.Plasma",
//         "NotifyActiveWindow",
//         caption,
//         resourceClass,
//         resourceName
//     );
// }


// // Connect the event with the handler using the abstraction
// connectWindowActivated(notifyActiveWindow);


// // We need a way to run a loop that can update the window title for 
// // apps with tabbed UIs. But loop techniques don't seem to work in
// // KWin scripts. 
