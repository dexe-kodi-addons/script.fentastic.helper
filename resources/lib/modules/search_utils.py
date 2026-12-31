# -*- coding: utf-8 -*-
import xbmc
import xbmcgui
import xbmcvfs
import sys
import json
import sqlite3 as database
from urllib.parse import quote
from urllib.parse import quote_plus
from modules.cpath_maker import quoted_skin_string

# Variables
MAX_HISTORY_ITEMS = 20

WINDOW_HOME = 10000
WINDOW_SEARCH = 10025
WINDOW_SEARCH_RESULTS = 1121
WINDOW_SEARCH_RESULTS_ID = 10000 + WINDOW_SEARCH_RESULTS
SEARCH_STACK_IDS = (27015, 27016, 27017, 27018, 27019, 27021)

ADDON_DATA = xbmcvfs.translatePath(
    "special://profile/addon_data/script.fentastic.helper/"
)
DB_PATH = xbmcvfs.translatePath(
    "special://profile/addon_data/script.fentastic.helper/spath_cache.db"
)


def refresh_redlight_search_mode():
    from modules.redlight_search import refresh_search_mode

    refresh_search_mode()


def set_umbrella_search_urls(query):
    from modules.umbrella_search import native_urls

    urls = native_urls(query)
    for name in ("SearchUmbrellaAnimeURL", "SearchUmbrellaPeopleURL"):
        if name in urls:
            xbmc.executebuiltin(f"Skin.SetString({name},{quoted_skin_string(urls[name])})")
        else:
            xbmc.executebuiltin(f"Skin.Reset({name})")


def set_seren_search_args(query):
    # Seren decodes once in parse_qsl and again in deconstruct_action_args.
    # JSON strings preserve literal % escapes, numbers, and punctuation.
    if query:
        encoded = quote(quote(json.dumps(query), safe=""), safe="")
        xbmc.executebuiltin(f"Skin.SetString(SearchSerenEncoded,{encoded})")
    else:
        xbmc.executebuiltin("Skin.Reset(SearchSerenEncoded)")


def set_prism_search_args(query):
    # Prism decodes the outer URL and then its JSON payload. A dictionary
    # also avoids Prism's special handling of literal "None" and "null".
    if query:
        encoded = quote(quote(json.dumps({"query": query}), safe=""), safe="")
        xbmc.executebuiltin(f"Skin.SetString(SearchPrismEncoded,{encoded})")
    else:
        xbmc.executebuiltin("Skin.Reset(SearchPrismEncoded)")


def clear_search_stacks():
    # These properties belong to Search Results, not the home widgets.
    for list_id in SEARCH_STACK_IDS:
        for suffix in ("path", "label"):
            xbmc.executebuiltin(
                f"ClearProperty(fentastic.{list_id}.{suffix},{WINDOW_SEARCH_RESULTS})"
            )


class SPaths:
    def __init__(self):
        self._connect_database()

    # -----------------------------------------------------------------
    # Database Helpers
    # -----------------------------------------------------------------
    def _connect_database(self):
        if not xbmcvfs.exists(ADDON_DATA):
            xbmcvfs.mkdir(ADDON_DATA)

        self.dbcon = database.connect(DB_PATH, timeout=20)
        try:
            self.dbcur = self.dbcon.cursor()
            self.dbcur.execute(
                "CREATE TABLE IF NOT EXISTS spath ("
                "spath_id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "spath TEXT)"
            )
            self.dbcon.commit()
        except Exception:
            self.dbcon.close()
            raise

    def fetch_all_spaths(self):
        return self.dbcur.execute(
            "SELECT spath_id, spath FROM spath ORDER BY spath_id DESC LIMIT ?",
            (MAX_HISTORY_ITEMS,),
        ).fetchall()

    def close(self):
        self.dbcon.close()

    def add_spath(self, term):
        self.dbcur.execute("DELETE FROM spath WHERE spath = ?", (term,))
        self.dbcur.execute("INSERT INTO spath (spath) VALUES (?)", (term,))
        self.dbcon.commit()

    def clear_all(self):
        self.dbcur.execute("DELETE FROM spath")
        self.dbcur.execute("DELETE FROM sqlite_sequence WHERE name='spath'")
        self.dbcon.commit()

    # -----------------------------------------------------------------
    # SEARCH HISTORY
    # -----------------------------------------------------------------
    def apply_search_history_to_skin(self, rows=None):
        if rows is None:
            rows = self.fetch_all_spaths()

        rows = rows[:MAX_HISTORY_ITEMS]

        # Read skin setting
        limit = xbmc.getInfoLabel("Skin.String(searchhistory.limit)")
        try:
            limit = int(limit)
        except ValueError:
            limit = 5  # fallback default

        labels = [term for _, term in rows[:limit]]

        # Populate fixed items
        for i in range(MAX_HISTORY_ITEMS):
            slot = i + 1
            if i < len(labels):
                xbmc.executebuiltin(
                    f"Skin.SetString(SearchHistory.{slot},{quoted_skin_string(labels[i])})"
                )
            else:
                xbmc.executebuiltin(f"Skin.Reset(SearchHistory.{slot})")

        xbmc.executebuiltin(
            f"Skin.SetString(SearchHistoryCount,{len(labels)})"
        )

    # -----------------------------------------------------------------
    # SEARCH TOOLS
    # -----------------------------------------------------------------
    def open_search_window(self):
        refresh_redlight_search_mode()
        # Only the Open Search Window behavior restores the latest search.
        # Other search behaviors retain their existing handling.
        restore_last = (
            not xbmc.getCondVisibility('Skin.HasSetting(DefaultSearchWindowBehavior)')
            and not xbmc.getCondVisibility('Skin.HasSetting(NoSearchResultsWindow)')
        )
        rows = self.fetch_all_spaths()
        self.apply_search_history_to_skin(rows)
        latest = rows[0][1].strip() if restore_last and rows else ''

        clear_search_stacks()
        xbmc.executebuiltin('Skin.Reset(SearchInput)')
        xbmc.executebuiltin('Skin.Reset(SearchInputEncoded)')
        xbmc.executebuiltin('Skin.Reset(SearchInputTraktEncoded)')
        xbmc.executebuiltin('ClearProperty(fentastic.results,1121)')

        set_umbrella_search_urls(latest)
        set_seren_search_args(latest)
        set_prism_search_args(latest)
        if latest:
            encoded = quote(latest)
            xbmc.executebuiltin(f'Skin.SetString(SearchInput,{quoted_skin_string(latest)})')
            xbmc.executebuiltin(f'Skin.SetString(SearchInputEncoded,{encoded})')
            xbmc.executebuiltin(f'Skin.SetString(SearchInputTraktEncoded,{encoded})')
            xbmc.executebuiltin('SetProperty(fentastic.results,1,1121)')

        xbmc.executebuiltin('ActivateWindow(1121)')
        xbmc.sleep(150)
        if rows:
            xbmc.executebuiltin('SetFocus(9000)')
        else:
            xbmc.executebuiltin('SetFocus(27400)')


    def search_input(self, search_term=None):
        if not search_term or not search_term.strip():
            title = ("Search" if xbmcgui.getCurrentWindowId() == WINDOW_HOME else "New Search")
            home = xbmcgui.Window(WINDOW_HOME)
            history = []
            if not xbmc.getCondVisibility('Skin.HasSetting(HideKeyboardSearchHistory)'):
                try:
                    limit = int(xbmc.getInfoLabel('Skin.String(searchhistory.limit)'))
                except ValueError:
                    limit = 5
                history = [term for _, term in self.fetch_all_spaths()[:max(0, min(limit, MAX_HISTORY_ITEMS))]]

            home.clearProperty('Fentastic.KeyboardHistory.Selected')
            try:
                for index, term in enumerate(history, 1):
                    home.setProperty(f'Fentastic.KeyboardHistory.{index}', term)
                if history:
                    home.setProperty('Fentastic.KeyboardHistory.Active', 'true')
                kb = xbmc.Keyboard("", title)
                kb.doModal()
                if not kb.isConfirmed():
                    return
                selected = home.getProperty('Fentastic.KeyboardHistory.Selected')
                if selected.isdigit() and 1 <= int(selected) <= len(history):
                    search_term = history[int(selected) - 1].strip()
                else:
                    search_term = kb.getText().strip()
            finally:
                home.clearProperty('Fentastic.KeyboardHistory.Active')
                home.clearProperty('Fentastic.KeyboardHistory.Selected')
                for index in range(1, MAX_HISTORY_ITEMS + 1):
                    home.clearProperty(f'Fentastic.KeyboardHistory.{index}')
            if not search_term:
                return

        search_term = search_term.strip()
        refresh_redlight_search_mode()
        encoded = quote(search_term)

        # Reset any preview belonging to the previous search before changing its query.
        clear_search_stacks()

        set_umbrella_search_urls(search_term)
        set_seren_search_args(search_term)
        set_prism_search_args(search_term)

        # Set search strings FIRST
        xbmc.executebuiltin(f"Skin.SetString(SearchInput,{quoted_skin_string(search_term)})")
        xbmc.executebuiltin(f"Skin.SetString(SearchInputEncoded,{encoded})")
        xbmc.executebuiltin(f"Skin.SetString(SearchInputTraktEncoded,{encoded})")

        # Show spinner
        xbmc.executebuiltin("Skin.SetString(SearchBusy,1)")

        # Open results window if needed
        if xbmcgui.getCurrentWindowId() not in (WINDOW_SEARCH_RESULTS, WINDOW_SEARCH_RESULTS_ID):
            xbmc.executebuiltin(f"ActivateWindow({WINDOW_SEARCH_RESULTS})")
            xbmc.sleep(150)

        self.add_spath(search_term)
        self.apply_search_history_to_skin()

        xbmc.executebuiltin("SetProperty(fentastic.results,1,1121)")

        # Trigger widget refresh
        xbmc.executebuiltin("Skin.SetString(SearchBusy,1)")
        xbmc.executebuiltin("Container(27001).Update()")

        # Wait for widgets to settle
        xbmc.executebuiltin("Skin.Reset(SearchBusy)")

    def re_search(self, slot=None):
        term = ""
        # Pass the fixed numeric slot, not punctuation-sensitive raw text.
        if slot is not None:
            if not str(slot).isdigit() or not 1 <= int(slot) <= MAX_HISTORY_ITEMS:
                return
            term = xbmc.getInfoLabel("Skin.String(SearchHistory.%d)" % int(slot))
            if term:
                self.search_input(term)
            return

        # Legacy RunScript arguments are comma-separated
        for arg in sys.argv:
            if arg.startswith("query="):
                term = arg.replace("query=", "", 1)
                break

        if not term:
            xbmc.log("FENtastic+: re_search called with empty query", xbmc.LOGWARNING)
            return

        self.search_input(term)

    def search_from_history(self):
        query = ''

        for arg in sys.argv:
            if arg.startswith('query='):
                query = arg.replace('query=', '', 1).strip()
                break

        if not query:
            # Read the selected label directly, so commas, quotes and ampersands
            # never pass through Kodi's builtin argument parser.
            query = xbmc.getInfoLabel('Container(9000).ListItem.Label')
        if not query:
            xbmc.log('FENtastic+: search_from_history called with empty query', xbmc.LOGWARNING)
            return

        self.search_input(query)
        
    def run_last_search(self):
        refresh_redlight_search_mode()
        search_term = xbmc.getInfoLabel('Skin.String(SearchInput)')

        if not search_term:
            xbmc.executebuiltin('RunScript(script.fentastic.helper,mode=search_input)')
            return

        set_umbrella_search_urls(search_term)
        set_seren_search_args(search_term)
        set_prism_search_args(search_term)

        # Reopen the search results window using the existing SearchInput/SearchInputEncoded
        xbmc.executebuiltin('ActivateWindow(1121)')

    def change_search_provider(self):
        providers = [
            ('0', 'TMDb Helper', 'plugin.video.themoviedb.helper'),
            ('1', 'Fen Light', 'plugin.video.fenlight'),
            ('2', 'Umbrella', 'plugin.video.umbrella'),
            ('3', 'POV', 'plugin.video.pov'),
            ('4', 'The Gears', 'plugin.video.gears'),
            ('5', 'Red Light', 'plugin.video.redlight'),
            ('6', 'Seren', 'plugin.video.seren'),
            ('7', 'Prism', 'plugin.video.prism'),
        ]

        installed = [
            (pid, name, addon_id)
            for pid, name, addon_id in providers
            if xbmc.getCondVisibility(
                'System.HasAddon({0})'.format(addon_id)
            )
        ]

        if not installed:
            xbmcgui.Dialog().notification(
                'FENtastic',
                'No search providers are installed'
            )
            return

        current = xbmc.getInfoLabel(
            'Skin.String(current_search_provider)'
        )

        labels = [name for pid, name, addon_id in installed]

        preselect = 0
        for idx, (pid, name, addon_id) in enumerate(installed):
            if pid == current:
                preselect = idx
                break

        choice = xbmcgui.Dialog().select(
            'Choose Search Provider',
            labels,
            preselect=preselect
        )

        if choice < 0:
            return

        provider_id, provider_name, addon_id = installed[choice]

        # No change
        if provider_id == current:
            return

        # Clear the previous provider’s list paths before switching.
        clear_search_stacks()

        # Set provider
        xbmc.executebuiltin(
            'Skin.SetString(current_search_provider,{0})'
            .format(provider_id)
        )

        # Close SearchResults window
        xbmc.executebuiltin('ActivateWindow(home)')

        # Run last search term again with new provider
        self.run_last_search()

        
    def remove_all_spaths(self):    # Clear search history
        dialog = xbmcgui.Dialog()
        if not dialog.yesno("FENtastic","Are you sure you want to clear all search history?"):
            return

        self.clear_all()
        clear_search_stacks()
        self.apply_search_history_to_skin([])

        xbmc.executebuiltin("ClearProperty(fentastic.results,1121)")
        xbmc.executebuiltin("Skin.SetString(SearchHistoryCount,0)")
        xbmc.executebuiltin("Skin.Reset(SearchInput)")
        xbmc.executebuiltin("Skin.Reset(SearchInputEncoded)")
        xbmc.executebuiltin("Skin.Reset(SearchInputTraktEncoded)")

        set_umbrella_search_urls("")
        set_seren_search_args("")
        set_prism_search_args("")

        # Exit search UI entirely
        xbmc.executebuiltin("ActivateWindow(home)")
