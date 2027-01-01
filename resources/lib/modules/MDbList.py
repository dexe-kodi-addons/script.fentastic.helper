import xbmc, xbmcgui, xbmcvfs
import datetime as dt
import sqlite3 as database
import time
import requests
import json
import re
import uuid
from queue import LifoQueue, Empty, Full
from threading import Lock

# logger = xbmc.log
settings_path = xbmcvfs.translatePath(
    "special://profile/addon_data/script.fentastic.helper/"
)
ratings_database_path = xbmcvfs.translatePath(
    "special://profile/addon_data/script.fentastic.helper/ratings_cache.db"
)
CACHE_INVALIDATION = "fentastic.ratings_cache_generation"
IMAGE_PATH = "special://skin/resources/rating_images/"


def make_session(url="https://"):
    session = requests.Session()
    session.mount(url, requests.adapters.HTTPAdapter(pool_maxsize=4))
    return session


# Reuse HTTP connections without sharing any Session between concurrent
# requests. A worker leases the Session exclusively until API.close().
_session_pool = LifoQueue(maxsize=4)


def acquire_session():
    try:
        return _session_pool.get_nowait()
    except Empty:
        return make_session()


def release_session(session):
    try:
        _session_pool.put_nowait(session)
    except Full:
        session.close()


api_url = "https://api.mdblist.com/%s/%s/%s/"
batch_url = "https://api.mdblist.com/%s/%s/"
# Keep batches modest even when a user has unlimited widget lengths.
BATCH_SIZE = 40
batch_unavailable_until = {}


class BatchUnavailable(Exception):
    """The media batch endpoint is unavailable; use the single-title path."""

# Versioned keys bypass earlier legacy/negative results without deleting the database.
CACHE_VERSION = "api3"
rate_limit_until = {}
_rate_limit_lock = Lock()
RATING_KEYS = ("metascore", "tomatoMeter", "tomatoUserMeter", "imdbRating", "popularRating", "tmdbRating")

def lookup_log(message):
    xbmc.log("###FENtastic: MDBList " + message, xbmc.LOGDEBUG)


def lookup_candidates(lookup):
    imdb_id, media_type, tmdb_id = lookup
    typed = media_type in ("movie", "show")
    valid_tmdb = typed and re.fullmatch(r"[1-9][0-9]*", tmdb_id or "")
    candidates = []
    if valid_tmdb:
        candidates.append(("tmdb", media_type, tmdb_id, tmdb_id))
    if re.fullmatch(r"tt[0-9]+", imdb_id or ""):
        for kind in ((media_type,) if typed else ("movie", "show")):
            candidates.append(("imdb", kind, imdb_id, tmdb_id if valid_tmdb else ""))
    return candidates


def candidate_cache_key(candidate):
    provider, kind, media_id, expected_tmdb = candidate
    key = f"{CACHE_VERSION}:{provider}:{kind}:{media_id}"
    if provider == "imdb" and expected_tmdb:
        key += f":tmdb:{expected_tmdb}"
    return key


def normalise_lookup(meta):
    return (str(meta.get("imdb_id") or ""), meta.get("media_type") or "",
            str(meta.get("tmdb_id") or ""))


class MDbListAPI:
    last_checked_imdb_id = None

    def __init__(self, cache_only=False):
        self.session = None
        if cache_only:
            # A cache-only reader is used by the monitor on focus changes.
            # It must never wait for internet requests or long SQLite locks.
            if not xbmcvfs.exists(ratings_database_path):
                raise database.OperationalError("Ratings cache not created")
            self.dbcon = database.connect(ratings_database_path, timeout=0.05)
            self.dbcur = self.dbcon.cursor()
        else:
            self.connect_database()

    def connect_database(self):
        if not xbmcvfs.exists(settings_path):
            xbmcvfs.mkdir(settings_path)
        self.dbcon = database.connect(ratings_database_path, timeout=60)
        try:
            self.dbcon.execute(
                """
            CREATE TABLE IF NOT EXISTS ratings (
                imdb_id TEXT PRIMARY KEY,
                ratings TEXT,
                last_updated TIMESTAMP
            );
            """
            )
            self.dbcon.execute(
                "CREATE TABLE IF NOT EXISTS ratings_generation "
                "(id INTEGER PRIMARY KEY CHECK (id = 1), generation INTEGER NOT NULL)"
            )
            self.dbcon.execute("INSERT OR IGNORE INTO ratings_generation VALUES (1, 0)")
            self.dbcon.commit()
            self.dbcur = self.dbcon.cursor()
        except Exception:
            self.dbcon.close()
            raise

    def close(self):
        try:
            self.dbcon.close()
        finally:
            if self.session is not None:
                release_session(self.session)
                self.session = None

    def datetime_workaround(self, data, str_format):
        try:
            datetime_object = dt.datetime.strptime(data, str_format)
        except:
            datetime_object = dt.datetime(*(time.strptime(data, str_format)[0:6]))
        return datetime_object

    def cache_generation(self):
        return self.dbcon.execute(
            "SELECT generation FROM ratings_generation WHERE id = 1"
        ).fetchone()[0]

    def insert_or_update_ratings(self, imdb_id, ratings, generation):
        return self.insert_or_update_many({imdb_id: ratings}, generation)

    def insert_or_update_many(self, entries, generation):
        # Cache an entire response in a single transaction. A clear during an
        # in-flight network request must not repopulate the cleared database.
        if not entries:
            return generation == self.cache_generation()
        with self.dbcon:
            self.dbcon.execute("BEGIN IMMEDIATE")
            if generation != self.cache_generation():
                return False
            now = dt.datetime.now()
            self.dbcur.executemany(
                "INSERT OR REPLACE INTO ratings (imdb_id, ratings, last_updated) VALUES (?, ?, ?)",
                [(key, json.dumps(value), now) for key, value in entries.items()],
            )
        return True

    def delete_all_ratings(self):
        with self.dbcon:
            self.dbcon.execute("BEGIN IMMEDIATE")
            self.dbcur.execute("DELETE FROM ratings")
            self.dbcur.execute("UPDATE ratings_generation SET generation = generation + 1 WHERE id = 1")
        # Window properties are shared by the RunScript and service interpreters.
        xbmcgui.Window(10000).setProperty(CACHE_INVALIDATION, uuid.uuid4().hex)
        dialog = xbmcgui.Dialog()
        dialog.ok("FENtastic", "All ratings have been cleared from the database.")

    def get_cached_info(self, imdb_id):
        self.dbcur.execute(
            "SELECT imdb_id, ratings, last_updated FROM ratings WHERE imdb_id=?",
            (imdb_id,),
        )
        entry = self.dbcur.fetchone()
        if entry:
            _, ratings_data, last_updated = entry
            try:
                ratings = json.loads(ratings_data)
                last_updated_date = self.datetime_workaround(
                    last_updated, "%Y-%m-%d %H:%M:%S.%f"
                )
                if not isinstance(ratings, dict):
                    return None
            except (ValueError, TypeError):
                return None
            ttl = dt.timedelta(days=7) if self.has_ratings(ratings) else dt.timedelta(hours=1)
            if dt.datetime.now() - last_updated_date < ttl:
                # Preserve existing cache entries while migrating old absolute
                # installation paths to the active skin's portable path.
                old_root = "special://home/addons/skin.fentastic/resources/rating_images/"
                for key, value in ratings.items():
                    if isinstance(value, str) and value.startswith(old_root):
                        ratings[key] = IMAGE_PATH + value[len(old_root):]
                return ratings
        return None

    @staticmethod
    def has_ratings(data):
        return any(data.get(key) for key in RATING_KEYS)

    def get_cached_lookup(self, lookup):
        """Read existing ratings only, never access the network."""
        candidates = lookup_candidates(lookup)
        if not candidates:
            return {}
        incomplete = False
        best = {}
        for candidate in candidates:
            data = self.get_cached_info(candidate_cache_key(candidate))
            if data is None:
                incomplete = True
            elif self.has_ratings(data):
                return data
            elif data and not best:
                best = data
        return None if incomplete else best

    def fetch_info(self, meta, api_key):
        lookup = normalise_lookup(meta)
        candidates = lookup_candidates(lookup)
        if not candidates or not api_key:
            return {}
        generation = self.cache_generation()
        cached = self.get_cached_lookup(lookup)
        if cached is not None:
            return cached
        best = {}
        for candidate in candidates:
            provider, kind, media_id, expected_tmdb = candidate
            if generation != self.cache_generation():
                return {}
            key = candidate_cache_key(candidate)
            data = self.get_cached_info(key)
            if data is None:
                try:
                    lookup_log("request provider=%s type=%s id=%s" % (provider, kind, media_id))
                    data = self.get_result(provider, kind, media_id, api_key, expected_tmdb)
                except requests.RequestException:
                    if best:
                        return best if generation == self.cache_generation() else {}
                    raise
                if not self.insert_or_update_ratings(key, data, generation):
                    return {}
            if self.has_ratings(data):
                return data if generation == self.cache_generation() else {}
            if data and not best:
                best = data
        return best if generation == self.cache_generation() else {}

    def fetch_batch(self, lookups, api_key, emit):
        """Warm widget titles using the typed MDBList media batch endpoint.

        Deliver disk hits and completed groups immediately. A missing row is
        not a confirmed single-title 404; do not persist it as a negative.
        Retain the TMDb-first / typed IMDb fallback order for each title.
        """
        generation = self.cache_generation()
        remaining = {}
        best = {}
        incomplete = set()
        for lookup in dict.fromkeys(lookups):
            cached = self.get_cached_lookup(lookup)
            if cached is not None:
                emit(lookup, cached, "ok")
            else:
                remaining[lookup] = lookup_candidates(lookup)
        while remaining:
            if generation != self.cache_generation():
                return
            groups = {}
            for lookup, candidates in list(remaining.items()):
                while candidates:
                    candidate = candidates[0]
                    data = self.get_cached_info(candidate_cache_key(candidate))
                    if data is None:
                        groups.setdefault(candidate[:2], []).append((lookup, candidate))
                        break
                    candidates.pop(0)
                    if self.has_ratings(data):
                        emit(lookup, data, "ok")
                        del remaining[lookup]
                        break
                    if data and not best.get(lookup):
                        best[lookup] = data
                else:
                    emit(lookup, best.get(lookup, {}),
                         "unconfirmed" if lookup in incomplete else "ok")
                    del remaining[lookup]
            for (provider, kind), items in groups.items():
                for offset in range(0, len(items), BATCH_SIZE):
                    if generation != self.cache_generation():
                        return
                    chunk = items[offset:offset + BATCH_SIZE]
                    ids = list(dict.fromkeys(candidate[2] for _, candidate in chunk))
                    payload = self.get_batch_result(provider, kind, ids, api_key)
                    entries = {}
                    completed = []
                    for lookup, candidate in chunk:
                        remaining[lookup].pop(0)
                        _, _, media_id, expected_tmdb = candidate
                        raw = payload.get(media_id)
                        # The batch route must identify each returned title. In
                        # particular, an IMDb fallback cannot resolve to a
                        # different TMDb movie/show sharing the same IMDb ID.
                        if (raw is None or
                                (provider == "imdb" and expected_tmdb and
                                 self.response_id(raw, "tmdb") != expected_tmdb)):
                            incomplete.add(lookup)
                            continue
                        try:
                            if not isinstance(raw.get("ratings"), list):
                                raise ValueError("Batch media response has no ratings list")
                            data = self.parse_ratings(raw)
                        except (ValueError, TypeError):
                            incomplete.add(lookup)
                            continue
                        entries[candidate_cache_key(candidate)] = data
                        # Validated aliases allow a title whose focused item
                        # exposes only the other ID to reuse the same result.
                        if self.has_ratings(data):
                            returned_imdb = self.response_id(raw, "imdb")
                            returned_tmdb = self.response_id(raw, "tmdb", allow_generic=provider == "tmdb")
                            if not re.fullmatch(r"[1-9][0-9]*", returned_tmdb):
                                returned_tmdb = ""
                            aliases = []
                            if re.fullmatch(r"tt[0-9]+", returned_imdb):
                                aliases.append(("imdb", kind, returned_imdb, returned_tmdb))
                                aliases.append(("imdb", kind, returned_imdb, ""))
                            if returned_tmdb:
                                aliases.append(("tmdb", kind, returned_tmdb, returned_tmdb))
                            for alias in aliases:
                                alias_key = candidate_cache_key(alias)
                                # Preserve a fresh single-title cache entry
                                # (it may include a trailer omitted in a batch).
                                existing = self.get_cached_info(alias_key)
                                if existing is None or not self.has_ratings(existing):
                                    entries.setdefault(alias_key, data)
                            completed.append((lookup, data))
                        elif data and not best.get(lookup):
                            best[lookup] = data
                    if not self.insert_or_update_many(entries, generation):
                        return
                    for lookup, data in completed:
                        emit(lookup, data, "ok")
                        del remaining[lookup]

    @staticmethod
    def response_id(data, provider, allow_generic=False):
        ids = data.get("ids") or {}
        values = [ids.get(provider)] if isinstance(ids, dict) else []
        values.extend((data.get(provider + "id"), data.get(provider + "_id")))
        values = {str(value) for value in values if value not in (None, "")}
        if len(values) == 1:
            return next(iter(values))
        # Do not trust a generic ID if explicitly named provider IDs conflict.
        if not values and allow_generic and provider == "tmdb" and data.get("id") is not None:
            return str(data["id"])
        return ""

    @staticmethod
    def response_kind(data):
        value = data.get("type") or data.get("mediatype") or data.get("media_type")
        return {"tvshow": "show", "tv": "show"}.get(value, value) if isinstance(value, str) else ""

    @staticmethod
    def handle_cooldown(response, api_key):
        if response.status_code == 429:
            try:
                delay = max(1, int(response.headers.get("Retry-After", "60")))
            except (ValueError, TypeError):
                delay = 60
        elif response.status_code in (401, 403):
            delay = 30
        else:
            return
        with _rate_limit_lock:
            rate_limit_until[api_key] = max(rate_limit_until.get(api_key, 0), time.monotonic() + delay)

    def get_batch_result(self, provider, media_type, media_ids, api_key):
        if time.monotonic() < rate_limit_until.get(api_key, 0):
            raise requests.HTTPError("MDBList API cooldown")
        if time.monotonic() < batch_unavailable_until.get(api_key, 0):
            raise BatchUnavailable()
        if self.session is None:
            self.session = acquire_session()
        body = {"ids": [int(value) if provider == "tmdb" else value for value in media_ids]}
        response = self.session.post(batch_url % (provider, media_type),
                                     params={"apikey": api_key}, json=body, timeout=(4, 10))
        with response:
            lookup_log("batch HTTP %s provider=%s type=%s count=%d" %
                       (response.status_code, provider, media_type, len(media_ids)))
            self.handle_cooldown(response, api_key)
            if response.status_code in (400, 404, 405, 413, 422, 501):
                batch_unavailable_until[api_key] = time.monotonic() + 300
                raise BatchUnavailable()
            response.raise_for_status()
            raw = response.json()
        if not isinstance(raw, list):
            # A rejected or unexpected batch format is not evidence that any
            # individual title is missing. Fall back to single-title requests.
            batch_unavailable_until[api_key] = time.monotonic() + 300
            raise BatchUnavailable()
        requested = set(media_ids)
        result = {}
        ambiguous = set()
        for item in raw:
            if not isinstance(item, dict) or item.get("error"):
                continue
            kind = self.response_kind(item)
            if kind and kind != media_type:
                continue
            identity = self.response_id(item, provider, allow_generic=provider == "tmdb")
            if identity not in requested or identity in ambiguous:
                continue
            if identity in result:
                # Ambiguous duplicate identity: confirm via the single route.
                result.pop(identity)
                ambiguous.add(identity)
            else:
                result[identity] = item
        return result

    def get_result(self, provider, media_type, media_id, api_key, expected_tmdb=""):
        if time.monotonic() < rate_limit_until.get(api_key, 0):
            raise requests.HTTPError("MDBList rate limit cooldown")
        # Each concurrent worker owns its own Session; requests.Session is
        # not shared across threads.
        if self.session is None:
            self.session = acquire_session()
        response = self.session.get(api_url % (provider, media_type, media_id),
                               params={"apikey": api_key}, timeout=(3, 8))
        with response:
            lookup_log("HTTP %s provider=%s type=%s id=%s" %
                       (response.status_code, provider, media_type, media_id))
            if response.status_code == 404:
                return {}
            self.handle_cooldown(response, api_key)
            if response.status_code != 200:
                response.raise_for_status()
                return {}
            json_data = response.json()
        if not isinstance(json_data, dict):
            raise ValueError("Invalid MDBList media response")
        if json_data.get("error"):
            raise ValueError("MDBList returned an error response")
        if self.response_kind(json_data) and self.response_kind(json_data) != media_type:
            lookup_log("response media type mismatch")
            return {}
        ids = json_data.get("ids") or {}
        if isinstance(ids, dict):
            returned_id = ids.get(provider)
            if returned_id and str(returned_id) != media_id:
                lookup_log("response provider ID mismatch")
                return {}
            returned_tmdb = ids.get("tmdb")
            if expected_tmdb and returned_tmdb and str(returned_tmdb) != expected_tmdb:
                lookup_log("response TMDb ID mismatch; ignoring alternative record")
                return {}
        return self.parse_ratings(json_data)

    @staticmethod
    def parse_ratings(json_data):
        ratings = json_data.get("ratings") or []
        if not isinstance(ratings, list):
            raise ValueError("Invalid MDBList ratings response")
        lookup_log("returned sources=%s" %
                   (",".join(str(r.get("source", "")) for r in ratings if isinstance(r, dict)) or "none"))
        data = {}
        for rating in ratings:
            if not isinstance(rating, dict):
                continue
            source = rating.get("source")
            value = rating.get("value")
            popular = rating.get("popular")
            try:
                if value is not None:
                    value = float(value)
                    if not 0 <= value <= (10 if source == "imdb" else 100):
                        value = None
                    elif value.is_integer():
                        value = int(value)
            except (ValueError, TypeError, OverflowError):
                value = None
            try:
                popular = int(popular) if popular is not None else None
                if popular is not None and popular < 1:
                    popular = None
            except (ValueError, TypeError, OverflowError):
                popular = None
            if source == "imdb":
                if value is not None:
                    data["imdbRating"] = str(float(value))
                    data["imdbImage"] = IMAGE_PATH + "imdb.png"
                    if popular is not None:
                        data["popularRating"] = "#" + str(popular)
                        if popular <= 10:
                            data["popularImage"] = IMAGE_PATH + "purpleflame.png"
                        elif 10 < popular <= 33:
                            data["popularImage"] = IMAGE_PATH + "pinkflame.png"
                        elif 33 < popular <= 66:
                            data["popularImage"] = IMAGE_PATH + "redflame.png"
                        elif 66 < popular <= 100:
                            data["popularImage"] = IMAGE_PATH + "blueflame.png"
                        else:
                            data["popularRating"] = ""
                            data["popularImage"] = ""
                    else:
                        data["popularRating"] = ""
                        data["popularImage"] = ""
                else:
                    data["imdbRating"] = ""
                    data["imdbImage"] = ""
                    data["popularRating"] = ""
                    data["popularImage"] = ""
            elif source == "metacritic":
                if value is not None:
                    data["metascore"] = str(value)
                    data["metascoreImage"] = IMAGE_PATH + "metacritic.png"
                else:
                    data["metascore"] = ""
                    data["metascoreImage"] = ""
            elif source == "tomatoes":
                if value is not None:
                    data["tomatoMeter"] = str(value)
                    if value > 74:
                        data["tomatoImage"] = IMAGE_PATH + "rtcertified.png"
                    elif value > 59:
                        data["tomatoImage"] = IMAGE_PATH + "rtfresh.png"
                    else:
                        data["tomatoImage"] = IMAGE_PATH + "rtrotten.png"
                else:
                    data["tomatoMeter"] = ""
                    data["tomatoImage"] = ""
            elif source in ("popcorn", "tomatoesaudience"):
                # Current MDBList responses use popcorn. Retain compatibility
                # with the older alias, but prefer a valid current score.
                if value is not None and (source == "popcorn" or not data.get("tomatoUserMeter")):
                    data["tomatoUserMeter"] = str(value)
                    if value > 59:
                        data["tomatoUserImage"] = IMAGE_PATH + "popcorn.png"
                    else:
                        data["tomatoUserImage"] = IMAGE_PATH + "popcorn_spilt.png"
            elif source == "tmdb":
                if value is not None:
                    data["tmdbRating"] = str(value / 10.0)
                    data["tmdbImage"] = IMAGE_PATH + "tmdb.png"
                else:
                    data["tmdbRating"] = ""
                    data["tmdbImage"] = ""
        trailer = json_data.get("trailer")
        if isinstance(trailer, str) and trailer:
            data["trailer"] = trailer
        return data


def play_trailer_in_window(play_url):
    list_item = xbmcgui.ListItem(path=play_url)
    xbmc.Player().play(play_url, list_item)


def selected_trailer_lookup():
    row = xbmc.getInfoLabel("Window.Property(fentastic.widget_rating_row)")
    prefixes = ("ListItem.",)
    if row.isdigit() and (xbmc.getCondVisibility("Control.HasFocus(%s)" % row) or
                          xbmc.getCondVisibility("Window.IsVisible(contextmenu)")):
        prefixes = ("Container(%s).ListItem." % row, "ListItem.")
    for prefix in prefixes:
        kind = xbmc.getInfoLabel(prefix + "DBtype").lower()
        if kind not in ("movie", "tvshow", "season", "episode"):
            continue
        imdb_id = ""
        for field in ("IMDBNumber", "UniqueID(imdb)"):
            value = xbmc.getInfoLabel(prefix + field)
            if re.fullmatch(r"tt[0-9]+", value or ""):
                imdb_id = value
                break
        tmdb_id = ""
        media_type = {"movie": "movie", "tvshow": "show"}.get(kind, "")
        if media_type:
            for field in ("UniqueID(tmdb)", "Property(tmdb_id)", "Property(tmdbid)"):
                value = xbmc.getInfoLabel(prefix + field)
                if re.fullmatch(r"[1-9][0-9]*", value or ""):
                    tmdb_id = value
                    break
        if imdb_id or tmdb_id:
            return imdb_id, media_type, tmdb_id
    return "", "", ""


def play_trailer():
    api_key = xbmc.getInfoLabel("Skin.String(mdblist_api_key)")
    if not api_key:
        return
    lookup = selected_trailer_lookup()
    imdb_id, kind, tmdb_id = lookup
    # A previous title's published trailer may briefly remain while focus moves.
    # Trust it only if the published identity matches the selected poster.
    matches = bool(imdb_id and imdb_id == xbmc.getInfoLabel("Window.Property(fentastic.rating_item)"))
    if tmdb_id and kind in ("movie", "show"):
        matches = matches or tmdb_id == xbmc.getInfoLabel("Window.Property(fentastic.rating_tmdb_%s)" % kind)
    trailer_url = xbmc.getInfoLabel("Window.Property(fentastic.trailer)") if matches else ""
    if not trailer_url and lookup_candidates(lookup):
        # Batch results may omit trailer metadata. Only perform a full
        # lookup when a user actually requests a trailer.
        api = None
        try:
            api = MDbListAPI()
            for provider, kind, media_id, expected in lookup_candidates(lookup):
                result = api.get_result(provider, kind, media_id, api_key, expected)
                trailer_url = result.get("trailer", "")
                if trailer_url:
                    break
        except Exception as exc:
            lookup_log("trailer lookup failed (%s)" % type(exc).__name__)
        finally:
            if api is not None:
                api.close()
        if lookup != selected_trailer_lookup():
            return
    if trailer_url:
        match = re.search(r"v=([a-zA-Z0-9_-]+)", trailer_url)
        if match:
            video_id = match.group(1)
            xbmc.executebuiltin("Skin.SetBool(TrailerPlaying)")
            play_url = "plugin://plugin.video.youtube/play/?video_id=" + video_id
            play_trailer_in_window(play_url)


def set_api_key():
    keyboard = xbmc.Keyboard("", "Enter MDbList API Key")
    keyboard.doModal()
    if keyboard.isConfirmed() and keyboard.getText():
        xbmc.executebuiltin(f"Skin.SetString(mdblist_api_key,{keyboard.getText()})")
        from modules.custom_actions import addon_icon
        xbmcgui.Dialog().notification('FENtastic Plus', 'mdblist API key set!', addon_icon, 3000)
