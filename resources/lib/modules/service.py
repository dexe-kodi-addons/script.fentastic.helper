import xbmc, xbmcgui
from threading import Thread
from queue import Queue, Empty
from time import monotonic
from modules.MDbList import MDbListAPI
import json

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
        self.retry_after = 0
        self.paused = False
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
            if not api_key:
                self.waitForAbort(10)
                continue
            if not self.get_visibility(
                "Window.IsVisible(videos) | Window.IsVisible(home) | Window.IsVisible(1121)"
            ):
                self.waitForAbort(2)
                continue
            if self.get_visibility("Container.Scrolling"):
                self.waitForAbort(0.2)
                continue
            if self.get_visibility("Skin.HasSetting(TrailerPlaying)"):
                self.waitForAbort(3)
                while xbmc.Player().isPlaying():
                    if self.waitForAbort(0.5):
                        break
                xbmc.executebuiltin("Skin.ToggleSetting(TrailerPlaying)")
                self.waitForAbort(0.2)
                continue
            window_id = self.get_window_id()
            window = self.window(window_id)
            imdb_id = self.get_infolabel("ListItem.IMDBNumber")
            context = (window_id, api_key, imdb_id)
            if context != self.last_context:
                self.last_context = context
                self.last_set_imdb_id = None
                self.retry_after = 0
                self.apply_ratings(window, {})

            # Only the monitor publishes ratings to the currently focused item.
            try:
                request, result = self.results.get_nowait()
            except Empty:
                pass
            else:
                self.pending = None
                if request[1] == api_key and result:
                    self.window(request[0]).setProperty(
                        f"fentastic.cachedRatings.{request[2]}", json.dumps(result)
                    )
                if request == context:
                    if result:
                        self.apply_ratings(window, result)
                        self.last_set_imdb_id = imdb_id
                    else:
                        self.retry_after = monotonic() + 30

            if imdb_id and imdb_id.startswith("tt") and imdb_id != self.last_set_imdb_id:
                cached = window.getProperty(f"fentastic.cachedRatings.{imdb_id}")
                if cached:
                    try:
                        self.apply_ratings(window, json.loads(cached))
                        self.last_set_imdb_id = imdb_id
                    except (ValueError, TypeError, AttributeError):
                        window.clearProperty(f"fentastic.cachedRatings.{imdb_id}")
                elif self.pending is None and monotonic() >= self.retry_after:
                    self.pending = context
                    Thread(target=self.set_ratings, args=(context,), daemon=True).start()
            self.waitForAbort(0.2)

    def apply_ratings(self, window, result):
        for key, value in {**empty_ratings, **result}.items():
            window.setProperty("fentastic.%s" % key, value)

    def set_ratings(self, context):
        api = None
        result = {}
        try:
            api = self.mdblist_api()
            result = api.fetch_info({"imdb_id": context[2]}, context[1]) or {}
        except Exception:
            logger("###FENtastic: Ratings request failed", 2)
        finally:
            if api is not None:
                api.dbcon.close()
            self.results.put((context, result))


logger("###FENtastic: Ratings Service Started", 1)
RatingsService().listitem_monitor()
logger("###FENtastic: RatingsService Finished", 1)
