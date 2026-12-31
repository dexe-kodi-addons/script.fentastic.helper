# -*- coding: utf-8 -*-
"""Search directory adapters for Fen Light and The Gears, without changing their files or accounts."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode

import requests
import xbmc
import xbmcgui
import xbmcplugin
import xbmcvfs

FENLIGHT = "plugin.video.fenlight"
GEARS = "plugin.video.gears"
PROVIDER_PREFIX = {FENLIGHT: "fenlight", GEARS: "gears"}
SEARCH_MODES = {
    prefix + "_search_" + kind: (addon, kind)
    for addon, prefix in PROVIDER_PREFIX.items()
    for kind in ("collections", "keywords", "trakt_lists")
}
HELPER = "script.fentastic.helper"
TMDB_API = "https://api.themoviedb.org/3"
TRAKT_API = "https://api.trakt.tv"
FOLDER = "DefaultFolder.png"


def _setting(setting_id, addon=FENLIGHT):
    # Read only the application's TMDb API key or public Trakt client ID.
    # Both providers use a prefixed Window property and an unprefixed SQLite ID.
    if addon not in PROVIDER_PREFIX or setting_id not in ("tmdb_api", "trakt.client"):
        return ""
    value = xbmcgui.Window(10000).getProperty(PROVIDER_PREFIX[addon] + "." + setting_id)
    if not value:
        path = xbmcvfs.translatePath("special://profile/addon_data/%s/databases/settings.db" % addon)
        try:
            uri = Path(os.path.abspath(path)).as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
                row = db.execute("SELECT setting_value FROM settings WHERE setting_id = ?", (setting_id,)).fetchone()
                value = row[0] if row else ""
        except (OSError, ValueError, sqlite3.Error):
            return ""
    return value.strip() if isinstance(value, str) and value.strip() not in ("", "empty_setting", "None") else ""


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _number(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _url(addon, **params):
    return "plugin://%s/?%s" % (addon, urlencode(params))


def _image(path, size, fallback=""):
    return "https://image.tmdb.org/t/p/%s%s" % (size, path) if isinstance(path, str) and path.startswith("/") and not path.startswith("//") else fallback


def _get(url, params, headers=None):
    # Avoid credential-bearing redirects and never log request URLs or keys.
    try:
        response = requests.get(url, params=params, headers=headers, timeout=(3, 8), allow_redirects=False)
        if response.status_code == 200:
            return response.json(), response.headers
    except (requests.RequestException, ValueError):
        pass
    return None, {}


def _folder(handle, url, title, art=None, plot=""):
    item = xbmcgui.ListItem(label=title, offscreen=True)
    item.setArt(art or {"icon": FOLDER, "thumb": FOLDER, "poster": FOLDER})
    tag = item.getVideoInfoTag()
    tag.setTitle(title)
    if plot:
        tag.setPlot(plot)
    xbmcplugin.addDirectoryItem(handle, url, item, isFolder=True)


def _tmdb_search(handle, mode, query, page, media_type, addon=FENLIGHT):
    key = _setting("tmdb_api", addon)
    if not key or page > 500:
        return 0
    collection = SEARCH_MODES.get(mode) == (addon, "collections")
    kind = "collection" if collection else "keyword"
    params = {"api_key": key, "query": query, "page": page}
    if collection:
        params["include_adult"] = "false"
    data, _ = _get("%s/search/%s" % (TMDB_API, kind), params)
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        return 0
    for row in data["results"]:
        if not isinstance(row, dict):
            continue
        title, tmdb_id = _text(row.get("name")), _number(row.get("id"))
        if not title or tmdb_id <= 0:
            continue
        if collection:
            url = _url(addon, mode="build_movie_list", action="tmdb_movies_sets", key_id=tmdb_id, name=title)
            poster = _image(row.get("poster_path"), "w780", FOLDER)
            art = {"icon": poster, "thumb": poster, "poster": poster}
            fanart = _image(row.get("backdrop_path"), "w1280")
            if fanart:
                art["fanart"] = fanart
            _folder(handle, url, title, art)
        else:
            tv = media_type == "tvshow"
            url = _url(addon, mode="build_tvshow_list" if tv else "build_movie_list",
                       action="tmdb_tv_keyword_results" if tv else "tmdb_movie_keyword_results",
                       key_id=tmdb_id, category_name=title)
            _folder(handle, url, title)
    return min(500, _number(data.get("total_pages")))


def _trakt_search(handle, query, page, addon=FENLIGHT):
    key = _setting("trakt.client", addon)
    if not key:
        return 0
    data, headers = _get(TRAKT_API + "/search/list",
                         {"query": query, "fields": "name,description", "limit": 50, "page": page},
                         {"trakt-api-version": "2", "trakt-api-key": key, "Content-Type": "application/json"})
    if not isinstance(data, list):
        return 0
    for result in data:
        if not isinstance(result, dict) or result.get("type") != "list":
            continue
        row = result.get("list")
        if not isinstance(row, dict) or row.get("privacy") == "private" or _number(row.get("item_count")) <= 0:
            continue
        owner = row.get("user") if isinstance(row.get("user"), dict) else {}
        owner_ids = owner.get("ids") if isinstance(owner.get("ids"), dict) else {}
        user = _text(owner_ids.get("slug")) or _text(owner.get("username")) or _text(row.get("username"))
        ids = row.get("ids") if isinstance(row.get("ids"), dict) else {}
        slug = _text(ids.get("slug")) or (str(_number(ids.get("trakt"))) if _number(ids.get("trakt")) > 0 else "")
        title = _text(row.get("name"))
        if not (title and user and slug):
            continue
        route = dict(mode="trakt.list.build_trakt_list", user=user, slug=slug, list_type="user_lists", list_name=title)
        if addon == GEARS:
            route.update(iconImage="trakt", name=title)
        url = _url(addon, **route)
        label = "%s | %s (x%s)" % (title, user, _number(row.get("item_count")))
        _folder(handle, url, label, plot=_text(row.get("description")))
    return _number(headers.get("X-Pagination-Page-Count"))


def list_search(handle, params):
    mode = params.get("mode")
    query = _text(params.get("query"))
    page = max(1, _number(params.get("page"), 1))
    media_type = params.get("media_type")
    try:
        addon, kind = SEARCH_MODES.get(mode, (None, None))
        xbmcplugin.setContent(handle, "movies" if kind == "collections" else "files")
        if not addon or not query or not xbmc.getCondVisibility("System.AddonIsEnabled(%s)" % addon):
            return
        if kind == "trakt_lists":
            pages = _trakt_search(handle, query, page, addon)
        elif kind == "collections" or (kind == "keywords" and media_type in ("movie", "tvshow")):
            pages = _tmdb_search(handle, mode, query, page, media_type, addon)
        else:
            return
        if page < pages:
            next_params = {"mode": mode, "query": query, "page": page + 1}
            if kind == "keywords":
                next_params["media_type"] = media_type
            _folder(handle, _url(HELPER, **next_params), "Next Page (%s) >>" % (page + 1))
    finally:
        xbmcplugin.endOfDirectory(handle, cacheToDisc=False)
