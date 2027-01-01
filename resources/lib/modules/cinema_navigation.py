# -*- coding: utf-8 -*-
"""Lightweight focus transfer from the Cinema main menu to its current section."""
from time import monotonic
from uuid import uuid4

import xbmc
import xbmcgui


SECTION_GROUPS = {
    "movies": 19000, "tvshows": 22000, "custom1": 23000, "custom2": 24000,
    "custom3": 25000, "custom4": 26000, "custom5": 27000, "custom6": 28000,
    "music": 7000, "disc": 21000, "musicvideos": 16000, "livetv": 12000,
    "radio": 13000, "games": 17000, "addons": 8000, "pictures": 4000,
    "video": 11000, "favorites": 14000, "weather": 15000,
}
SECTION_PROPERTY = "fentastic.cinema_section"
REQUEST_PROPERTY = "fentastic.cinema.focus_request"
MENU_FOCUS = "ControlGroup(1700).HasFocus"
RETRY_SECONDS = 2.0
RETRY_INTERVAL = 0.1


def _cinema_home_active():
    return (xbmcgui.getCurrentWindowId() == 10000
            and xbmc.getCondVisibility("Window.IsActive(home)")
            and xbmc.getCondVisibility("Skin.HasSetting(CinemaLookFeel)"))


def _focus_id(window):
    try:
        return window.getFocusId()
    except (RuntimeError, SystemError):
        return None


def focus_cinema_section(section_id=None):
    """Transfer focus immediately and retry briefly if a section is still loading.

    Only operate while the original Cinema menu is focused. A newer request,
    section change, dialog/window change or user focus movement cancels a retry.
    Never force focus back to the menu: a late focus message may have succeeded.
    """
    if not _cinema_home_active():
        return False
    window = xbmcgui.Window(10000)
    active_section = window.getProperty(SECTION_PROPERTY).lower()
    if section_id and str(section_id).lower() != active_section:
        return False
    group_id = SECTION_GROUPS.get(active_section)
    if group_id is None:
        return False

    target_focus = "ControlGroup(%d).HasFocus" % group_id
    if xbmc.getCondVisibility(target_focus):
        return True
    if not xbmc.getCondVisibility(MENU_FOCUS):
        return False

    origin = _focus_id(window)
    request = uuid4().hex
    window.setProperty(REQUEST_PROPERTY, request)
    monitor = xbmc.Monitor()
    deadline = monotonic() + RETRY_SECONDS

    try:
        while not monitor.abortRequested():
            if (window.getProperty(REQUEST_PROPERTY) != request
                    or window.getProperty(SECTION_PROPERTY).lower() != active_section
                    or not _cinema_home_active()):
                return False
            if xbmc.getCondVisibility(target_focus):
                return True
            if not xbmc.getCondVisibility(MENU_FOCUS):
                return False
            current = _focus_id(window)
            if origin is not None and current is not None and current != origin:
                return False
            if monotonic() >= deadline:
                break

            # Kodi resolves the section group to an available focusable child,
            # including tab selectors, stacked widgets and native fallback buttons.
            # Wait for the builtin to execute; check again after a GUI update.
            xbmc.executebuiltin("SetFocus(%d)" % group_id, True)
            if xbmc.getCondVisibility(target_focus):
                return True
            if monitor.waitForAbort(RETRY_INTERVAL):
                return False

        # An empty/disabled section stays on the menu without false notifications
        # or a late SetFocus(1700) that could undo successful navigation.
        return xbmc.getCondVisibility(target_focus)
    finally:
        if window.getProperty(REQUEST_PROPERTY) == request:
            window.clearProperty(REQUEST_PROPERTY)
