import xbmc, xbmcgui
import re
from threading import Thread
from queue import Queue, Empty
from time import monotonic
from modules.MDbList import (
    MDbListAPI, CACHE_INVALIDATION, rate_limit_until, batch_unavailable_until,
    BatchUnavailable, BATCH_SIZE, lookup_candidates,
)
from sqlite3 import Error as DatabaseError
from collections import OrderedDict, deque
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


# Home widget IDs follow cpath_maker.py (ten slots per section, plus
# the child container of a stacked widget). Include fixed native video rows.
HOME_WIDGET_BASES = {"movies": 19010, "tvshows": 22010,
                     "custom1": 23010, "custom2": 24010, "custom3": 25010,
                     "custom4": 26010, "custom5": 27010, "custom6": 28010}
HOME_NATIVE_ROWS = (14100, 29100, 29300, 4100, 7100, 7200, 7300,
                    7400, 7500, 7600, 8100, 8200, 8300, 8400, 8500, 8700,
                    11100, 11200, 12200, 12300, 12400, 12500, 12600,
                    13200, 13300, 13400, 13500, 13600, 15100, 15200,
                    16200, 16300, 16400, 16500, 16600, 17200)
SEARCH_WIDGET_ROWS = tuple(range(27011, 27023)) + tuple(
    row * 10 + 1 for row in range(27011, 27023))
MEDIA_TYPES = ("movie", "tvshow", "season", "episode")
MAX_CACHE = 4096
MAX_BACKGROUND_REQUESTS = 2
MAX_FOREGROUND_REQUESTS = 2  # second slot allows a new settled focus to bypass an obsolete request
MAX_REQUESTS = MAX_BACKGROUND_REQUESTS + MAX_FOREGROUND_REQUESTS
POLL_INTERVAL = 0.05
SCAN_INTERVAL = 0.25
SCAN_BATCH = 40
SCAN_TIME_BUDGET = 0.025
FOCUS_SETTLE = 0.25
# A batch of 40 titles is typically ready in one or two GUI scan passes.
# Keep the coalescing window short; never wait for a slow plugin to load
# other widgets before requesting the titles already available.
BATCH_COALESCE = 0.1
ROW_PROPERTY = "fentastic.widget_rating_row"
HOLD_PROPERTY = "fentastic.rating_context_ready"


class RatingsService(xbmc.Monitor):
    def __init__(self):
        xbmc.Monitor.__init__(self)
        self.mdblist_api = MDbListAPI
        self.last_publication = None
        self.pending = {}  # (key, generation, lookup) -> job ID
        self.active_jobs = {}  # job ID -> (background, requests)
        self.next_job_id = 0
        self.results = Queue()
        self.cache_reader = None
        self.last_disk_lookup = None
        self.disk_revision = 0
        self.focus_target = None
        self.focus_since = 0
        self.unconfirmed = set()
        self.batch_ready_at = 0
        self.ratings_cache = OrderedDict()
        self.cache_api_key = None
        self.cache_generation = None
        self.retry_after = 0
        self.prefetch_queue = OrderedDict()
        self.scan_rows = ()
        self.scan_positions = deque()
        self.scan_after = 0
        self.scan_window = None
        self.rescan_after = 0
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
        home = self.window(10000)
        home.setProperty("fentastic.rating_tmdb_ready", "true")
        home.clearProperty(ROW_PROPERTY)
        home.clearProperty(HOLD_PROPERTY)
        while not self.abortRequested():
            if self.paused:
                self.waitForAbort(2)
                continue
            if xbmc.getSkinDir() != "skin.fentastic":
                self.waitForAbort(15)
                continue
            api_key = self.read_label("Skin.String(mdblist_api_key)")
            generation = home.getProperty(CACHE_INVALIDATION)
            window_id = self.get_window_id()
            if (api_key, generation) != (self.cache_api_key, self.cache_generation):
                self.ratings_cache.clear()
                self.unconfirmed.clear()
                self.close_cache_reader()
                self.focus_target = None
                self.reset_scan()
                self.cache_api_key, self.cache_generation = api_key, generation
                self.last_publication = None
                self.retry_after = 0
                for wid in (10000, 10025, 11121):
                    try:
                        window = self.window(wid)
                        window.clearProperty(HOLD_PROPERTY)
                        window.clearProperty(ROW_PROPERTY)
                        self.apply_ratings(window, {})
                    except (RuntimeError, ValueError, SystemError):
                        # Custom windows can be absent until the skin loads.
                        pass
            self.collect_results(api_key, generation)
            if not api_key:
                self.waitForAbort(2)
                continue
            # ContextMenu is a modal dialog over the media window. Use the
            # previous widget's explicit container, never the dialog ListItem.
            context_menu = self.get_visibility("Window.IsVisible(contextmenu)")
            if context_menu:
                if self.get_visibility("Window.IsVisible(home)"):
                    window_id = 10000
                elif self.get_visibility("Window.IsVisible(1121)"):
                    window_id = 11121
                else:
                    self.waitForAbort(POLL_INTERVAL)
                    continue
            if (window_id not in (10000, 10025, 11121, 1121) or
                    not self.get_visibility("Window.IsVisible(home) | Window.IsVisible(videos) | Window.IsVisible(1121)")):
                self.reset_scan()
                self.last_publication = None
                self.waitForAbort(0.5)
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
                continue

            try:
                window = self.window(window_id)
            except (RuntimeError, ValueError, SystemError):
                self.waitForAbort(0.2)
                continue
            widget_window = window_id in (10000, 11121, 1121)
            # Keep the original scroll debounce in the full video library;
            # background prefetch is a widget feature, not a library crawl.
            if not widget_window and self.get_visibility("Container.Scrolling"):
                self.waitForAbort(0.2)
                continue
            confluence = window_id == 10000 and self.get_visibility("Skin.HasSetting(ConfluenceLookFeel)")
            if context_menu:
                held_row = window.getProperty(ROW_PROPERTY)
                if not held_row.isdigit():
                    self.waitForAbort(POLL_INTERVAL)
                    continue
                row = int(held_row)
            else:
                row = self.focused_row(window) if widget_window else None
            if confluence and row not in (8110, 8122):
                row = next((cid for cid in (8110, 8122)
                            if not context_menu and self.get_visibility("Control.HasFocus(%d)" % cid)), None)
            prefix = "Container(%d).ListItem." % row if row is not None else "ListItem."
            # Explicit container IDs avoid ambiguous ListItem labels on Home.
            # Fall back to the native selected item where add-ons expose IMDb
            # only via the video tag (Confluence).
            lookup = ("", "", "")
            prefer_tmdb_marker = False
            if (row is not None and not context_menu and
                    self.read_label(prefix + "DBtype").lower() not in MEDIA_TYPES and
                    self.read_label("ListItem.DBtype").lower() in MEDIA_TYPES):
                prefix = "ListItem."
            if not widget_window or row is not None:
                if (self.read_label(prefix + "DBtype").lower() in MEDIA_TYPES
                        and not self.get_visibility(prefix + "IsParentFolder")
                        and not self.get_visibility(prefix + "IsCollection")):
                    lookup = self.lookup_ids((prefix,))
                    if not context_menu and prefix != "ListItem." and not (lookup[0] or lookup[2]):
                        lookup = self.lookup_ids(("ListItem.",))
                    if row in (8110, 8122) and not lookup[0]:
                        prefer_tmdb_marker = bool(lookup[2])
                        lookup = (self.confluence_imdb_id(row, window), lookup[1], lookup[2])
            imdb_id, media_type, tmdb_id = lookup
            marker = tmdb_id if prefer_tmdb_marker else imdb_id or tmdb_id
            marker_type = "imdb" if imdb_id and not prefer_tmdb_marker else media_type
            if context_menu and not marker:
                # Some providers cannot expose the underlying selected item
                # through the modal. Keep the last validated publication.
                self.waitForAbort(POLL_INTERVAL)
                continue
            row_value = str(row) if row is not None and marker else ""
            if window.getProperty(ROW_PROPERTY) != row_value:
                window.clearProperty(HOLD_PROPERTY)
                window.setProperty(ROW_PROPERTY, row_value)

            # Publish a cache hit directly, without first blanking the values.
            # The skin checks title identity, so a previous item's scores are
            # never shown for a new item while that item is still loading.
            publication = (window_id, row, lookup, marker_type, marker)
            focus_target = (window_id, row, lookup)
            if focus_target != self.focus_target:
                self.focus_target = focus_target
                self.focus_since = monotonic()
            cached = self.cached_ratings(lookup)
            disk_check = (lookup, self.disk_revision)
            if marker and cached is None and disk_check != self.last_disk_lookup:
                self.last_disk_lookup = disk_check
                cached = self.read_disk_cache(lookup)
                if cached is not None:
                    self.store_ratings(lookup, cached, "ok")
            if marker and lookup in self.prefetch_queue:
                self.prefetch_queue.move_to_end(lookup, last=False)
            marker_prop = self.marker_property(marker_type)
            if marker and cached is not None:
                published = (publication, cached)
                # The same title can appear in several widgets. If its score
                # and marker are already published in this window, keep them.
                previous = self.last_publication
                if (previous is None or previous[0][0] != window_id or
                        previous[1] != cached or window.getProperty(marker_prop) != marker):
                    self.apply_ratings(window, cached, marker, marker_type)
                self.last_publication = published
                if window.getProperty(HOLD_PROPERTY) != "true":
                    window.setProperty(HOLD_PROPERTY, "true")
            else:
                if window.getProperty(HOLD_PROPERTY):
                    window.clearProperty(HOLD_PROPERTY)
                if self.last_publication != (publication, None):
                    # Keep the hidden values intact but invalidate their identity
                    # (and trailer) until the next item's data is ready.
                    self.invalidate_publication(window)
                    self.last_publication = (publication, None)
            # A fast-scroll selection does not start its own network request.
            # If the user stops on an uncached card, its lookup gets the
            # reserved foreground slot, rather than waiting behind a FIFO of
            # previously skipped titles. A running batch already containing it
            # will deliver its result without a duplicate request.
            prefetch_enabled = (not context_menu and widget_window and
                                self.get_visibility("Skin.HasSetting(ratings.widget.mdblist) | Skin.HasSetting(ratings.info.mdblist)"))
            if prefetch_enabled:
                self.scan_widgets(window_id, confluence, row)
                # Move the selected poster to the front of any batch that has
                # not been submitted yet.
                if marker and lookup in self.prefetch_queue:
                    self.prefetch_queue.move_to_end(lookup, last=False)
                self.dispatch_prefetch(api_key, generation, lookup if marker else None)
            elif not context_menu:
                self.reset_scan()
            if (marker and (cached is None or lookup in self.unconfirmed)
                    and monotonic() - self.focus_since >= (FOCUS_SETTLE if widget_window else 0)
                    and (api_key, generation, lookup) not in self.pending):
                self.start_request(lookup, api_key, generation, background=False)
            self.waitForAbort(POLL_INTERVAL)

    def focused_row(self, window):
        try:
            row = window.getFocusId()
            if row > 0:
                return row
        except (RuntimeError, AttributeError, SystemError, TypeError):
            pass
        return None

    def reset_scan(self):
        self.prefetch_queue.clear()
        self.scan_rows = ()
        self.scan_positions.clear()
        self.scan_after = 0
        self.scan_window = None
        self.rescan_after = 0
        self.batch_ready_at = 0

    def scan_widgets(self, window_id, confluence, focused_row):
        now = monotonic()
        if window_id != self.scan_window:
            self.reset_scan()
            self.scan_window = window_id
        if now >= self.scan_after:
            # Active generated widget rows can already contain items below the
            # screen. Do not restrict prefetch to controls currently onscreen.
            active_section_rows = False
            if confluence:
                candidates = (8110, 8122)
            elif window_id == 10000:
                section = (self.window(10000).getProperty("fentastic.cinema_section")
                           if self.get_visibility("Skin.HasSetting(CinemaLookFeel)")
                           else self.read_label("Container(9000).ListItem.Property(id)"))
                base = HOME_WIDGET_BASES.get(section)
                if base:
                    active_section_rows = True
                    ids = tuple(base + slot for slot in range(1, 11))
                    candidates = ids + tuple(row * 10 + 1 for row in ids)
                else:
                    candidates = HOME_NATIVE_ROWS
                # Touch or custom navigation may focus a different loaded row.
                if focused_row and focused_row not in candidates:
                    candidates += (focused_row,)
            else:
                candidates = SEARCH_WIDGET_ROWS
            rows = []
            for row in candidates:
                if not active_section_rows and row != focused_row and not self.get_visibility(
                        "Control.IsVisible(%d)" % row):
                    continue
                count = self.read_label("Container(%d).NumItems" % row)
                if count.isdigit() and int(count) > 0:
                    count = int(count)
                    first = "Container(%d).ListItemAbsolute(0)." % row
                    last = "Container(%d).ListItemAbsolute(%d)." % (row, count - 1)
                    row_window = self.window(window_id)
                    # Detect changed tab/stack source or same-sized list
                    # replacement promptly, even while posters are appearing.
                    source = (row_window.getProperty("fentastic.widgettab.%d.selected" % row),
                              row_window.getProperty("fentastic.%d.path" % (row // 10)) if row % 10 == 1 else "",
                              self.read_label(first + "Label"), self.read_label(last + "Label"))
                    rows.append((row, count, source))
            rows.sort(key=lambda item: item[0] != focused_row)
            signature = tuple(sorted(rows))
            if signature != self.scan_rows:
                self.scan_rows = signature
                self.scan_positions.clear()
                self.prefetch_queue.clear()
                self.batch_ready_at = 0
                self.rescan_after = 0
            if not self.scan_positions and now >= self.rescan_after:
                self.scan_positions.extend((row, 0, count) for row, count, _ in rows)
                self.rescan_after = now + 15
            self.scan_after = now + SCAN_INTERVAL
        # Process up to SCAN_BATCH *items*, not the number of rows.
        # The old loop only scanned one poster per row in each pass.
        scan_started = monotonic()
        for _ in range(SCAN_BATCH):
            if not self.scan_positions or monotonic() - scan_started > SCAN_TIME_BUDGET:
                break
            row, index, count = self.scan_positions.popleft()
            prefix = "Container(%d).ListItemAbsolute(%d)." % (row, index)
            kind = self.read_label(prefix + "DBtype").lower()
            if (kind in MEDIA_TYPES and not self.get_visibility(prefix + "IsParentFolder")
                    and not self.get_visibility(prefix + "IsCollection")):
                lookup = self.lookup_ids((prefix,), known_dbtype=kind)
                if (lookup[0] or lookup[2]) and self.cached_ratings(lookup) is None:
                    if (self.cache_api_key, self.cache_generation, lookup) not in self.pending:
                        self.queue_prefetch(lookup)
            if index + 1 < count:
                self.scan_positions.append((row, index + 1, count))
        # Bound queued work on unusually large/unlimited widgets; subsequent
        # scans pick up the remainder as earlier entries are processed.
        while len(self.prefetch_queue) > MAX_CACHE:
            self.prefetch_queue.popitem(last=True)

    def queue_prefetch(self, lookup, priority=False):
        if not self.prefetch_queue:
            self.batch_ready_at = monotonic() + BATCH_COALESCE
        self.prefetch_queue.setdefault(lookup, None)
        if priority:
            self.prefetch_queue.move_to_end(lookup, last=False)

    def close_cache_reader(self):
        if self.cache_reader is not None:
            try:
                self.cache_reader.close()
            except Exception:
                pass
            self.cache_reader = None
        self.last_disk_lookup = None

    def read_disk_cache(self, lookup):
        try:
            if self.cache_reader is None:
                self.cache_reader = self.mdblist_api(cache_only=True)
            return self.cache_reader.get_cached_lookup(lookup)
        except (DatabaseError, OSError, RuntimeError):
            self.close_cache_reader()
            # Avoid reopening a not-yet-created cache on every polling tick.
            self.last_disk_lookup = (lookup, self.disk_revision)
            return None

    def cached_ratings(self, lookup):
        entry = self.ratings_cache.get(lookup)
        if entry is None:
            return None
        expires, result = entry
        if monotonic() >= expires:
            del self.ratings_cache[lookup]
            self.unconfirmed.discard(lookup)
            return None
        self.ratings_cache.move_to_end(lookup)
        return result

    def store_ratings(self, lookup, result, status):
        if status == "unconfirmed":
            self.unconfirmed.add(lookup)
        else:
            self.unconfirmed.discard(lookup)
        # A transport or partial batch failure is not a persistent miss.
        ttl = 5 if status == "failed" else 90 if status == "unconfirmed" else 1800 if self.has_provider_ratings(result) else 300
        self.ratings_cache[lookup] = (monotonic() + ttl, result)
        self.ratings_cache.move_to_end(lookup)
        while len(self.ratings_cache) > MAX_CACHE:
            evicted, _ = self.ratings_cache.popitem(last=False)
            self.unconfirmed.discard(evicted)

    def collect_results(self, api_key, generation):
        while True:
            try:
                job_id, request, result, status = self.results.get_nowait()
            except Empty:
                return
            if status == "done":
                self.active_jobs.pop(job_id, None)
                continue
            if self.pending.get(request) == job_id:
                self.pending.pop(request, None)
            key, revision, lookup = request
            if (key, revision) != (api_key, generation):
                continue
            if status == "retry":
                # Batch route unavailable. Re-read the current loaded rows
                # rather than queueing stale items from an inactive tab.
                self.scan_rows = ()
                self.scan_positions.clear()
                self.prefetch_queue.clear()
                self.scan_after = 0
                self.rescan_after = 0
                continue
            if status == "failed":
                # Throttle background retries, but independent focused disk
                # hits and the latest foreground request are not blocked.
                self.retry_after = max(self.retry_after, monotonic() + 3)
                result = {}
            self.store_ratings(lookup, result, status)
            if status in ("ok", "unconfirmed"):
                # Another row's lookup may have populated a verified provider
                # alias on disk for the current selection.
                self.disk_revision += 1

    def job_count(self, background):
        return sum(job[0] == background for job in self.active_jobs.values())

    def start_request(self, lookup, api_key, generation, background):
        return self.start_job([lookup], api_key, generation, background, use_batch=False)

    def start_job(self, lookups, api_key, generation, background, use_batch):
        if len(self.active_jobs) >= MAX_REQUESTS:
            return False
        if self.job_count(background) >= (MAX_BACKGROUND_REQUESTS if background else MAX_FOREGROUND_REQUESTS):
            return False
        if monotonic() < rate_limit_until.get(api_key, 0):
            return False
        if background and monotonic() < self.retry_after:
            return False
        requests = tuple((api_key, generation, lookup) for lookup in dict.fromkeys(lookups)
                         if (api_key, generation, lookup) not in self.pending)
        if not requests:
            return False
        self.next_job_id += 1
        job_id = self.next_job_id
        self.active_jobs[job_id] = (background, requests)
        for request in requests:
            self.pending[request] = job_id
        try:
            Thread(target=self.set_ratings, args=(job_id, requests, use_batch), daemon=True).start()
        except RuntimeError:
            self.active_jobs.pop(job_id, None)
            for request in requests:
                self.pending.pop(request, None)
            self.retry_after = monotonic() + 3
            return False
        return True

    def dispatch_prefetch(self, api_key, generation, focused=None):
        if monotonic() < max(self.retry_after, rate_limit_until.get(api_key, 0)):
            return
        if self.scan_positions and len(self.prefetch_queue) < BATCH_SIZE and monotonic() < self.batch_ready_at:
            return
        use_batch = monotonic() >= batch_unavailable_until.get(api_key, 0)
        size = BATCH_SIZE if use_batch else 1
        if focused in self.prefetch_queue:
            self.prefetch_queue.move_to_end(focused, last=False)
        while self.prefetch_queue and len(self.active_jobs) < MAX_REQUESTS and self.job_count(True) < MAX_BACKGROUND_REQUESTS:
            # Keep each initial batch homogeneous (provider and media type),
            # so it is usually a single HTTP request rather than one request
            # per provider/type. Preserve the current focus's queue priority.
            batch = []
            group = None
            for lookup in list(self.prefetch_queue):
                if self.cached_ratings(lookup) is not None or (api_key, generation, lookup) in self.pending:
                    self.prefetch_queue.pop(lookup, None)
                    continue
                candidates = lookup_candidates(lookup)
                if not candidates:
                    self.prefetch_queue.pop(lookup, None)
                    continue
                primary = candidates[0][:2]
                if group is None:
                    group = primary
                if primary != group:
                    continue
                batch.append(lookup)
                if len(batch) >= size:
                    break
            if not batch:
                break
            if not self.start_job(batch, api_key, generation, background=True, use_batch=use_batch):
                break
            for lookup in batch:
                self.prefetch_queue.pop(lookup, None)

    def read_label(self, label):
        try:
            value = self.get_infolabel(label)
        except (RuntimeError, SystemError, AttributeError, TypeError):
            return ""
        return value if isinstance(value, str) else ""

    def lookup_ids(self, prefixes, known_dbtype=None):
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
                known_dbtype or self.read_label(prefix + "DBtype").lower())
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

    @staticmethod
    def invalidate_publication(window):
        for key in ("fentastic.rating_item", "fentastic.rating_tmdb_movie",
                    "fentastic.rating_tmdb_show", "fentastic.rating_media_type",
                    "fentastic.trailer", HOLD_PROPERTY):
            if window.getProperty(key):
                window.clearProperty(key)

    def apply_ratings(self, window, result, identity="", media_type=""):
        # Invalidate markers before replacing values, then commit the new
        # identity. This prevents any mismatched title/score during updates.
        self.invalidate_publication(window)
        for key, value in {**empty_ratings, **result}.items():
            property_name = "fentastic.%s" % key
            if window.getProperty(property_name) != value:
                window.setProperty(property_name, value)
        if identity:
            window.setProperty(self.marker_property(media_type), identity)

    def set_ratings(self, job_id, requests, use_batch):
        api = None
        remaining = {request[2]: request for request in requests}
        api_key, generation, _ = requests[0]
        status = "failed"

        def emit(lookup, result, result_status):
            request = remaining.pop(lookup, None)
            if request is not None:
                self.results.put((job_id, request, result, result_status))

        try:
            if generation != self.window(10000).getProperty(CACHE_INVALIDATION):
                return
            api = self.mdblist_api()
            if use_batch:
                api.fetch_batch(list(remaining), api_key, emit)
            else:
                # Single-title foreground lookup is always the latest settled
                # selection, or one bounded fallback when batch is unavailable.
                lookup = requests[0][2]
                imdb_id, media_type, tmdb_id = lookup
                result = api.fetch_info({"imdb_id": imdb_id, "tmdb_id": tmdb_id,
                                         "media_type": media_type}, api_key) or {}
                emit(lookup, result, "ok")
        except BatchUnavailable:
            status = "retry"
            logger("###FENtastic: MDBList batch unavailable; using single-title fallback", 2)
        except Exception as exc:
            logger("###FENtastic: Ratings request failed (%s)" % type(exc).__name__, 2)
        finally:
            try:
                if api is not None:
                    api.close()
            except Exception:
                logger("###FENtastic: Ratings database close failed", 2)
            finally:
                for lookup in list(remaining):
                    emit(lookup, {}, status)
                self.results.put((job_id, None, None, "done"))


logger("###FENtastic: Ratings Service Started (MDBList batch prefetch, TMDb first)", 1)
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
    ratings_service.close_cache_reader()
    ratings_service.window(10000).clearProperty("fentastic.rating_tmdb_ready")
    ratings_service.window(10000).clearProperty(ROW_PROPERTY)
    ratings_service.window(10000).clearProperty(HOLD_PROPERTY)
    logger("###FENtastic: RatingsService Finished", 1)
