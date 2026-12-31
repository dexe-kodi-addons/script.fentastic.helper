# -*- coding: utf-8 -*-
"""TMDb collection/keyword search adapters for Prism 5.2.1.

Prism handles native Simkl title searches and actor search directly. Extra
directories require an explicitly configured personal TMDb API key; Prism's
external TMDb player bridge resolves exact IDs and handles playback itself.
"""
import json
from datetime import date
from urllib.parse import quote

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from modules.fenlight_search import FOLDER, HELPER, TMDB_API, _folder, _get, _image, _number, _text, _url

PRISM = "plugin.video.prism"
MODES = (
    "prism_search_collections", "prism_search_collection_items",
    "prism_search_keywords", "prism_search_keyword_items",
    "prism_search_seasons", "prism_search_episodes",
)


def _setting(addon, setting):
    try:
        return _text(xbmcaddon.Addon(addon).getSetting(setting))
    except (RuntimeError, AttributeError):
        return ""


def _key():
    return _setting(PRISM, "tmdb.apikey") or _setting(HELPER, "umbrella.tmdb.apikey")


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


def _play_url(tmdb_id, season=None, episode=None):
    # Native Prism tmdbHelper takes tmdb_type and exact TMDb IDs. Unlike
    # Seren, it does not resolve a bare TV-show TMDb ID into showSeasons.
    args = {"tmdb_id": tmdb_id, "tmdb_type": "movie"}
    if season is not None and episode is not None:
        args.update(tmdb_type="tv", season=season, episode=episode)
    # Prism's create_url applies an inner URL quote to dict arguments.
    return _url(PRISM, action="tmdbHelper", action_args=quote(json.dumps(args), safe=""))


def _video_item(title, row, media_type):
    item = xbmcgui.ListItem(label=title, offscreen=True)
    item.setArt(_art(row))
    tag = item.getVideoInfoTag()
    tag.setTitle(title)
    tag.setMediaType(media_type)
    tag.setPlot(_text(row.get("overview")))
    tmdb_id = _number(row.get("id"))
    if tmdb_id > 0:
        tag.setUniqueIDs({"tmdb": str(tmdb_id)}, "tmdb")
    air_date = _text(row.get("release_date") or row.get("first_air_date") or row.get("air_date"))
    if len(air_date) == 10 and air_date[:4].isdigit():
        tag.setPremiered(air_date)
        tag.setYear(int(air_date[:4]))
    try:
        rating = float(row.get("vote_average"))
        if 0 < rating <= 10:
            tag.setRating(rating, _number(row.get("vote_count")))
    except (TypeError, ValueError, OverflowError):
        pass
    return item, tag


def _media(handle, row, media_type):
    movie = media_type == "movie"
    tmdb_id = _number(row.get("id"))
    title = _text(row.get("title" if movie else "name"))
    if tmdb_id <= 0 or not title:
        return
    item, tag = _video_item(title, row, "movie" if movie else "tvshow")
    if movie:
        item.setProperty("IsPlayable", "true")
        url = _play_url(tmdb_id)
    else:
        tag.setTvShowTitle(title)
        url = _url(HELPER, mode="prism_search_seasons", tmdb_id=tmdb_id)
    xbmcplugin.addDirectoryItem(handle, url, item, isFolder=not movie)


def _seasons(handle, tmdb_id, key):
    data = _data("/tv/%s" % tmdb_id, key)
    title = _text(data.get("name"))
    if not title:
        return
    for row in sorted(_rows(data, "seasons"), key=lambda r: _number(r.get("season_number"), -1)):
        season = _number(row.get("season_number"), -1)
        if season < 0:
            continue
        name = _text(row.get("name")) or ("Season %s" % season)
        item, tag = _video_item(name, row, "season")
        tag.setTvShowTitle(title)
        tag.setSeason(season)
        url = _url(HELPER, mode="prism_search_episodes", tmdb_id=tmdb_id, season=season, show=title)
        xbmcplugin.addDirectoryItem(handle, url, item, isFolder=True)


def _episodes(handle, tmdb_id, season, show, key):
    data = _data("/tv/%s/season/%s" % (tmdb_id, season), key)
    for row in sorted(_rows(data, "episodes"), key=lambda r: _number(r.get("episode_number"), -1)):
        episode = _number(row.get("episode_number"), -1)
        if episode <= 0 or _number(row.get("season_number"), season) != season:
            continue
        # Avoid entries for episodes that have not aired.
        try:
            aired = date.fromisoformat(_text(row.get("air_date")))
        except ValueError:
            continue
        if aired > date.today():
            continue
        title = _text(row.get("name")) or "Episode %s" % episode
        item, tag = _video_item(title, row, "episode")
        if show:
            tag.setTvShowTitle(show)
        tag.setSeason(season)
        tag.setEpisode(episode)
        still = _image(row.get("still_path"), "w780", FOLDER)
        item.setArt({"thumb": still, "icon": still})
        runtime = _number(row.get("runtime"))
        if runtime > 0:
            tag.setDuration(runtime * 60)
        item.setProperty("IsPlayable", "true")
        xbmcplugin.addDirectoryItem(handle, _play_url(tmdb_id, season, episode), item, isFolder=False)


def _next(handle, params, page, total):
    if page < min(500, total):
        _folder(handle, _url(HELPER, **dict(params, page=page + 1)), "Next Page (%s) >>" % (page + 1))


def list_search(handle, params):
    mode = params.get("mode")
    query = _text(params.get("query"))
    page = max(1, _number(params.get("page"), 1))
    media_type = params.get("media_type", "movie")
    try:
        content = {"prism_search_collection_items": "movies", "prism_search_seasons": "seasons",
                   "prism_search_episodes": "episodes",
                   "prism_search_keyword_items": "movies" if media_type == "movie" else "tvshows"}
        xbmcplugin.setContent(handle, content.get(mode, "files"))
        if mode not in MODES or page > 500 or not xbmc.getCondVisibility("System.AddonIsEnabled(%s)" % PRISM):
            return
        key = _key()
        if not key:
            return
        if mode == "prism_search_collections" and query:
            data = _data("/search/collection", key, query=query, page=page, include_adult="false")
            for row in _rows(data):
                collection_id, name = _number(row.get("id")), _text(row.get("name"))
                if collection_id > 0 and name:
                    _folder(handle, _url(HELPER, mode="prism_search_collection_items", collection_id=collection_id),
                            name, _art(row), _text(row.get("overview")))
            _next(handle, {"mode": mode, "query": query}, page, _number(data.get("total_pages")))
        elif mode == "prism_search_collection_items":
            collection_id = _number(params.get("collection_id"))
            if collection_id > 0:
                data = _data("/collection/%s" % collection_id, key)
                for row in sorted(_rows(data, "parts"), key=lambda r: _text(r.get("release_date")) or "9999"):
                    _media(handle, row, "movie")
        elif mode == "prism_search_keywords" and query and media_type in ("movie", "tvshow"):
            data = _data("/search/keyword", key, query=query, page=page)
            for row in _rows(data):
                keyword_id, name = _number(row.get("id")), _text(row.get("name"))
                if keyword_id > 0 and name:
                    _folder(handle, _url(HELPER, mode="prism_search_keyword_items",
                                         media_type=media_type, keyword_id=keyword_id), name)
            _next(handle, {"mode": mode, "query": query, "media_type": media_type}, page,
                  _number(data.get("total_pages")))
        elif mode == "prism_search_keyword_items" and media_type in ("movie", "tvshow"):
            keyword_id = _number(params.get("keyword_id"))
            if keyword_id > 0:
                data = _data("/discover/" + ("movie" if media_type == "movie" else "tv"), key,
                             with_keywords=keyword_id, page=page, sort_by="popularity.desc", include_adult="false")
                for row in _rows(data):
                    _media(handle, row, media_type)
                _next(handle, {"mode": mode, "keyword_id": keyword_id, "media_type": media_type}, page,
                      _number(data.get("total_pages")))
        elif mode == "prism_search_seasons":
            tmdb_id = _number(params.get("tmdb_id"))
            if tmdb_id > 0:
                _seasons(handle, tmdb_id, key)
        elif mode == "prism_search_episodes":
            tmdb_id = _number(params.get("tmdb_id"))
            season = _number(params.get("season"), -1)
            if tmdb_id > 0 and season >= 0:
                _episodes(handle, tmdb_id, season, _text(params.get("show")), key)
    finally:
        xbmcplugin.endOfDirectory(handle, cacheToDisc=False)


def manual_search(category):
    if not xbmc.getCondVisibility("System.AddonIsEnabled(%s)" % PRISM):
        return
    mapping = {"collections": ("prism_search_collections", "movie"),
               "movie_keywords": ("prism_search_keywords", "movie"),
               "tv_keywords": ("prism_search_keywords", "tvshow")}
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
