# -*- coding: utf-8 -*-
"""Search adapters for TMDb Helper; native routes handle browsing and playback."""
from concurrent.futures import ThreadPoolExecutor
import json
from urllib.parse import parse_qs, urlsplit

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from modules.fenlight_search import FOLDER, HELPER, TMDB_API, _folder, _get, _image, _number, _text, _url

TMDBH = "plugin.video.themoviedb.helper"
ANIME_KEYWORD = 210024


def _setting(addon, setting_id):
    try:
        return _text(xbmcaddon.Addon(addon).getSetting(setting_id))
    except (RuntimeError, AttributeError):
        return ""


def _keyword_entries(query, page):
    """Get the provider's native keyword directory without accessing its API key."""
    directory = _url(TMDBH, info="search", tmdb_type="keyword", query=query,
                     page=page, length=1, nextpage="true", widget="false")
    request = {"jsonrpc": "2.0", "id": 1, "method": "Files.GetDirectory",
               "params": {"directory": directory, "media": "files"}}
    try:
        response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
        rows = response.get("result", {}).get("files", [])
        return rows if isinstance(rows, list) else []
    except (TypeError, AttributeError, ValueError, RuntimeError):
        return []


def _tv_keywords(handle, query, page):
    next_page = None
    for row in _keyword_entries(query, page):
        if not isinstance(row, dict):
            continue
        label = _text(row.get("label"))
        try:
            parsed = urlsplit(_text(row.get("file")))
            if parsed.scheme != "plugin" or parsed.netloc != TMDBH:
                continue
            params = parse_qs(parsed.query)
        except ValueError:
            continue
        if params.get("info") == ["discover"] and params.get("tmdb_type") == ["movie"]:
            values = params.get("with_keywords", [])
            keyword_id = _number(values[0]) if len(values) == 1 else 0
            if not label or keyword_id <= 0:
                continue
            # TMDb Helper maps keyword directories to movie discovery by default.
            # Retain the exact numeric keyword ID and open its native TV discovery.
            url = _url(TMDBH, info="discover", tmdb_type="tv",
                       with_keywords=keyword_id, with_id="True",
                       plugin_category=label)
            _folder(handle, url, label)
        elif (params.get("info") == ["search"] and params.get("tmdb_type") == ["keyword"]
              and params.get("query") == [query]):
            values = params.get("page", [])
            candidate = _number(values[0]) if len(values) == 1 else 0
            if page < candidate <= 500:
                next_page = candidate
    if next_page:
        _folder(handle, _url(HELPER, mode="tmdbhelper_search_tv_keywords", query=query, page=next_page),
                "Next Page (%s) >>" % next_page)


def _anime_key():
    # The existing helper field is a personal, application-level TMDb API key.
    # Reuse it for both Umbrella keyword and TMDb Helper anime searches.
    # Never import TMDb Helper's restricted key or read its account tokens.
    return _setting(HELPER, "umbrella.tmdb.apikey")


def _anime_data(path, params, key):
    api = "https://api.tmdb.org/3" if _setting(TMDBH, "use_alternate_api_url").lower() == "true" else TMDB_API
    data, _ = _get(api + path, dict(params, api_key=key))
    return data if isinstance(data, dict) else {}


def _anime_item(handle, row, seasons):
    tmdb_id, title = _number(row.get("id")), _text(row.get("name"))
    if tmdb_id <= 0 or not title:
        return
    poster = _image(row.get("poster_path"), "w780", FOLDER)
    fanart = _image(row.get("backdrop_path"), "w1280")
    art = {"icon": poster, "thumb": poster, "poster": poster}
    if fanart:
        art["fanart"] = fanart
    item = xbmcgui.ListItem(label=title, offscreen=True)
    item.setArt(art)
    tag = item.getVideoInfoTag()
    tag.setTitle(title)
    tag.setTvShowTitle(title)
    tag.setMediaType("tvshow")
    tag.setUniqueIDs({"tmdb": str(tmdb_id)}, "tmdb")
    tag.setPlot(_text(row.get("overview")))
    date = _text(row.get("first_air_date"))
    if len(date) == 10 and date[:4].isdigit():
        tag.setPremiered(date)
        tag.setYear(int(date[:4]))
    try:
        rating = float(row.get("vote_average"))
        if 0 < rating <= 10:
            tag.setRating(rating, _number(row.get("vote_count")))
    except (TypeError, ValueError, OverflowError):
        pass
    xbmcplugin.addDirectoryItem(handle, _url(TMDBH, info=seasons, tmdb_type="tv", tmdb_id=tmdb_id),
                                item, isFolder=True)


def _anime(handle, query, page):
    key = _anime_key()
    if not key:
        return
    # Match an actual anime keyword rather than all animation or Japanese TV.
    data = _anime_data("/search/tv", {"query": query, "page": page, "include_adult": "false"}, key)
    results = data.get("results")
    if not isinstance(results, list):
        return
    candidates = [row for row in results if isinstance(row, dict) and _number(row.get("id")) > 0 and _text(row.get("name"))]

    def is_anime(row):
        keywords = _anime_data("/tv/%s/keywords" % _number(row["id"]), {}, key).get("results")
        return isinstance(keywords, list) and any(
            isinstance(word, dict) and _number(word.get("id")) == ANIME_KEYWORD for word in keywords)

    seasons = "flatseasons" if _setting(TMDBH, "flatten_seasons").lower() == "true" else "seasons"
    if candidates:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for row, matches in zip(candidates, pool.map(is_anime, candidates)):
                if matches:
                    _anime_item(handle, row, seasons)
    if page < min(500, _number(data.get("total_pages"))):
        _folder(handle, _url(HELPER, mode="tmdbhelper_search_anime", query=query, page=page + 1),
                "Next Page (%s) >>" % (page + 1))


def list_search(handle, params):
    mode = params.get("mode")
    query = _text(params.get("query"))
    page = max(1, _number(params.get("page"), 1))
    try:
        xbmcplugin.setContent(handle, "tvshows" if mode == "tmdbhelper_search_anime" else "files")
        if not query or page > 500 or not xbmc.getCondVisibility("System.AddonIsEnabled(%s)" % TMDBH):
            return
        if mode == "tmdbhelper_search_tv_keywords":
            _tv_keywords(handle, query, page)
        elif mode == "tmdbhelper_search_anime":
            _anime(handle, query, page)
    finally:
        xbmcplugin.endOfDirectory(handle, cacheToDisc=False)
