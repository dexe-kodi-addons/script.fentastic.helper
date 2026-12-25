# -*- coding: utf-8 -*-
"""Filtered native add-on directories for Confluence only."""
import json
import re
from urllib.parse import urlencode

import xbmc

SOURCES = {"addons://sources/" + name + "/" for name in
           ("video", "audio", "game", "executable", "image")}
SOURCES.add("androidapp://sources/apps/")
BASE = "plugin://script.fentastic.helper/"


def widget_url(path):
    return BASE + "?" + urlencode({"mode": "confluence_addons", "source": path})


def addon_entries(path):
    if path not in SOURCES:
        return []
    try:
        response = json.loads(xbmc.executeJSONRPC(json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "Files.GetDirectory",
            "params": {"directory": path, "media": "files", "properties": ["thumbnail"]}
        })))
        entries = response.get("result", {}).get("files", [])
    except (ValueError, RuntimeError, TypeError):
        return []
    result = []
    for entry in entries:
        url = entry.get("file", "")
        if path.startswith("androidapp://"):
            if url.startswith("androidapp://") and url.rstrip("/") != path.rstrip("/"):
                result.append(entry)
            continue
        # Accept only actual add-on roots, not browser folders or actions.
        match = re.fullmatch(r"(?:plugin|script)://([A-Za-z0-9_.-]+)/?", url)
        if not match:
            match = re.fullmatch(re.escape(path) + r"([A-Za-z0-9_.-]+)/?", url)
        if not match:
            match = re.fullmatch(r"addons://execute/([A-Za-z0-9_.-]+)/?", url)
        if not match:
            continue
        addon_id = match.group(1)
        if "." not in addon_id:
            continue
        if not xbmc.getCondVisibility("System.HasAddon(%s) + System.AddonIsEnabled(%s)" % (addon_id, addon_id)):
            continue
        result.append(entry)
    return result


def list_addons(handle, path):
    import xbmcgui
    import xbmcplugin
    for entry in addon_entries(path):
        item = xbmcgui.ListItem(label=entry.get("label", ""))
        thumb = entry.get("thumbnail", "")
        item.setArt({"thumb": thumb, "icon": thumb, "poster": thumb})
        xbmcplugin.addDirectoryItem(handle, entry["file"], item,
                                    isFolder=entry.get("filetype") == "directory")
    xbmcplugin.endOfDirectory(handle, cacheToDisc=False)


def has_addons(path):
    """Use Kodi's enabled add-on inventory; keep native widget URLs intact."""
    if path not in SOURCES:
        return False
    if path.startswith("androidapp://"):
        return bool(addon_entries(path))
    content = path.rstrip("/").rsplit("/", 1)[-1]
    try:
        response = json.loads(xbmc.executeJSONRPC(json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "Addons.GetAddons",
            "params": {"content": content, "enabled": True}
        })))
        if "result" in response:
            return bool(response["result"].get("addons", []))
        xbmc.log("FENtastic: Add-on inventory unavailable for " + content + ": " + str(response.get("error")), xbmc.LOGWARNING)
    except (ValueError, RuntimeError, TypeError):
        pass
    # Fallback to the native directory without interpreting its launch URLs.
    try:
        response = json.loads(xbmc.executeJSONRPC(json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "Files.GetDirectory",
            "params": {"directory": path, "media": "files"}
        })))
        return any(entry.get("file") and entry["file"].rstrip("/") != path.rstrip("/")
                   for entry in response.get("result", {}).get("files", []))
    except (ValueError, RuntimeError, TypeError):
        return False
