# -*- coding: utf-8 -*-
"""User-configured, profile-local shortcuts for Confluence Mod."""
import base64
import binascii
import re
import xml.etree.ElementTree as ET
from contextlib import closing

import xbmc
import xbmcaddon
import xbmcgui
from modules.management_dialog import select_management, SAVE, CANCEL, MOVE_OPTIONS
from modules.item_visibility import status_label, toggle_label
import xbmcvfs

MAX_SHORTCUTS = 12
PREFIX = "ConfluenceShortcut"
FIELDS = ("Label", "Icon", "DefaultIcon", "Disabled", "Action")
TITLE = "Manage shelf widget"
FALLBACK_ICON = "DefaultFolder.png"
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".tbn")


def _key(slot, field):
    return "%s%d.%s" % (PREFIX, slot, field)


def _get(key):
    return xbmc.getInfoLabel("Skin.String(%s)" % key)


def _set(key, value):
    if _get(key) == value:
        return
    if not value:
        xbmc.executebuiltin("Skin.Reset(%s)" % key, True)
        return
    safe = value.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", "")
    xbmc.executebuiltin('Skin.SetString(%s,"%s")' % (key, safe), True)


def _encode(action):
    # Preserve commas, ampersands, quotes and Unicode in Kodi actions.
    return base64.urlsafe_b64encode(action.encode("utf-8")).decode("ascii")


def _decode(value):
    try:
        return base64.b64decode(value, altchars=b"-_", validate=True).decode("utf-8")
    except (ValueError, UnicodeError, binascii.Error):
        return ""


def _load():
    items = []
    for slot in range(1, MAX_SHORTCUTS + 1):
        item = {field: _get(_key(slot, field)) for field in FIELDS}
        if not _decode(item["Action"]):
            continue
        item["Label"] = item["Label"] or "Shortcut %d" % slot
        item["DefaultIcon"] = item["DefaultIcon"] or FALLBACK_ICON
        item["Icon"] = item["Icon"] or item["DefaultIcon"]
        items.append(item)
    return items


def _save(items):
    if len(items) > MAX_SHORTCUTS:
        raise ValueError("Too many shortcuts")
    for slot in range(1, MAX_SHORTCUTS + 1):
        item = items[slot - 1] if slot <= len(items) else {}
        # Publish the action last, after its label and artwork have been stored.
        for field in FIELDS:
            _set(_key(slot, field), item.get(field, ""))


def snapshot_settings(data):
    """Capture live shelf and menu settings before Kodi flushes settings.xml."""
    root = ET.fromstring(data)
    if root.tag != "settings":
        raise ValueError("Invalid skin settings XML")

    keys = {_key(slot, field).lower(): _key(slot, field)
            for slot in range(1, MAX_SHORTCUTS + 1) for field in FIELDS}
    from modules.confluence_menu_style import SETTINGS, SHOW_ICONS_SETTING
    keys.update({config[0].lower(): config[0] for config in SETTINGS.values()})
    from modules.text_appearance import SETTINGS as TEXT_APPEARANCE_SETTINGS
    keys.update({config[0].lower(): config[0] for config in TEXT_APPEARANCE_SETTINGS.values()})
    keys.update({name.lower(): name for name in ("IconsOnlyLogo", "LastIconsOnlyLogoDir")})
    stored = {}
    for node in root.findall("setting"):
        key = node.get("id", "").lower()
        if key in keys:
            stored.setdefault(key, []).append(node)

    changed = False
    for key, setting in keys.items():
        value = _get(setting)
        nodes = stored.get(key, [])
        if not value:
            # Do not restore a stale value for a shortcut that was just removed.
            for node in nodes:
                root.remove(node)
                changed = True
            continue
        if nodes:
            node = nodes[0]
            for duplicate in nodes[1:]:
                root.remove(duplicate)
                changed = True
            if node.get("id") == key and node.get("type") == "string" and node.text == value:
                continue
            node.set("id", key)
            node.set("type", "string")
        else:
            node = ET.SubElement(root, "setting", {"id": key, "type": "string"})
        node.text = value
        changed = True

    # The order managers use existing skin bools. Capture their live state
    # as well so a preset made immediately after OK includes the change.
    from modules.main_menu_order import MENU_VISIBILITY_SETTINGS
    from modules.topbar_order import VISIBILITY
    bool_keys = set(MENU_VISIBILITY_SETTINGS.values())
    # The current top-bar/floor ordering module uses visibility expressions,
    # not the retired BAR_VISIBILITY_SETTINGS mapping. Snapshot the raw
    # settings (including negated conditions such as HomeNoSearchButton),
    # without treating dynamic playback conditions as persistent settings.
    for condition in VISIBILITY.values():
        match = re.fullmatch(r"!?Skin\.HasSetting\(([^)]+)\)", condition)
        if match:
            bool_keys.add(match.group(1))
    bool_keys.add(SHOW_ICONS_SETTING)
    for setting in sorted(bool_keys):
        nodes = [node for node in root.findall("setting") if node.get("id", "").lower() == setting.lower()]
        value = "true" if xbmc.getCondVisibility("Skin.HasSetting(%s)" % setting) else "false"
        if nodes:
            node = nodes[0]
            for duplicate in nodes[1:]:
                root.remove(duplicate)
                changed = True
            if node.get("id") == setting and node.get("type") == "bool" and node.text == value:
                continue
            node.set("id", setting)
            node.set("type", "bool")
        else:
            node = ET.SubElement(root, "setting", {"id": setting, "type": "bool"})
        node.text = value
        changed = True

    if not changed:
        return data
    if hasattr(ET, "indent"):
        ET.indent(root, space="    ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _clean_label(label):
    return re.sub(r"\[/?(?:B|I|COLOR[^\]]*)\]", "", str(label or ""), flags=re.I).replace("[CR]", " ").strip()


def _addon_id(path):
    # Also recognize Kodi add-on execution URLs and favourite action strings.
    match = re.search(r"(?:plugin|script)://([A-Za-z0-9_.-]+)", path)
    if not match:
        match = re.search(r"addons://(?:execute|sources/[^/]+)/([A-Za-z0-9_.-]+)", path)
    if not match:
        match = re.search(r"(?i)Run(?:Addon|Script)\(\s*[\x22']?([A-Za-z0-9_.-]+)", path)
    return match.group(1) if match else ""


def _source_icon(source):
    thumb = str(source.get("thumbnail") or "")
    if thumb and thumb not in ("DefaultFolder.png", "DefaultAddon.png", "DefaultFavourites.png"):
        return thumb
    addon_id = _addon_id(source.get("file", ""))
    if addon_id:
        try:
            icon = xbmcaddon.Addon(addon_id).getAddonInfo("icon")
            if icon:
                return icon
        except (RuntimeError, ValueError):
            pass
    return thumb or FALLBACK_ICON


def _quote(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _source_action(source):
    from modules.cpath_maker import get_activate_window, is_builtin_action

    path = str(source.get("file") or "").strip()
    if not path or path == "noop":
        return ""
    if source.get("filetype") == "action" or is_builtin_action(path):
        return path
    if path.lower() == "favourites://":
        return "ActivateWindow(Favourites)"
    if path.lower().startswith("sources://pictures"):
        return "ActivateWindow(Pictures,%s,return)" % _quote(path)
    if re.fullmatch(r"(?:script://|addons://execute/)[A-Za-z0-9_.-]+/?", path):
        return "RunAddon(%s)" % _addon_id(path)
    if path.lower().startswith("plugin://"):
        addon_id = _addon_id(path)
        if addon_id.startswith("plugin.audio."):
            return "ActivateWindow(Music,%s,return)" % _quote(path)
        if addon_id.startswith("plugin.image."):
            return "ActivateWindow(Pictures,%s,return)" % _quote(path)
        if addon_id.startswith("plugin.program."):
            return "ActivateWindow(Programs,%s,return)" % _quote(path)
    action = get_activate_window(path)
    # Retain the existing path routing, quoting only the directory argument.
    return action.replace("," + path + ",return)", "," + _quote(path) + ",return)", 1)


def _from_source(source):
    if not source:
        return None
    action = _source_action(source)
    if not action:
        return None
    icon = _source_icon(source)
    return {
        "Label": _clean_label(source.get("label")) or "Shortcut",
        "Icon": icon,
        "DefaultIcon": icon,
        "Action": _encode(action),
    }


def _details(label, description, icon):
    item = xbmcgui.ListItem(label, description, offscreen=True)
    item.setArt({"icon": icon, "thumb": icon})
    return item


def _choose_addon(dialog):
    from modules.confluence_addons import addon_entries

    entries = {}
    for category in ("video", "audio", "executable", "image", "game"):
        for source in addon_entries("addons://sources/%s/" % category):
            addon_id = _addon_id(source.get("file", ""))
            if not addon_id or addon_id in entries:
                continue
            label = _clean_label(source.get("label")) or addon_id
            entries[addon_id] = {
                "label": label,
                "file": "RunAddon(%s)" % addon_id,
                "filetype": "action",
                "thumbnail": _source_icon(source),
            }
    sources = sorted(entries.values(), key=lambda source: source["label"].casefold())
    if not sources:
        dialog.ok(TITLE, "No enabled add-ons found.")
        return None
    options = [_details(source["label"], "Open add-on", source["thumbnail"]) for source in sources]
    selected = dialog.select("Choose add-on", options, useDetails=True)
    return _from_source(sources[selected]) if selected >= 0 else None


def _choose_source(dialog):
    choice = dialog.select("Choose shelf item source", ["Installed add-ons", "Browse paths, favourites and actions"])
    if choice == 0:
        return _choose_addon(dialog)
    if choice == 1:
        from modules.cpath_maker import CPaths
        # Reuse only the existing browser; do not modify custom menu paths.
        with closing(CPaths("topbar.custom_menu")) as picker:
            return _from_source(picker.path_browser(allow_actions=True, allow_dialogs=True))
    return None


def _choose_icon(dialog, folder_state):
    from modules.menu_icons import ICON_ROOT, normalize_icon_path
    folder = normalize_icon_path(folder_state.get("folder") or _get("fentastic.last_icon_folder"))
    if not folder or not xbmcvfs.exists(folder):
        folder = ICON_ROOT
    icon = dialog.browse(2, "Choose shelf item icon", "pictures", "|".join(IMAGE_EXTENSIONS), False, False, folder)
    if isinstance(icon, str) and icon.lower().endswith(IMAGE_EXTENSIONS):
        icon = normalize_icon_path(icon)
        # Derive the containing directory without losing special:// or SMB URLs.
        parent = icon.replace("\\", "/").rsplit("/", 1)[0] + "/"
        folder_state["folder"] = parent
        return icon
    return ""


def _edit(dialog, items, index, folder_state):
    item = items[index]
    actions = list(zip(MOVE_OPTIONS, ("up", "down", "top", "bottom"))) + [
        ("Change icon", "icon"),
        ("Restore default icon", "restore"),
        ("Rename", "rename"),
        ("Rebuild", "source"),
        (toggle_label(item.get("Disabled") == "true"), "toggle"),
        ("Remove", "remove"),
    ]
    choice = dialog.select("Shelf item options", [label for label, _ in actions])
    if choice < 0:
        return index
    action = actions[choice][1]
    if action == "icon":
        icon = _choose_icon(dialog, folder_state)
        if icon:
            item["Icon"] = icon
    elif action == "restore":
        item["Icon"] = item["DefaultIcon"]
    elif action == "source":
        replacement = _choose_source(dialog)
        if replacement:
            replacement["Disabled"] = item.get("Disabled", "")
            items[index] = replacement
    elif action == "rename":
        label = _clean_label(dialog.input("Set shelf item label", defaultt=item["Label"], type=xbmcgui.INPUT_ALPHANUM))
        if label:
            item["Label"] = label
    elif action == "toggle":
        item["Disabled"] = "" if item.get("Disabled") == "true" else "true"
    elif action == "remove":
        if dialog.yesno(TITLE, "Remove %s?" % item["Label"]):
            items.pop(index)
            return max(0, min(index, len(items) - 1))
    else:
        target = {"up": index - 1, "down": index + 1, "top": 0, "bottom": len(items) - 1}[action]
        if 0 <= target < len(items) and target != index:
            items.insert(target, items.pop(index))
            return target
    return index


def manage():
    if not xbmc.getCondVisibility("Skin.HasSetting(ConfluenceLookFeel)"):
        return
    dialog = xbmcgui.Dialog()
    items = _load()
    original = [item.copy() for item in items]
    folder_state = {}
    selected = 0
    while True:
        options = ["Shelf item %d : %s" % (index + 1, status_label(item["Label"], item.get("Disabled") == "true"))
                   for index, item in enumerate(items)]
        if len(items) < MAX_SHORTCUTS:
            options.append("Add shelf item")
        choice = select_management("%s (%d/%d)" % (TITLE, len(items), MAX_SHORTCUTS), options,
                                   preselect=min(selected, len(options) - 1))
        if choice == CANCEL:
            return
        if choice == SAVE:
            break
        if choice == len(items):
            item = _choose_source(dialog)
            if item:
                items.append(item)
                selected = len(items) - 1
        else:
            selected = _edit(dialog, items, choice, folder_state)
    if items != original:
        _save(items)
    if folder_state.get("folder"):
        _set("fentastic.last_icon_folder", folder_state["folder"])


def launch(slot):
    if not xbmc.getCondVisibility("Skin.HasSetting(ConfluenceLookFeel)"):
        return
    try:
        slot = int(slot)
    except (TypeError, ValueError):
        return
    if not 1 <= slot <= MAX_SHORTCUTS:
        return
    if _get(_key(slot, "Disabled")) == "true":
        return
    action = _decode(_get(_key(slot, "Action")))
    if action:
        xbmc.executebuiltin(action)
