import os
import traceback

from ..models.key import Key
from evdev import InputDevice
from .conditional_guard import report_failure
from .logger import debug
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
                provider_ctx = self._win_ctx_provider.get_window_context()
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
