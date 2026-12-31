# -*- coding: utf-8 -*-
"""Extra TMDb-based search directories for Seren 3.9.361.

Native Seren search/playback is deliberately kept in Seren. Only a personal
TMDb API key is used for the extra directories; no built-in keys or tokens.
"""
from concurrent.futures import ThreadPoolExecutor
import json

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from modules.fenlight_search import FOLDER, HELPER, TMDB_API, _folder, _get, _image, _number, _text, _url

SEREN = "plugin.video.seren"
ANIME_KEYWORD = 210024
MODES = ("seren_search_collections", "seren_search_collection_items",
         "seren_search_anime", "seren_search_keywords", "seren_search_keyword_items")


def _setting(addon, name):
    try:
        return _text(xbmcaddon.Addon(addon).getSetting(name))
    except (RuntimeError, AttributeError):
        return ""


def _key():
    return _setting(SEREN, "tmdb.apikey") or _setting(HELPER, "umbrella.tmdb.apikey")


def _data(path, key, **params):
    data, _ = _get(TMDB_API + path, dict(params, api_key=key))
    return data if isinstance(data, dict) else {}


def _rows(data, field="results"):
    rows = data.get(field)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _art(row):
    poster = _image(row.get("poster_path"), "w780", FOLDER)
    art = {"poster": poster, "thumb": poster, "icon": poster}
    fanart = _image(row.get("backdrop_path"), "w1280")
    if fanart:
        art["fanart"] = fanart
    return art


def _media(handle, row, media_type):
    movie = media_type == "movie"
    tmdb_id = _number(row.get("id"))
    title = _text(row.get("title" if movie else "name"))
    if tmdb_id <= 0 or not title:
        return
    # Seren's legacy player contract resolves this TMDb ID to a Trakt ID itself.
    # Do not guess Trakt IDs or match by title.
    args = {"item_type": "movie" if movie else "show", "tmdb_id": str(tmdb_id)}
    url = _url(SEREN, action="getSources" if movie else "showSeasons", action_args=json.dumps(args))
    item = xbmcgui.ListItem(label=title, offscreen=True)
    item.setArt(_art(row))
    tag = item.getVideoInfoTag()
    tag.setTitle(title)
    tag.setMediaType("movie" if movie else "tvshow")
    if not movie:
        tag.setTvShowTitle(title)
    tag.setUniqueIDs({"tmdb": str(tmdb_id)}, "tmdb")
    tag.setPlot(_text(row.get("overview")))
    date = _text(row.get("release_date" if movie else "first_air_date"))
    if len(date) == 10 and date[:4].isdigit():
        tag.setPremiered(date)
        tag.setYear(int(date[:4]))
    try:
        rating = float(row.get("vote_average"))
        if 0 < rating <= 10:
            tag.setRating(rating, _number(row.get("vote_count")))
    except (TypeError, ValueError, OverflowError):
        pass
    if movie:
        item.setProperty("IsPlayable", "true")
    xbmcplugin.addDirectoryItem(handle, url, item, isFolder=not movie)


def _next(handle, params, page, total):
    if page < min(500, total):
        url = _url(HELPER, **dict(params, page=page + 1))
        _folder(handle, url, "Next Page (%s) >>" % (page + 1))


def list_search(handle, params):
    mode = params.get("mode")
    query = _text(params.get("query"))
    page = max(1, _number(params.get("page"), 1))
    media_type = params.get("media_type", "movie")
    try:
        content = {"seren_search_collection_items": "movies", "seren_search_anime": "tvshows",
                   "seren_search_keyword_items": "movies" if media_type == "movie" else "tvshows"}
        xbmcplugin.setContent(handle, content.get(mode, "files"))
        if mode not in MODES or page > 500 or not xbmc.getCondVisibility("System.AddonIsEnabled(%s)" % SEREN):
            return
        key = _key()
        if not key:
            return
        if mode == "seren_search_collections" and query:
            data = _data("/search/collection", key, query=query, page=page, include_adult="false")
            for row in _rows(data):
                collection_id, name = _number(row.get("id")), _text(row.get("name"))
                if collection_id > 0 and name:
                    _folder(handle, _url(HELPER, mode="seren_search_collection_items", collection_id=collection_id),
                            name, _art(row), _text(row.get("overview")))
            _next(handle, {"mode": mode, "query": query}, page, _number(data.get("total_pages")))
        elif mode == "seren_search_collection_items":
            collection_id = _number(params.get("collection_id"))
            if collection_id > 0:
                data = _data("/collection/%s" % collection_id, key)
                for row in sorted(_rows(data, "parts"), key=lambda item: _text(item.get("release_date")) or "9999"):
                    _media(handle, row, "movie")
        elif mode == "seren_search_keywords" and query and media_type in ("movie", "tvshow"):
            data = _data("/search/keyword", key, query=query, page=page)
            for row in _rows(data):
                keyword_id, name = _number(row.get("id")), _text(row.get("name"))
                if keyword_id > 0 and name:
                    _folder(handle, _url(HELPER, mode="seren_search_keyword_items", media_type=media_type,
                                         keyword_id=keyword_id), name)
            _next(handle, {"mode": mode, "query": query, "media_type": media_type}, page,
                  _number(data.get("total_pages")))
        elif mode == "seren_search_keyword_items" and media_type in ("movie", "tvshow"):
            keyword_id = _number(params.get("keyword_id"))
            if keyword_id > 0:
                data = _data("/discover/" + ("movie" if media_type == "movie" else "tv"), key,
                             with_keywords=keyword_id, page=page, sort_by="popularity.desc", include_adult="false")
                for row in _rows(data):
                    _media(handle, row, media_type)
                _next(handle, {"mode": mode, "keyword_id": keyword_id, "media_type": media_type}, page,
                      _number(data.get("total_pages")))
        elif mode == "seren_search_anime" and query:
            data = _data("/search/tv", key, query=query, page=page, include_adult="false")
            rows = [row for row in _rows(data) if _number(row.get("id")) > 0 and _text(row.get("name"))]
            def is_anime(row):
                words = _rows(_data("/tv/%s/keywords" % _number(row["id"]), key))
                return any(_number(word.get("id")) == ANIME_KEYWORD for word in words)
            if rows:
                with ThreadPoolExecutor(max_workers=6) as pool:
                    for row, matches in zip(rows, pool.map(is_anime, rows)):
                        if matches:
                            _media(handle, row, "tvshow")
            _next(handle, {"mode": mode, "query": query}, page, _number(data.get("total_pages")))
    finally:
        xbmcplugin.endOfDirectory(handle, cacheToDisc=False)


def manual_search(category):
    if not xbmc.getCondVisibility("System.AddonIsEnabled(%s)" % SEREN):
        return
    if category == "trakt":
        skin = xbmc.getLocalizedString
        choice = xbmcgui.Dialog().select(skin(31651), [skin(31810), skin(31811)])
        if choice in (0, 1):
            action = ("searchTraktMovieLists", "searchTraktShowLists")[choice]
            xbmc.executebuiltin("ActivateWindow(Videos,%s,return)" % _url(SEREN, action=action))
        return
    mapping = {"collections": ("seren_search_collections", "movie"),
               "anime": ("seren_search_anime", "tvshow"),
               "movie_keywords": ("seren_search_keywords", "movie"),
               "tv_keywords": ("seren_search_keywords", "tvshow")}
    if category not in mapping:
        return
    if not _key():
        xbmcaddon.Addon(HELPER).openSettings()
        if not _key():
            return
    keyboard = xbmc.Keyboard("", xbmc.getLocalizedString(137))
    keyboard.doModal()
    if keyboard.isConfirmed() and keyboard.getText().strip():
        mode, media = mapping[category]
        url = _url(HELPER, mode=mode, query=keyboard.getText().strip(), media_type=media)
        xbmc.executebuiltin("ActivateWindow(Videos,%s,return)" % url)
