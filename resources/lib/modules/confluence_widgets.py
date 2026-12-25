# -*- coding: utf-8 -*-
"""Confluence fixed home area: one active content row and optional upper selector.
All directories are loaded by Kodi's native containers, never by this service.
"""
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from contextlib import closing
from time import monotonic

import xbmc
import xbmcgui
import xbmcvfs

SECTIONS = {"movies": "movie", "tvshows": "tvshow",
            **{"custom%d" % i: "custom%d" % i for i in range(1, 7)}}
SECTION_INFO = "Container(9000).ListItem.Property(id)"
PREFIX = "fentastic.confluence."
SELECTION_PREFIX = "ConfluenceWidgetSelection."
DB_LOCATION = "special://profile/addon_data/script.fentastic.helper/cpath_cache.db"
FAVOURITES = "plugin://script.fentastic.helper/?mode=favourites_widget"
MODE = "Skin.HasSetting(ConfluenceLookFeel)"
DISABLED = "Skin.HasSetting(ConfluenceNoWidgets)"
ADDON_ID = re.compile(r"^[A-Za-z0-9_.-]+$")
STANDARD_TYPES = {
    "WidgetListPoster": False,
    "WidgetListBigPoster": True,
    "WidgetListLandscape": False,
    "WidgetListBigLandscape": True,
    "WidgetListEpisodes": False,
    "WidgetListBigEpisodes": True,
}
CATEGORY_TYPE = "WidgetListCategory"
KNOWN_TYPES = set(STANDARD_TYPES) | {CATEGORY_TYPE}
MAX_TABS = 10
MAX_WIDGETS = 10
SELECTOR_ID = 8111
SELECTOR_LABELS = tuple("selector.%d.label" % n for n in range(1, MAX_WIDGETS + 1))
SELECTOR_PROPERTIES = ("selector.section", "selector.index", "selector.pos", "selector.count", "selector.token", "selector.ready") + SELECTOR_LABELS
TAB_ID = 8114
CATEGORY_ID = 8115
TAB_LABELS = tuple("tab.%d.label" % n for n in range(1, MAX_TABS + 1))
PROPERTIES = ("section", "path", "category_path", "title", "child_title",
              "count", "pending", "token", "limit", "category_limit", "kind",
              "big", "tab_selected", "tab_pos", "tab_request", "child_pending", "countdown",
              "expects_child", "category_poster", "target") + TAB_LABELS


def enabled():
    return (xbmc.getSkinDir() == "skin.fentastic"
            and xbmc.getCondVisibility(MODE)
            and not xbmc.getCondVisibility(DISABLED))


def _window():
    return xbmcgui.Window(10000)


def set_property(window, name, value=""):
    key = PREFIX + name
    value = str(value or "")
    if window.getProperty(key) != value:
        if value:
            window.setProperty(key, value)
        else:
            window.clearProperty(key)


def clear(window):
    # Clear the path first, before clearing metadata for the old selection.
    set_property(window, "path")
    set_property(window, "category_path")
    for name in PROPERTIES:
        set_property(window, name)


def normalized_path(value):
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if value == "favourites://":
        return FAVOURITES
    # Sources come from the widget DB, never from executable builtin strings.
    if value.startswith(("plugin://", "library://", "videodb://", "musicdb://",
                         "special://", "sources://", "pvr://", "addons://",
                         "androidapp://", "smb://", "nfs://", "upnp://",
                         "file://", "/", "\\\\")) or re.match(r"^[A-Za-z]:[\\/]", value):
        return value
    return ""


def source_available(path):
    if not path.startswith("plugin://"):
        return True
    addon_id = path.split("/", 3)[2]
    return bool(ADDON_ID.fullmatch(addon_id)
                and xbmc.getCondVisibility("System.HasAddon(%s) + System.AddonIsEnabled(%s)" % (addon_id, addon_id)))


from modules.item_visibility import enabled_sql

def make_choice(section, slot, title, raw_path, kind):
    """Keep original settings intact; adapt only the Confluence presentation."""
    if not isinstance(kind, str):
        return None
    tabs = []
    if kind.startswith("WidgetListTabbed") and kind.replace("WidgetListTabbed", "WidgetList", 1) in KNOWN_TYPES:
        try:
            raw_tabs = json.loads(raw_path)
        except (ValueError, TypeError):
            return None
        if not isinstance(raw_tabs, list):
            return None
        all_tabs = []
        for i, tab in enumerate(raw_tabs[:MAX_TABS]):
            if not isinstance(tab, dict):
                continue
            path = normalized_path(tab.get("path"))
            if path:
                entry = (str(tab.get("label") or "Tab %d" % (i + 1)), path)
                all_tabs.append(entry)
                if not tab.get("disabled", False):
                    tabs.append(entry)
        if not tabs:
            return None
        mode, path, big = "tabbed", "", False
        # Stable across tab reordering, and independent of the configured display type.
        identity = ["tabbed", sorted(all_tabs)]
    else:
        path = normalized_path(raw_path)
        if not path:
            return None
        if kind in STANDARD_TYPES:
            mode, big = "standard", STANDARD_TYPES[kind]
        elif kind == CATEGORY_TYPE:
            mode, big = "category", False
        elif kind.endswith("Stacked") and kind[:-len("Stacked")] in KNOWN_TYPES:
            mode, big = "stacked", False
        else:
            return None
        # Keep existing standard source tokens from the earlier implementation.
        identity = path if mode == "standard" else [mode, path]
    token = hashlib.sha256(json.dumps([section, title, identity], ensure_ascii=False).encode("utf-8")).hexdigest()[:24]
    return {"token": token, "title": title, "slot": slot, "path": path,
            "kind": mode, "big": big, "tabs": tabs}


def catalog_from_rows(rows):
    """One choice per configured widget, in saved slot order."""
    result = {section: [] for section in (*SECTIONS, "favorites", "addons")}
    prefixes = {db_name: section for section, db_name in SECTIONS.items()}
    ordered = []
    for setting, path, header, kind in rows:
        parts = str(setting or "").split(".")
        if (len(parts) != 3 or parts[0] not in prefixes or parts[1] != "widget"
                or not parts[2].isdigit() or not 1 <= int(parts[2]) <= 10):
            continue
        ordered.append((prefixes[parts[0]], int(parts[2]), path, header, kind))
    seen = set()
    for section, slot, path, header, kind in sorted(ordered, key=lambda row: (row[0], row[1])):
        choice = make_choice(section, slot, str(header or "Widget %d" % slot), path, kind)
        if choice and choice["token"] not in seen:
            seen.add(choice["token"])
            result[section].append(choice)
    result["favorites"].append(make_choice("favorites", 1, "Favourites", FAVOURITES, "WidgetListPoster"))
    return result


def read_catalog():
    """Use the *active* Kodi profile; never create, write or hold the DB open."""
    path = Path(xbmcvfs.translatePath(DB_LOCATION))
    if not path.is_file():
        return catalog_from_rows([])
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)) as conn:
            rows = conn.execute(
                "SELECT cpath_setting, cpath_path, cpath_header, cpath_type "
                "FROM custom_paths WHERE cpath_setting LIKE ?" + enabled_sql(conn), ("%.widget.%",)
            ).fetchall()
        return catalog_from_rows(rows)
    except (OSError, sqlite3.Error, ValueError):
        xbmc.log("FENtastic: Confluence widget configuration unavailable", xbmc.LOGWARNING)
        return None


def choices_for(catalog, section):
    if section == "addons":
        sources = (
            ("Video Add-ons", "addons://sources/video/", "videos", "HomeAddonsNoVideoAddons", ""),
            ("Music Add-ons", "addons://sources/audio/", "music", "HomeAddonsNoMusicAddons", ""),
            ("Game Add-ons", "addons://sources/game/", "games", "HomeAddonsNoGameAddons", "System.GetBool(gamesgeneral.enable)"),
            ("Program Add-ons", "addons://sources/executable/", "programs", "HomeAddonsNoProgramAddons", ""),
            ("Android Apps", "androidapp://sources/apps/", "programs", "HomeAddonsNoAndroidApps", "System.Platform.Android"),
            ("Picture Add-ons", "addons://sources/image/", "pictures", "HomeAddonsNoPictureAddons", ""),
        )
        available = []
        for slot, (title, path, target, hidden, condition) in enumerate(sources, 1):
            if xbmc.getCondVisibility("Skin.HasSetting(%s)" % hidden) or (condition and not xbmc.getCondVisibility(condition)):
                continue
            from modules.confluence_addons import has_addons
            if not has_addons(path):
                continue
            choice = make_choice(section, slot, title, path, CATEGORY_TYPE)
            choice["path"] = path
            choice["target"] = target
            available.append(choice)
        return available
    available = []
    for original in (catalog or {}).get(section, ()):
        choice = dict(original)
        if choice["kind"] == "tabbed":
            choice["tabs"] = [(title, path) for title, path in choice["tabs"] if source_available(path)]
            if not choice["tabs"]:
                continue
        elif not source_available(choice["path"]):
            continue
        available.append(choice)
    return available


def selected_index(choices, token):
    return next((i for i, choice in enumerate(choices) if choice["token"] == token), 0)


def current_section():
    return xbmc.getInfoLabel(SECTION_INFO)


def saved_token(section):
    return xbmc.getInfoLabel("Skin.String(%s%s)" % (SELECTION_PREFIX, section))


def delay_seconds(value):
    try:
        return max(0, min(10000, int(value))) / 1000.0 if str(value).strip() else 0.3
    except (TypeError, ValueError):
        return 0.3


def item_limit(value):
    try:
        number = int(value)
        return str(number) if 0 < number <= 2147483647 else "20"
    except (TypeError, ValueError):
        return "20"


def clear_selector(window):
    set_property(window, "selector.section")
    for name in SELECTOR_PROPERTIES:
        set_property(window, name)


def control_focused(window, control_id):
    try:
        if window.getFocusId() == control_id:
            return True
    except (RuntimeError, AttributeError, SystemError):
        pass
    return xbmc.getCondVisibility("Control.HasFocus(%d)" % control_id)


def native_list_index(window, control_id, count, property_name):
    """Absolute native list position, including when focus is elsewhere."""
    for field in ("CurrentItem", "ListItem.Property(%s)" % property_name):
        try:
            index = int(xbmc.getInfoLabel("Container(%d).%s" % (control_id, field))) - 1
        except (TypeError, ValueError):
            continue
        if 0 <= index < count:
            return index
    try:
        index = window.getControl(control_id).getSelectedPosition()
        if 0 <= index < count:
            return index
    except (RuntimeError, TypeError, AttributeError, SystemError):
        pass
    if control_focused(window, control_id):
        try:
            index = int(xbmc.getInfoLabel("ListItem.Property(%s)" % property_name)) - 1
            if 0 <= index < count:
                return index
        except (TypeError, ValueError):
            pass
    return -1


def selector_title(choice):
    return choice["title"]


def selected_folder(window, control_id, focused):
    # The global ListItem labels are reliable for the actually focused list
    # (the standard stacked-widget monitor uses the same labels).
    prefix = "Container(%d).ListItem." % control_id
    for field in (("ListItem.", prefix) if focused else (prefix,)):
        path = normalized_path(xbmc.getInfoLabel(field + "FolderPath")
                               or xbmc.getInfoLabel(field + "FileNameAndPath"))
        if path and xbmc.getCondVisibility(field + "IsFolder"):
            return path, xbmc.getInfoLabel(field + "Label"), 0
    # Some native skin lists expose neither scoped labels nor conditions until
    # selected. Read the native selected item if the control supports it.
    try:
        item = window.getControl(control_id).getSelectedItem()
        if item is not None and item.isFolder():
            path = normalized_path(item.getPath())
            if path:
                return path, item.getLabel(), 0
    except (RuntimeError, AttributeError, TypeError, SystemError):
        pass
    return None


class WidgetSelector:
    """Native one-item horizontal list; the service observes its selection.

    The source list survives RowSelection.reset(), so changing a widget never
    hides the focused heading. No scripts, dialogs or provider calls on arrows.
    """
    def __init__(self, window):
        self.window = window
        self.signature = None
        self.index = 0
        self.ready = False

    def reset(self):
        clear_selector(self.window)
        self.signature = None
        self.index = 0
        self.ready = False

    def publish_index(self, choices):
        set_property(self.window, "selector.index", str(self.index + 1))
        set_property(self.window, "selector.pos", str(self.index))
        set_property(self.window, "selector.token", choices[self.index]["token"])

    def native_index(self, count):
        return native_list_index(self.window, SELECTOR_ID, count, "widget_index")

    def update(self, section, choices):
        if not choices or section not in (*SECTIONS, "favorites", "addons"):
            if self.signature is not None or self.window.getProperty(PREFIX + "selector.section"):
                self.reset()
            return ""
        if section == "favorites" or len(choices) == 1:
            if self.signature is not None or self.window.getProperty(PREFIX + "selector.section"):
                self.reset()
            return choices[0]["token"]
        choices = choices[:MAX_WIDGETS]
        signature = (section, tuple((choice["token"], selector_title(choice)) for choice in choices))
        if signature != self.signature:
            # Keep the selector visible when rebuilding the same section.
            if self.signature is None or self.signature[0] != section:
                set_property(self.window, "selector.section")
            self.signature = signature
            self.index = selected_index(choices, saved_token(section))
            self.ready = False
            set_property(self.window, "selector.ready")
            for i, key in enumerate(SELECTOR_LABELS):
                set_property(self.window, key, selector_title(choices[i]) if i < len(choices) else "")
            set_property(self.window, "selector.count", str(len(choices)))
            self.publish_index(choices)
            set_property(self.window, "selector.section", section)

        # Wait until Kodi has rebuilt its static-item visibility before restoring
        # the remembered position. Never let stale indices select another section.
        populated = xbmc.getCondVisibility(
            "Control.IsVisible(%d) + Integer.IsEqual(Container(%d).NumItems,%d)"
            % (SELECTOR_ID, SELECTOR_ID, len(choices)))
        if not populated:
            self.ready = False
            set_property(self.window, "selector.ready")
            return choices[self.index]["token"]
        if xbmc.getCondVisibility("System.HasActiveModalDialog"):
            return choices[self.index]["token"]
        index = self.native_index(len(choices))
        if not self.ready:
            focused = control_focused(self.window, SELECTOR_ID)
            if not focused and index != self.index:
                try:
                    self.window.getControl(SELECTOR_ID).selectItem(self.index)
                except (RuntimeError, AttributeError, SystemError):
                    pass
                # Wait for the native selection to reflect the restored index.
                return choices[self.index]["token"]
            self.ready = True
            set_property(self.window, "selector.ready", "true")
        # Read the selected index even if focus has just left the list.
        # A quick left/right followed by Down must not lose the user's request.
        if 0 <= index < len(choices) and index != self.index:
            self.index = index
            self.publish_index(choices)
            token = choices[index]["token"]
            # Only trusted section names and generated hashes enter a builtin.
            xbmc.executebuiltin("Skin.SetString(%s%s,%s)" % (SELECTION_PREFIX, section, token), True)
        return choices[self.index]["token"]


def advanced_delay(value):
    try:
        return max(0, int(value)) / 1000.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


class RowSelection:
    """Debounce group changes and child requests independently."""
    def __init__(self, window):
        self.window = window
        self.request = None
        self.choice = None
        self.deadline = 0.0
        self.started = False
        self.category_ready_at = 0.0
        self.tab_reset = False
        self.child = None
        self.pending_child = None
        self.child_deadline = 0.0

    def reset(self):
        clear(self.window)
        self.request = self.choice = None
        self.deadline = self.category_ready_at = self.child_deadline = 0.0
        self.started = self.tab_reset = False
        self.child = self.pending_child = None

    def publish_child(self, candidate):
        # Candidate = (path, title, tab index or 0). Labels never enter builtins.
        self.child = candidate
        set_property(self.window, "child_title", candidate[1])
        set_property(self.window, "path", candidate[0])

    def cancel_child(self):
        self.pending_child = None
        set_property(self.window, "countdown")
        set_property(self.window, "child_pending")

    def request_child(self, candidate, delay, now, show_countdown):
        if candidate == self.child:
            self.cancel_child()
            return False
        # First populated tab/category is immediate; only actual changes wait.
        if self.child is None or delay <= 0:
            self.publish_child(candidate)
            self.cancel_child()
            return False
        key = (candidate, delay)
        if self.pending_child != key:
            self.pending_child = key
            self.child_deadline = now + delay
        if now >= self.child_deadline:
            self.publish_child(candidate)
            self.cancel_child()
            return False
        set_property(self.window, "child_pending", "true")
        text = "Loading %s in %.1f s" % (candidate[1], max(0.0, self.child_deadline - now))
        set_property(self.window, "countdown", text if show_countdown else "")
        return True

    def update(self, section, choices, token, delay, now, limit,
               category_limit="20", stacked_limit="20"):
        if not choices:
            if self.request is not None or self.window.getProperty(PREFIX + "section"):
                self.reset()
            return False
        choice = choices[selected_index(choices, token)]
        category_poster = choice["kind"] == "category"
        kind = "standard" if category_poster else choice["kind"]
        key = (section, choice["token"], choice["path"], kind, tuple(choice["tabs"]))
        if key != self.request:
            self.reset()
            self.request = key
            self.deadline = now + delay
            self.choice = choice
            # Publish group metadata before making the section visible.
            set_property(self.window, "title", choice["title"])
            set_property(self.window, "kind", kind)
            set_property(self.window, "token", choice["token"])
            set_property(self.window, "count", len(choices))
            set_property(self.window, "expects_child", "true")
            set_property(self.window, "category_poster", "true" if category_poster else "")
            set_property(self.window, "target", choice.get("target", "videos"))
            set_property(self.window, "pending", "true")
            set_property(self.window, "section", section)
        self.choice = choice
        set_property(self.window, "big", "true" if choice["big"] else "false")
        set_property(self.window, "limit", stacked_limit if kind == "stacked" else category_limit if category_poster else limit)
        set_property(self.window, "category_limit", category_limit)
        if now < self.deadline:
            return True
        if not self.started:
            if kind == "standard":
                self.publish_child((choice["path"], "", 0))
            elif kind == "stacked":
                set_property(self.window, "category_path", choice["path"])
                self.category_ready_at = now + 0.35
            elif kind == "tabbed":
                for i, (title, _) in enumerate(choice["tabs"], 1):
                    set_property(self.window, TAB_LABELS[i - 1], title)
                title, path = choice["tabs"][0]
                set_property(self.window, "tab_selected", "1")
                set_property(self.window, "tab_pos", "0")
                self.publish_child((path, title, 1))
                self.tab_reset = True
            set_property(self.window, "pending")
            self.started = True
        return False

    def update_advanced(self, now):
        """Read only the active native selector; never query add-on directories."""
        if not self.started or not self.choice:
            return False
        kind = self.choice["kind"]
        if kind not in ("tabbed", "stacked"):
            return False
        if xbmc.getCondVisibility("System.HasActiveModalDialog"):
            return bool(self.pending_child)
        if kind == "tabbed":
            tabs = self.choice["tabs"]
            focused = control_focused(self.window, TAB_ID)
            explicit = self.window.getProperty(PREFIX + "tab_request")
            if explicit:
                set_property(self.window, "tab_request")
            try:
                clicked = int(explicit) - 1
            except (TypeError, ValueError):
                clicked = -1
            populated = xbmc.getCondVisibility(
                "Control.IsVisible(%d) + Integer.IsEqual(Container(%d).NumItems,%d)"
                % (TAB_ID, TAB_ID, len(tabs)))
            index = native_list_index(self.window, TAB_ID, len(tabs), "tab_index") if populated else -1
            if self.tab_reset and populated:
                # Keep the first tab loaded while the new native list resets.
                # A user who has already entered it takes precedence.
                if not focused and clicked < 0 and index != 0:
                    try:
                        self.window.getControl(TAB_ID).selectItem(0)
                    except (RuntimeError, AttributeError, SystemError):
                        pass
                    return False
                self.tab_reset = False
            if 0 <= clicked < len(tabs):
                index = clicked
                self.tab_reset = False
            if 0 <= index < len(tabs):
                title, path = tabs[index]
                set_property(self.window, "tab_selected", index + 1)
                set_property(self.window, "tab_pos", str(index))
                candidate = (path, title, index + 1)
            elif self.pending_child:
                candidate = self.pending_child[0]
            else:
                return False
            return self.request_child(candidate, advanced_delay(xbmc.getInfoLabel("Skin.String(TabWidgetLoadDelay)")),
                                      now, xbmc.getCondVisibility("Skin.HasSetting(TabWidgetShowCountdown)"))

        # Native parent directory loads first. Wait for it to finish; then
        # derive just one child source from the currently selected folder.
        if now < self.category_ready_at or xbmc.getCondVisibility("Container(%d).IsUpdating" % CATEGORY_ID):
            return False
        if not xbmc.getCondVisibility("Integer.IsGreater(Container(%d).NumItems,0)" % CATEGORY_ID):
            self.cancel_child()
            return False
        focused = control_focused(self.window, CATEGORY_ID)
        if self.child is None or focused:
            candidate = selected_folder(self.window, CATEGORY_ID, focused)
            if candidate is None or not source_available(candidate[0]):
                self.cancel_child()
                if focused and self.child is not None:
                    # Non-folder entries retain native click behavior, but
                    # must not leave the preceding category's posters visible.
                    self.child = None
                    set_property(self.window, "path")
                    set_property(self.window, "child_title")
                return False
        elif self.pending_child:
            candidate = self.pending_child[0]
        else:
            return False
        return self.request_child(candidate, advanced_delay(xbmc.getInfoLabel("Skin.String(category_widget_delay)")),
                                  now, xbmc.getCondVisibility("Skin.HasSetting(category_widget_display_delay)"))


def monitor_confluence_widgets(monitor):
    # No DB accesses outside Confluence or while browsing non-Home windows.
    # Read the profile catalog on Home activation, skin reload and retry after
    # transient DB changes; do not requery it on every idle tick.
    window = _window()
    set_property(window, "addons_filtered")
    state = RowSelection(window)
    selector = WidgetSelector(window)
    active = False
    catalog = None
    catalog_section = None
    available = []
    refresh_at = 0.0
    try:
        while not monitor.abortRequested():
            try:
                if not enabled():
                    if active or state.request is not None or window.getProperty(PREFIX + "section"):
                        state.reset()
                    if selector.signature is not None or window.getProperty(PREFIX + "selector.section"):
                        selector.reset()
                    active = False
                    catalog = None
                    catalog_section = None
                    if monitor.waitForAbort(1):
                        break
                    continue
                if xbmcgui.getCurrentWindowId() != 10000:
                    active = False
                    if monitor.waitForAbort(0.75):
                        break
                    continue
                now = monotonic()
                refresh = window.getProperty(PREFIX + "refresh")
                if not active or refresh or (catalog is None and now >= refresh_at):
                    # A recreated Home may have reset its native list position.
                    if not active:
                        selector.signature = None
                        selector.ready = False
                        set_property(window, "selector.ready")
                    if refresh:
                        window.clearProperty(PREFIX + "refresh")
                    catalog = read_catalog()
                    refresh_at = now + 2
                    catalog_section = None
                active = True
                section = current_section()
                if section != catalog_section:
                    set_property(window, "addons_filtered")
                    available = choices_for(catalog, section)
                    catalog_section = section
                token = selector.update(section, available)
                pending = state.update(section, available, token,
                                       delay_seconds(xbmc.getInfoLabel("Skin.String(ConfluenceWidgetLoadDelay)")),
                                       now, item_limit(xbmc.getInfoLabel("Skin.String(WidgetItemLimit)")),
                                       item_limit(xbmc.getInfoLabel("Skin.String(CategoryWidgetItemLimit)")),
                                       item_limit(xbmc.getInfoLabel("Skin.String(StackedWidgetItemLimit)")))
                if section == "addons":
                    set_property(window, "addons_filtered", "v3")
                if not pending:
                    pending = state.update_advanced(now)
                # Faster only while an actual source/child request is pending.
                if monitor.waitForAbort(0.12 if pending else 0.3):
                    break
            except (RuntimeError, ValueError, OSError, sqlite3.Error):
                xbmc.log("FENtastic: Confluence widget selector will retry", xbmc.LOGWARNING)
                state.reset()
                selector.reset()
                active = False
                catalog = None
                catalog_section = None
                if monitor.waitForAbort(1):
                    break
    finally:
        clear(window)
        clear_selector(window)
