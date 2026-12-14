import os
import time
import traceback

from ..models.key import Key
from evdev import InputDevice
from .conditional_guard import report_failure
from .logger import debug, warn
from .window_context import WindowContextProviderInterface as WCPI, NO_CONTEXT_WAS_ERROR


def _as_text(value):
    """str stays as is, bytes become text with replacement, anything else
    becomes "" (which the properties below turn into their error strings)."""
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode('utf-8', 'replace')
    return ""


def _report_provider_failure(exc):
    """Log a provider exception once per type and raise site, then count repeats."""
    site = 'unknown'
    frames = traceback.extract_tb(exc.__traceback__)
    if frames:
        site = f'{os.path.basename(frames[-1].filename)}:{frames[-1].lineno}'
    report_failure('window context', f'{exc.__class__.__name__} at {site}', exc)


def _text_context(ctx):
    """
    Every provider's result enters here, once per query: make sure the matchers
    only ever see str for wm_class and wm_name, whatever the provider returned.
    """
    if not isinstance(ctx, dict):
        return NO_CONTEXT_WAS_ERROR
    return {
        "wm_class":         _as_text(ctx.get("wm_class")),
        "wm_name":          _as_text(ctx.get("wm_name")),
        "wndw_ctxt_error":  bool(ctx.get("wndw_ctxt_error", True)),
    }


class ContextQueryWatch:
    """
    Times each window context query. The query runs once per key press on the
    event loop, so the keyboard is not read while it waits. A query that takes
    SLOW_QUERY_MS or more is logged, at most one line per provider in
    LOG_INTERVAL_SECONDS; the next line counts the ones left out and gives the
    longest. What the provider returns or raises passes through unchanged.
    """

    # A working query takes about a millisecond; 100 ms is six 60 Hz frames
    SLOW_QUERY_MS           = 100
    LOG_INTERVAL_SECONDS    = 10.0

    def __init__(self, clock=time.monotonic, log=warn):
        self._clock     = clock
        self._log       = log
        # provider name -> {'next_line_at', 'left_out', 'left_out_max_ms'}
        self._log_state = {}

    def query(self, provider):
        """Return provider.get_window_context(), timed; an exception is re-raised as it came."""
        start = self._clock()
        try:
            return provider.get_window_context()
        finally:
            # Nothing raised here may replace the provider's answer or exception
            # (a log write to a closed pipe, say): the line is dropped instead.
            try:
                waited_ms = (self._clock() - start) * 1000
                if waited_ms >= self.SLOW_QUERY_MS:
                    self._log_slow_query(type(provider).__name__, waited_ms)
            except Exception:
                pass

    def _log_slow_query(self, provider_name, waited_ms):
        now = self._clock()
        state = self._log_state.setdefault(provider_name,
                    {'next_line_at': now, 'left_out': 0, 'left_out_max_ms': 0.0})
        if now < state['next_line_at']:
            state['left_out']           += 1
            state['left_out_max_ms']    = max(state['left_out_max_ms'], waited_ms)
            return
        line = (f"CTX_QUERY: Window context query of '{provider_name}' took "
                f"{waited_ms:.0f} ms; key events waited that long before they were read.")
        if state['left_out']:
            line += (f" Also {state['left_out']} slow queries since the last line, "
                    f"the longest {state['left_out_max_ms']:.0f} ms.")
        self._log(line)
        state.update(next_line_at=now + self.LOG_INTERVAL_SECONDS, left_out=0, left_out_max_ms=0.0)


# The one watch of the keymapper's process
context_query_watch = ContextQueryWatch()


class KeyContext:
    def __init__(self, device: InputDevice, window_context: WCPI):
        self._X_ctx = None
        self._device = device
        self._win_ctx_provider = window_context

    @classmethod
    def from_cache(cls, device, cached_ctx_data):
        """Create a KeyContext with pre-populated window context state.
        
        Used for release/repeat events where we don't need to query
        window context again — we use the state from the original press.
        """
        instance = cls.__new__(cls)
        instance._device = device
        instance._win_ctx_provider = None
        instance._X_ctx = cached_ctx_data
        return instance

    def _query_window_context(self):
        # Query window context only if we don't have one already
        if self._X_ctx is not None:
            return
        # Make sure that the window context provider is valid before query
        if self._win_ctx_provider is not None:
            try:
                provider_ctx = context_query_watch.query(self._win_ctx_provider)
            except Exception as exc:
                # A provider that raises must not make the key disappear: treat it
                # as no context, which passes keys through unmapped.
                debug(f"KeyContext: window context lookup failed "
                        f"('{exc.__class__.__name__}': '{exc}'), key passes through unmapped",
                        ctx='CX')
                _report_provider_failure(exc)
                provider_ctx = NO_CONTEXT_WAS_ERROR
            self._X_ctx = _text_context(provider_ctx)
        # No valid window context provider? Prevent crash, use context error
        else:
            self._X_ctx = NO_CONTEXT_WAS_ERROR

    @property
    def wm_class(self):
        self._query_window_context()
        # guarantee string type returned
        return self._X_ctx["wm_class"] or "ERR: KeyContext: NoneType in wm_class"

    @property
    def wm_name(self):
        self._query_window_context()
        # guarantee string type returned
        return self._X_ctx["wm_name"] or "ERR: KeyContext: NoneType in wm_name"

    @property
    def wndw_ctxt_error(self):
        self._query_window_context()
        return self._X_ctx["wndw_ctxt_error"]

    @property
    def device_name(self):
        # guarantee string type returned
        return self._device.name or "ERR: KeyContext: NoneType in device_name"

    @property
    def capslock_on(self):
        return Key.LED_CAPSL in self._device.leds()

    @property
    def numlock_on(self):
        return Key.LED_NUML in self._device.leds()
