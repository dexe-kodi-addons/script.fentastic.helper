# -*- coding: utf-8 -*-
"""Trakt title search adapter for Red Light using a user-supplied client ID.

Red Light's bundled credentials are scoped to Red Light. Never import or
decode them, and never access its account tokens or settings database.
"""
import re
from urllib.parse import quote, urlsplit

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from modules.fenlight_search import HELPER, TRAKT_API, _folder, _get, _number, _text, _url

REDLIGHT = "plugin.video.redlight"
CLIENT_SETTING = "redlight.trakt.client"
CONFIGURED_PROPERTY = "fentastic.redlight.trakt_search_configured"
USERNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
RESERVED = ("me", "likes", "hidden", "settings", "lists")


def _client_id():
    try:
        return xbmcaddon.Addon(HELPER).getSetting(CLIENT_SETTING).strip()
    except (RuntimeError, AttributeError):
        return ""


def refresh_search_mode():
    """Publish only whether a helper client ID exists, never the ID itself."""
    window = xbmcgui.Window(10000)
    if _client_id():
        window.setProperty(CONFIGURED_PROPERTY, "true")
    else:
        window.clearProperty(CONFIGURED_PROPERTY)


def configure():
    xbmcaddon.Addon(HELPER).openSettings()
    refresh_search_mode()


def _lookup(query):
    """Recognize explicit public list IDs, URLs and owner/list references."""
    if query.isdigit():
        return ("id", query, "")
    try:
        candidate = query if "://" in query else "https://" + query
        parsed = urlsplit(candidate)
    except ValueError:
        return None
    if parsed.scheme in ("http", "https") and parsed.hostname in ("trakt.tv", "www.trakt.tv"):
        path = parsed.path.strip("/")
        match = re.fullmatch(r"lists/(\d+)", path, re.I)
        if match:
            return ("id", match[1], "")
        match = re.fullmatch(r"users/([^/]+)(?:/lists(?:/([^/]+))?)?", path, re.I)
        if match:
            return ("list" if match[2] else "user", match[1], match[2] or "")
    match = re.fullmatch(r"([^/\s]+)/lists(?:/([^/?#]+))?/?", query, re.I)
    if match:
        return ("list" if match[2] else "user", match[1], match[2] or "")
    return None


def _render(handle, row, direct=False, owner_hint=""):
    if not isinstance(row, dict) or row.get("privacy") == "private":
        return False
    count = _number(row.get("item_count"))
    if count <= 0 and not direct:
        return False
    title = _text(row.get("name"))
    ids = row.get("ids") if isinstance(row.get("ids"), dict) else {}
    list_id = _number(ids.get("trakt"))
    slug = _text(ids.get("slug"))
    owner = row.get("user") if isinstance(row.get("user"), dict) else {}
    owner_ids = owner.get("ids") if isinstance(owner.get("ids"), dict) else {}
    user = _text(owner_ids.get("slug")) or _text(owner.get("username")) or _text(row.get("username")) or owner_hint
    if row.get("type") == "official":
        if not direct:
            return False
        user = "Trakt Official"
    if not (title and list_id > 0 and user):
        return False
    # Match Red Light's native route, including its numeric list ID for sorting.
    url = _url(REDLIGHT, mode="trakt.list.build_trakt_list", list_id=list_id,
               list_type="user_lists", list_name=title, user=user, slug=slug or str(list_id),
               iconImage="trakt", name=title)
    label = "%s | %s (x%s)" % (title, user, count)
    _folder(handle, url, label, plot=_text(row.get("description")))
    return True


def _search(handle, query, page, key, owner_lookup=False):
    headers = {"trakt-api-version": "2", "trakt-api-key": key, "Content-Type": "application/json"}

    def get(path, params=None):
        return _get(TRAKT_API + path, params or {}, headers)

    lookup = _lookup(query)
    if owner_lookup:
        lookup = ("user", query, "")
    if lookup:
        kind, user_or_id, slug = lookup
        if kind == "id":
            data, _ = get("/lists/" + quote(user_or_id, safe=""))
            if _render(handle, data, direct=True):
                return 1, False
            # A bare numeric title can still match normal lists.
            if not query.isdigit():
                return 0, False
        elif kind == "list":
            data, _ = get("/users/%s/lists/%s" % (quote(user_or_id, safe=""), quote(slug, safe="")))
            _render(handle, data, direct=True, owner_hint=user_or_id)
            return 1, False
        else:
            if user_or_id.lower() in RESERVED:
                return 0, False
            data, response_headers = get("/users/%s/lists" % quote(user_or_id, safe=""), {"page": page, "limit": 50})
            for row in data if isinstance(data, list) else []:
                _render(handle, row, direct=True, owner_hint=user_or_id)
            return _number(response_headers.get("X-Pagination-Page-Count"), page), owner_lookup

    # Red Light's native implementation calls /search?type=list. Use the
    # documented typed endpoint instead; preserve the search string and page.
    data, response_headers = get("/search/list", {"query": query, "fields": "name,description", "limit": 50, "page": page})
    if not isinstance(data, list):
        return 0, False
    rendered = 0
    for result in data:
        if isinstance(result, dict) and result.get("type") == "list":
            rendered += int(_render(handle, result.get("list")))
    pages = _number(response_headers.get("X-Pagination-Page-Count"), page)
    # Like native Red Light, accept a bare username, but do not replace
    # successful title matches with an unrelated account's lists.
    if page == 1 and not rendered and pages <= 1 and USERNAME.fullmatch(query) and not query.isdigit() and query.lower() not in RESERVED:
        return _search(handle, query, page, key, owner_lookup=True)
    return pages, False


def list_search(handle, params):
    query = _text(params.get("query"))
    page = max(1, _number(params.get("page"), 1))
    try:
        xbmcplugin.setContent(handle, "files")
        key = _client_id()
        if not key or not query or not xbmc.getCondVisibility("System.AddonIsEnabled(%s)" % REDLIGHT):
            return
        pages, owner_lookup = _search(handle, query, page, key, params.get("owner_lookup") == "true")
        if page < pages:
            next_params = {"mode": "redlight_search_trakt_lists", "query": query, "page": page + 1}
            if owner_lookup:
                next_params["owner_lookup"] = "true"
            _folder(handle, _url(HELPER, **next_params), "Next Page (%s) >>" % (page + 1))
    finally:
        xbmcplugin.endOfDirectory(handle, cacheToDisc=False)
