import xbmc, xbmcgui, xbmcvfs
import datetime as dt
import sqlite3 as database
import time
import requests
import json
import re
import uuid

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


api_url = "https://api.mdblist.com/%s/%s/%s/"
session = make_session("https://")
# Versioned keys bypass earlier legacy/negative results without deleting the database.
CACHE_VERSION = "api3"
rate_limit_until = {}
RATING_KEYS = ("metascore", "tomatoMeter", "tomatoUserMeter", "imdbRating", "popularRating", "tmdbRating")

def lookup_log(message):
    xbmc.log("###FENtastic: MDBList " + message, xbmc.LOGDEBUG)


class MDbListAPI:
    last_checked_imdb_id = None

    def __init__(self):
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
        self.dbcon.close()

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
        # A network request started before a clear must not repopulate the DB.
        # Check and write within one SQLite write transaction.
        with self.dbcon:
            self.dbcon.execute("BEGIN IMMEDIATE")
            if generation != self.cache_generation():
                return False
            ratings_data = json.dumps(ratings)
            self.dbcur.execute(
                """
                INSERT OR REPLACE INTO ratings (imdb_id, ratings, last_updated)
                VALUES (?, ?, ?)
                """,
                (imdb_id, ratings_data, dt.datetime.now()),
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

    def fetch_info(self, meta, api_key):
        imdb_id = str(meta.get("imdb_id") or "")
        tmdb_id = str(meta.get("tmdb_id") or "")
        media_type = meta.get("media_type")
        # TMDb IDs identify the specific movie/show record. IMDb is the
        # alternative, and unknown media types use explicit typed IMDb lookups.
        # Never use a numeric TMDb ID without knowing its media type.
        lookups = []
        if media_type in ("movie", "show") and re.fullmatch(r"[1-9][0-9]*", tmdb_id):
            lookups.append(("tmdb", media_type, tmdb_id))
        if re.fullmatch(r"tt[0-9]+", imdb_id):
            kinds = (media_type,) if media_type in ("movie", "show") else ("movie", "show")
            lookups.extend(("imdb", kind, imdb_id) for kind in kinds)
        if not lookups or not api_key:
            return {}
        generation = self.cache_generation()
        best = {}
        for provider, kind, media_id in lookups:
            if generation != self.cache_generation():
                return {}
            # An IMDb fallback for a known TMDb title must not reuse a cached
            # result for a different TMDb record sharing that IMDb identifier.
            expected_tmdb = tmdb_id if media_type == kind and re.fullmatch(r"[1-9][0-9]*", tmdb_id) else ""
            cache_key = f"{CACHE_VERSION}:{provider}:{kind}:{media_id}"
            if provider == "imdb" and expected_tmdb:
                cache_key += f":tmdb:{expected_tmdb}"
            data = self.get_cached_info(cache_key)
            if data is not None:
                lookup_log("database cache %s; ratings=%s" %
                           (cache_key, "yes" if self.has_ratings(data) else "no"))
            else:
                # Do not issue a second request after authentication, rate
                # limit, transport or server failures affecting the same API.
                try:
                    lookup_log("request provider=%s type=%s id=%s" % (provider, kind, media_id))
                    data = self.get_result(provider, kind, media_id, api_key, expected_tmdb)
                except requests.RequestException as exc:
                    lookup_log("request error provider=%s id=%s exception=%s" %
                               (provider, media_id, type(exc).__name__))
                    if best:
                        return best if generation == self.cache_generation() else {}
                    raise
                lookup_log("result provider=%s id=%s supported_ratings=%s" %
                           (provider, media_id,
                            ",".join(key for key in RATING_KEYS if data.get(key)) or "none"))
                # Store clean misses for a shorter time; transient failures
                # are never written as negative cache entries.
                if not self.insert_or_update_ratings(cache_key, data, generation):
                    return {}
            if self.has_ratings(data):
                return data if generation == self.cache_generation() else {}
            if data and not best:
                best = data
        return best if generation == self.cache_generation() else {}

    def get_result(self, provider, media_type, media_id, api_key, expected_tmdb=""):
        if time.monotonic() < rate_limit_until.get(api_key, 0):
            raise requests.HTTPError("MDBList rate limit cooldown")
        response = session.get(api_url % (provider, media_type, media_id),
                               params={"apikey": api_key}, timeout=(5, 15))
        with response:
            lookup_log("HTTP %s provider=%s type=%s id=%s" %
                       (response.status_code, provider, media_type, media_id))
            if response.status_code == 404:
                return {}
            if response.status_code == 429:
                try:
                    delay = max(1, int(response.headers.get("Retry-After", "60")))
                except (ValueError, TypeError):
                    delay = 60
                rate_limit_until[api_key] = time.monotonic() + delay
            if response.status_code != 200:
                response.raise_for_status()
                return {}
            json_data = response.json()
        if not isinstance(json_data, dict):
            raise ValueError("Invalid MDBList media response")
        if json_data.get("error"):
            raise ValueError("MDBList returned an error response")
        if json_data.get("type") and json_data["type"] != media_type:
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


def play_trailer():
    if xbmc.getCondVisibility("!String.IsEmpty(Skin.String(mdblist_api_key))"):
        trailer_url = xbmc.getInfoLabel("Window.Property(fentastic.trailer)")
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
