# -*- coding: utf-8 -*-
"""Umbrella search additions without changing its code or account settings."""
from urllib.parse import quote_plus, urlencode

import xbmc
import xbmcaddon
import xbmcplugin

from modules.fenlight_search import HELPER, _folder, _get, _number, _text, _url

UMBRELLA = "plugin.video.umbrella"


def _setting(addon, setting_id):
    try:
        return _text(xbmcaddon.Addon(addon).getSetting(setting_id))
    except (RuntimeError, AttributeError):
        return ""


def _tmdb_api():
    # Use the same hostname as Umbrella's native indexers.
    return ("https://api.tmdb.org/3" if _setting(UMBRELLA, "tmdb.baseaddress") == "true"
            else "https://api.themoviedb.org/3")


def native_urls(query):
    """Return encoded outer URL values; Umbrella applies its own credentials."""
    if not query or not xbmc.getCondVisibility("System.AddonIsEnabled(%s)" % UMBRELLA):
        return {}
    anime = "https://api.trakt.tv/search/show?" + urlencode({
        "limit": 20, "page": 1, "query": query, "genres": "anime",
    })
    # actorSearch formats the entire URL with its own API key. Escape the
    # percent signs of the user query so that only the key is substituted.
    people = _tmdb_api() + "/search/person?api_key=%s&query=" + quote_plus(query).replace("%", "%%") + "&language=en-US&page=1&include_adult=false"
    return {"SearchUmbrellaAnimeURL": quote_plus(anime), "SearchUmbrellaPeopleURL": quote_plus(people)}


def _keyword_key():
    # Only explicitly configured app-level keys; never copy Umbrella's built-in key.
    return _setting(UMBRELLA, "tmdb.apikey") or _setting(HELPER, "umbrella.tmdb.apikey")


def configure():
    xbmcaddon.Addon(HELPER).openSettings()


def list_search(handle, params):
    query = _text(params.get("query"))
    page = max(1, _number(params.get("page"), 1))
    media_type = params.get("media_type")
    try:
        xbmcplugin.setContent(handle, "files")
        if not query or page > 500 or media_type not in ("movie", "tvshow"):
            return
        if not xbmc.getCondVisibility("System.AddonIsEnabled(%s)" % UMBRELLA):
            return
        key = _keyword_key()
        if not key:
            return
        api = _tmdb_api()
        data, _ = _get(api + "/search/keyword", {"api_key": key, "query": query, "page": page})
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            return
        movie = media_type == "movie"
        for row in data["results"]:
            if not isinstance(row, dict):
                continue
            title, keyword_id = _text(row.get("name")), _number(row.get("id"))
            if not title or keyword_id <= 0:
                continue
            url = api + "/discover/%s?api_key=%%s&language=en-US&with_keywords=%s&sort_by=popularity.desc&page=1" % (
                "movie" if movie else "tv", keyword_id)
            # Native Umbrella indexer supplies its own key, metadata and paging.
            _folder(handle, _url(UMBRELLA, action="movies" if movie else "tvshows", url=url, folderName=title), title)
        if page < min(500, _number(data.get("total_pages"))):
            _folder(handle, _url(HELPER, mode="umbrella_search_keywords", query=query,
                                media_type=media_type, page=page + 1), "Next Page (%s) >>" % (page + 1))
    finally:
        xbmcplugin.endOfDirectory(handle, cacheToDisc=False)
