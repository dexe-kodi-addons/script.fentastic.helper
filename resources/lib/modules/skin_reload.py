# -*- coding: utf-8 -*-
"""Coalesce reloads while Skin Settings is open; apply them when it closes."""
import json

import xbmc
import xbmcgui

SETTINGS_WINDOW = 10035
PENDING = "fentastic.reload.pending"
COLOR = "fentastic.reload.color"
BUSY = "fentastic.reload.flushing"


def in_skin_settings():
    return xbmcgui.getCurrentWindowId() == SETTINGS_WINDOW


def _home():
    return xbmcgui.Window(10000)


def _mark_pending(restart_widgets=False):
    home = _home()
    if restart_widgets or home.getProperty(PENDING) == "widgets":
        home.setProperty(PENDING, "widgets")
    else:
        home.setProperty(PENDING, "reload")


def _native_color(method, value=None):
    params = {"setting": "lookandfeel.skincolors"}
    if value is not None:
        params["value"] = value
    result = json.loads(xbmc.executeJSONRPC(json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": method, "params": params})))
    if "error" in result:
        raise RuntimeError(str(result["error"]))
    if value is None:
        return result["result"]["value"]
    if result.get("result") is not True:
        raise RuntimeError("Kodi rejected the skin color")
    return True


def effective_skin_color():
    return _home().getProperty(COLOR) or _native_color("Settings.GetSettingValue")


def queue_skin_color(value):
    """Stage the native color, which would otherwise reload Kodi immediately."""
    _home().setProperty(COLOR, value)
    _mark_pending()
    return True


def request_skin_reload(restart_widgets=False, *, immediate=False):
    """Look & Feel switching is the only settings action that opts into immediate reload."""
    _mark_pending(restart_widgets)
    if immediate or not in_skin_settings():
        flush_pending(immediate=immediate)


def flush_after_settings():
    """The XML unload action can precede Kodi's actual window transition."""
    monitor = xbmc.Monitor()
    for _ in range(100):
        if not in_skin_settings():
            if not monitor.waitForAbort(0.15) and not in_skin_settings():
                flush_pending()
            return
        if monitor.waitForAbort(0.05):
            return
    # Keep the request for the next exit if settings is still active.


def flush_pending(*, immediate=False):
    if (in_skin_settings() and not immediate) or xbmc.Monitor().abortRequested():
        return
    home = _home()
    pending = home.getProperty(PENDING)
    if not pending or home.getProperty(BUSY):
        return
    home.setProperty(BUSY, "true")
    restart_after = False
    try:
        if in_skin_settings() and not immediate:
            return
        color = home.getProperty(COLOR)
        # Consume before reloading: the window may be recreated by Kodi.
        home.clearProperty(PENDING)
        home.clearProperty(COLOR)
        widgets = pending == "widgets"
        if widgets:
            from modules.cpath_maker import invalidate_stacked_widgets
            invalidate_stacked_widgets()
        native_reload = False
        if color:
            try:
                if _native_color("Settings.GetSettingValue").casefold() != color.casefold():
                    _native_color("Settings.SetSettingValue", color)
                    native_reload = True
            except Exception as exc:
                xbmc.log("FENtastic: deferred skin color failed: %s" % exc, xbmc.LOGERROR)
                # Keep the displayed color consistent with the actual scheme.
                try:
                    from modules.custom_actions import _get_color_option
                    label, _ = _get_color_option(_native_color("Settings.GetSettingValue"))
                    xbmc.executebuiltin("Skin.SetString(CurrentSkinColor,%s)" % label if label
                                        else "Skin.Reset(CurrentSkinColor)", True)
                except Exception:
                    pass
                xbmcgui.Dialog().notification("FENtastic Plus", "Unable to apply skin color")
        # Kodi automatically reloads on a native color change. Do not reload twice.
        if not native_reload:
            xbmc.executebuiltin("ReloadSkin()", True)
            restart_after = widgets
        # A native reload invokes the normal Home startup widget initialization.
    finally:
        home.clearProperty(BUSY)
    if restart_after:
        from modules.cpath_maker import starting_widgets
        starting_widgets()
    # A concurrent request outside settings may have arrived during the reload.
    if not in_skin_settings() and _home().getProperty(PENDING):
        flush_pending()
