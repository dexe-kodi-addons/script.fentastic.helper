# -*- coding: utf-8 -*-
import xbmc, xbmcgui

# from modules.logger import logger


def get_stack_label(window, stack_id):
    for suffix in range(666, 673):
        try:
            return window.getControl(int(stack_id + str(suffix)))
        except RuntimeError:
            continue
    return None


def widget_monitor(list_id):
    try:
        _widget_monitor(list_id)
    except RuntimeError:
        # A skin reload or window close can invalidate GUI controls.
        return


def _widget_monitor(list_id):
    if not isinstance(list_id, str) or len(list_id) != 5 or not list_id.isdigit():
        return
    monitor = xbmc.Monitor()
    try:
        delay = max(0, int(xbmc.getInfoLabel("Skin.String(category_widget_delay)"))) / 1000.0
    except (TypeError, ValueError, OverflowError):
        delay = 0.0
    display_delay = (xbmc.getInfoLabel("Skin.HasSetting(category_widget_display_delay)") == "True")
    stack_id = list_id + "1"
    while not monitor.abortRequested():
        window_id = xbmcgui.getCurrentWindowId()
        if window_id not in [10000, 11121]:
            break
        if monitor.waitForAbort(0.25) or xbmcgui.getCurrentWindowId() != window_id:
            return
        window = xbmcgui.Window(window_id)
        if list_id != str(window.getFocusId()):
            break
        last_path = window.getProperty("fentastic.%s.path" % list_id)
        cpath_path = xbmc.getInfoLabel("ListItem.FolderPath")
        if not cpath_path or last_path == cpath_path or xbmc.getCondVisibility("System.HasActiveModalDialog"):
            continue
        # Resolve the controls only when there is an actual category change.
        # Do not repeatedly probe GUI controls while focus is stationary.
        window.getControl(int(stack_id))
        stack_label_control = get_stack_label(window, stack_id)
        if stack_label_control is None:
            return
        switch_widget = True
        countdown = delay
        while not monitor.abortRequested() and countdown > 0 and switch_widget:
            interval = min(0.25, countdown)
            if monitor.waitForAbort(interval) or xbmcgui.getCurrentWindowId() != window_id:
                return
            countdown -= interval
            if list_id != str(window.getFocusId()):
                switch_widget = False
            if last_path == cpath_path:
                switch_widget = False
            if xbmc.getInfoLabel("ListItem.FolderPath") != cpath_path:
                switch_widget = False
            if xbmc.getCondVisibility("System.HasActiveModalDialog"):
                switch_widget = False
            if xbmcgui.getCurrentWindowId() not in [10000, 11121]:
                switch_widget = False
            if display_delay and switch_widget:
                widget_label = xbmc.getInfoLabel("ListItem.Label")
                stack_label_control.setLabel("Loading [COLOR accent_color][B]{}[/B][/COLOR] in [B]%0.2f[/B] seconds".format(widget_label) % max(0, countdown))
        if monitor.abortRequested() or xbmcgui.getCurrentWindowId() != window_id:
            return
        if (switch_widget and list_id == str(window.getFocusId())
                and xbmc.getInfoLabel("ListItem.FolderPath") == cpath_path
                and window.getProperty("fentastic.%s.path" % list_id) == last_path
                and not xbmc.getCondVisibility("System.HasActiveModalDialog")):
            cpath_label = xbmc.getInfoLabel("ListItem.Label")
            stack_label_control.setLabel(cpath_label)
            if window.getProperty("fentastic.%s.label" % list_id) != cpath_label:
                window.setProperty("fentastic.%s.label" % list_id, cpath_label)
            window.setProperty("fentastic.%s.path" % list_id, cpath_path)
            if monitor.waitForAbort(0.2) or xbmcgui.getCurrentWindowId() != window_id:
                return
            update_wait_time = 0
            while (xbmc.getCondVisibility("Container(%s).IsUpdating" % stack_id) and not update_wait_time > 3):
                if monitor.waitForAbort(0.10) or xbmcgui.getCurrentWindowId() != window_id:
                    return
                update_wait_time += 0.10
            if monitor.waitForAbort(0.50) or xbmcgui.getCurrentWindowId() != window_id:
                return
            try:
                window = xbmcgui.Window(window_id)
                if (window.getProperty("fentastic.%s.path" % list_id) == cpath_path
                        and str(window.getFocusId()) != stack_id):
                    window.getControl(int(stack_id)).selectItem(0)
            except:
                pass
        else:
            stack_label_control.setLabel(window.getProperty("fentastic.%s.label" % list_id))
            monitor.waitForAbort(0.25)
