# -*- coding: utf-8 -*-
from modules.skin_reload import request_skin_reload
import os
import re
import tempfile
import xml.etree.ElementTree as ET

import xbmc
import xbmcgui
from modules.management_dialog import select_management, SAVE, CANCEL, MOVE_OPTIONS
import xbmcvfs
from modules.item_visibility import status_label, toggle_label


MENU_ITEMS = {
	"FENtasticMainMenuMovies": ("Movies", "!Skin.HasSetting(HomeMenuNoMoviesButton)"),
	"FENtasticMainMenuTVShows": ("TV Shows", "!Skin.HasSetting(HomeMenuNoTVShowsButton)"),
	"FENtasticMainMenuCustom1": ("Custom 1", "!Skin.HasSetting(HomeMenuNoCustom1Button)"),
	"FENtasticMainMenuCustom2": ("Custom 2", "!Skin.HasSetting(HomeMenuNoCustom2Button)"),
	"FENtasticMainMenuCustom3": ("Custom 3", "!Skin.HasSetting(HomeMenuNoCustom3Button)"),
	"FENtasticMainMenuCustom4": ("Custom 4", "!Skin.HasSetting(HomeMenuNoCustom4Button)"),
	"FENtasticMainMenuCustom5": ("Custom 5", "!Skin.HasSetting(HomeMenuNoCustom5Button)"),
	"FENtasticMainMenuCustom6": ("Custom 6", "!Skin.HasSetting(HomeMenuNoCustom6Button)"),
	"FENtasticMainMenuMusic": ("Music", "!Skin.HasSetting(HomeMenuNoMusicButton)"),
	"FENtasticMainMenuDisc": ("Disc", "System.HasMediaDVD"),
	"FENtasticMainMenuMusicVideos": ("Music videos", "!Skin.HasSetting(HomeMenuNoMusicVideoButton)"),
	"FENtasticMainMenuLiveTV": ("Live TV", "!Skin.HasSetting(HomeMenuNoTVButton)"),
	"FENtasticMainMenuRadio": ("Radio", "!Skin.HasSetting(HomeMenuNoRadioButton)"),
	"FENtasticMainMenuGames": ("Games", "System.GetBool(gamesgeneral.enable) + !Skin.HasSetting(HomeMenuNoGamesButton)"),
	"FENtasticMainMenuAddons": ("Add-ons", "!Skin.HasSetting(HomeMenuNoProgramsButton)"),
	"FENtasticMainMenuPictures": ("Pictures", "!Skin.HasSetting(HomeMenuNoPicturesButton)"),
	"FENtasticMainMenuVideos": ("Videos", "!Skin.HasSetting(HomeMenuNoVideosButton)"),
	"FENtasticMainMenuFavourites": ("Favourites", "!Skin.HasSetting(HomeMenuNoFavButton)"),
	"FENtasticMainMenuWeather": ("Weather", "!Skin.HasSetting(HomeMenuNoWeatherButton)"),
}

# Reuse the same visibility settings as the skin, rather than introducing
# a second state that would disagree with the section toggles.
MENU_VISIBILITY_SETTINGS = {
    item: match.group(1) for item, (_, condition) in MENU_ITEMS.items()
    for match in [re.search(r"!Skin.HasSetting\(([^)]+)\)", condition)] if match
}


DEFAULT_MENU_ORDER = (
	"FENtasticMainMenuMovies",
	"FENtasticMainMenuTVShows",
	"FENtasticMainMenuCustom1",
	"FENtasticMainMenuCustom2",
	"FENtasticMainMenuCustom3",
	"FENtasticMainMenuCustom4",
	"FENtasticMainMenuCustom5",
	"FENtasticMainMenuCustom6",
	"FENtasticMainMenuMusic",
	"FENtasticMainMenuDisc",
	"FENtasticMainMenuMusicVideos",
	"FENtasticMainMenuLiveTV",
	"FENtasticMainMenuRadio",
	"FENtasticMainMenuGames",
	"FENtasticMainMenuAddons",
	"FENtasticMainMenuPictures",
	"FENtasticMainMenuVideos",
	"FENtasticMainMenuFavourites",
	"FENtasticMainMenuWeather",
)

ORDER_SETTING = "fentastic.mainmenu.order"

MENU_BLOCK_RE = re.compile(r'(?P<indent>^[\t ]*)<include name="FENtasticMainMenuItems">\s*(?P<content>.*?)\s*</include>', re.MULTILINE | re.DOTALL,)
INCLUDE_RE = re.compile(r'<include content="([^"]+)"/>')

CONFIGURABLE_MENU_TYPES = (
	("Movies", "movie", "FENtasticMainMenuMovies"),
	("TV Shows", "tvshow", "FENtasticMainMenuTVShows"),
	("Custom 1", "custom1", "FENtasticMainMenuCustom1"),
	("Custom 2", "custom2", "FENtasticMainMenuCustom2"),
	("Custom 3", "custom3", "FENtasticMainMenuCustom3"),
	("Custom 4", "custom4", "FENtasticMainMenuCustom4"),
	("Custom 5", "custom5", "FENtasticMainMenuCustom5"),
	("Custom 6", "custom6", "FENtasticMainMenuCustom6"),
)

CONFIGURED_MENU_FILES = {
	"FENtasticMainMenuMovies": "script-fentastic-main_menu_movies.xml",
	"FENtasticMainMenuTVShows": "script-fentastic-main_menu_tvshows.xml",
	"FENtasticMainMenuCustom1": "script-fentastic-main_menu_custom1.xml",
	"FENtasticMainMenuCustom2": "script-fentastic-main_menu_custom2.xml",
	"FENtasticMainMenuCustom3": "script-fentastic-main_menu_custom3.xml",
	"FENtasticMainMenuCustom4": "script-fentastic-main_menu_custom4.xml",
	"FENtasticMainMenuCustom5": "script-fentastic-main_menu_custom5.xml",
	"FENtasticMainMenuCustom6": "script-fentastic-main_menu_custom6.xml",
}


def _menu_file():
	skin_path = xbmcvfs.translatePath("special://skin/")
	return os.path.join(skin_path, "xml", "Includes_MainMenu.xml")


def _menu_block(text):
	match = MENU_BLOCK_RE.search(text)
	if not match:
		raise ValueError("FENtasticMainMenuItems include was not found")
	return match


def _read_order(text):
	match = _menu_block(text)
	order = INCLUDE_RE.findall(match.group("content"))
	return [item for item in order if item in MENU_ITEMS]


def normalize_order(order):
	"""Retain known items once, then append any newly introduced menu items."""
	result = []
	for item in order:
		if item in MENU_ITEMS and item not in result:
			result.append(item)
	return result + [item for item in DEFAULT_MENU_ORDER if item not in result]


def order_from_xml(text):
	order = _read_order(text)
	if not order:
		raise ValueError("Main menu order file is empty")
	return normalize_order(order)


def serialize_order(order):
	return "|".join(normalize_order(order))


def render_order(text, order):
	match = _menu_block(text)
	indent = match.group("indent")
	item_indent = indent + "\t"
	lines = ['%s<include name="FENtasticMainMenuItems">' % indent]
	lines.extend('%s<include content="%s"/>' % (item_indent, item) for item in order)
	lines.append('%s</include>' % indent)
	replacement = "\n".join(lines)
	return text[:match.start()] + replacement + text[match.end():]


def _write_order(path, text, order):
	updated = render_order(text, order)
	ET.fromstring(updated)
	fd, staged = tempfile.mkstemp(prefix=".fentastic-menu-", suffix=".tmp",
	                             dir=os.path.dirname(path))
	try:
		with os.fdopen(fd, "w", encoding="utf-8") as menu_file:
			menu_file.write(updated)
		os.replace(staged, path)
	finally:
		if os.path.exists(staged):
			os.unlink(staged)


def _persist_order(order):
	xbmc.executebuiltin("Skin.SetString(%s,%s)" % (ORDER_SETTING, serialize_order(order)), True)


def restore_saved_main_menu_order(inherit_current=True):
	"""Reapply the profile's order to a newly installed or rebuilt skin XML."""
	path = _menu_file()
	try:
		with xbmcvfs.File(path) as menu_file:
			text = menu_file.read()
		current = _read_order(text)
		saved = xbmc.getInfoLabel("Skin.String(%s)" % ORDER_SETTING)
		# Migrate existing installs from their XML. A new profile must not
		# inherit the previous profile's generated menu order.
		known = [item for item in saved.split("|") if item in MENU_ITEMS]
		order = normalize_order(known or (current if inherit_current else DEFAULT_MENU_ORDER))
		changed = current != order
		if changed:
			_write_order(path, text, order)
		if saved != serialize_order(order):
			_persist_order(order)
		return changed
	except Exception as exc:
		xbmc.log("FENtastic Helper: Unable to restore main menu order: %s" % exc, xbmc.LOGERROR)
		return False


def _has_configured_menu_item(item):
	filename = CONFIGURED_MENU_FILES.get(item)
	if not filename:
		return True

	path = os.path.join(xbmcvfs.translatePath("special://skin/"), "xml", filename)
	try:
		with xbmcvfs.File(path) as menu_file:
			text = menu_file.read()
	except Exception as exc:
		xbmc.log("FENtastic Helper: Unable to inspect %s: %s" % (filename, exc), xbmc.LOGWARNING)
		return False

	compact = re.sub(r"\s+", "", text).lower()
	if "<item>" not in compact:
		return False
	if "<label>empty</label>" in compact:
		return False
	if "<visible>false</visible>" in compact:
		return False
	return True


def _get_menu_label(item):
	filename = CONFIGURED_MENU_FILES.get(item)
	if not filename:
		return MENU_ITEMS[item][0]

	path = os.path.join(xbmcvfs.translatePath("special://skin/"), "xml", filename)
	try:
		with xbmcvfs.File(path) as menu_file:
			text = menu_file.read()
	except Exception as exc:
		xbmc.log("FENtastic Helper: Unable to read label from %s: %s" % (filename, exc), xbmc.LOGWARNING)
		return MENU_ITEMS[item][0]

	try:
		label = (ET.fromstring(text).findtext(".//item/label") or "").strip()
	except ET.ParseError:
		return MENU_ITEMS[item][0]
	if not label or label.lower() == "empty":
		return MENU_ITEMS[item][0]

	return label


def get_eligible_configurable_menu_types():
	configurable_types = {
		item: media_type
		for label, media_type, item in CONFIGURABLE_MENU_TYPES
	}

	try:
		with xbmcvfs.File(_menu_file()) as menu_file:
			menu_order = _read_order(menu_file.read())
	except Exception as exc:
		xbmc.log("FENtastic Helper: Unable to read configurable main menu order: %s" % exc, xbmc.LOGWARNING)
		menu_order = [item for label, media_type, item in CONFIGURABLE_MENU_TYPES]

	return [
		(status_label(_get_menu_label(item), not xbmc.getCondVisibility(MENU_ITEMS[item][1])), configurable_types[item])
		for item in menu_order
		if item in configurable_types
		and _has_configured_menu_item(item)
	]


def _enabled_order(order):
	return [item for item in order if xbmc.getCondVisibility(MENU_ITEMS[item][1]) and _has_configured_menu_item(item)]


def _merge_enabled_order(full_order, enabled_order):
	enabled_items = set(enabled_order)
	enabled_iter = iter(enabled_order)
	return [next(enabled_iter) if item in enabled_items else item for item in full_order]


def _move(order, index, direction):
	target = index + direction
	if target < 0 or target >= len(order):
		return index
	order[index], order[target] = order[target], order[index]
	return target


def _save_and_reload(dialog, path, text, full_order, enabled_order, visibility_changes=None):
	try:
		updated_order = _merge_enabled_order(full_order, enabled_order)
		_write_order(path, text, updated_order)
		_persist_order(updated_order)
		for item, disabled in (visibility_changes or {}).items():
			setting = MENU_VISIBILITY_SETTINGS[item]
			xbmc.executebuiltin(("Skin.SetBool(%s)" if disabled else "Skin.Reset(%s)") % setting, True)
	except Exception as exc:
		xbmc.log("FENtastic Helper: Unable to save main menu order: %s" % exc, xbmc.LOGERROR)
		dialog.ok("FENtastic", "Unable to save the main menu order.")
		return
	request_skin_reload()


def manage_main_menu_order():
	dialog = xbmcgui.Dialog()
	path = _menu_file()
	try:
		with xbmcvfs.File(path) as menu_file:
			text = menu_file.read()
		full_order = _read_order(text)
	except Exception as exc:
		xbmc.log("FENtastic Helper: Unable to read main menu order: %s" % exc, xbmc.LOGERROR)
		dialog.ok("FENtastic", "Unable to read the main menu order file.")
		return

	if len(full_order) != len(MENU_ITEMS) or len(set(full_order)) != len(MENU_ITEMS):
		dialog.ok("FENtastic", "The main menu order file is incomplete.")
		return

	enabled = set(_enabled_order(full_order))
	enabled_order = [item for item in full_order if item in enabled or
	                 (item in MENU_VISIBILITY_SETTINGS and _has_configured_menu_item(item)
	                  and (item != "FENtasticMainMenuGames" or xbmc.getCondVisibility("System.GetBool(gamesgeneral.enable)")))]
	if not enabled_order:
		dialog.ok("FENtastic", "No main menu items are available.")
		return

	original_enabled_order = list(enabled_order)
	original_disabled = {item: xbmc.getCondVisibility("Skin.HasSetting(%s)" % MENU_VISIBILITY_SETTINGS[item])
	                     for item in enabled_order if item in MENU_VISIBILITY_SETTINGS}
	disabled = dict(original_disabled)
	selected = 0
	while True:
		labels = ["Menu Item %d : %s" % (index + 1, status_label(_get_menu_label(item), disabled.get(item))) for index, item in enumerate(enabled_order)]
		selected = select_management("Manage main menu order", labels, preselect=selected)
		if selected == CANCEL:
			return
		if selected == SAVE:
			changes = {item: value for item, value in disabled.items() if value != original_disabled[item]}
			if enabled_order != original_enabled_order or changes:
				_save_and_reload(dialog, path, text, full_order, enabled_order, changes)
			return

		item = enabled_order[selected]
		options = list(MOVE_OPTIONS)
		if item in disabled:
			options.append(toggle_label(disabled[item]))
		action = dialog.select("Main menu item options", options)
		if action == 4 and item in disabled:
			disabled[item] = not disabled[item]
		if action == 0:
			selected = _move(enabled_order, selected, -1)
		elif action == 1:
			selected = _move(enabled_order, selected, 1)
		elif action in (2, 3):
			target = 0 if action == 2 else len(enabled_order) - 1
			if selected != target:
				enabled_order.insert(target, enabled_order.pop(selected))
				selected = target

def reset_main_menu_order(reload_skin=False):
	path = _menu_file()
	try:
		with xbmcvfs.File(path) as menu_file:
			text = menu_file.read()
		current_order = _read_order(text)
		if len(current_order) != len(DEFAULT_MENU_ORDER):
			raise ValueError("Main menu order file is incomplete")
		_write_order(path, text, DEFAULT_MENU_ORDER)
		_persist_order(DEFAULT_MENU_ORDER)
	except Exception as exc:
		xbmc.log("FENtastic Helper: Unable to reset main menu order: %s" % exc, xbmc.LOGERROR)
		return False
	if reload_skin:
		request_skin_reload()
	return True

