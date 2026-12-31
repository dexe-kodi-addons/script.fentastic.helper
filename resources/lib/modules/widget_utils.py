# -*- coding: utf-8 -*-
import xbmc, xbmcgui
import json
from urllib.parse import unquote
from urllib.parse import parse_qs, urlsplit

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


def _native_search_preview(provider, list_id, path):
    if provider == "0":
        if list_id not in ("27015", "27016", "27017", "27021"):
            return True
        try:
            parsed = urlsplit(path)
            if parsed.scheme != "plugin" or parsed.netloc != "plugin.video.themoviedb.helper":
                return False
            args = parse_qs(parsed.query)
            if list_id == "27017":
                return (args.get("info") == ["trakt_userlist"] and bool(args.get("list_slug"))
                        and bool(args.get("user_slug")))
            expected_type = "tv" if list_id == "27016" else "movie"
            id_key = "with_companies" if list_id == "27021" else "with_keywords"
            return (args.get("info") == ["discover"] and args.get("tmdb_type") == [expected_type]
                    and bool(args.get(id_key)))
        except (TypeError, ValueError):
            return False
    if provider in ("6", "7"):
        try:
            parsed = urlsplit(path)
            args = parse_qs(parsed.query)
            if list_id in ("27015", "27016"):
                return (parsed.scheme == "plugin" and parsed.netloc == "script.fentastic.helper"
                        and args.get("mode") == ["seren_search_keyword_items" if provider == "6" else "prism_search_keyword_items"]
                        and args.get("media_type") == ["movie" if list_id == "27015" else "tvshow"]
                        and int(args.get("keyword_id", ["0"])[0]) > 0)
            if provider == "6" and list_id in ("27018", "27019"):
                if (parsed.scheme != "plugin" or parsed.netloc != "plugin.video.seren"
                        or args.get("action") != ["traktList"]
                        or args.get("media_type") != ["movies" if list_id == "27018" else "shows"]):
                    return False
                item = json.loads(unquote(args.get("action_args", [""])[0]))
                return isinstance(item, dict) and bool(item.get("username")) and int(item.get("trakt_id", 0)) > 0
            return True
        except (TypeError, ValueError, AttributeError):
            return False
    if provider == "2":
        expected_action = {"27015": "movies", "27016": "tvshows", "27018": "movies", "27019": "tvshows"}.get(list_id)
        if not expected_action:
            return True
        try:
            parsed = urlsplit(path)
            return (parsed.scheme == "plugin" and parsed.netloc == "plugin.video.umbrella"
                    and parse_qs(parsed.query).get("action") == [expected_action])
        except (TypeError, ValueError):
            return False
    expected_mode = {
        "27015": "build_movie_list",
        "27016": "build_tvshow_list",
        "27017": "build_trakt_list" if provider == "3" else "trakt.list.build_trakt_list",
    }.get(list_id)
    if not expected_mode:
        return True
    try:
        parsed = urlsplit(path)
    except (TypeError, ValueError):
        return False
    return (
        parsed.scheme == "plugin"
        and parsed.netloc == {"1": "plugin.video.fenlight", "3": "plugin.video.pov", "4": "plugin.video.gears", "5": "plugin.video.redlight"}.get(provider)
        and parse_qs(parsed.query).get("mode") == [expected_mode]
    )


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
        if xbmc.getCondVisibility("System.HasActiveModalDialog"):
            continue
        search_context = None
        if window_id == 11121:
            search_context = (
                xbmc.getInfoLabel("Skin.String(current_search_provider)"),
                xbmc.getInfoLabel("Skin.String(SearchInputEncoded)")
            )
            if ((search_context[0] in ("1", "3", "4", "5") and list_id in ("27015", "27016", "27017"))
                    or (search_context[0] in ("2", "6") and list_id in ("27015", "27016", "27018", "27019"))
                    or (search_context[0] == "7" and list_id in ("27015", "27016"))
                    or (search_context[0] == "0" and list_id in ("27015", "27016", "27017", "27021"))):
                if not _native_search_preview(search_context[0], list_id, cpath_path):
                    # 'Next Page' opens the next page of list/keyword names, not media.
                    if last_path:
                        window.clearProperty("fentastic.%s.path" % list_id)
                        window.clearProperty("fentastic.%s.label" % list_id)
                    continue
        if not cpath_path or last_path == cpath_path:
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
        if search_context is not None and search_context != (
            xbmc.getInfoLabel("Skin.String(current_search_provider)"),
            xbmc.getInfoLabel("Skin.String(SearchInputEncoded)")
        ):
            continue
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
