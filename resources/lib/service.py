import xbmc, xbmcgui
import re
from threading import Thread
from queue import Queue, Empty
from time import monotonic
from modules.MDbList import MDbListAPI, CACHE_INVALIDATION
from collections import OrderedDict
from modules.tab_widget_delay import monitor_tab_delay

logger = xbmc.log
empty_ratings = {
    "metascore": "",
    "tomatoMeter": "",
    "tomatoUserMeter": "",
    "tomatoImage": "",
    "imdbRating": "",
    "popularRating": "",
    "tmdbRating": "",
    "imdbImage": "",
    "popularImage": "",
    "metascoreImage": "",
    "tomatoUserImage": "",
    "tmdbImage": "",
    "trailer": "",
}


class RatingsService(xbmc.Monitor):
    def __init__(self):
        xbmc.Monitor.__init__(self)
        self.mdblist_api = MDbListAPI
        self.last_set_lookup = None
        self.last_context = None
        self.pending = None
        self.results = Queue()
        self.ratings_cache = OrderedDict()
        self.cache_api_key = None
        self.cache_generation = None
        self.retry_after = 0
        self.paused = False
        self.last_confluence_diagnostic = None
        self.last_lookup_diagnostic = None
        self.window = xbmcgui.Window
        self.get_window_id = xbmcgui.getCurrentWindowId
        self.get_infolabel = xbmc.getInfoLabel
        self.get_visibility = xbmc.getCondVisibility

    def onNotification(self, sender, method, data):
        if sender == "xbmc":
            if method in ("GUI.OnScreensaverActivated", "System.OnSleep"):
                self.paused = True
                logger("###FENtastic: Device is Asleep, PAUSING Ratings Service", 1)
            elif method in ("GUI.OnScreensaverDeactivated", "System.OnWake"):
                self.paused = False
                logger("###FENtastic: Device is Awake, RESUMING Ratings Service", 1)

    def listitem_monitor(self):
        self.window(10000).setProperty("fentastic.rating_tmdb_ready", "true")
        while not self.abortRequested():
            if self.paused:
                self.waitForAbort(2)
                continue
            if xbmc.getSkinDir() != "skin.fentastic":
                self.waitForAbort(15)
                continue
            api_key = self.get_infolabel("Skin.String(mdblist_api_key)")
            generation = self.window(10000).getProperty(CACHE_INVALIDATION)
            if (api_key, generation) != (self.cache_api_key, self.cache_generation):
                self.ratings_cache.clear()
                self.cache_api_key = api_key
                self.cache_generation = generation
                self.last_context = None
                self.last_set_lookup = None
                self.retry_after = 0
            if not api_key:
                self.waitForAbort(10)
                continue
            window_id = self.get_window_id()
            confluence_home = (window_id == 10000 and
                               self.get_visibility("Skin.HasSetting(ConfluenceLookFeel)"))
            if not confluence_home and not self.get_visibility(
                "Window.IsVisible(videos) | Window.IsVisible(home) | Window.IsVisible(1121)"
            ):
                self.waitForAbort(2)
                continue
            if self.get_visibility("Skin.HasSetting(TrailerPlaying)"):
                self.waitForAbort(3)
                player = xbmc.Player()
                while player.isPlaying():
                    if self.waitForAbort(0.5):
                        return
                if self.abortRequested():
                    return
                xbmc.executebuiltin("Skin.Reset(TrailerPlaying)")
                self.waitForAbort(0.2)
                continue
            window = self.window(window_id)
            # The native Confluence rows are independent of the default
            # Home container. Do not block their ratings on a scrolling flag
            # which can remain set even when the selected item is stationary.
            focused_row = self.confluence_focused_row(window, window_id) if confluence_home else None
            prefer_tmdb_marker = False
            if focused_row is not None:
                lookup = self.lookup_ids(("Container(%d).ListItem." % focused_row, "ListItem."))
                if not lookup[0]:
                    # A tag-only IMDb ID can be used for the request, but the
                    # skin must match a visible identity to show the result.
                    prefer_tmdb_marker = bool(lookup[2])
                    lookup = (self.confluence_imdb_id(focused_row, window), lookup[1], lookup[2])
            elif confluence_home:
                # No media row is focused.
                lookup = ("", "", "")
            else:
                if self.get_visibility("Container.Scrolling"):
                    self.waitForAbort(0.2)
                    continue
                lookup = self.lookup_ids(("ListItem.",))
            imdb_id, media_type, tmdb_id = lookup
            marker = tmdb_id if prefer_tmdb_marker else imdb_id or tmdb_id
            marker_type = "imdb" if imdb_id and not prefer_tmdb_marker else media_type
            # Log only public title metadata, never the API key or plugin URL.
            prefix = "Container(%d).ListItem." % focused_row if focused_row is not None else "ListItem."
            dbtype = self.read_label(prefix + "DBtype")
            title = self.read_label(prefix + "Title") or self.read_label(prefix + "Label")
            diagnostic = (window_id, title, dbtype, lookup)
            if diagnostic != self.last_lookup_diagnostic:
                self.last_lookup_diagnostic = diagnostic
                if dbtype.lower() in ("movie", "tvshow", "season", "episode"):
                    logger("###FENtastic: MDBList focus title=%r type=%s imdb=%s tmdb=%s lookup_type=%s" %
                           (title, dbtype, imdb_id or "missing", tmdb_id or "missing",
                            media_type or "none"), xbmc.LOGDEBUG)
                    if not marker:
                        logger("###FENtastic: MDBList no usable ID; native rating fallback", xbmc.LOGDEBUG)
            context = (window_id, api_key, lookup, generation)
            if context != self.last_context:
                self.last_context = context
                self.last_set_lookup = None
                self.retry_after = monotonic() + 0.2 if focused_row is not None else 0
                self.apply_ratings(window, {})
            diagnostic = (focused_row, lookup) if (focused_row is not None and
                          self.get_visibility("Skin.HasSetting(ratings.info.mdblist)")) else None
            if diagnostic != self.last_confluence_diagnostic:
                self.last_confluence_diagnostic = diagnostic
                if diagnostic:
                    logger("###FENtastic: Confluence MDBList row %d, lookup ID %s" %
                           (focused_row, "available" if marker else "missing"), xbmc.LOGDEBUG)

            # Only the monitor publishes ratings to the currently focused item.
            try:
                request, result = self.results.get_nowait()
            except Empty:
                pass
            else:
                self.pending = None
                if (request[1] == api_key and request[3] == generation and
                        self.has_provider_ratings(result)):
                    self.ratings_cache[request[2]] = result
                    self.ratings_cache.move_to_end(request[2])
                    if len(self.ratings_cache) > 128:
                        self.ratings_cache.popitem(last=False)
                if request == context:
                    providers = ",".join(k for k in ("metascore", "tomatoMeter", "tomatoUserMeter",
                                            "imdbRating", "popularRating", "tmdbRating") if result.get(k))
                    logger("###FENtastic: MDBList lookup complete imdb=%s tmdb=%s providers=%s marker=%s:%s" %
                           (imdb_id or "missing", tmdb_id or "missing", providers or "none",
                            marker_type or "none", marker or "none"), xbmc.LOGDEBUG)
                    if result:
                        self.apply_ratings(window, result, marker, marker_type)
                        self.last_set_lookup = lookup
                    else:
                        # A completed empty or failed lookup may use the native rating.
                        # Keep the retry behavior for temporary failures.
                        self.apply_ratings(window, {}, marker, marker_type)
                        self.retry_after = monotonic() + 30
                    if focused_row is not None and self.get_visibility("Skin.HasSetting(ratings.info.mdblist)"):
                        logger("###FENtastic: Confluence MDBList result: %s" %
                               ("ratings returned" if self.has_provider_ratings(result) else "no provider ratings"),
                               xbmc.LOGDEBUG)

            # ReloadSkin may recreate a window without changing the focused
            # IMDb ID. Restore its completed publication from the cache.
            marker_property = self.marker_property(marker_type)
            needs_publish = (lookup != self.last_set_lookup or
                             window.getProperty(marker_property) != marker)
            if marker and needs_publish:
                cached = self.ratings_cache.get(lookup)
                if cached:
                    self.ratings_cache.move_to_end(lookup)
                    self.apply_ratings(window, cached, marker, marker_type)
                    logger("###FENtastic: MDBList memory cache hit imdb=%s tmdb=%s ratings=%s" %
                           (imdb_id or "missing", tmdb_id or "missing",
                            "yes" if self.has_provider_ratings(cached) else "no"), xbmc.LOGDEBUG)
                    self.last_set_lookup = lookup
                    if focused_row is not None and self.get_visibility("Skin.HasSetting(ratings.info.mdblist)"):
                        logger("###FENtastic: Confluence MDBList cache: %s" %
                               ("ratings published" if self.has_provider_ratings(cached) else "no provider ratings"),
                               xbmc.LOGDEBUG)
                elif self.pending is None and monotonic() >= self.retry_after:
                    self.pending = context
                    try:
                        Thread(target=self.set_ratings, args=(context,), daemon=True).start()
                    except RuntimeError:
                        self.pending = None
                        self.retry_after = monotonic() + 30
            self.waitForAbort(0.2)

    def confluence_focused_row(self, window, window_id):
        if window_id != 10000 or not self.get_visibility("Skin.HasSetting(ConfluenceLookFeel)"):
            return None
        try:
            focused = window.getFocusId()
            if focused in (8110, 8122):
                return focused
        except (RuntimeError, AttributeError, SystemError):
            pass
        return next((row for row in (8110, 8122)
                     if self.get_visibility("Control.HasFocus(%d)" % row)), None)

    def read_label(self, label):
        try:
            value = self.get_infolabel(label)
        except (RuntimeError, SystemError, AttributeError, TypeError):
            return ""
        return value if isinstance(value, str) else ""

    def lookup_ids(self, prefixes):
        imdb_id = ""
        tmdb_id = ""
        media_type = ""
        for prefix in prefixes:
            if not imdb_id:
                for field in ("IMDBNumber", "UniqueID(imdb)"):
                    value = self.read_label(prefix + field)
                    if re.fullmatch(r"tt[0-9]+", value or ""):
                        imdb_id = value
                        break
            # Do not confuse season or episode TMDb IDs with a show ID.
            kind = {"movie": "movie", "tvshow": "show"}.get(
                self.read_label(prefix + "DBtype").lower())
            if kind and not media_type:
                media_type = kind
            if kind and not tmdb_id:
                for field in ("UniqueID(tmdb)", "Property(tmdb_id)", "Property(tmdbid)"):
                    value = self.read_label(prefix + field)
                    if re.fullmatch(r"[1-9][0-9]*", value or ""):
                        tmdb_id, media_type = value, kind
                        break
        return imdb_id, media_type, tmdb_id

    def confluence_imdb_id(self, row, window):
        # Use the native row's ID when possible, then try the focused ListItem.
        # Some add-ons attach the IMDb ID only to the native video info tag.
        for prefix in ("Container(%d).ListItem." % row, "ListItem."):
            for field in ("IMDBNumber", "UniqueID(imdb)"):
                imdb_id = self.read_label(prefix + field)
                if re.fullmatch(r"tt[0-9]+", imdb_id or ""):
                    return imdb_id
        try:
            item = window.getControl(row).getSelectedItem()
            tag = item.getVideoInfoTag()
        except (AttributeError, RuntimeError, SystemError, TypeError):
            return ""
        for getter, args in (("getUniqueID", ("imdb",)), ("getIMDBNumber", ())):
            try:
                imdb_id = getattr(tag, getter)(*args)
                if isinstance(imdb_id, str) and re.fullmatch(r"tt[0-9]+", imdb_id):
                    return imdb_id
            except (AttributeError, RuntimeError, SystemError, TypeError):
                pass
        return ""

    @staticmethod
    def has_provider_ratings(result):
        return any(result.get(k) for k in ("metascore", "tomatoMeter", "tomatoUserMeter",
                                           "imdbRating", "popularRating", "tmdbRating"))

    @staticmethod
    def marker_property(media_type):
        if media_type == "movie":
            return "fentastic.rating_tmdb_movie"
        if media_type == "show":
            return "fentastic.rating_tmdb_show"
        return "fentastic.rating_item"

    def apply_ratings(self, window, result, identity="", media_type=""):
        # Invalidate all markers before replacing the ratings. Preserve the
        # pre-TMDb publication contract for IMDb items, including empty results.
        for key in ("fentastic.rating_item", "fentastic.rating_tmdb_movie",
                    "fentastic.rating_tmdb_show", "fentastic.rating_media_type"):
            if window.getProperty(key):
                window.clearProperty(key)
        for key, value in {**empty_ratings, **result}.items():
            property_name = "fentastic.%s" % key
            if window.getProperty(property_name) != value:
                window.setProperty(property_name, value)
        if identity:
            window.setProperty(self.marker_property(media_type), identity)

    def set_ratings(self, context):
        api = None
        result = {}
        try:
            if context[3] != self.window(10000).getProperty(CACHE_INVALIDATION):
                return
            api = self.mdblist_api()
            imdb_id, media_type, tmdb_id = context[2]
            result = api.fetch_info({"imdb_id": imdb_id, "tmdb_id": tmdb_id,
                                     "media_type": media_type}, context[1]) or {}
        except Exception as exc:
            logger("###FENtastic: Ratings request failed (%s)" % type(exc).__name__, 2)
        finally:
            try:
                if api is not None:
                    api.dbcon.close()
            except Exception:
                logger("###FENtastic: Ratings database close failed", 2)
            finally:
                self.results.put((context, result))


logger("###FENtastic: Ratings Service Started (MDBList current API, TMDb first)", 1)
ratings_service = RatingsService()
try:
    Thread(target=monitor_tab_delay, args=(xbmc.Monitor(),), daemon=True).start()
except RuntimeError:
    logger("###FENtastic: Tab delay monitor could not start; using instant loading", 2)
try:
    from modules.confluence_widgets import monitor_confluence_widgets
    Thread(target=monitor_confluence_widgets, args=(xbmc.Monitor(),), daemon=True).start()
except (ImportError, RuntimeError):
    logger("###FENtastic: Confluence widget selector could not start", 2)
try:
    ratings_service.listitem_monitor()
finally:
    ratings_service.window(10000).clearProperty("fentastic.rating_tmdb_ready")
    logger("###FENtastic: RatingsService Finished", 1)
