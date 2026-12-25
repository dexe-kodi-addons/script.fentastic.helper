# -*- coding: utf-8 -*-
"""Debounce native tab content without invoking a script for every keypress."""
from time import monotonic
import xbmc
import xbmcgui
from modules.widget_configs import MAX_WIDGET_TABS, tab_button_id

PENDING = "fentastic.widgettab.pending"
READY = "fentastic.widgettab.ready"
SERVICE_READY = "fentastic.widgettab.delay_service_ready"
COUNTDOWN = "fentastic.widgettab.countdown"
COUNTDOWN_REQUEST = "fentastic.widgettab.countdown_request"


def clear_countdown(window):
    if window.getProperty(COUNTDOWN_REQUEST):
        window.clearProperty(COUNTDOWN_REQUEST)
    if window.getProperty(COUNTDOWN):
        window.clearProperty(COUNTDOWN)


def get_tab_label(window, list_id):
    """Use the focused tab's native button label, with a safe fallback."""
    try:
        focus_id = str(window.getFocusId())
        if focus_id not in {tab_button_id(list_id + "77", number) for number in range(1, MAX_WIDGET_TABS + 1)}:
            return "tab"
        label = " ".join(window.getControl(int(focus_id)).getLabel().split())
        return (label[:44] + "…") if len(label) > 45 else (label or "tab")
    except (RuntimeError, TypeError, ValueError, AttributeError, SystemError):
        return "tab"


def delay_seconds(value):
    """Convert the user-entered numeric setting to seconds; zero disables it."""
    try:
        milliseconds = int(value)
        return milliseconds / 1000.0 if milliseconds > 0 else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


class TabDelay:
    """Only the most recent request can complete; every change restarts the clock."""
    def __init__(self):
        self.request = None
        self.delay = None
        self.started = 0.0

    def update(self, request, delay, now):
        if not request or not delay:
            self.request = None
            self.delay = None
            return False
        if (request, delay) != (self.request, self.delay):
            self.request, self.delay, self.started = request, delay, now
            return False
        return now - self.started >= delay


def monitor_tab_delay(monitor):
    window = xbmcgui.Window(10000)
    state = TabDelay()
    active = False
    countdown_label = "tab"
    try:
        while not monitor.abortRequested():
            if xbmc.getSkinDir() != "skin.fentastic" or xbmc.getCondVisibility("Skin.HasSetting(ConfluenceLookFeel)"):
                if active:
                    clear_countdown(window)
                    window.clearProperty(SERVICE_READY)
                    window.clearProperty(PENDING)
                    window.clearProperty(READY)
                    active = False
                state.update(None, None, monotonic())
                if monitor.waitForAbort(1):
                    break
                continue
            if not active:
                clear_countdown(window)
                window.clearProperty(PENDING)
                window.clearProperty(READY)
                window.setProperty(SERVICE_READY, "true")
                active = True
            delay = delay_seconds(xbmc.getInfoLabel("Skin.String(TabWidgetLoadDelay)"))
            if not delay:
                clear_countdown(window)
                # Blank, zero or invalid values must never leave content held.
                if window.getProperty(PENDING):
                    window.clearProperty(PENDING)
                    window.clearProperty(READY)
                state.update(None, None, monotonic())
                if monitor.waitForAbort(0.5):
                    break
                continue
            now = monotonic()
            request = window.getProperty(PENDING)
            list_id, sep, token = request.partition(":")
            if (not sep or not list_id.isdigit() or len(token) != 24
                    or any(char not in "0123456789abcdef" for char in token)
                    or request == window.getProperty(READY)):
                clear_countdown(window)
                state.update(None, None, now)
            elif state.update(request, delay, now):
                clear_countdown(window)
                # A stale completion is harmless: XML only accepts READY
                # when it exactly matches the current pending request.
                if (window.getProperty(PENDING) == request
                        and window.getProperty("fentastic.widgettab.%s.selected" % list_id) == token):
                    window.setProperty(READY, request)
                elif window.getProperty(PENDING) == request:
                    # A stale selection (for example after a widget rebuild)
                    # has no content to release. Stop holding this request.
                    window.clearProperty(PENDING)
                state.update(None, None, now)
            elif (xbmc.getCondVisibility("Skin.HasSetting(TabWidgetShowCountdown)")
                    and window.getProperty(PENDING) == request
                    and window.getProperty("fentastic.widgettab.%s.selected" % list_id) == token):
                # Tie the countdown to the exact pending request so a quick
                # change of tab never displays the previous tab's timer.
                if window.getProperty(COUNTDOWN_REQUEST) != request:
                    clear_countdown(window)
                    countdown_label = get_tab_label(window, list_id)
                remaining = max(0.0, delay - (now - state.started))
                message = "Loading %s in %.2f seconds" % (countdown_label, remaining)
                if window.getProperty(COUNTDOWN) != message:
                    window.setProperty(COUNTDOWN, message)
                if window.getProperty(COUNTDOWN_REQUEST) != request:
                    window.setProperty(COUNTDOWN_REQUEST, request)
            else:
                clear_countdown(window)
            # Fast polling is only needed during a valid, unresolved request.
            # READY is retained for the XML; it must not keep the monitor busy.
            waiting = bool(state.request and state.request == window.getProperty(PENDING)
                           and state.request != window.getProperty(READY)
                           and window.getProperty("fentastic.widgettab.%s.selected" % list_id) == token)
            interval = 0.05 if waiting else (0.15 if xbmcgui.getCurrentWindowId() == 10000 else 0.5)
            if monitor.waitForAbort(interval):
                break
    except Exception as exc:
        xbmc.log("FENtastic: tab delay monitor failed: %s" % exc, xbmc.LOGWARNING)
    finally:
        # Without a running monitor, the skin falls back to instant loading.
        if active:
            clear_countdown(window)
            window.clearProperty(SERVICE_READY)
            window.clearProperty(PENDING)
            window.clearProperty(READY)
