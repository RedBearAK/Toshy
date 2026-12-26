import time
import inspect

from evdev import ecodes, InputEvent
from dataclasses import dataclass, field
from typing import Dict, List

from . import pointer_monitor
from .config_api import (
    _ENVIRON,
    _REPEATING_KEYS,
    escape_next_key,
    escape_next_combo,
    ignore_key,
    get_configuration,
)
from .layout_correction import (
    correct_key_for_match,
    decorrect_key_for_output,
    get_correction_map,
    xkb_symbol_for_key,
)
from .lib import logger
from .lib.asyncio_utils import get_or_create_event_loop
from .lib.key_context import KeyContext
from .lib.logger import debug
from .models.action import Action
from .models.combo import Combo, ComboHint, PreCorrectedCombo
from .models.trigger import Trigger
from .models.key import Key
from .models.keymap import Keymap
from .models.keystate import Keystate
from .models.modifier import Modifier
from .models.multitap import MultiTap, MULTITAP_MAX_TAPS
from .models.modmap import Modmap, MultiModmap
from .models.timeout_rule import TimeoutRule
from .output import Output

_MODMAPS: 'list[Modmap]' = None
_MULTI_MODMAPS: 'list[MultiModmap]' = None
_KEYMAPS: 'list[Keymap]' = None
_TIMEOUTS = None
_TIMEOUT_RULES: 'list[TimeoutRule]' = None

def boot_config():
    global _MODMAPS
    global _MULTI_MODMAPS
    global _KEYMAPS
    global _TIMEOUTS
    global _TIMEOUT_RULES
    _MODMAPS, _MULTI_MODMAPS, _KEYMAPS, _TIMEOUTS, _TIMEOUT_RULES = \
        get_configuration()


# ============================================================ #


_active_keymaps = None
_output = Output()
_key_states: Dict[Key, Keystate] = {}
# Held keys that are not modifiers (those are in _key_states): inkey -> the
# key its press was resolved to. Its repeats and its release go to that key.
_plain_keys: Dict[Key, Key] = {}
_sticky = {}
# The physical keys (inkeys) that hold the bind in `_sticky`: another key
# with the same identity, pressed during the bind, is an ordinary modifier
_sticky_holders = set()



@dataclass
class RepeatCache:
    """
    Cache for repeat key remapping results to avoid redundant transform_key() evaluation.

    ONLY caches simple outputs:
    - 'passthrough': Direct key passthrough (no remapping)
    - 'combo': Single Combo output
    - 'key': Single Key output

    Does NOT cache:
    - Callables/functions (need re-evaluation for fresh state)
    - Action lists (complex to track, rarely meant to repeat)
    - Nested keymaps (stateful)

    These complex cases fall back to normal evaluation path (no performance loss,
    just no cache benefit). Most performance gain comes from simple repeating
    shortcuts like cursor movement (Emacs Ctrl+F/B) or gaming (WASD remaps).

    Cached on key PRESS, replayed on REPEAT, invalidated on:
    - Different key press
    - Modifier state change
    - Key release
    - Nested keymap entry

    Attributes:
        inkey: Input key that was remapped
        mods_held: Frozen snapshot of modifiers at press time (tuple of Key objects)
        output_type: 'passthrough', 'combo', or 'key'
        output_data: Replayable output - Key | Combo | tuple[Key, Action]
        valid: Quick invalidation flag
    """
    inkey: Key
    mods_held: tuple
    output_type: str
    output_data: "Key | Combo | tuple[Key, Action]"
    valid: bool = True


@dataclass
class HeldComboContext:
    """
    Context for a combo output being held on the virtual keyboard for
    compositor-driven repeat.

    Created on the first repeat event when the output is a single Combo.
    The output key and modifiers stay pressed on the virtual device, and
    incoming repeat events are suppressed. The compositor drives repeat
    at the DE-configured rate.

    Teardown fires when:
    - The trigger key is released (normal case).
    - Any new key is pressed (interleaved input).
    - An input modifier from the original combo is released while the
        trigger key is still held.

    Attributes:
        trigger_key:          Input key whose release triggers teardown.
        output_combo:         The Combo being held on output.
        released_input_mods:  Input modifier Keys that were lifted during setup.
        pressed_output_mods:  Output modifier Keys that were pressed during setup.
        output_key:           The non-modifier Key held on output.
        setup_time:           time.time() at setup, for duration logging.
        suppress_count:       Number of input repeat events suppressed during sustain.
    """
    trigger_key:            "Key"
    output_combo:           "Combo"
    released_input_mods:    "list[Key]"
    pressed_output_mods:    "list[Key]"
    output_key:             "Key"
    setup_time:             float
    suppress_count:         int = 0


_repeat_cache: "RepeatCache | None"         = None
_modifiers_changed_since_cache              = False
_awaiting_first_repeat_key                  = None
_first_repeat_processed                     = False
_held_combo_ctx: "HeldComboContext | None"  = None


def invalidate_repeat_cache():
    """Invalidate the repeat cache, forcing re-evaluation on next repeat."""
    global _repeat_cache, _first_repeat_processed
    if _repeat_cache is not None:
        _repeat_cache.valid = False
        _first_repeat_processed = False
        if logger.VERBOSE:
            debug("Repeat cache invalidated")


def _get_modifier_snapshot():
    """
    Get current modifier state as a hashable tuple for cache comparison.
    Returns tuple of pressed modifier Key objects, sorted for consistent comparison.
    """
    mod_keys = [x.key for x in _key_states.values() if x.key_is_pressed]
    mod_keys = [x for x in mod_keys if Modifier.is_key_modifier(x)]
    return tuple(sorted(mod_keys, key=lambda k: k.value))


def try_replay_cached_repeat(key: Key, action: Action):
    """
    Attempt to replay cached remapping result for repeat events.
    Returns True if cache hit and replay succeeded, False otherwise.

    OPTIMIZED: Only checks modifier state if _modifiers_changed_since_cache flag is set.
    This reduces repeat overhead from ~15-25 ops to ~5-10 ops in common case.
    """
    global _repeat_cache, _modifiers_changed_since_cache

    # No cache or cache invalidated
    if _repeat_cache is None or not _repeat_cache.valid:
        return False

    # Different key repeating
    if key != _repeat_cache.inkey:
        return False

    # OPTIMIZATION: Only check modifier state if flag indicates change
    if _modifiers_changed_since_cache:
        current_mods = _get_modifier_snapshot()
        _modifiers_changed_since_cache = False  # Clear flag after checking

        if current_mods != _repeat_cache.mods_held:
            # Mods changed mid-repeat - invalidate and force re-evaluation
            invalidate_repeat_cache()
            if logger.VERBOSE:
                debug("Modifier state changed during repeat - cache invalidated")
            return False

    # Cache hit! Replay the cached output
    if logger.VERBOSE:
        debug(f"Repeat cache HIT for {key} - replaying cached {_repeat_cache.output_type}")

    # Replay based on output type
    if _repeat_cache.output_type == 'passthrough':
        # For passthrough, send the current action (not the cached one)
        _output.send_key_action_fast(key, action)
    elif _repeat_cache.output_type == 'combo':
        _output.send_combo(_repeat_cache.output_data)
    elif _repeat_cache.output_type == 'key':
        _output.send_key(_repeat_cache.output_data)
    else:
        # Unknown type - shouldn't happen, but fall back to normal evaluation
        debug(f"Unknown cache output_type: {_repeat_cache.output_type}")
        return False

    return True


def populate_repeat_cache(key: Key, action: Action):
    """
    Populate the repeat cache from output tracking after successful transform.
    Only caches simple outputs (passthrough, combo, key).
    Complex outputs (callables, lists, nested keymaps) are not cached.

    NOW CALLED ON FIRST REPEAT (not on PRESS) to avoid overhead for keys that don't repeat.
    """
    global _repeat_cache, _modifiers_changed_since_cache, _awaiting_first_repeat_key

    # Only cache on first REPEAT event (not press)
    if not action.is_repeat:
        return

    # Check if output was tracked (from previous PRESS event)
    if _output._last_output_for_cache is None:
        _awaiting_first_repeat_key = None  # Clear awaiting flag
        return

    output_type, output_data = _output._last_output_for_cache

    # Only cache simple output types
    if output_type not in ('passthrough', 'combo', 'key'):
        _awaiting_first_repeat_key = None  # Clear awaiting flag
        _output.clear_cache_tracking()
        return

    # Don't cache when in nested keymap state
    if _active_keymaps is not None and _active_keymaps not in (escape_next_key, escape_next_combo):
        # Check if _active_keymaps is a list and not the top-level KEYMAPS
        if isinstance(_active_keymaps, list) and _active_keymaps != _KEYMAPS:
            _awaiting_first_repeat_key = None  # Clear awaiting flag
            _output.clear_cache_tracking()
            return

    # Get current modifier snapshot
    mods_snapshot = _get_modifier_snapshot()

    # Create the cache
    _repeat_cache = RepeatCache(
        inkey=key,
        mods_held=mods_snapshot,
        output_type=output_type,
        output_data=output_data,
        valid=True
    )

    # Reset modifier change flag since we just cached current state
    _modifiers_changed_since_cache = False

    # Clear awaiting flag
    _awaiting_first_repeat_key = None

    if logger.VERBOSE:
        debug(f"First repeat: Cache populated: {key} -> {output_type} with {len(mods_snapshot)} mods")

    # Clear the output tracking now that cache is populated
    _output.clear_cache_tracking()


def teardown_held_combo():
    """
    Tear down an active held combo, releasing the output key and modifiers,
    and restoring input modifiers that are still physically held.

    Safe to call when no held combo is active (no-op).
    Logs a summary line with hold duration and suppressed repeat count.
    """
    global _held_combo_ctx
    if _held_combo_ctx is None:
        return

    ctx = _held_combo_ctx
    _held_combo_ctx = None

    # Build a set of currently-pressed output-side identities. Keystates are
    # keyed on inkey (pre-modmap), but released_input_mods came from the
    # output side (_pressed_modifier_keys, post-modmap), so we have to
    # match on keystate.key, not the dict key.
    pressed_output_keys = {
        ks.key for ks in _key_states.values() if ks.key_is_pressed
    }

    mods_to_restore = [
        k for k in ctx.released_input_mods
        if k in pressed_output_keys
    ]

    _output.send_combo_held_teardown(
        ctx.output_key,
        ctx.pressed_output_mods,
        mods_to_restore,
    )
    # The restored modifiers are on the output again: their releases (and a
    # bind that lifts them) must know it
    for ks in _key_states.values():
        if ks.key_is_pressed and ks.key in mods_to_restore:
            ks.exerted_on_output = True

    duration = time.time() - ctx.setup_time
    debug(
        f"Held combo teardown: {ctx.output_key} held {duration:.2f}s, "
        f"suppressed {ctx.suppress_count} repeats"
    )


def reset_transform():
    global _active_keymaps
    global _output
    global _key_states
    global _sticky
    global _sticky_holders
    global _repeat_cache
    global _modifiers_changed_since_cache
    global _awaiting_first_repeat_key
    global _first_repeat_processed
    global _held_combo_ctx
    global _multitap_states
    global _suspend_timer
    global _pending_multi
    # No timer from before the reset may fire into the new state
    if _suspend_timer is not None:
        _suspend_timer.cancel()
        _suspend_timer = None
    if _pending_multi is not None:
        _pending_multi.timer.cancel()
        _pending_multi = None
    # Cancel in-flight multi-tap sequences so no finalize timer fires into
    # the freshly reset state.
    for multitap_state in _multitap_states.values():
        pending_handle = multitap_state['finalize_handle']
        if pending_handle is not None:
            pending_handle.cancel()
    _active_keymaps                     = None
    _output                             = Output()
    _key_states                         = {}
    _plain_keys.clear()
    _sticky                             = {}
    _sticky_holders                     = set()
    _repeat_cache                       = None
    _modifiers_changed_since_cache      = False
    _awaiting_first_repeat_key          = None
    _first_repeat_processed             = False
    _held_combo_ctx                     = None
    _multitap_states                    = {}


def shutdown():
    global _suspend_timer
    global _pending_multi
    teardown_held_combo()
    # A multipurpose key still waiting is dropped, undecided: nothing of it
    # went out. The modifiers whose releases it held back are still on the
    # output (or never went out), and the output's shutdown below lifts them.
    if _pending_multi is not None:
        _pending_multi.timer.cancel()
        _pending_multi = None
        debug("shutdown: dropped the waiting multipurpose key")
    # No suspend window outlives the shutdown (suspended keys never went out)
    if _suspend_timer is not None:
        _suspend_timer.cancel()
        _suspend_timer = None
        pointer_monitor.unlisten()
    _output.shutdown()

# ============================================================ #


def none_pressed():
    """No modifier is held. A multipurpose key held as a key that is not a
    modifier is recorded in _key_states (for its release) where a plain key
    is not; it does not count, as a plain key does not."""
    for ks in _key_states.values():
        if Modifier.is_key_modifier(ks.key):
            return False
    return True


def get_pressed_mods():
    # Changing Keystate.is_pressed() to use property decorator, for consistency.
    keys = [x.key for x in _key_states.values() if x.key_is_pressed]
    keys = [x for x in keys if Modifier.is_key_modifier(x)]
    return [Modifier.from_key(key) for key in keys]


def get_pressed_states():
    # Changing Keystate.is_pressed() to use property decorator, for consistency.
    return [x for x in _key_states.values() if x.key_is_pressed]


def is_sticky(key):
    for k in _sticky.keys():
        if k == key:
            return True
    return False


def is_bind_holder(keystate: Keystate):
    """
    Whether this physical key holds the bind. A second physical key with
    the holder's identity (a key modmapped to it, or a multipurpose key
    that resolved to it) pressed during the bind does not.
    """
    if not is_sticky(keystate.key):
        return False
    # No physical key was found when the bind engaged: the identity decides
    return not _sticky_holders or keystate.inkey in _sticky_holders


def update_pressed_states(keystate: Keystate):
    # release
    if keystate.action == Action.RELEASE:
        # pop() returns None if key not found, avoiding possible KeyError
        # Removed try/except and debug line, because ALL keys come in 
        # here now, when released. Excessive/irrelevant logging resulted.
        _key_states.pop(keystate.inkey, None)

    # press / add
    if keystate.inkey not in _key_states:
        # add state
        if keystate.action == Action.PRESS:
            _key_states[keystate.inkey] = keystate
        return


# ─── SUSPEND AND RESUME INPUT SIDE ──────────────────────────────────────────────


# keep track of how long until we need to resume the input
# and send held keys to the output (that haven't been used
# as part of a combo)
_suspend_timer = None
_last_suspend_timeout = 0


def resume_keys():
    global _last_suspend_timeout
    global _suspend_timer
    if not is_suspended():
        return

    _suspend_timer.cancel()
    _last_suspend_timeout = 0
    _suspend_timer = None
    # A multipurpose key still waiting keeps the pointer window open
    if _pending_multi is None:
        pointer_monitor.unlisten()

    # keys = get_suspended_mods()
    states: list[Keystate] = [x for x in _key_states.values() if x.suspended]
    if len(states) > 0:
        debug("resuming keys:", [x.key for x in states])

    for ks in states:
        # A modifier the held combo consumed (spent, never on the output)
        # stays off the output while the combo's key is held down: pressed
        # now, it would modify that key's repeats. It joins the modifiers the
        # held combo restores when it ends.
        if (_held_combo_ctx is not None and ks.spent
                and not ks.exerted_on_output and not is_bind_holder(ks)
                and Modifier.is_key_modifier(ks.key)):
            ks.suspended = False
            if ks.key not in _held_combo_ctx.released_input_mods:
                _held_combo_ctx.released_input_mods.append(ks.key)
            continue
        # spent keys that are held long enough to resume
        # no longer count as spent
        ks.spent = False
        # sticky keys (input side) remain silently held
        # and are only lifted when they are lifted from the input
        ks.suspended = False
        if is_bind_holder(ks):
            continue

        if not ks.exerted_on_output:
            ks.exerted_on_output = True
            _output.send_key_action(ks.key, Action.PRESS)


def is_suspended():
    return _suspend_timer is not None


def _resolve_timeout(ctx, key):
    """Resolve a timeout value for `key`, honoring conditional overrides.

    Walks the conditional timeout rules first-match-wins. A rule matches for
    this key only if its predicate passes for the current context AND it sets
    a value for this key (unset keys fall through). Returns (value, rule),
    where rule is the winning TimeoutRule on an override, or None when the
    global default applies.
    """
    if _TIMEOUT_RULES:
        for rule in _TIMEOUT_RULES:
            value = rule.get(key)
            if value is None:
                continue
            if not rule.matches(ctx):
                continue
            return (value, rule)
    return (_TIMEOUTS[key], None)


def resuspend_keys(timeout, is_override=False):
    # Floor: an open window is not shortened by a shorter timeout, unless an
    # explicit per-condition override sets it (authoritative both ways).
    if is_suspended():
        if not is_override and timeout < _last_suspend_timeout:
            return
    _suspend_timer.cancel()
    debug("resuspending keys")
    suspend_keys(timeout)


def pressed_mods_not_exerted_on_output():
    return [key for key in get_pressed_mods() if not _output.is_mod_pressed(key)]


def suspend_or_resuspend_keys(timeout, is_override=False):
    if is_suspended():
        resuspend_keys(timeout, is_override)
    else:
        suspend_keys(timeout)


def suspend_keys(timeout):
    global _suspend_timer
    global _last_suspend_timeout

    debug("suspending keys:", pressed_mods_not_exerted_on_output())

    # Changed Keystate.key_is_pressed() to use property decorator, for consistency.
    states: list[Keystate] = [x for x in _key_states.values() if x.key_is_pressed]
    for s in states:
        s.suspended = True

    loop = get_or_create_event_loop()

    _last_suspend_timeout = timeout
    _suspend_timer = loop.call_later(timeout, resume_keys)

    pointer_monitor.listen(loop, _on_pointer_use)

    # Motionless-click rescue: if the pointer was used just before this
    # modifier press, treat it as pointer-combo intent and resume now,
    # so a click with no motion of its own still lands on a held mod.
    if pointer_monitor.recent_activity_within():
        debug("resume because of recent pointer activity before mod press")
        resume_keys()


def _on_pointer_use():
    """Pointer use while keys are suspended or a multipurpose key is waiting:
    the user is clicking or scrolling with the held keys, so a waiting
    multipurpose key is a hold, and the suspended keys go out."""
    _decide_pending_multi(as_hold=True, cause="pointer use")
    resume_keys()


# ─── MULTIPURPOSE KEYS: TAP OR HOLD ─────────────────────────────────────────────

# A pressed multipurpose key waits in front of the pipeline until it is
# decided. on_key(), on_mod_key(), the suspend machinery and transform_key()
# never see it undecided. While it waits:
#   - its own repeats are dropped;
#   - a modifier's release is held back in its queue (whether the decided
#     identity goes out before or after that release changes what was typed);
#   - other keys' releases and repeats pass at once (a plain key held down
#     longer on the output could autorepeat).
# Its own release decides tap; another key's press, its timer, pointer use and
# shutdown decide hold. Deciding feeds its press through on_key() as a live
# event of its identity would go, then the held-back releases in their order,
# then (for a tap) its release. From there it is a plain key or modifier.


@dataclass
class PendingMulti:
    """A multipurpose key waiting for its tap-or-hold decision."""
    keystate:   Keystate
    ctx:        KeyContext
    timer:      object = None     # the loop's TimerHandle
    # held-back modifier releases, in arrival order: (inkey, ctx)
    queue:      list = field(default_factory=list)


_pending_multi: "PendingMulti | None" = None


def _start_pending_multi(keystate: Keystate, ctx: KeyContext):
    """A multipurpose key's press: it waits, with its own timer."""
    global _pending_multi
    # A new press ends a held combo, as it does for any other key
    if _held_combo_ctx is not None:
        teardown_held_combo()
    timeout, rule = _resolve_timeout(ctx, "multipurpose")
    if rule is not None and logger.VERBOSE:
        debug(f"## timeout override {rule.name!r}: multipurpose={timeout}s")
    loop = get_or_create_event_loop()
    record = PendingMulti(keystate, ctx)
    record.timer = loop.call_at(loop.time() + timeout, _pending_multi_timeout)
    _pending_multi = record
    debug(f"Multipurpose key {keystate.inkey.name} waits for tap or hold, up to {timeout}s")
    pointer_monitor.listen(loop, _on_pointer_use)
    # Motionless-click rescue, as for a modifier press in suspend_keys()
    if pointer_monitor.recent_activity_within():
        debug("hold because of recent pointer activity before multipurpose press")
        _on_pointer_use()


def _pending_multi_timeout():
    """Its timer: held long enough, the hold. The hold goes out now, as the
    suspended keys do at the end of a suspend window. Every other way out
    of the wait cancels this timer."""
    _decide_pending_multi(as_hold=True, cause="timeout")
    resume_keys()


def _pending_multi_takes(key_code, action: Action, device):
    """Front of on_event() while a multipurpose key waits. Returns True when
    the event is used up here (dropped, decided on, or held back)."""
    record = _pending_multi
    if key_code == record.keystate.inkey:
        if action.is_released:
            debug()
            debug(f"in {record.keystate.inkey} ({action})", ctx="II")
            _decide_pending_multi(as_hold=False, cause="its release")
        # its own repeats are dropped
        return True
    if action.just_pressed:
        _decide_pending_multi(as_hold=True, cause=f"{Key(key_code).name} press")
        return False
    if action.is_released:
        held_ks = _key_states.get(key_code)
        if held_ks is not None and Modifier.is_key_modifier(held_ks.key):
            if any(inkey == held_ks.inkey for inkey, _ in record.queue):
                return True     # its release is already held back
            debug()
            debug(f"in {held_ks.inkey} ({action}): held back until "
                    f"{record.keystate.inkey.name} is decided", ctx="II")
            ctx = KeyContext.from_cache(device, _last_press_ctx_data)
            record.queue.append((held_ks.inkey, ctx))
            return True
    return False


def _decide_pending_multi(as_hold, cause):
    """Decide the waiting multipurpose key, if any: set its identity, feed its
    press through on_key(), then the held-back releases in order, and for a
    tap its own release last. The caller handles the deciding event itself
    (another key's press, the end of the suspend window)."""
    global _pending_multi
    record = _pending_multi
    if record is None:
        return
    _pending_multi = None
    record.timer.cancel()
    if not is_suspended():
        pointer_monitor.unlisten()

    keystate = record.keystate
    if as_hold:
        keystate.resolve_as_modifier()
    else:
        keystate.resolve_as_momentary()
    mod_name = Modifier.get_modifier_name(keystate.key)
    mod_suffix = f" ({mod_name} mod)" if mod_name else ""
    kind = "hold" if as_hold else "tap"
    debug(f"Resolved multi-key {keystate.inkey.name} as "
            f"{keystate.key.name}{mod_suffix} ({kind}, {cause})")

    # Whatever a keymap command run by the press raises (the dispatcher
    # reports it), the held-back releases and the tap's release still go
    # through, so no modifier is left held for good
    try:
        on_key(keystate, record.ctx)
    finally:
        if as_hold and keystate.inkey not in _key_states:
            # A hold identity that is not a modifier: on_mod_key() did not
            # record it, so record it here, already out, for its own release
            keystate.exerted_on_output = True
            _key_states[keystate.inkey] = keystate
        try:
            for inkey, ctx in record.queue:
                if inkey not in _key_states:
                    continue
                held_ks = find_keystate_or_new(inkey=inkey, action=Action.RELEASE)
                debug(f"in {inkey} ({Action.RELEASE}), held back", ctx="II")
                on_key(held_ks, ctx)
        finally:
            if not as_hold:
                keystate.prior = keystate.copy()
                delattr(keystate.prior, "prior")
                keystate.action = Action.RELEASE
                on_key(keystate, record.ctx)


# ─── DUMP DIAGNOSTICS ────────────────────────────────────────────────────────


def dump_diagnostics():
    print("*** TRANSFORM  ***")
    print(f"are we suspended: {is_suspended()}")
    print("_suspend_timer:")
    print(_suspend_timer)
    print("_last_key:")
    print(_last_key)
    print("_key_states:")
    print(_key_states)
    print("_sticky:")
    print(_sticky)
    print("_pending_multi:")
    print(_pending_multi)
    _output.diag()
    print("")


# ─── COMBO CONTEXT LOGGING ────────────────────────────────────────────────────────


def log_combo_context(combo, ctx: KeyContext, keymap: Keymap, _active_keymaps: List[Keymap]):
    """Log context around usage of combo"""
    import textwrap

    debug("")
    debug(f"WM_CLASS: '{ctx.wm_class}' | WM_NAME: '{ctx.wm_name}'")
    debug(f"DEVICE: '{ctx.device_name}' | CAPS_LOCK: '{ctx.capslock_on}' | NUM_LOCK: '{ctx.numlock_on}'")
    debug(f'ACTIVE KEYMAPS:')

    indent = ' ' * 5
    max_len = max(80 - len(indent), 64)
    wrapped_items = textwrap.wrap(", ".join([f"'{item.name}'" for item in _active_keymaps]), width=max_len)
    output_str = f"{indent}{wrapped_items[0]}"
    for item in wrapped_items[1:]:
        if not item.startswith("'"):
            item = ' … ' + item
        output_str += f"\n{indent}{item}"
    print(output_str)

    debug(f"COMBO: {combo} => {keymap[combo]} in KMAP: '{keymap.name}'")


# ─── KEYBOARD INPUT PROCESSING HELPERS ──────────────────────────────────────────


# last key that sent a PRESS event (used to track press/release of multi-keys
# to decide to use their temporary form)
_last_key = None


# translate keycode (like xmodmap)
def apply_modmap(keystate: Keystate, ctx: KeyContext):
    inkey = keystate.inkey
    keystate.key = inkey
    # first modmap is always the default, unconditional
    active_modmap = _MODMAPS[0]
    # debug("active", active_modmap)
    conditional_modmaps: list[Modmap] = _MODMAPS[1:]
    # debug("conditionals", conditional_modmaps)
    if conditional_modmaps:
        for modmap in conditional_modmaps:
            if inkey in modmap:
                if modmap.matches(ctx):
                    active_modmap = modmap
                    break
    if active_modmap and inkey in active_modmap:
        debug(f"MODMAP: {inkey} => {active_modmap[inkey]} [{active_modmap.name}]")
        keystate.key = active_modmap[inkey]


def apply_multi_modmap(keystate: Keystate, ctx: KeyContext):
    active_multi_modmap = _MULTI_MODMAPS[0]
    conditional_multimaps: list[MultiModmap] = _MULTI_MODMAPS[1:]
    if conditional_multimaps:
        for modmap in conditional_multimaps:
            if keystate.inkey in modmap:
                if modmap.matches(ctx):
                    active_multi_modmap = modmap
                    break

    if active_multi_modmap:
        if keystate.key in active_multi_modmap:
            momentary, held, _ = active_multi_modmap[keystate.key]
            keystate.key = momentary
            keystate.multikey = held
            keystate.is_multi = True

            # Log the multipurpose mapping
            held_mod_name = Modifier.get_modifier_name(held)
            held_suffix = f" ({held_mod_name} mod)" if held_mod_name else ""
            debug(f"MULTI_MODMAP: {keystate.inkey} => {momentary} / {held}{held_suffix} [{active_multi_modmap.name}]")


JUST_KEYS = []
JUST_KEYS.extend([Key[x] for x in "QWERTYUIOPASDFGHJKLZXCVBNM"])


# from .lib.benchit import *
def find_keystate_or_new(inkey, action):
    if inkey not in _key_states:
        return Keystate(inkey=inkey, action=action)

    keystate: Keystate = _key_states[inkey]
    keystate.prior = keystate.copy()
    delattr(keystate.prior, "prior")
    keystate.action = action
    keystate.time = time
    return keystate


# ─── KEYBOARD INPUT PROCESSING PIPELINE ─────────────────────────────────────────

# The input processing pipeline:
#
# - on_event
#   - forward non key events
#   - modmapping
#   - multi-mapping
#   - a pressed multipurpose key waits here until it is decided as its tap
#     or its hold identity (see _pending_multi_takes)
# - on_key
#   - on_mod_key
#   - suspend/resume, etc
# - transform_key
# - handle_commands
#   - process the actual combos, commands


session_type    = _ENVIRON['session_type']
wl_compositor   = _ENVIRON['wl_compositor']

from .lib.window_context import WindowContextProviderInterface as WCPI

window_context                  = WCPI.make_provider(session_type, wl_compositor)
_last_press_ctx_data            = {"wm_class": "", "wm_name": "", "wndw_ctxt_error": False}

ignore_repeating_keys = _REPEATING_KEYS['ignore_repeating_keys']


# @benchit
def on_event(event: InputEvent, device):
    global _last_press_ctx_data, _awaiting_first_repeat_key, _first_repeat_processed

    # Early exit for non-key events - they should not touch cache tracking
    if event.type != ecodes.EV_KEY or device is None:
        # Wheel scroll on a grabbed pointer device signals pointer intent,
        # same as the pointer monitor does for ungrabbed devices. Guard
        # ordering matters: is_suspended() is the cheapest test and almost
        # always False, and this branch runs on every motion event from
        # every grabbed pointer device.
        if ((is_suspended() or _pending_multi is not None)
                and event.type == ecodes.EV_REL
                and event.code in pointer_monitor.TRIGGER_REL_CODES):
            debug("resume because of wheel scroll on grabbed device")
            _on_pointer_use()
        _output.send_event(event)
        return

    # Now we know it's a key event - safe to do clear/preserve logic
    key_code = event.code

    # Clear tracking in most cases - preserve only when awaiting first repeat
    if (_awaiting_first_repeat_key is None 
        or _first_repeat_processed
        or key_code != _awaiting_first_repeat_key):
        _output.clear_cache_tracking()

    # Get action for knowing about repeats, press/release
    action = Action(event.value)

    # A multipurpose key waiting for its tap-or-hold decision sees every key
    # event first (see _pending_multi_takes)
    if _pending_multi is not None and _pending_multi_takes(event.code, action, device):
        return

    # EXPERIMENTAL: Pass through "repeat" key events without further processing, blindly.
    # Drastically decreases CPU usage when holding a non-modifier key down (e.g., gaming).
    # This blind passthrough can be enabled using the ignore_repeating_keys() API function
    # in the user's config file, like so: ignore_repeating_keys(True)
    if ignore_repeating_keys and action.is_repeat:
        if logger.VERBOSE:
            print()     # give some space from regular event blocks in the log
            debug(
                "### Passing through repeating key event unprocessed to reduce CPU usage. ###", 
                ctx="--"
            )
        _output.send_event(event)
        return

    key = Key(event.code)
    keystate = find_keystate_or_new(inkey=key, action=action)

    # This blank line separates each logging block from the
    # previous block for better readability.
    debug()

    if action.is_released or action.is_repeat:
        ctx = KeyContext.from_cache(device, _last_press_ctx_data)
    else:
        ctx = KeyContext(device, window_context)
        if action.just_pressed:
            _last_press_ctx_data = {
                "wm_class": ctx.wm_class,
                "wm_name": ctx.wm_name,
                "wndw_ctxt_error": ctx.wndw_ctxt_error
            }

    debug(f"in {key} ({action})", ctx="II")

    # A held key keeps the identity its press got: the window, a setting or a
    # LED that a modmap asks about may have changed since
    held_as = _plain_keys.pop(key, None) if action.is_released else _plain_keys.get(key)
    keystate.key = keystate.key or held_as

    # if there is a window context error (we don't have any window context)
    # then we turn off all mappings until it's resolved and act
    # more or less as a pass thru for all input => output
    if ctx.wndw_ctxt_error:
        keystate.key = keystate.key or keystate.inkey

    # we only do modmap on the PRESS pass, keys may not
    # redefine themselves midstream while repeating or
    # as they are lifted
    if not keystate.key:
        apply_modmap(keystate, ctx)
        apply_multi_modmap(keystate, ctx)
        if keystate.is_multi:
            if action.just_pressed:
                _start_pending_multi(keystate, ctx)
                return
            # A repeat or release with no press seen (held since before
            # the device was grabbed): the tap identity, as it comes
            keystate.resolve_as_momentary()

    if action.just_pressed and not Modifier.is_key_modifier(keystate.key):
        _plain_keys[key] = keystate.key

    on_key(keystate, ctx)


# def on_mod_key(keystate: Keystate, ctx):
#     global _modifiers_changed_since_cache
#     hold_output = False
#     should_suspend = False

#     key, action = (keystate.key, keystate.action)

#     # Set flag when modifier state changes
#     if action.is_pressed or action.is_released:
#         _modifiers_changed_since_cache = True
#         if logger.VERBOSE:
#             debug(f"Modifier state changed: {key} {action}")

#     # Changing is_pressed to use a property decorator, for consistentcy.
#     if action.is_pressed:
#         if none_pressed():
#             should_suspend = True

#     # Changing Action.is_released() to use a property decorator, for consistentcy.
#     elif action.is_released:
#         if is_sticky(key):
#             outkey = _sticky[key]
#             debug(f"lift of BIND {key} => {outkey}")
#             _output.send_key_action(outkey, Action.RELEASE)
#             del _sticky[key]
#             hold_output = not keystate.exerted_on_output
#         elif keystate.spent:
#             # if we are being released (after spent) before we can be resumed
#             # then our press (as far as output is concerned) should be silent
#             debug("silent lift of spent mod", key)
#             hold_output = not keystate.exerted_on_output
#         else:
#             debug("resume because of mod release")
#             resume_keys()

#     update_pressed_states(keystate)

#     if should_suspend or is_suspended():
#         keystate.suspended = True
#         hold_output = True
#         # Changed just_pressed to use property decorator, for consistency.
#         if action.just_pressed:
#             suspend_or_resuspend_keys(_TIMEOUTS["suspend"])

#     if not hold_output:
#         if action.is_repeat:
#             _output.send_key_action_fast(key, action)
#         else:
#             _output.send_key_action(key, action)
#         # Changing Action.is_released() to use a property decorator, for consistentcy.
#         if action.is_released:
#             keystate.exerted_on_output = False


def on_mod_key(keystate: Keystate, ctx):
    global _modifiers_changed_since_cache
    hold_output = False
    should_suspend = False

    key, action = (keystate.key, keystate.action)

    # Set flag when modifier state changes
    if action.is_pressed or action.is_released:
        _modifiers_changed_since_cache = True
        if logger.VERBOSE:
            debug(f"Modifier state changed: {key} {action}")

    # Changing is_pressed to use a property decorator, for consistentcy.
    if action.is_pressed:
        if none_pressed():
            should_suspend = True

    # Changing Action.is_released() to use a property decorator, for consistentcy.
    elif action.is_released:
        if is_bind_holder(keystate) and len(_sticky_holders) > 1:
            # Two physical keys of the holder's identity were held when the
            # bind engaged: it lasts until the last of them is released
            _sticky_holders.discard(keystate.inkey)
            debug(f"BIND {key} still held by another key")
            hold_output = not keystate.exerted_on_output
        elif is_bind_holder(keystate):
            outkey = _sticky[key]
            debug(f"lift of BIND {key} => {outkey}")
            _output.send_key_action(outkey, Action.RELEASE)
            del _sticky[key]
            _sticky_holders.clear()
            # Another key of the holder's identity may have lifted it already
            hold_output = not (keystate.exerted_on_output and _output.is_mod_pressed(key))
            # Fence: the bind is over, so the output holds the holder's key
            # only for another pressed key of that identity. With none, the
            # holder's release lifts it, whatever put it there.
            if hold_output and _output.is_mod_pressed(key) and not any(
                    ks is not keystate and ks.key == key and ks.key_is_pressed
                    and ks.exerted_on_output for ks in _key_states.values()):
                debug(f"lift of {key} with the bind's end: no pressed key holds it")
                hold_output = False
        elif keystate.spent:
            # if we are being released (after spent) before we can be resumed
            # then our press (as far as output is concerned) should be silent
            debug("silent lift of spent mod", key)
            hold_output = not keystate.exerted_on_output
        else:
            debug("resume because of mod release")
            resume_keys()

    update_pressed_states(keystate)

    if should_suspend or is_suspended():
        keystate.suspended = True
        hold_output = True
        # Changed just_pressed to use property decorator, for consistency.
        if action.just_pressed:
            suspend_timeout, rule = _resolve_timeout(ctx, "suspend")
            if rule is not None and logger.VERBOSE:
                debug(f"## timeout override {rule.name!r}: suspend="
                        f"{suspend_timeout}s")
            suspend_or_resuspend_keys(  suspend_timeout,
                                        is_override=rule is not None)

    # The suspend window a modifier's press opened ends when the last pressed
    # modifier is released, by whichever branch above. A bind holder's or a
    # spent modifier's release does not resume, and the window's timer would
    # outlive the gesture: the next modifier press, perhaps in another
    # application, would join the old window under its timeout instead of
    # opening its own. No modifier is left pressed, so nothing goes out here.
    if action.is_released and is_suspended() and none_pressed():
        debug("end of the suspend window: the last modifier was released")
        resume_keys()

    # A modifier bound away from the output (sticky) produces no output
    # events of its own until the bind ends: a repeat sent here would put it
    # on the output beside its bound key, where nothing lifts it again.
    # Another physical key with its identity is an ordinary modifier.
    if is_bind_holder(keystate) and not action.is_released:
        hold_output = True

    if not hold_output:
        if action.is_repeat:
            _output.send_key_action_fast(key, action)
        else:
            _output.send_key_action(key, action)
        if action.just_pressed:
            keystate.exerted_on_output = True
        # Changing Action.is_released() to use a property decorator, for consistentcy.
        if action.is_released:
            keystate.exerted_on_output = False


def on_key(keystate: Keystate, ctx):
    global _last_key, _awaiting_first_repeat_key, _first_repeat_processed

    key, action = (keystate.key, keystate.action)

    # ⚡ EARLY EXIT - Skip all cache logic for button events (BTN_*)
    # Mouse buttons pass through cleanly but shouldn't engage cache machinery
    # designed for keyboard key repeat optimization.
    if key.name.startswith('BTN_'):
        mod_name = Modifier.get_modifier_name(key)
        mod_suffix = f" ({mod_name} mod)" if mod_name else ""
        debug("on_key", f"{key}{mod_suffix}", action)
        if action.just_pressed and is_suspended():
            debug("resume because of button press")
            resume_keys()
        _output.send_key_action_fast(key, action)
        return

    # ⚡ HELD COMBO CHECK — Must fire before cache logic or any other processing.
    # If a held combo is active, either sustain (suppress repeats) or teardown.
    if _held_combo_ctx is not None:

        # Sustain — suppress trigger key repeats, compositor drives output
        if action.is_repeat and key == _held_combo_ctx.trigger_key:
            _held_combo_ctx.suppress_count += 1
            if logger.VERBOSE:
                debug(
                    f"Held combo sustain: suppressed repeat "
                    f"#{_held_combo_ctx.suppress_count} for {key}"
                )
            return

        # Trigger key release — teardown and consume the event
        if action.is_released and key == _held_combo_ctx.trigger_key:
            teardown_held_combo()
            update_pressed_states(keystate)
            _awaiting_first_repeat_key = None
            _first_repeat_processed = False
            _output.clear_cache_tracking()
            return

        # New key press — teardown first, then fall through to process it
        if action.just_pressed:
            teardown_held_combo()
            # Fall through to normal processing for the new keypress

        # Modifier release — combo is no longer valid as a unit, teardown
        # then fall through to process the modifier release normally
        elif action.is_released and Modifier.is_key_modifier(key):
            teardown_held_combo()
            # Fall through to normal processing for the modifier release

        # Non-trigger, non-modifier release (e.g., releasing a previously
        # held key unrelated to the active combo) — no teardown, just fall
        # through to normal processing. The held combo stays active.

    # ⚡ CACHE LOGIC - Skip entirely when no cache exists (fast typing optimization)
    if _repeat_cache is not None:
        # Cache exists - do cache operations
        if action.is_repeat and try_replay_cached_repeat(key, action):
            return  # Cache hit - we're done!

        # Invalidate cache when a different non-modifier key is pressed
        if action.just_pressed and not Modifier.is_key_modifier(key):
            if _repeat_cache.inkey != key:
                invalidate_repeat_cache()
                if logger.VERBOSE:
                    debug(f"Cache invalidated: different key pressed ({key} vs "
                            f"cached {_repeat_cache.inkey})")
        # Invalidate cache when the cached key is released
        elif action.is_released and key == _repeat_cache.inkey:
            invalidate_repeat_cache()
            if logger.VERBOSE:
                debug(f"Cache invalidated: cached key released ({key})")

    # Handle first repeat - cache miss but we have tracking from PRESS
    if action.is_repeat and not _first_repeat_processed and not Modifier.is_key_modifier(key):
        _first_repeat_processed = True  # Latch — stops further attempts
        # This is the first repeat - populate cache from preserved PRESS tracking
        populate_repeat_cache(key, action)
        # Now replay from newly populated cache
        if _repeat_cache is not None and try_replay_cached_repeat(key, action):
            return

    # Clear awaiting flag if DIFFERENT key pressed or awaiting key released
    if action.just_pressed and not Modifier.is_key_modifier(key):
        if _awaiting_first_repeat_key is not None and key.value != _awaiting_first_repeat_key:
            _awaiting_first_repeat_key = None
            _first_repeat_processed = False
            _output.clear_cache_tracking()
    elif action.is_released and _awaiting_first_repeat_key == key.value:
        _awaiting_first_repeat_key = None
        _first_repeat_processed = False
        _output.clear_cache_tracking()

    mod_name = Modifier.get_modifier_name(key)
    mod_suffix = f" ({mod_name} mod)" if mod_name else ""
    debug("on_key", f"{key}{mod_suffix}", action)

    # Continue with normal processing...
    if Modifier.is_key_modifier(key):
        on_mod_key(keystate, ctx)

    # regular key releases, not modifiers
    # Changing Action.is_released() to use a property decorator, for consistentcy.
    elif action.is_released:
        if _output.is_key_pressed(key):
            _output.send_key_action_fast(key, action)
        update_pressed_states(keystate)
    else:
        # not a modifier or a multi-key, so pass straight to transform
        transform_key(key, action, ctx)

    # Set awaiting flag after successful PRESS (output tracking preserved for first repeat)
    if action.just_pressed and not Modifier.is_key_modifier(key):
        _awaiting_first_repeat_key = key.value

    # Changed just_pressed to use property decorator, for consistency.
    if action.just_pressed:
        _last_key = key


def transform_key(key, action: Action, ctx: KeyContext):
    global _active_keymaps
    is_top_level = False

    # if we do not have window context information we essentially short-circuit
    # the keymapper, acting in essentially a pass thru mode sending what is
    # typed straight thru from input to output
    if ctx.wndw_ctxt_error:
        resume_keys()
        _output.send_key_action_fast(key, action)
        return

    # combo = Combo(get_pressed_mods(), key)
    match_key = correct_key_for_match(key)
    if logger.VERBOSE and match_key is not key:
        debug(f"Layout correction: combo lookup treats {_annotate(key)} as {match_key!r}", ctx="LC")
    combo = Combo(get_pressed_mods(), match_key)

    if _active_keymaps is escape_next_key:
        debug(f"Escape key: {combo} => {key}")
        # The escaped key goes out without the modifiers the escape combo
        # consumed (spent), but with any pressed since, held suspended
        for ks in _key_states.values():
            if (ks.suspended and not ks.spent and not ks.exerted_on_output
                    and ks.key_is_pressed and not is_bind_holder(ks)):
                ks.suspended = False
                ks.exerted_on_output = True
                _output.send_key_action(ks.key, Action.PRESS)
        _output.send_key_action_fast(key, action)
        _active_keymaps = None
        return

    # New version of `escape_next_key` that doesn't strip out modifiers from next combo.
    # We need this to wait for a non-modifier key, then send through the unremapped combo (or key).
    # More complicated than just escaping the very next normal key press.

    if _active_keymaps is escape_next_combo:
        # Ignore modifier keys and releases - wait for next actual keypress
        # Changing Action.is_released() to use a property decorator, for consistentcy.
        if Modifier.is_key_modifier(key) or action.is_released:
            _output.send_key_action_fast(key, action)
            return  # Stay in escape mode, don't consume the flag

        # This is a non-modifier key press - apply escape and consume flag
        debug(f"Escape combo: {combo} => {combo}")
        resume_keys()  # Ensure current modifiers are on output
        _output.send_key_action_fast(key, action)
        _active_keymaps = None  # Consume the flag now
        return

    # Decide keymap(s)
    if _active_keymaps is None:
        is_top_level = True
        _active_keymaps = [km for km in _KEYMAPS if km.matches(ctx)]

    for keymap in _active_keymaps:
        if combo not in keymap:
            continue

        if logger.VERBOSE:
            log_combo_context(combo, ctx, keymap, _active_keymaps)

        held = get_pressed_states()
        for ks in held:
            # if we are triggering a momentary on the output we can mark ourselves
            # spent, but if the key is already asserted on the output then we cannot
            # count it as spent and must hold it so that it's release later will
            # trigger the release on the output
            if not _output.is_mod_pressed(ks.key):
                ks.spent = True
        debug("spent modifiers", [_.key for _ in held if _.spent])
        reset_mode = handle_commands(keymap[combo], key, action, ctx, combo)
        if reset_mode:
            _active_keymaps = None
        return

    # Not found in all KEYMAPS
    if is_top_level:
        # need to output any keys we've suspended
        resume_keys()
        # If it's top-level, pass through keys
        # _output.send_key_action(key, action)
        # Use the "fast" version of send_key_action for "normal" typing:
        _output.send_key_action_fast(key, action)

    _active_keymaps = None


# ─── AUTO BIND AND STICKY KEYS SUPPORT ──────────────────────────────────────────


# binds the first input modifier to the first output modifier
def simple_sticky(combo: Combo, output_combo: Combo):
    inmods = combo.modifiers
    outmods = output_combo.modifiers
    if len(inmods) == 0 or len(outmods) == 0:
        return {}
    inkey = inmods[0].get_key()
    outkey = outmods[0].get_key()

    # _key_states is keyed on the physical inkey (pre-modmap), but `inkey` here is
    # an output-side modifier identity (post-modmap) — e.g. a multipurpose key that
    # resolved to RIGHT_CTRL, whose keystate is still filed under its physical key.
    # Match on keystate.key, not the dict key, same as teardown_held_combo() does.
    # Every physical key with that identity held now is a holder: a key
    # modmapped to Right Ctrl held beside the real Right Ctrl. One pressed
    # later is not: it is the user's own modifier press.
    global _sticky_holders
    holders = [ks for ks in _key_states.values()
                if ks.key == inkey and ks.key_is_pressed]
    _sticky_holders = {ks.inkey for ks in holders}

    if any(ks.exerted_on_output for ks in holders):
        key_in_output = any([inkey in mod.keys for mod in outmods])
        if not key_in_output:
            # we are replacing the input key with the bound outkey, so if
            # the input key is exerted on the output we should lift it.
            # A combo sent earlier in the same command list may have lifted
            # it already and queued it to be pressed again at the list's
            # end: it leaves that queue too, or it comes back on the output
            # with nothing left to release it.
            if not _output.withdraw_suspended_mod(inkey) or _output.is_mod_pressed(inkey):
                _output.send_key_action(inkey, Action.RELEASE)
            # its release later will still need to result in us lifting
            # the sticky out key from output, but that is currently handled
            # by `_sticky` in `on_mod_key`
            for ks in holders:
                ks.exerted_on_output = False

    stuck = {inkey: outkey}
    debug("BIND:", stuck)
    return stuck


def auto_sticky(combo, input_combo):
    global _sticky

    # can not engage a second sticky over top of a first
    if len(_sticky) > 0:
        debug("refusing to engage second sticky bind over existing sticky bind")
        return

    _sticky = simple_sticky(input_combo, combo)
    for k in _sticky.values():
        if not _output.is_mod_pressed(k):
            _output.send_key_action(k, Action.PRESS)


# ─── COMMAND PROCESSING ───────────────────────────────────────────────────────


def _annotate(key):
    """Append the active-layout symbol to a key's repr for log readability —
    e.g. "<Key.W: 17> (XKB: 'z')". Bare repr when no symbol is known (US-like
    layouts, or a key outside the correction set)."""
    symbol = xkb_symbol_for_key(key)
    return f"{key!r} (XKB: {symbol!r})" if symbol else repr(key)


def _decorrect_output_command(command):
    """Inverse-correct the key of a matched-remap output so XKB renders the
    intended symbol on the active layout. A Combo is rebuilt with its key
    de-corrected (modifiers are never corrected); a bare Key is de-corrected
    directly. Every other command type — callables, lists, nested Keymaps, the
    escape/bind/ignore sentinels, None — is returned unchanged, so its identity
    survives the downstream `is` checks and its inner keys get de-corrected when
    they recurse back through this same loop.

    A PreCorrectedCombo is returned untouched: it carries keystrokes the string
    emitter already built against the active layout (via the symbol table), so
    de-correcting it would double-apply correction. The check precedes the Combo
    branch because PreCorrectedCombo is a Combo subclass and would otherwise be
    caught and rewritten by it.

    Called only when a correction map is installed; the caller gates on that, so
    there is no internal no-op short-circuit here."""
    if isinstance(command, PreCorrectedCombo):
        return command
    if isinstance(command, Combo):
        out_key = decorrect_key_for_output(command.key)
        if logger.VERBOSE and out_key is not command.key:
            debug(f"Layout correction (output): {command.key!r} -> {_annotate(out_key)}", ctx="LC")
        return Combo(command.modifiers, out_key)
    if isinstance(command, Key):
        out_key = decorrect_key_for_output(command)
        if logger.VERBOSE and out_key is not command:
            debug(f"Layout correction (output): {command!r} -> {_annotate(out_key)}", ctx="LC")
        return out_key
    return command


# ─── MULTI-TAP ──────────────────────────────────────────────────────────────
# Runtime machinery for MultiTap descriptors (models/multitap.py). The
# descriptor is passive config data; everything stateful lives here. A tap
# arrives through the MultiTap branch of handle_commands (the keymap matched
# the trigger combo and its value is a MultiTap object), gets counted against
# per-descriptor sequence state, and the chosen action is emitted later from
# a finalize timer through the real handle_commands — inheriting layout
# de-correction, suspend_when_lifting, and full command-type dispatch that
# the old config-side reimplementation had to mirror by hand.

# Per-sequence state, keyed by descriptor object identity (MultiTap defines
# neither __eq__ nor __hash__, so a plain dict keys by identity). Each
# MultiTap(...) call site in a keymap is one distinct object, so state is
# one-per-mapping by construction.
_multitap_states: 'dict[MultiTap, dict]' = {}

# Grace period (seconds) between tap-sequence finalization and action
# emission. Long enough for an already-in-flight modifier release to be
# processed by the loop (so resume_keys lifts the trigger mods before the
# action emits), short enough to be imperceptible. Kept from the config-side
# implementation for identical timing behavior; evaluate removal separately
# (suspend_when_lifting may make it redundant now that emission goes through
# handle_commands).
_MULTITAP_EMIT_GRACE = 0.15


def _multitap_finalize(mtap: MultiTap, captured_ctx):
    """Finalize a tap sequence: consume its state, pick the action for the
    tap count reached, and schedule deferred emission through
    handle_commands after the grace period."""
    state = _multitap_states.get(mtap)
    if state is None:
        return

    tap_count = state['count']
    debug(f"## multitap: finalizing {tap_count} tap(s) for {mtap!r}")

    # State is consumed now; the deferred emit below captures all it needs.
    del _multitap_states[mtap]

    tap_action = mtap.tap_actions.get(tap_count)
    if tap_action is None:
        debug(f"## multitap: no action defined for {tap_count} tap(s) on {mtap!r}")
        return

    def _emit():
        # Deferred emission must be invisible to the repeat-cache tracking:
        # it can fire between another key's press and first repeat, and the
        # first-write-wins tracking would otherwise associate this action
        # with that unrelated key. Snapshot and restore around the call.
        cache_tracking_snapshot = _output._last_output_for_cache
        try:
            # Ignore reset_mode: the reset decision belongs to a pipeline
            # caller, which does not exist for a timer callback. Intentional
            # side effects (an action switching keymaps sets _active_keymaps
            # itself) still apply.
            handle_commands(tap_action, None, None, captured_ctx)
        except Exception as emit_err:
            debug(f"## multitap: error emitting {tap_count}-tap action: {emit_err}")
        finally:
            _output._last_output_for_cache = cache_tracking_snapshot

    loop = get_or_create_event_loop()
    loop.call_later(_MULTITAP_EMIT_GRACE, _emit)


def _multitap_fresh_state(mtap: MultiTap, ctx) -> dict:
    """Build per-sequence state, resolving timing once at sequence start so
    one sequence uses consistent values even if focus changes mid-sequence.
    Priority: explicit MultiTap kwargs, then conditional timeouts() rules,
    then global timeouts() values."""
    if mtap.tap_interval is not None:
        tap_interval = mtap.tap_interval
    else:
        tap_interval, _ = _resolve_timeout(ctx, "tap_interval")

    if mtap.min_tap_delay is not None:
        min_tap_delay = mtap.min_tap_delay
    else:
        min_tap_delay, _ = _resolve_timeout(ctx, "min_tap_delay")

    # Mixed sources (e.g. explicit interval + rule-resolved delay) can pair
    # values timeouts() never saw together; enforce the consistency floor
    # here too, or every second tap gets rejected as a "repeat".
    if min_tap_delay >= tap_interval:
        adjusted = tap_interval * 0.25
        debug(f"## multitap: min_tap_delay ({min_tap_delay}s) >= tap_interval "
                f"({tap_interval}s) for {mtap!r}, adjusted to {adjusted:.3f}s")
        min_tap_delay = adjusted

    return {
        'count':            0,
        'last_tap_time':    0.0,
        'finalize_handle':  None,
        'captured_ctx':     ctx,
        'tap_interval':     tap_interval,
        'min_tap_delay':    min_tap_delay,
    }


def _multitap_on_tap(mtap: MultiTap, ctx):
    """Count one tap of a MultiTap trigger combo, rescheduling finalization.
    Called from the MultiTap branch of handle_commands on every matching
    press/repeat event; min_tap_delay filtering handles key autorepeat."""
    current_time = time.time()

    state = _multitap_states.get(mtap)
    if state is None:
        state = _multitap_fresh_state(mtap, ctx)
        _multitap_states[mtap] = state

    time_since_last = current_time - state['last_tap_time']

    # Too soon: key repeat protection.
    if state['count'] > 0 and time_since_last < state['min_tap_delay']:
        debug(f"## multitap: ignoring repeat for {mtap!r} "
                f"(too soon: {time_since_last:.3f}s)")
        return

    # Too late: finalize the previous sequence with its captured context,
    # then start a new sequence with the current context (and freshly
    # resolved timing).
    if state['count'] > 0 and time_since_last >= state['tap_interval']:
        debug(f"## multitap: too late for {mtap!r} "
                f"(gap: {time_since_last:.3f}s), finalizing previous")
        _multitap_finalize(mtap, state['captured_ctx'])
        state = _multitap_fresh_state(mtap, ctx)
        _multitap_states[mtap] = state

    pending_handle = state['finalize_handle']
    if pending_handle is not None:
        pending_handle.cancel()
        state['finalize_handle'] = None

    state['count'] += 1
    state['last_tap_time'] = current_time

    debug(f"## multitap: tap #{state['count']} for {mtap!r}")

    # Ignore taps beyond the ceiling (the sequence still finalizes at the
    # ceiling count when the interval lapses).
    if state['count'] > MULTITAP_MAX_TAPS:
        debug(f"## multitap: ignoring tap beyond maximum "
                f"(tap #{state['count']})")
        return

    # Schedule finalization. Preserved quirk from the original: a lone first
    # tap with no tap_1_action schedules nothing — the sequence resolves on
    # the next tap (continuing it) or a later tap (finalizing it as a no-op
    # via the too-late branch above).
    if mtap.tap_actions.get(1) is not None or state['count'] > 1:
        captured_ctx = state['captured_ctx']
        loop = get_or_create_event_loop()
        state['finalize_handle'] = loop.call_later(
            state['tap_interval'],
            lambda: _multitap_finalize(mtap, captured_ctx)
        )
        debug(f"## multitap: scheduled finalization for {mtap!r} "
                f"in {state['tap_interval']}s")


def handle_commands(commands, key, action, ctx, input_combo=None):
    """
    returns: reset_mode (True/False) if this is True, _active_keymaps will be reset
    """
    global _active_keymaps, _held_combo_ctx
    _next_bind = False

    if not isinstance(commands, list):
        commands = [commands]
    elif len(commands) > 1:
        _output._last_output_for_cache = ('uncacheable', None)

    # if input_combo and input_combo.hint == ComboHint.BIND:
        # auto_sticky(commands[0], input_combo)

    # resuspend any keys still not exerted on the output, giving
    # them a chance to be lifted or to trigger another macro as-is
    if is_suspended():
        suspend_timeout, rule = _resolve_timeout(ctx, "suspend")
        resuspend_keys( suspend_timeout,
                        is_override=rule is not None)

    with _output.suspend_when_lifting():
        # Execute commands
        correction_active = bool(get_correction_map())
        for command in commands:
            if correction_active:
                command = _decorrect_output_command(command)
            if callable(command):
                # very likely we're just passing None forwards here but that OK
                cmd_param_cnt = len(inspect.signature(command).parameters)
                # if command doesn't take arguments, don't give it context object
                if cmd_param_cnt == 0:
                    reset_mode = handle_commands(command(), key, action, ctx)
                else:
                    reset_mode = handle_commands(command(ctx), key, action, ctx)
                # if the command wants to disable reset, lets propagate that
                if reset_mode is False:
                    return False
            elif isinstance(command, Combo):
                if _next_bind:
                    auto_sticky(command, input_combo)
                    _output.send_combo(command)
                elif (len(commands) != 1
                        or input_combo is None
                        or action is None
                        or not action.just_pressed):
                    _output.send_combo(command)
                else:
                    # Single Combo on initial press: use held combo for
                    # compositor-driven repeat instead of tap cycle
                    result = _output.send_combo_held_setup(command)
                    if result is None:
                        _output.send_combo(command)
                    else:
                        released_input_mods, pressed_output_mods = result
                        _held_combo_ctx = HeldComboContext(
                            trigger_key         = key,
                            output_combo        = command,
                            released_input_mods = released_input_mods,
                            pressed_output_mods = pressed_output_mods,
                            output_key          = command.key,
                            setup_time          = time.time(),
                        )
                        if logger.VERBOSE:
                            debug(f"Held combo setup: {command} (trigger: {key})")
            elif isinstance(command, Key):
                _output.send_key(command)
            elif isinstance(command, MultiTap):
                # Multi-tap descriptor: count this tap now; the chosen action
                # emits later from the finalize timer through handle_commands.
                # Mark uncacheable so the repeat cache never replays anything
                # for the trigger key (autorepeat must keep reaching the
                # min_tap_delay filter in _multitap_on_tap).
                _output._last_output_for_cache = ('uncacheable', None)
                _multitap_on_tap(command, ctx)
            elif command is escape_next_key:
                _active_keymaps = escape_next_key
                return False
            elif command is escape_next_combo:
                _active_keymaps = escape_next_combo
                return False
            elif command is ComboHint.BIND:
                _next_bind = True
                continue
            elif command is ignore_key:
                debug("ignore_key", key)
                return True
            # Go to next keymap
            elif isinstance(command, Keymap):
                keymap = command
                if Trigger.IMMEDIATELY in keymap:
                    handle_commands(keymap[Trigger.IMMEDIATELY], None, None, ctx)
                _active_keymaps = [keymap]
                return False
            #
            # TODO: figure out if the block below is deprecated now that these functions return 
            # inner functions instead of lists (but the inner functions still return lists):
            #
            # to_keystrokes and unicode_keystrokes produce lists so
            # we'll just handle it recursively
            elif isinstance(command, list):
                reset_mode = handle_commands(command, key, action, ctx)
                if reset_mode is False:
                    return False
            elif command is None:
                pass
            else:
                debug(f"unknown command {command}")
            _next_bind = False
        # Reset keymap in ordinary flow
        return True


# End of File #
