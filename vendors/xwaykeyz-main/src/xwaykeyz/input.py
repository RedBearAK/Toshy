# src/xwaykeyz/input.py
# Async startup version - waits for devices to be idle before grabbing

import os
import errno
import signal
import asyncio
import traceback

from asyncio import Task, TimerHandle
from copy import copy
from inotify_simple import INotify, flags
from inotify_simple import Event as inotify_Event
from sys import exit
from typing import List, Optional

from evdev import InputDevice, InputEvent, ecodes
from evdev.eventio import EventIO

from . import config_api, transform
from .device_quirks import (
    DeviceQuirk, initialize_device_quirks, shutdown_device_quirks
)
from .devices import DeviceFilter, DeviceGrabError, DeviceRegistry
from .lib import logger
from .lib.asyncio_utils import get_or_create_event_loop
from .lib.conditional_guard import report_failure
from .lib.dummy_device import DummyDevice
from .lib.logger import debug, error, info, warn
from .models.action import Action, PRESS, RELEASE, REPEAT
from .models.key import Key
from .transform import boot_config, dump_diagnostics, on_event


CONFIG = config_api
_sup = None
_active_quirks_lst: 'list[DeviceQuirk]' = []


def shutdown():
    # Undo any device state a quirk is holding (e.g., Fn held on a Touch Bar Mac).
    shutdown_device_quirks(_active_quirks_lst)
    loop = get_or_create_event_loop()
    loop.stop()
    transform.shutdown()


# The exit comes last whatever happens before it: asyncio swallows an exception raised in a signal
# handler, so a message that failed on a dead stdout used to leave the keymapper running.
# main_loop() calls shutdown() again on the way out.
def sig_term():
    try:
        logger.safe_print("signal TERM received", flush=True)
        shutdown()
    finally:
        logger.settle_streams()
        exit(0)


def sig_int():
    try:
        logger.safe_print("signal INT received", flush=True)
        shutdown()
    finally:
        logger.settle_streams()
        exit(0)


def watch_dev_input():
    inotify = INotify()
    inotify.add_watch("/dev/input", flags.CREATE | flags.ATTRIB | flags.DELETE)
    return inotify


# Why? xmodmap won't persist mapping changes until it's seen at least
# one keystroke on a new device, so we need to give it something that
# won't do any harm, but is still an actual keypress, hence shift.
async def wakeup_output():
    """
    Send a synthetic Shift press/release through the transform engine.
    Converted to async to use proper async sleep during startup phase.
    """
    # Store the user's current setting for verbosity
    _verbose_state = copy(logger.VERBOSE)

    # Keep the Shift key cycling events from appearing in the verbose logging at startup
    logger.VERBOSE = False

    # Use a dummy device instead of 'None', cures X11 issue of first mod key press being ignored!
    dummy_device = DummyDevice()
    down = InputEvent(0, 0, ecodes.EV_KEY, Key.LEFT_SHIFT, Action.PRESS)
    up = InputEvent(0, 0, ecodes.EV_KEY, Key.LEFT_SHIFT, Action.RELEASE)
    for ev in [down, up]:
        on_event(ev, dummy_device)
        await asyncio.sleep(0.01)   # Chill after press and release of Shift key

    # Restore the user's setting for verbosity, whether it was True or False
    logger.VERBOSE = _verbose_state



def main_loop(arg_devices, device_watch, ignore_devices=None):
    inotify = None

    boot_config()

    # Static check for `when` conditionals that reference names the config
    # never defined (a hoist removed in an upgrade, a typo). Non-fatal: the
    # runtime guard disables those conditionals, this just says so up front.
    config_api.check_conditionals()

    # We will handle device quirks that we cause, if we can.
    # Canonical example: keymapper blocks function of Fn key on
    # Touch Bar Mac models, by grabbing internal keyboard and
    # preventing kernel driver from seeing KEY_FN.
    global _active_quirks_lst
    _active_quirks_lst = initialize_device_quirks()

    if device_watch:
        inotify = watch_dev_input()

    loop = get_or_create_event_loop()
    registry = DeviceRegistry(
        loop,
        input_cb=receive_input,
        filterer=DeviceFilter(arg_devices, ignores=ignore_devices),
        release_cb=release_keys_of_removed_device,
    )

    async def async_startup():
        """Run async startup tasks before entering the main event loop."""
        await wakeup_output()
        await registry.autodetect()

    try:
        # Run async startup (wakeup_output and device grabbing) before main loop
        loop.run_until_complete(async_startup())

        # Begin always-on passive pointer watching for the recency-flag
        # rescue (motionless clicks on precursor-less pointing devices).
        transform.pointer_monitor.start_passive_watch(loop)

        if device_watch:
            loop.add_reader(inotify.fd, _inotify_handler, registry, inotify)

        global _sup
        # The old "noqa: F841" comment was to suppress a flake8/Ruff notice about 
        # the "unused local variable" regarding "_sub", which was local.
        # This is cured by the global line, so it actually becomes global.
        # No functional difference overall. The var is only needed to prevent
        # premature garbage collection of the loop, apparently.
        _sup = loop.create_task(supervisor())
        loop.add_signal_handler(signal.SIGINT, sig_int)
        loop.add_signal_handler(signal.SIGTERM, sig_term)
        info("Ready to process input.")
        loop.run_forever()
    except DeviceGrabError:
        loop.stop()
    finally:
        shutdown()
        registry.ungrab_all()
        if device_watch:
            inotify.close()


_tasks: List[Task] = []


async def supervisor():
    while True:
        await asyncio.sleep(5)
        for task in _tasks:
            if task.done():
                if task.exception():
                    import traceback

                    traceback.print_exception(task.exception())
                _tasks.remove(task)


def receive_input(device: EventIO):
    events = list(device.read())

    drop_at = None
    for idx, event in enumerate(events):
        if _is_syn_dropped(event):
            drop_at = idx
            break
    if drop_at is None:
        _process_batch(events, device)
        # The registry inspects the batch after the fact (stuck-key repair).
        return events

    # SYN_DROPPED: the kernel's buffer for this device overflowed and it
    # discarded the queued events. The kernel's protocol: ignore the events
    # up to and including the next SYN_REPORT (the frame the marker cut),
    # then query the device's state. Complete frames before the marker are
    # older than all of it and go through first; the frame cut before the
    # marker (since the last SYN_REPORT) is incomplete as well.
    frame_start = 0
    for idx in range(drop_at):
        if _is_syn_report(events[idx]):
            frame_start = idx + 1
    after = events[drop_at + 1:]
    cut_end = len(after)
    for idx, event in enumerate(after):
        if _is_syn_report(event):
            cut_end = idx + 1
            break
    processed = _process_batch(events[:frame_start], device)
    discarded = events[frame_start:drop_at] + after[:cut_end]
    processed += _resync_after_drop(device, events[drop_at], discarded,
                                    after[cut_end:])
    # The registry inspects the batch after the fact (stuck-key repair).
    return processed


def _is_syn_dropped(event):
    return event.type == ecodes.EV_SYN and event.code == ecodes.SYN_DROPPED


def _is_syn_report(event):
    return event.type == ecodes.EV_SYN and event.code == ecodes.SYN_REPORT


def _process_batch(events, device):
    """Complete frames from one read, in order; returns them."""
    # Pre-scan: find key codes that have a release event in this batch.
    # Any repeat events for these keys are stale — the user already
    # let go, and the repeats just haven't been processed yet.
    released_in_batch = set()
    for event in events:
        if event.type == ecodes.EV_KEY and event.value == RELEASE:
            released_in_batch.add(event.code)

    for event in events:
        # Drop stale repeat events for keys whose release is already
        # waiting in this same batch. This prevents buffered repeats
        # from continuing to emit output after the user releases a key.
        if (event.type == ecodes.EV_KEY
                and event.value == REPEAT
                and event.code in released_in_batch):
            continue

        _process_event(event, device)
    return events


def _process_event(event: InputEvent, device):
    """One event from a device, through the emergency keys, the quirks and
    the transform; then the record of which keys this device holds down."""
    if event.type == ecodes.EV_KEY:
        if event.code == CONFIG.EMERGENCY_EJECT_KEY:
            error("BAIL OUT: Emergency eject - shutting down.")
            shutdown()
            exit(0)
        if event.code == CONFIG.DUMP_DIAGNOSTICS_KEY:
            action = Action(event.value)
            # Changed just_pressed to use property decorator, for consistency.
            if action.just_pressed:
                debug("DIAG: Diagnostics requested.")
                dump_diagnostics()
            return

    if _active_quirks_lst and event.type == ecodes.EV_KEY:
        for quirk in _active_quirks_lst:
            quirk.handle_key_event(event.code, event.value, device)

    _dispatch_event(event, device)

    if event.type == ecodes.EV_KEY:
        if event.value == PRESS:
            _held_by_device.setdefault(_device_id(device), set()).add(event.code)
        elif event.value == RELEASE:
            held = _held_by_device.get(_device_id(device))
            if held is not None:
                held.discard(event.code)


# ─── KEYS HELD PER DEVICE: RESYNC AFTER SYN_DROPPED, RELEASE AT REMOVAL ────────

# Key codes whose press from a device went through _process_event() and whose
# release has not, by device path. The transform's own records are per key
# code, not per device; this says which device a held key came from, so a
# resync or a removal releases only that device's keys.
_held_by_device: 'dict[str, set[int]]' = {}

# Seconds between two log lines about dropped events from one device; the
# drops in between are summed up in one line at the end of the interval
SYN_DROPPED_LOG_INTERVAL = 10.0
# Per device path: {'last': the loop's time of the last line, 'count': drops
# not yet logged, 'released': key names they released, 'timer': TimerHandle}
_drop_log: 'dict[str, dict]' = {}

def _device_id(device):
    return getattr(device, 'path', None) or f'id-{id(device)}'


def _key_name(code):
    try:
        return Key(code).name
    except ValueError:
        return str(code)


def _held_elsewhere(code, device_id):
    """Whether a device other than this one holds this key code down."""
    return any(code in held for dev_id, held in _held_by_device.items()
                if dev_id != device_id)


def _release_device_keys(device, codes, timestamp=(0, 0)):
    """
    Release these keys of this device through the normal path, as if their
    release had arrived from it. A key code another device still holds down
    is only forgotten for this device: the transform's record of it belongs
    to that other key now. Returns (released, kept) as lists of key codes.
    """
    device_id = _device_id(device)
    released, kept = [], []
    for code in sorted(codes):
        if _held_elsewhere(code, device_id):
            kept.append(code)
            _held_by_device.get(device_id, set()).discard(code)
            continue
        released.append(code)
        sec, usec = timestamp
        _process_event(InputEvent(sec, usec, ecodes.EV_KEY, code, RELEASE), device)
    return released, kept


def _resync_after_drop(device, marker, discarded, later):
    """
    After SYN_DROPPED: bring this device's keys in line with the kernel's key
    state, and process the complete frames read after the cut one. Returns
    the events the registry is to see (stuck-key repair).

    Order. The state (EVIOCGKEY) is read once, now. It is newer than every
    event in `later`, which is already in our batch: the kernel copies its key
    bits and, in the same locked step, flushes the EV_KEY events still in its
    queue (evdev_handle_get_val()), so those flushed transitions are in the
    state and will never be read. So:
      1. undo `later`'s key events on the state, newest first: that gives the
         state at the cut frame's SYN_REPORT, where `later` begins;
      2. release what the records hold from this device that is up there:
         those releases were lost before `later`, so a modifier lost that way
         does not turn `later`'s keys into combos;
      3. process `later` normally; it starts from that state, so none of its
         transitions is counted twice (a release in `later` is of a key down
         at step 1, not released there);
      4. release what the records still hold that the state has up: the
         releases the ioctl flushed after our read.
    A key down in the state whose press never went through here (lost with
    the discarded events) is not pressed: that would invent a keystroke. It
    stays unknown until its release, which does nothing harmful.
    """
    device_id = _device_id(device)
    name = getattr(device, 'name', device_id)
    stamp = (marker.sec, marker.usec)
    try:
        state = set(device.active_keys())
    except OSError as err:
        if err.errno == errno.ENODEV:
            raise   # the registry ungrabs the device and releases its keys
        _log_syn_dropped(device_id, name, [],
            f"Input events from '{name}' were dropped by the kernel, and its key "
            f"state could not be read to resynchronise ({err}); keys held there "
            f"stay held until pressed and released again")
        return _process_batch(later, device)

    # A second marker in one read is not expected (each overflow empties the
    # queue and puts its marker first, and a read takes the whole queue). If
    # one comes, its cut frame goes too, and the state before `later` is not
    # known: only step 4 runs.
    state_before = set(state)
    if any(_is_syn_dropped(event) for event in later):
        kept_events, skipping = [], False
        for event in later:
            if _is_syn_dropped(event):
                skipping = True
                discarded.append(event)
            elif skipping:
                discarded.append(event)
                skipping = not _is_syn_report(event)
            else:
                kept_events.append(event)
        later = kept_events
        state_before = None
    else:
        for event in reversed(later):
            if event.type == ecodes.EV_KEY:
                if event.value == PRESS:
                    state_before.discard(event.code)
                else:
                    state_before.add(event.code)

    released, kept = [], []
    if state_before is not None:
        recorded = set(_held_by_device.get(device_id, set()))
        released, kept = _release_device_keys(device, recorded - state_before, stamp)
    _process_batch(later, device)
    recorded = set(_held_by_device.get(device_id, set()))
    late_released, late_kept = _release_device_keys(device, recorded - state, stamp)
    released += late_released
    kept += late_kept
    unknown_down = state - set(_held_by_device.get(device_id, set()))

    _log_syn_dropped(device_id, name, released,
        f"Input events from '{name}' were dropped by the kernel (its buffer "
        f"overflowed while the keymapper was not reading; {len(discarded)} "
        f"event(s) of the frame it cut discarded). Resynchronised with the device: "
        f"{_describe_resync(released, kept, unknown_down)}")

    synthetic = [InputEvent(marker.sec, marker.usec, ecodes.EV_KEY, code, RELEASE)
                    for code in released]
    # A release in the discarded frame that the state confirms reached the
    # device: the registry's stuck-key repair is waiting for exactly that
    # (a key held since before the grab, whose press the desktop got)
    confirmed = [event for event in discarded
                    if event.type == ecodes.EV_KEY and event.value == RELEASE
                    and event.code not in state and event.code not in released]
    return later + synthetic + confirmed


def _describe_resync(released, kept, unknown_down):
    parts = []
    if released:
        parts.append(f"released {', '.join(_key_name(c) for c in released)} "
                        f"(down in the keymapper, up on the device)")
    else:
        parts.append("no key needed releasing")
    if kept:
        parts.append(f"kept {', '.join(_key_name(c) for c in kept)} "
                        f"(held on another device)")
    if unknown_down:
        parts.append(f"ignored until released: "
                        f"{', '.join(_key_name(c) for c in sorted(unknown_down))} "
                        f"(down on the device, its press never processed)")
    return '; '.join(parts)


def _log_syn_dropped(device_id, name, released, line):
    """One line per drop, at most one per SYN_DROPPED_LOG_INTERVAL per device;
    the drops in between are summed up at the end of the interval."""
    # The loop's clock, the one its timer below runs on
    loop = get_or_create_event_loop()
    now = loop.time()
    state = _drop_log.setdefault(device_id, {'last': None, 'count': 0,
                                             'released': [], 'timer': None,
                                             'name': name})
    state['name'] = name
    if state['last'] is None or now - state['last'] >= SYN_DROPPED_LOG_INTERVAL:
        # A summary still waiting for its timer (the loop was busy) goes first
        _flush_drop_log(device_id)
        state['last'] = now
        warn(line)
        return
    state['count'] += 1
    state['released'].extend(_key_name(c) for c in released)
    if state['timer'] is None:
        delay = SYN_DROPPED_LOG_INTERVAL - (now - state['last'])
        state['timer'] = loop.call_later(delay, _flush_drop_log, device_id)


def _flush_drop_log(device_id):
    """The summary line for drops not logged on their own; nothing if none."""
    state = _drop_log.get(device_id)
    if state is None:
        return
    if state['timer'] is not None:
        state['timer'].cancel()
        state['timer'] = None
    if not state['count']:
        return
    released = state['released']
    released_txt = (f"released {', '.join(released)}" if released
                    else "no key needed releasing")
    warn(f"Input events from '{state['name']}' were dropped by the kernel "
            f"{state['count']} more time(s) since the last report; "
            f"resynchronising {released_txt}")
    state['last'] = get_or_create_event_loop().time()
    state['count'] = 0
    state['released'] = []


def release_keys_of_removed_device(device):
    """
    The device is going away (removed, or ungrabbed): its releases will not
    reach us. Release the keys it holds down through the normal path.
    """
    device_id = _device_id(device)
    _flush_drop_log(device_id)
    _drop_log.pop(device_id, None)
    held = _held_by_device.get(device_id)
    if held:
        name = getattr(device, 'name', device_id)
        released, kept = _release_device_keys(device, set(held))
        msg = f"Device '{name}' went away with keys held: "
        msg += (f"released {', '.join(_key_name(c) for c in released)}"
                if released else "no key needed releasing")
        if kept:
            msg += f"; kept {', '.join(_key_name(c) for c in kept)} (held on another device)"
        info(msg)
    _held_by_device.pop(device_id, None)


def _dispatch_event(event: InputEvent, device):
    """
    Hand one event to the transform layer without letting an exception take
    the rest of the batch with it.

    If on_event() raises, the batch would never be returned to the device
    registry, its presses would never be recorded, and every later release
    would look like a key stuck from before the grab. The registry would then
    ungrab the device to inject it raw, on every keystroke. The event itself
    is lost either way; the bookkeeping and the rest of the batch are not.

    Exception, not BaseException: the emergency eject exits via SystemExit
    and must still get out.
    """
    try:
        on_event(event, device)
    except Exception as exc:
        # Key the report on exception type and raise site, not on the key,
        # so a systemic bug produces one traceback rather than one per key.
        site = 'unknown'
        frames = traceback.extract_tb(exc.__traceback__)
        if frames:
            site = f'{os.path.basename(frames[-1].filename)}:{frames[-1].lineno}'
        code_str = f'code={event.code} value={event.value}'
        if event.type == ecodes.EV_KEY:
            try:
                code_str = f'{Key(event.code).name} {Action(event.value).name}'
            except (ValueError, KeyError):
                pass
        report_failure('event dispatch', f'{exc.__class__.__name__} at {site}', exc,
                        where=f"{code_str} from '{getattr(device, 'name', device)}'")


_add_timer: Optional[TimerHandle] = None
_notify_events = []


def _inotify_handler(registry, inotify: INotify):
    global _add_timer
    global _notify_events

    # Use non-blocking read (timeout 0) to avoid blocking
    # Only process if there are actual events
    events = inotify.read(0)
    if not events:
        return

    _notify_events.extend(events)

    if _add_timer:
        _add_timer.cancel()

    def device_change_task():
        task = loop.create_task(device_change(registry, _notify_events))
        _tasks.append(task)

    loop = asyncio.get_running_loop()
    # slow the roll a bit to allow for udev to change permissions, etc...
    _add_timer = loop.call_later(0.5, device_change_task)


async def device_change(registry, events):

    if not isinstance(registry, DeviceRegistry):
        return

    if not isinstance(events, list):
        return

    while events:
        event = events.pop(0)

        if not isinstance(event, inotify_Event):
            raise TypeError(f"Expected inotify_Event, got {type(event).__name__}")

        # ignore mouse, mice, etc, non-event devices

        # This guard clause lights up '.startswith()' by affirming the string type.
        if not isinstance(event.name, str):
            continue

        if not event.name.startswith("event"):
            continue

        filename = f"/dev/input/{event.name}"

        # deal with a permission problem of unknown origin
        tries                   = 9
        loop_cnt                = 1
        delay                   = 0.2
        delay_max               = delay * (2 ** (tries - 1))

        device = None
        while loop_cnt <= tries:
            try:
                device = InputDevice(filename)
                break  # Successful device initialization, exit retry loop
            except FileNotFoundError:
                registry.ungrab_by_filename(filename)
                break  # Exit retry loop if the device is not found
            except BrokenPipeError as bp_err:
                if loop_cnt == tries:
                    error(f"BrokenPipeError after {tries} attempts for '{filename}':\n\t{bp_err}")
                    error("Device may be in transition (KVM switch?), will retry on next event")
                    break  # Exit retry loop after final attempt
                else:
                    error(  f"Retrying to initialize '{filename}' due to BrokenPipeError. "
                            f"Attempt {loop_cnt} of {tries}.\n\t{bp_err}")
                await asyncio.sleep(delay)
                delay = min(delay * 2, delay_max)
                loop_cnt += 1
            except PermissionError as perm_err:
                if loop_cnt == tries:
                    error(f"PermissionError after {tries} attempts for '{filename}':\n\t{perm_err}")
                    break  # Final attempt due to PermissionError, exit retry loop
                else:
                    error(  f"Retrying to initialize '{filename}' due to PermissionError. "
                            f"Attempt {loop_cnt} of {tries}.\n\t{perm_err}")
                await asyncio.sleep(delay)
                delay = min(delay * 2, delay_max)
                loop_cnt += 1

        if device is None:
            continue

        # unplugging
        if event.mask == flags.DELETE:
            if device in registry:
                registry.ungrab(device)
            continue

        # potential new device - use async grab for hot-plugged devices too
        try:
            if device not in registry:
                if registry.cares_about(device):
                    await registry.grab(device)
        except FileNotFoundError:
            # likely received ATTR right before a DELETE, so we ignore
            continue

# End of file #
