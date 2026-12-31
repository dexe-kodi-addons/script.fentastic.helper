# -*- coding: utf-8 -*-
"""Missing POV search directories, using its configured TMDb read-only app token."""
from concurrent.futures import ThreadPoolExecutor

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from modules.fenlight_search import FOLDER, HELPER, TMDB_API, _folder, _get, _image, _number, _text, _url

POV = "plugin.video.pov"
# The same TMDb keyword used by POV's native Anime discovery.
ANIME_KEYWORD = 210024


def _read_token():
    # This is POV's application-level TMDb read token, not its account token.
    # Never access tmdb.token, OAuth credentials or write to POV settings.
    try:
        token = xbmcaddon.Addon(POV).getSetting("tmdb_read_token").strip()
        return token if token not in ("", "empty_setting", "None") else ""
    except (RuntimeError, AttributeError):
        return ""


def _tmdb(path, params, token):
    data, _ = _get(TMDB_API + path, params, {"Authorization": "Bearer " + token})
    return data if isinstance(data, dict) else {}


def _keywords(handle, query, page, media_type, token):
    data = _tmdb("/search/keyword", {"query": query, "page": page}, token)
    rows = data.get("results")
    if not isinstance(rows, list):
        return 0
    movie = media_type == "movie"
    kind = "movie" if movie else "tv"
    for row in rows:
        if not isinstance(row, dict):
            continue
        title, keyword_id = _text(row.get("name")), _number(row.get("id"))
        if not title or keyword_id <= 0:
            continue
        # POV's discover action expects a relative TMDb path with a single
        # literal %s placeholder for the native media-list page number.
        discover = "discover/%s?language=en-US&page=%%s&with_keywords=%s&sort_by=popularity.desc" % (kind, keyword_id)
        url = _url(POV, mode="build_movie_list" if movie else "build_tvshow_list",
                   action="tmdb_media_discover", query=discover, name=title, iconImage="discover.png")
        _folder(handle, url, title)
    return min(500, _number(data.get("total_pages")))


def _anime_item(handle, row):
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
    # POV's native season directory loads full metadata, watch status and episodes.
    xbmcplugin.addDirectoryItem(handle, _url(POV, mode="build_season_list", tmdb_id=tmdb_id), item, isFolder=True)


def _anime(handle, query, page, token):
    data = _tmdb("/search/tv", {"query": query, "page": page, "language": "en-US", "include_adult": "false"}, token)
    rows = data.get("results")
    if not isinstance(rows, list):
        return 0
    candidates = [row for row in rows if isinstance(row, dict) and _number(row.get("id")) > 0 and _text(row.get("name"))]

    def is_anime(row):
        result = _tmdb("/tv/%s/keywords" % _number(row["id"]), {}, token)
        keywords = result.get("results")
        return isinstance(keywords, list) and any(
            isinstance(keyword, dict) and _number(keyword.get("id")) == ANIME_KEYWORD for keyword in keywords
        )

    # One TMDb results page at a time, with bounded parallel checks. Preserve
    # search ranking and don't classify all animation or Japanese TV as anime.
    if candidates:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for row, matches in zip(candidates, pool.map(is_anime, candidates)):
                if matches:
                    _anime_item(handle, row)
    return min(500, _number(data.get("total_pages")))


def list_search(handle, params):
    mode = params.get("mode")
    query = _text(params.get("query"))
    page = max(1, _number(params.get("page"), 1))
    media_type = params.get("media_type")
    try:
        xbmcplugin.setContent(handle, "tvshows" if mode == "pov_search_anime" else "files")
        if not query or page > 500 or not xbmc.getCondVisibility("System.AddonIsEnabled(%s)" % POV):
            return
        token = _read_token()
        if not token:
            return
        if mode == "pov_search_anime":
            pages = _anime(handle, query, page, token)
        elif mode == "pov_search_keywords" and media_type in ("movie", "tvshow"):
            pages = _keywords(handle, query, page, media_type, token)
        else:
            return
        if page < pages:
            next_params = {"mode": mode, "query": query, "page": page + 1}
            if mode == "pov_search_keywords":
                next_params["media_type"] = media_type
            _folder(handle, _url(HELPER, **next_params), "Next Page (%s) >>" % (page + 1))
    finally:
        xbmcplugin.endOfDirectory(handle, cacheToDisc=False)
