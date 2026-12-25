import xbmc, xbmcgui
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
        self.last_set_imdb_id = None
        self.last_context = None
        self.pending = None
        self.results = Queue()
        self.ratings_cache = OrderedDict()
        self.cache_api_key = None
        self.cache_generation = None
        self.retry_after = 0
        self.paused = False
        self.last_confluence_diagnostic = None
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
                self.last_set_imdb_id = None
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
            if focused_row is not None:
                imdb_id = self.confluence_imdb_id(focused_row, window)
            elif confluence_home:
                # A selector, category, main menu or shortcut is focused.
                # Clear Home media ratings rather than reuse a previous item.
                imdb_id = ""
            else:
                if self.get_visibility("Container.Scrolling"):
                    self.waitForAbort(0.2)
                    continue
                imdb_id = self.get_infolabel("ListItem.IMDBNumber")
            context = (window_id, api_key, imdb_id, generation)
            if context != self.last_context:
                self.last_context = context
                self.last_set_imdb_id = None
                self.retry_after = monotonic() + 0.2 if focused_row is not None else 0
                self.apply_ratings(window, {})
            diagnostic = (focused_row, imdb_id) if (focused_row is not None and
                          self.get_visibility("Skin.HasSetting(ratings.info.mdblist)")) else None
            if diagnostic != self.last_confluence_diagnostic:
                self.last_confluence_diagnostic = diagnostic
                if diagnostic:
                    logger("###FENtastic: Confluence MDBList row %d, IMDb ID %s" %
                           (focused_row, "available" if imdb_id else "missing"), xbmc.LOGDEBUG)

            # Only the monitor publishes ratings to the currently focused item.
            try:
                request, result = self.results.get_nowait()
            except Empty:
                pass
            else:
                self.pending = None
                if request[1] == api_key and request[3] == generation and result:
                    self.ratings_cache[request[2]] = result
                    self.ratings_cache.move_to_end(request[2])
                    if len(self.ratings_cache) > 128:
                        self.ratings_cache.popitem(last=False)
                if request == context:
                    if result:
                        self.apply_ratings(window, result, imdb_id)
                        self.last_set_imdb_id = imdb_id
                    else:
                        self.retry_after = monotonic() + 30
                    if focused_row is not None and self.get_visibility("Skin.HasSetting(ratings.info.mdblist)"):
                        logger("###FENtastic: Confluence MDBList result: %s" %
                               ("ratings returned" if self.has_provider_ratings(result) else "no provider ratings"),
                               xbmc.LOGDEBUG)

            # ReloadSkin may recreate Home and clear its properties without
            # changing the focused IMDb ID. Restore the cached publication.
            needs_publish = (imdb_id != self.last_set_imdb_id or
                             (focused_row is not None and
                              window.getProperty("fentastic.rating_item") != imdb_id))
            if imdb_id and imdb_id.startswith("tt") and needs_publish:
                cached = self.ratings_cache.get(imdb_id)
                if cached:
                    self.ratings_cache.move_to_end(imdb_id)
                    self.apply_ratings(window, cached, imdb_id)
                    self.last_set_imdb_id = imdb_id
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

    def confluence_imdb_id(self, row, window):
        # Use the native row's ID when possible, then try the focused ListItem.
        # Some add-ons attach the IMDb ID only to the native video info tag.
        for prefix in ("Container(%d).ListItem." % row, "ListItem."):
            for field in ("IMDBNumber", "UniqueID(imdb)"):
                imdb_id = self.get_infolabel(prefix + field)
                if imdb_id and imdb_id.startswith("tt"):
                    return imdb_id
        try:
            item = window.getControl(row).getSelectedItem()
            tag = item.getVideoInfoTag()
        except (AttributeError, RuntimeError, SystemError, TypeError):
            return ""
        for getter, args in (("getUniqueID", ("imdb",)), ("getIMDBNumber", ())):
            try:
                imdb_id = getattr(tag, getter)(*args)
                if isinstance(imdb_id, str) and imdb_id.startswith("tt"):
                    return imdb_id
            except (AttributeError, RuntimeError, SystemError, TypeError):
                pass
        return ""

    @staticmethod
    def has_provider_ratings(result):
        return any(result.get(k) for k in ("metascore", "tomatoMeter", "tomatoUserMeter",
                                           "imdbRating", "popularRating", "tmdbRating"))

    def apply_ratings(self, window, result, imdb_id=""):
        # Clear the publication marker before changing ratings. The marker
        # lets the monitor restore cached Home ratings after a skin reload.
        identity = imdb_id if result else ""
        if window.getProperty("fentastic.rating_item"):
            window.clearProperty("fentastic.rating_item")
        for key, value in {**empty_ratings, **result}.items():
            property_name = "fentastic.%s" % key
            if window.getProperty(property_name) != value:
                window.setProperty(property_name, value)
        if identity:
            window.setProperty("fentastic.rating_item", identity)

    def set_ratings(self, context):
        api = None
        result = {}
        try:
            if context[3] != self.window(10000).getProperty(CACHE_INVALIDATION):
                return
            api = self.mdblist_api()
            result = api.fetch_info({"imdb_id": context[2]}, context[1]) or {}
        except Exception:
            logger("###FENtastic: Ratings request failed", 2)
        finally:
            try:
                if api is not None:
                    api.dbcon.close()
            except Exception:
                logger("###FENtastic: Ratings database close failed", 2)
            finally:
                self.results.put((context, result))


logger("###FENtastic: Ratings Service Started", 1)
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
ratings_service.listitem_monitor()
logger("###FENtastic: RatingsService Finished", 1)
