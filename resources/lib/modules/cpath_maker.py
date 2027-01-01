# -*- coding: utf-8 -*-
import xbmc, xbmcgui, xbmcvfs
import json
import os
import re
import tempfile
import uuid
import sqlite3 as database
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape
from threading import Thread
from contextlib import closing, contextmanager
from modules.management_dialog import select_management, SAVE, CANCEL, MOVE_OPTIONS
from modules import xmls
from modules.menu_icons import ICON_ROOT, normalize_icon_path, topbar_radio_artwork_xml, TOPBAR_RADIO_ARTWORK
from modules.item_visibility import status_label, toggle_label, enabled_tabs, enabled_sql, widget_has_active_content
from modules.widget_configs import MAX_WIDGET_TABS

def xml_text(value):
    """Escape raw database text, not already serialized XML."""
    return escape(str(value or ""))


def xml_attribute(value):
    """Escape a raw value for use inside a double-quoted XML attribute."""
    return escape(str(value or ""), {'"': "&quot;", "\t": "&#9;", "\n": "&#10;", "\r": "&#13;"})


def quoted_skin_string(value):
    """Keep a literal menu label or path inside a single Kodi builtin argument."""
    safe = str(value or "").replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", "")
    return '"%s"' % safe


def _atomic_replace_bytes(path, content):
    path = xbmcvfs.translatePath(path)
    fd, temporary = tempfile.mkstemp(prefix=".fentastic-", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            # Some Kodi Python builds (notably Xbox/UWP) omit os.fsync.
            # Preserve the flush, close and atomic replacement on those builds.
            fsync = getattr(os, "fsync", None)
            if callable(fsync):
                fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def atomic_xml_write(path, text):
    ET.fromstring(text)
    _atomic_replace_bytes(path, text.encode("utf-8"))


dialog = xbmcgui.Dialog()
window = xbmcgui.Window(10000)
Listitem = xbmcgui.ListItem
max_widgets = 10
max_submenu_items = 8
max_topbar_custom_menu_items = 8

submenu_types = ("movie", "tvshow", "custom1", "custom2", "custom3", "custom4", "custom5", "custom6",)

submenu_include_names = {item: "%sSubmenu" % item.capitalize() for item in submenu_types}
submenu_xml_names = {item: "script-fentastic-submenu_%s" % item for item in submenu_types}


def repair_empty_submenu_includes(xml_dir=None, strict=False):
    """Normalize legacy empty submenu XML without rebuilding menus or changing settings."""
    repaired = False
    for media_type in submenu_types:
        path = os.path.join(xml_dir or xbmcvfs.translatePath("special://skin/xml/"),
                            submenu_xml_names[media_type] + ".xml")
        include_name = submenu_include_names[media_type]
        try:
            root = ET.parse(path).getroot()
            if root.tag != "includes" or len(root) != 1:
                continue
            include = root[0]
            if (include.tag != "include" or include.attrib != {"name": include_name}
                    or len(include) or (include.text or "").strip()):
                continue
            text = (xmls.submenu_xml_start.format(include_name=include_name)
                    + xmls.submenu_xml_empty + xmls.submenu_xml_end)
            atomic_xml_write(path, text)
            repaired = True
        except FileNotFoundError:
            # Missing files are not the same as empty definitions; leave them alone.
            continue
        except (OSError, ET.ParseError, ValueError) as exc:
            if strict:
                raise
            xbmc.log("FENtastic Plus: unable to repair empty submenu %s: %s" %
                     (media_type, exc), xbmc.LOGWARNING)
    return repaired


def repair_topbar_custom_menu_include(xml_dir=None, strict=False, topbar_icon=None):
    """Repair missing button and empty item definitions without rebuilding user menus."""
    path = os.path.join(xml_dir or xbmcvfs.translatePath("special://skin/xml/"),
                        "script-fentastic-topbar_custom_menu.xml")
    try:
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        root = ET.parse(path, parser=parser).getroot()
        if root.tag != "includes":
            return False
        items = root.findall("./include[@name='TopBarCustomMenuItems']")
        if len(items) != 1:
            return False
        # Synchronize only the generated control definitions. Preserve the
        # custom menu's existing actions, labels, order, and placeholders.
        expected = ET.fromstring(
            xmls.topbar_custom_menu_xml_start.format(
                radio_artwork=topbar_radio_artwork_xml(topbar_icon))
            + xmls.topbar_custom_menu_xml_end
        )

        def signature(node):
            return (node.tag, tuple(sorted(node.attrib.items())), (node.text or "").strip(),
                    tuple(signature(child) for child in node))

        changed = False
        for name in ("FENtasticTopBarCustomMenuButton", TOPBAR_RADIO_ARTWORK):
            wanted = expected.find("./include[@name='%s']" % name)
            current = root.findall("./include[@name='%s']" % name)
            if len(current) == 1 and signature(current[0]) == signature(wanted):
                continue
            for node in current:
                root.remove(node)
            root.insert(list(root).index(items[0]), wanted)
            changed = True
        if not len(items[0]) and not (items[0].text or "").strip():
            items[0].append(ET.fromstring(xmls.topbar_custom_menu_xml_empty))
            changed = True
        if changed:
            from modules.widget_configs import _indent_xml

            if hasattr(ET, "indent"):
                ET.indent(root, space="    ")
            else:
                _indent_xml(root)
            atomic_xml_write(path, '<?xml version="1.0" encoding="UTF-8"?>\n'
                             + ET.tostring(root, encoding="unicode") + "\n")
        return changed
    except FileNotFoundError:
        return False
    except (OSError, ET.ParseError, ValueError) as exc:
        if strict:
            raise
        xbmc.log("FENtastic: unable to repair custom top-bar menu (%s)" % type(exc).__name__,
                 xbmc.LOGWARNING)
        return False


def repair_main_menu_icon_paths(xml_dir=None, strict=False):
    directory = xml_dir or xbmcvfs.translatePath("special://skin/xml/")
    changed = False
    for section in ("movies", "tvshows") + tuple("custom%d" % n for n in range(1, 7)):
        path = os.path.join(directory, "script-fentastic-main_menu_%s.xml" % section)
        try:
            parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
            root = ET.parse(path, parser=parser).getroot()
            updated = False
            for node in root.iter("thumb"):
                original = node.text
                normalized = normalize_icon_path(original)
                if normalized != original:
                    node.text = normalized
                    updated = True
            if updated:
                atomic_xml_write(path, '<?xml version="1.0" encoding="UTF-8"?>\n'
                                 + ET.tostring(root, encoding="unicode") + "\n")
                changed = True
        except FileNotFoundError:
            continue
        except (OSError, ET.ParseError, ValueError) as exc:
            if strict:
                raise
            xbmc.log("FENtastic: unable to migrate main menu icon paths (%s)" %
                     type(exc).__name__, xbmc.LOGWARNING)
    return changed


def repair_search_history_include(xml_dir=None, strict=False):
    """Migrate legacy static history actions, including old Red Light paths."""
    path = os.path.join(xml_dir or xbmcvfs.translatePath("special://skin/xml/"),
                        "script-fentastic-search_history.xml")
    try:
        with open(path, encoding="utf-8-sig") as stream:
            text = stream.read()
        updated = re.sub(
            r"RunScript\(script\.(?:fen|red)tastic\.helper,mode=re_search,query=\$INFO\[Skin\.String\(SearchHistory\.(\d+)\)\]\)",
            r"RunScript(script.fentastic.helper,mode=re_search,slot=\1)", text)
        if updated != text:
            atomic_xml_write(path, updated)
            return True
    except FileNotFoundError:
        return False
    except (OSError, ET.ParseError, ValueError) as exc:
        if strict:
            raise
        xbmc.log("FENtastic: unable to repair search history (%s)" % type(exc).__name__, xbmc.LOGWARNING)
    return False


def repair_generated_menu_includes(xml_dir=None, strict=False, topbar_icon=None):
    """Repair all generated menu types, including legacy icon paths."""
    submenu_changed = repair_empty_submenu_includes(xml_dir, strict)
    topbar_changed = repair_topbar_custom_menu_include(xml_dir, strict, topbar_icon)
    icon_changed = repair_main_menu_icon_paths(xml_dir, strict)
    history_changed = repair_search_history_include(xml_dir, strict)
    return submenu_changed or topbar_changed or icon_changed or history_changed


settings_path = xbmcvfs.translatePath("special://profile/addon_data/script.fentastic.helper/")
database_path = xbmcvfs.translatePath("special://profile/addon_data/script.fentastic.helper/cpath_cache.db")
(
    movies_widgets_xml,
    tvshows_widgets_xml,
    custom1_widgets_xml,
    custom2_widgets_xml,
    custom3_widgets_xml,
    custom4_widgets_xml,
    custom5_widgets_xml,
    custom6_widgets_xml,
) = (
    "script-fentastic-widget_movies",
    "script-fentastic-widget_tvshows",
    "script-fentastic-widget_custom1",
    "script-fentastic-widget_custom2",
    "script-fentastic-widget_custom3",
    "script-fentastic-widget_custom4",
    "script-fentastic-widget_custom5",
    "script-fentastic-widget_custom6",
)
(
    movies_main_menu_xml,
    tvshows_main_menu_xml,
    custom1_main_menu_xml,
    custom2_main_menu_xml,
    custom3_main_menu_xml,
    custom4_main_menu_xml,
    custom5_main_menu_xml,
    custom6_main_menu_xml,
) = (
    "script-fentastic-main_menu_movies",
    "script-fentastic-main_menu_tvshows",
    "script-fentastic-main_menu_custom1",
    "script-fentastic-main_menu_custom2",
    "script-fentastic-main_menu_custom3",
    "script-fentastic-main_menu_custom4",
    "script-fentastic-main_menu_custom5",
    "script-fentastic-main_menu_custom6",
)
default_xmls = {
    "movie.widget": (movies_widgets_xml, xmls.default_widget, "MovieWidgets"),
    "tvshow.widget": (tvshows_widgets_xml, xmls.default_widget, "TVShowWidgets"),
    "custom1.widget": (custom1_widgets_xml, xmls.default_widget, "Custom1Widgets"),
    "custom2.widget": (custom2_widgets_xml, xmls.default_widget, "Custom2Widgets"),
    "custom3.widget": (custom3_widgets_xml, xmls.default_widget, "Custom3Widgets"),
    "custom4.widget": (custom4_widgets_xml, xmls.default_widget, "Custom4Widgets"),
    "custom5.widget": (custom5_widgets_xml, xmls.default_widget, "Custom5Widgets"),
    "custom6.widget": (custom6_widgets_xml, xmls.default_widget, "Custom6Widgets"),
    
    "movie.main_menu": (movies_main_menu_xml, xmls.default_main_menu, "MoviesMainMenu"),
    "tvshow.main_menu": (tvshows_main_menu_xml, xmls.default_main_menu, "TVShowsMainMenu",),
    "custom1.main_menu": (custom1_main_menu_xml, xmls.default_main_menu, "Custom1MainMenu",),
    "custom2.main_menu": (custom2_main_menu_xml, xmls.default_main_menu, "Custom2MainMenu",),
    "custom3.main_menu": (custom3_main_menu_xml, xmls.default_main_menu, "Custom3MainMenu",),
    "custom4.main_menu": (custom4_main_menu_xml, xmls.default_main_menu, "Custom4MainMenu",),
    "custom5.main_menu": (custom5_main_menu_xml, xmls.default_main_menu, "Custom5MainMenu",),
    "custom6.main_menu": (custom6_main_menu_xml, xmls.default_main_menu, "Custom6MainMenu",),
}
main_include_dict = {
    "movie": {"main_menu": None, "widget": "MovieWidgets"},
    "tvshow": {"main_menu": None, "widget": "TVShowWidgets"},
    "custom1": {"main_menu": None, "widget": "Custom1Widgets"},
    "custom2": {"main_menu": None, "widget": "Custom2Widgets"},
    "custom3": {"main_menu": None, "widget": "Custom3Widgets"},
    "custom4": {"main_menu": None, "widget": "Custom4Widgets"},
    "custom5": {"main_menu": None, "widget": "Custom5Widgets"},
    "custom6": {"main_menu": None, "widget": "Custom6Widgets"},
}
widget_types = (
    ("Poster", "WidgetListPoster"),
    ("BigPoster", "WidgetListBigPoster"),
    ("Landscape", "WidgetListLandscape"),
    ("BigLandscape", "WidgetListBigLandscape"),
    ("LandscapeInfo", "WidgetListEpisodes"),
    ("BigLandscapeInfo", "WidgetListBigEpisodes"),
    ("Category", "WidgetListCategory"),
)
# Keep the tab sources in their existing JSON list; only cpath_type changes.
tabbed_widget_types = tuple(
    (label, kind.replace("WidgetList", "WidgetListTabbed", 1))
    for label, kind in widget_types
)
tabbed_widget_layouts = dict(
    (tabbed_kind, base_kind)
    for (_, tabbed_kind), (_, base_kind) in zip(tabbed_widget_types, widget_types)
)


def tabbed_widget_label(title, tabs, kind):
    display = dict((kind, label) for label, kind in tabbed_widget_types)[kind]
    tab_label = "Tabs (%s)" % len(tabs) if isinstance(tabs, list) else "Tabs"
    return "%s | %s | %s" % (title, tab_label, display)


def widget_config_label(widget):
    # Calculate the tab count from the actual saved sources so widgets
    # created or edited while the tab count was hidden also display it.
    kind = widget.get("cpath_type")
    if kind in tabbed_widget_layouts:
        try:
            tabs = json.loads(widget.get("cpath_path", ""))
        except (TypeError, ValueError):
            tabs = None
        return tabbed_widget_label(widget.get("cpath_header", ""), tabs, kind)
    return widget.get("cpath_label", "")


def widget_management_label(widget):
    label = widget_config_label(widget)
    if widget.get("disabled"):
        return status_label(label, True)
    if widget.get("cpath_type") in tabbed_widget_layouts:
        try:
            if not enabled_tabs(json.loads(widget["cpath_path"])):
                return label + " [No enabled tabs]"
        except (KeyError, ValueError, TypeError):
            pass
    return label


default_path = "fentastic://root"

FENTASTIC_HELPER_ACTIONS = (
    ("Save Preset", "Save the current skin configuration as a preset", "save_quick_preset"),
    ("My Presets", "Choose a saved preset with confirmation", "select_quick_preset"),
    ("Manage Presets", "Rename or delete saved presets", "manage_quick_presets"),
    ("Create Backup", "Back up the current configuration", "backup_config"),
    ("Restore Backup", "Restore a backed-up configuration", "restore_config"),
    ("Import Backup", "Import a configuration backup", "import_config"),
    ("Export Backup", "Export a configuration backup", "export_config"),
    ("Backup Favourites", "Back up Kodi favourites", "backup_favs"),
    ("Restore Favourites", "Restore Kodi favourites", "restore_favs"),
    ("Import Favourites", "Import Kodi favourites", "import_favs"),
    ("Export Favourites", "Export Kodi favourites", "export_favs"),
    ("Backup GUI Settings", "Back up Kodi GUI settings", "backup_gui"),
    ("Restore GUI Settings", "Restore Kodi GUI settings", "restore_gui"),
    ("Import GUI Settings", "Import Kodi GUI settings", "import_gui"),
    ("Export GUI Settings", "Export Kodi GUI settings", "export_gui"),
    ("Backup Advanced Settings", "Back up advancedsettings.xml", "backup_advanced"),
    ("Restore Advanced Settings", "Restore advancedsettings.xml", "restore_advanced"),
    ("Import Advanced Settings", "Import advancedsettings.xml", "import_advanced"),
    ("Export Advanced Settings", "Export advancedsettings.xml", "export_advanced"),
    ("Restore Default GUI", "Restore default Kodi GUI settings", "restore_gui_dflt"),
    ("Restore Default Skin", "Restore default FENtastic Plus settings", "restore_skin_dflt"),
    ("Clear Packages", "Remove cached Kodi package files", "clear_pkgs"),
    ("Clear Thumbnails", "Clear Kodi thumbnail cache", "clear_thumbnails"),
    ("Search Input", "Open the FENtastic search keyboard", "search_input"),
    ("Change Background", "Choose a custom background image", "set_image"),
    ("Change Logo", "Choose a custom logo image", "set_image_logo"),
    ("Video Cache Configuration", "Configure Kodi video cache settings", "advanced_set"),
    ("Set Backup Directory", "Choose the directory used for backups", "set_backup_directory"),
    ("Force Close Kodi", "Force Kodi to close", "force_close"),
)

FENTASTIC_DIALOGS = (
    ("Maintenance & Tools", 1106),
    ("Authorize Services", 1111),
    ("Trakt", 1108),
    ("Real-Debrid", 1113),
    ("Premiumize", 1114),
    ("All-Debrid", 1115),
    ("TorBox", 1116),
    ("OffCloud", 1117),
    ("Maintenance", 1120),
    ("Clear Add-on Cache", 1122),
    ("Presets", 1126),
    ("Featured Presets", 1158),
    ("My Presets", 1127),
    ("Manage Presets", 1128),
    ("Preset Actions", 1129),
    ("One-Click Presets", 1130),
    ("Backup & Restore", 1123),
    ("Manage Backups", 1124),
    ("Favourites", 1155),
    ("GUI Settings", 1156),
    ("Advanced Settings", 1135),
    ("Skin/GUI Defaults", 1157),
    ("Search", 1107),
    ("Choose Look & Feel Style", 1152),
    ("Choose Color", 1154),
)


def choose_fentastic_dialog():
	list_items = []

	for label, window_id in FENTASTIC_DIALOGS:
		# The style and color shortcuts use the same skin strings as the dialogs.
		# Existing saved shortcuts retain their user-defined label and window path.
		style_string_id = {1152: 31694, 1154: 31729}.get(window_id)
		if style_string_id:
			try:
				import xbmcaddon
				label = xbmcaddon.Addon("skin.fentastic").getLocalizedString(style_string_id) or label
			except Exception:
				pass
		listitem = Listitem(label, "" if style_string_id else "Open the %s dialog" % label, offscreen=True)
		listitem.setArt({"icon": "DefaultAddonProgram.png"})
		listitem.setProperty(
			"item",
			json.dumps({
				"label": label,
				"file": "ActivateWindow(%s)" % window_id,
				"thumbnail": "DefaultAddonProgram.png",
			}),
		)
		list_items.append(listitem)

	choice = dialog.select("FENtastic Dialogs", list_items, useDetails=True)
	if choice == -1:
		return {}

	return json.loads(list_items[choice].getProperty("item"))


def choose_fentastic_helper_action():
	list_items = []

	for label, description, mode in FENTASTIC_HELPER_ACTIONS:
		listitem = Listitem(label, description, offscreen=True)
		listitem.setArt({"icon": "DefaultAddonProgram.png"})
		listitem.setProperty(
			"item",
			json.dumps({
				"label": label,
				"file": "RunScript(script.fentastic.helper,mode=%s)" % mode,
				"thumbnail": "DefaultAddonProgram.png",
			}),
		)
		list_items.append(listitem)

	choice = dialog.select("FENtastic Helper", list_items, useDetails=True)
	if choice == -1:
		return {}

	return json.loads(list_items[choice].getProperty("item"))



def is_favourites_path(path):
	return path in ("favourites://", "plugin://script.fentastic.helper/?mode=favourites_widget",)


def get_widget_content_path(path):
	if is_favourites_path(path):
		return "plugin://script.fentastic.helper/?mode=favourites_widget"
	return path


def is_builtin_action(value):
	value = str(value or "").strip()
	if not value or "(" not in value or not value.endswith(")"):
		return False

	action_name = value.split("(", 1)[0].replace(".", "").replace("_", "")
	return action_name.isalnum()


def is_valid_manual_entry(value, allow_actions=False):
	value_lower = str(value or "").strip().lower()

	allowed_prefixes = (
		"plugin://",
		"library://",
		"videodb://",
		"musicdb://",
		"special://",
		"sources://",
		"pvr://",
		"addons://",
		"androidapp://",
		"favourites://",
	)

	if value_lower.startswith(allowed_prefixes):
		return True

	return bool(allow_actions and is_builtin_action(value_lower))


# -------------------------------------------------
# HELPER FUNCTIONS
# -------------------------------------------------
def show_busy_dialog():
    return xbmc.executebuiltin("ActivateWindow(busydialognocancel)")


def hide_busy_dialog():
    xbmc.executebuiltin("Dialog.Close(busydialognocancel)")
    xbmc.executebuiltin("Dialog.Close(busydialog)")
    
def get_main_menu_icon(media_type):
    skin_keys = {
        "movie": "movie.main_menu_icon",
        "tvshow": "tvshow.main_menu_icon",
        "custom1": "custom1.main_menu_icon",
        "custom2": "custom2.main_menu_icon",
        "custom3": "custom3.main_menu_icon",
        "custom4": "custom4.main_menu_icon",
        "custom5": "custom5.main_menu_icon",
        "custom6": "custom6.main_menu_icon",
    }
    default_icons = {
        "movie": "icons/sidemenu/movies.png",
        "tvshow": "icons/sidemenu/tv.png",
        "custom1": "icons/sidemenu/tv.png",
        "custom2": "icons/sidemenu/tv.png",
        "custom3": "icons/sidemenu/tv.png",
        "custom4": "icons/sidemenu/tv.png",
        "custom5": "icons/sidemenu/tv.png",
        "custom6": "icons/sidemenu/tv.png",
    }

    key = skin_keys.get(media_type)
    value = xbmc.getInfoLabel("Skin.String(%s)" % key) if key else ""
    if not value:
        value = default_icons.get(media_type, "")
    return normalize_icon_path(value)


def get_activate_window(path):
	if not path or path == "noop":
		return "noop"

	path = str(path).strip()
	path_lower = path.lower()

	if is_builtin_action(path):
		return path

	if path_lower.startswith(("musicdb://", "library://music")):
		return "ActivateWindow(Music,%s,return)" % path

	if path_lower.startswith("pvr://tv"):
		return "ActivateWindow(TV,%s,return)" % path

	if path_lower.startswith("pvr://radio"):
		return "ActivateWindow(Radio,%s,return)" % path

	if path_lower.startswith(("addons://", "androidapp://")):
		return "ActivateWindow(AddonBrowser,%s,return)" % path

	if path_lower.startswith("sources://music"):
		return "ActivateWindow(Music,%s,return)" % path

	if path_lower.startswith(("plugin://", "videodb://", "library://video", "sources://video", "special://videoplaylists")):
		return "ActivateWindow(Videos,%s,return)" % path

	return "ActivateWindow(Videos,%s,return)" % path


def get_home_menu_disabled_setting(media_type):
	visible_settings = {
		"movie": "HomeMenuNoMoviesButton",
		"tvshow": "HomeMenuNoTVShowsButton",
		"custom1": "HomeMenuNoCustom1Button",
		"custom2": "HomeMenuNoCustom2Button",
		"custom3": "HomeMenuNoCustom3Button",
		"custom4": "HomeMenuNoCustom4Button",
		"custom5": "HomeMenuNoCustom5Button",
		"custom6": "HomeMenuNoCustom6Button",
	}
	return visible_settings.get(media_type)


def home_menu_disabled(media_type):
	visible_setting = get_home_menu_disabled_setting(media_type)
	return bool(visible_setting and xbmc.getCondVisibility("Skin.HasSetting(%s)" % visible_setting))


def get_plugin_addon_id(path):
	if not path or not path.startswith("plugin://"):
		return ""
	try:
		return path.split("/")[2]
	except:
		return ""


def get_widget_addon_visible_condition(path):
	addon_id = get_plugin_addon_id(path)
	if not addon_id:
		return ""
	return "System.HasAddon(%s)" % addon_id


def add_widget_addon_visible_condition(body, visible_condition):
	if not visible_condition:
		return body
	return body.replace('<include content="', '<include condition="%s" content="' % xml_attribute(visible_condition), 1)

# -------------------------------------------------
# DIRECTORY HELPER
# -------------------------------------------------
def get_favourites_directory():
	favourites_file = "special://profile/favourites.xml"
	if not xbmcvfs.exists(favourites_file):
		return []

	try:
		with xbmcvfs.File(favourites_file, "r") as xml_file:
			xml_data = xml_file.read()

		root = ET.fromstring(xml_data)
	except Exception:
		return []

	results = []
	for favourite in root.findall("favourite"):
		action = str(favourite.text or "").strip()
		if not action:
			continue

		label = favourite.get("name") or "Favourite"
		thumbnail = favourite.get("thumb") or "DefaultFavourites.png"
		results.append({
			"label": label,
			"file": action,
			"thumbnail": thumbnail,
			"filetype": "action",
		})

	return results


def files_get_directory(directory, properties=["title", "file", "thumbnail"]):
    if directory == "favourites://":
        return get_favourites_directory()

    if directory == "fentastic://root":
        return [
            {"label": "Video add-ons", "file": "addons://sources/video/", "thumbnail": "DefaultAddon.png", "filetype": "directory"},
            {"label": "Programs", "file": "addons://sources/executable/", "thumbnail": "DefaultAddon.png", "filetype": "directory"},
            {"label": "Skin playlists", "file": "special://skin/playlists/", "thumbnail": "DefaultPlaylist.png", "filetype": "directory"},
            {"label": "User playlists", "file": "special://profile/playlists/", "thumbnail": "DefaultPlaylist.png", "filetype": "directory"},
            {"label": "Video library", "file": "library://video/", "thumbnail": "DefaultFolder.png", "filetype": "directory"},
            {"label": "Video sources", "file": "sources://video/", "thumbnail": "DefaultFolder.png", "filetype": "directory"},
            {"label": "Music add-ons", "file": "addons://sources/audio/", "thumbnail": "DefaultAddon.png", "filetype": "directory"},
            {"label": "Music library", "file": "library://music/", "thumbnail": "DefaultMusicAlbums.png", "filetype": "directory"},
            {"label": "Music sources", "file": "sources://music/", "thumbnail": "DefaultFolder.png", "filetype": "directory"},
            {"label": "Pictures", "file": "sources://pictures/", "thumbnail": "DefaultPicture.png", "filetype": "directory"},
            {"label": "Live TV", "file": "pvr://tv/", "thumbnail": "DefaultTVShows.png", "filetype": "directory"},
            {"label": "Radio", "file": "pvr://radio/", "thumbnail": "DefaultMusicSongs.png", "filetype": "directory"},
            {"label": "Favourites", "file": "favourites://", "thumbnail": "DefaultFavourites.png", "filetype": "directory"},
        ]

    if directory == "library://video/":
        return [
            {"label": "Movies", "file": "videodb://movies/", "thumbnail": "DefaultMovies.png", "filetype": "directory"},
            {"label": "TV shows", "file": "videodb://tvshows/", "thumbnail": "DefaultTVShows.png", "filetype": "directory"},
            {"label": "Music videos", "file": "videodb://musicvideos/", "thumbnail": "DefaultMusicVideos.png", "filetype": "directory"},
            {"label": "Recently added movies", "file": "videodb://recentlyaddedmovies/", "thumbnail": "DefaultFolder.png", "filetype": "directory"},
            {"label": "Recently added episodes", "file": "videodb://recentlyaddedepisodes/", "thumbnail": "DefaultFolder.png", "filetype": "directory"},
            {"label": "In-progress TV shows", "file": "videodb://inprogresstvshows", "thumbnail": "DefaultFolder.png", "filetype": "directory"},
        ]

    if directory == "library://music/":
        return [
            {"label": "Genres", "file": "musicdb://genres/", "thumbnail": "DefaultMusicGenres.png", "filetype": "directory"},
            {"label": "Artists", "file": "musicdb://artists/", "thumbnail": "DefaultMusicArtists.png", "filetype": "directory"},
            {"label": "Albums", "file": "musicdb://albums/", "thumbnail": "DefaultMusicAlbums.png", "filetype": "directory"},
            {"label": "Songs", "file": "musicdb://songs/", "thumbnail": "DefaultMusicSongs.png", "filetype": "directory"},
            {"label": "Top 100", "file": "musicdb://top100/", "thumbnail": "DefaultMusicTop100.png", "filetype": "directory"},
            {"label": "Recently added albums", "file": "musicdb://recentlyaddedalbums/", "thumbnail": "DefaultMusicRecentlyAdded.png", "filetype": "directory"},
            {"label": "Recently played albums", "file": "musicdb://recentlyplayedalbums/", "thumbnail": "DefaultMusicRecentlyPlayed.png", "filetype": "directory"},
            {"label": "Compilations", "file": "musicdb://compilations/", "thumbnail": "DefaultMusicCompilations.png", "filetype": "directory"},
            {"label": "Years", "file": "musicdb://years/", "thumbnail": "DefaultMusicYears.png", "filetype": "directory"},
            {"label": "Singles", "file": "musicdb://singles/", "thumbnail": "DefaultMusicSongs.png", "filetype": "directory"},
        ]

    allowed_prefixes = (
        "plugin://",
        "library://",
        "videodb://",
        "musicdb://",
        "special://",
        "sources://",
        "pvr://",
        "addons://",
        "androidapp://",
        "favourites://",
    )

    command = {"jsonrpc": "2.0", "id": "FENtastic", "method": "Files.GetDirectory", "params": {"directory": directory, "media": "files", "properties": properties,},}

    try:
        files = get_jsonrpc(command).get("files", [])
        results = [i for i in files if i.get("file", "").startswith(allowed_prefixes) and (i.get("filetype") == "directory" or i.get("file", "").lower().endswith(".xsp"))]
    except:
        results = None

    return results


def get_jsonrpc(request):
    response = xbmc.executeJSONRPC(json.dumps(request))
    result = json.loads(response)
    return result.get("result", None)

# -------------------------------------------------
# CUSTOM PATH MANAGER
# -------------------------------------------------
class CPaths:

    def __init__(self, cpath_setting):
        self.cpath_setting = cpath_setting
        self.cpath_lookup = "'%s'" % (self.cpath_setting + "%")
        self.media_type, self.path_type = self.cpath_setting.split(".", 1)
        if self.path_type == "submenu":
            self.main_include = submenu_include_names.get(self.media_type)
        elif self.cpath_setting == "topbar.custom_menu":
            self.main_include = "TopBarCustomMenuItems"
        else:
            self.main_include = main_include_dict[self.media_type][self.path_type]
        self.refresh_cpaths, self.last_cpath = False, None
        self.connect_database()

    def connect_database(self):
        if not xbmcvfs.exists(settings_path):
            xbmcvfs.mkdir(settings_path)
        self.dbcon = database.connect(database_path, timeout=20)
        try:
            self.dbcon.execute("CREATE TABLE IF NOT EXISTS custom_paths (cpath_setting text unique, cpath_path text, cpath_header text, cpath_type text, cpath_label text, cpath_disabled integer NOT NULL DEFAULT 0)")
            # Serialize migration so simultaneous helper invocations cannot race.
            with self.dbcon:
                self.dbcon.execute("BEGIN IMMEDIATE")
                columns = {row[1] for row in self.dbcon.execute("PRAGMA table_info(custom_paths)")}
                if "cpath_disabled" not in columns:
                    self.dbcon.execute("ALTER TABLE custom_paths ADD COLUMN cpath_disabled integer NOT NULL DEFAULT 0")
            self.dbcur = self.dbcon.cursor()
        except Exception:
            self.dbcon.close()
            raise

    def close(self):
        self.dbcon.close()

    def _scope_rows(self, connection):
        return connection.execute(
            "SELECT * FROM custom_paths WHERE cpath_setting = ? OR cpath_setting LIKE ? ORDER BY cpath_setting",
            (self.cpath_setting, self.cpath_setting + ".%"),
        ).fetchall()

    @contextmanager
    def management_draft(self):
        """Isolate edits; validate XML before committing the matching database rows."""
        real_connection, real_cursor = self.dbcon, self.dbcur
        original = self._scope_rows(real_connection)
        original_refresh = self.refresh_cpaths
        draft = database.connect(":memory:")
        state = {"save": False, "committed": False}
        try:
            real_connection.backup(draft)
            self.dbcon, self.dbcur = draft, draft.cursor()
            self.refresh_cpaths = False
            yield state
            if state["save"]:
                updated = self._scope_rows(draft)
                if updated != original:
                    published = False
                    previous_xml = None
                    target = None
                    try:
                        # Build and parse from the draft before touching live state.
                        self.refresh_cpaths = True
                        maker = {
                            "widget": self.make_widget_xml,
                            "main_menu": self.make_main_menu_xml,
                            "submenu": self.make_submenu_xml,
                            "custom_menu": self.make_topbar_custom_menu_xml,
                        }[self.path_type]
                        xml_path, text = maker(self.fetch_current_cpaths(), reload_skin=False, prepare_only=True)
                        ET.fromstring(text)
                        target = xbmcvfs.translatePath(xml_path)
                        # No lock was held while the user edited. Serialize only
                        # publication and detect another edit to this same section.
                        with real_connection:
                            real_connection.execute("BEGIN IMMEDIATE")
                            conflict = self._scope_rows(real_connection) != original
                            if not conflict:
                                try:
                                    with open(target, "rb") as f:
                                        previous_xml = f.read()
                                except FileNotFoundError:
                                    pass
                                real_connection.execute(
                                    "DELETE FROM custom_paths WHERE cpath_setting = ? OR cpath_setting LIKE ?",
                                    (self.cpath_setting, self.cpath_setting + ".%"),
                                )
                                real_connection.executemany("INSERT INTO custom_paths VALUES (?, ?, ?, ?, ?, ?)", updated)
                                # A failed XML write rolls back the SQLite transaction.
                                atomic_xml_write(target, text)
                                published = True
                        if conflict:
                            dialog.ok("FENtastic", "This configuration changed while you were editing. No changes were saved.")
                        else:
                            state["committed"] = True
                    except Exception as exc:
                        # If SQLite failed to commit after XML publication,
                        # restore the exact previous file (even if it was invalid).
                        rollback_failed = False
                        if published:
                            try:
                                if previous_xml is None:
                                    os.remove(target)
                                else:
                                    _atomic_replace_bytes(target, previous_xml)
                            except OSError as rollback_exc:
                                rollback_failed = True
                                xbmc.log("FENtastic: unable to restore previous configuration XML: %s" % rollback_exc, xbmc.LOGERROR)
                        xbmc.log("FENtastic: unable to save management changes: %s" % exc, xbmc.LOGERROR)
                        if rollback_failed:
                            dialog.ok("FENtastic", "Unable to save configuration or restore the previous XML. Rebuild your menus and widgets.")
                        else:
                            dialog.ok("FENtastic", "Unable to save configuration. No changes were saved.")
        finally:
            self.dbcon, self.dbcur = real_connection, real_cursor
            self.refresh_cpaths = original_refresh or state["committed"]
            draft.close()

    def finish_management_update(self):
        """Publish GUI state and reload only after both writes have succeeded."""
        if self.path_type == "widget":
            invalidate_stacked_widgets()
            if xbmc.getCondVisibility("Skin.HasSetting(ConfluenceLookFeel)"):
                window.setProperty("fentastic.confluence.refresh", "true")
        elif self.path_type == "main_menu":
            self.update_skin_strings()
        elif self.path_type == "submenu":
            self.update_submenu_visibility(self.fetch_current_cpaths())
        self.schedule_skin_reload()

    def add_cpath_to_database(self, cpath_setting, cpath_path, cpath_header, cpath_type, cpath_label):
        self.refresh_cpaths = True
        self.dbcur.execute(
            "INSERT OR REPLACE INTO custom_paths VALUES (?, ?, ?, ?, ?, "
            "COALESCE((SELECT cpath_disabled FROM custom_paths WHERE cpath_setting = ?), 0))",
            (cpath_setting, cpath_path, cpath_header, cpath_type, cpath_label, cpath_setting))
        self.dbcon.commit()

    def update_cpath_in_database(self, cpath_setting, cpath_path, cpath_header, cpath_type, cpath_label):
        self.refresh_cpaths = True
        self.dbcur.execute(
            "UPDATE custom_paths SET cpath_path = ?, cpath_header = ?, cpath_type = ?, cpath_label = ? WHERE cpath_setting = ?",
            (cpath_path, cpath_header, cpath_type, cpath_label, cpath_setting),
        )
        self.dbcon.commit()

    def toggle_cpath_disabled(self, cpath_setting):
        self.dbcur.execute("UPDATE custom_paths SET cpath_disabled = CASE WHEN cpath_disabled = 0 THEN 1 ELSE 0 END WHERE cpath_setting = ?", (cpath_setting,))
        self.dbcon.commit()
        self.refresh_cpaths = True

    def remove_cpath_from_database(self, cpath_setting):
        self.refresh_cpaths = True
        self.dbcur.execute("DELETE FROM custom_paths WHERE cpath_setting = ?", (cpath_setting,))
        self.dbcon.commit()

    def fetch_current_cpaths(self):
        results = self.dbcur.execute("SELECT * FROM custom_paths WHERE cpath_setting LIKE %s" % self.cpath_lookup).fetchall()
        try:
            results.sort(key=lambda k: int(k[0].split(".")[-1]))
        except:
            pass

        current_dict = {}
        for item in results:
            try:
                key = int(item[0].split(".")[-1])
            except:
                key = item[0]

            current_dict[key] = {
                "cpath_setting": item[0],
                "cpath_path": item[1],
                "cpath_header": item[2],
                "cpath_type": item[3],
                "cpath_label": item[4],
                "disabled": bool(item[5]),
            }

        return current_dict

    def fetch_one_cpath(self, cpath_setting):
        result = self.dbcur.execute("SELECT * FROM custom_paths WHERE cpath_setting = ?", (cpath_setting,)).fetchone()
        if result is None:
            return None

        return {
            "cpath_setting": result[0],
            "cpath_path": result[1],
            "cpath_header": result[2],
            "cpath_type": result[3],
            "cpath_label": result[4],
            "disabled": bool(result[5]),
        }


    # -------------------------------------------------
    # PATH BROWSING
    # -------------------------------------------------
    def path_browser(self, label="", file=default_path, thumbnail="", allow_no_path=False, allow_actions=False, allow_dialogs=False):
        show_busy_dialog()
        label = self.clean_header(label)
        results = files_get_directory(file)
        hide_busy_dialog()

        list_items = []

        # Only show "No Path" when we're using this for main menu paths
        if allow_no_path and file == default_path:
            no_path_item = Listitem("[COLOR dodgerblue]-- No Path --[/COLOR]", "Disable action / use no path", offscreen=True)
            no_path_item.setArt({"icon": ""})
            no_path_item.setProperty("item", json.dumps({"label": "No Path", "file": "noop", "thumbnail": ""}))
            list_items.append(no_path_item)

        if file != default_path:
            listitem = Listitem("Use [COLOR dodgerblue]%s[/COLOR] as path" % label, "Set as path", offscreen=True)
            listitem.setArt({"icon": thumbnail})
            listitem.setProperty("item", json.dumps({"label": label, "file": file, "thumbnail": thumbnail}))
            list_items.append(listitem)

        for i in results or []:
            stripped_label = i["label"].replace("[B]", "").replace("[/B]", "")
            while "[COLOR" in stripped_label:
                start = stripped_label.find("[COLOR")
                end = stripped_label.find("]", start) + 1
                stripped_label = stripped_label[:start] + stripped_label[end:]
            stripped_label = stripped_label.replace("[/COLOR]", "")

            is_action = i.get("filetype") == "action"
            item_label = stripped_label if is_action else "%s »" % stripped_label
            item_description = "Use favourite" if is_action else "Browse path..."

            listitem = Listitem(item_label, item_description, offscreen=True)
            listitem.setArt({"icon": i.get("thumbnail") or "DefaultFolder.png"})
            listitem.setProperty("item", json.dumps({
                "label": i["label"],
                "file": i["file"],
                "thumbnail": i.get("thumbnail") or "",
                "filetype": i.get("filetype", "directory"),
            }))
            list_items.append(listitem)

        if file == default_path:
            if allow_dialogs:
                helper_item = Listitem("FENtastic Helper", "Choose a FENtastic Helper action", offscreen=True)
                helper_item.setArt({"icon": "DefaultAddonProgram.png"})
                helper_item.setProperty("item", json.dumps({
                    "label": "FENtastic Helper",
                    "file": "__fentastic_helper__",
                    "thumbnail": "DefaultAddonProgram.png",
                }))
                list_items.append(helper_item)

                dialogs_item = Listitem("FENtastic Dialogs", "Choose a FENtastic dialog", offscreen=True)
                dialogs_item.setArt({"icon": "DefaultAddonProgram.png"})
                dialogs_item.setProperty("item", json.dumps({
                    "label": "FENtastic Dialogs",
                    "file": "__fentastic_dialogs__",
                    "thumbnail": "DefaultAddonProgram.png",
                }))
                list_items.append(dialogs_item)

            manual_item = Listitem("Enter path manually", "Type a Kodi path or built-in action", offscreen=True)
            manual_item.setArt({"icon": "DefaultKeyboard.png"})
            manual_item.setProperty("item", json.dumps({"label": "Manual entry", "file": "__manual_entry__", "thumbnail": ""}))
            list_items.append(manual_item)

        choice = dialog.select("Choose path", list_items, useDetails=True)
        if choice == -1:
            return {}

        choice = json.loads(list_items[choice].getProperty("item"))

        # If user chose "No Path", just return that directly
        if choice["file"] == "noop":
            return choice

        if choice.get("filetype") == "action":
            if not allow_actions:
                dialog.ok("Favourites", "Individual favourites cannot be used as widget paths.")
                return self.path_browser(label=label, file=file, thumbnail=thumbnail, allow_no_path=allow_no_path, allow_actions=allow_actions, allow_dialogs=allow_dialogs)
            return choice

        if choice["file"] == "__fentastic_helper__":
            if not allow_actions:
                dialog.ok("FENtastic Helper", "FENtastic Helper actions cannot be used for widgets.")
                return self.path_browser(label=label, file=file, thumbnail=thumbnail, allow_no_path=allow_no_path, allow_actions=allow_actions, allow_dialogs=allow_dialogs)

            helper_action = choose_fentastic_helper_action()
            if helper_action:
                return helper_action

            return self.path_browser(label=label, file=file, thumbnail=thumbnail, allow_no_path=allow_no_path, allow_actions=allow_actions, allow_dialogs=allow_dialogs)

        if choice["file"] == "__fentastic_dialogs__":
            dialog_action = choose_fentastic_dialog()
            if dialog_action:
                return dialog_action

            return self.path_browser(label=label, file=file, thumbnail=thumbnail, allow_no_path=allow_no_path, allow_actions=allow_actions, allow_dialogs=allow_dialogs)

        if choice["file"] == "__manual_entry__":
            heading = "Enter Kodi path or action" if allow_actions else "Enter Kodi path"
            manual_entry = dialog.input(heading, type=xbmcgui.INPUT_ALPHANUM).strip()

            if not manual_entry:
                return {}

            if not is_valid_manual_entry(manual_entry, allow_actions=allow_actions):
                example = (
                    "Enter a valid Kodi path or one of these actions:[CR][CR]"
                    "[COLOR gold]ActivateWindow(...)[/COLOR][CR]"
                    "[COLOR gold]RunScript(...)[/COLOR]"
                    if allow_actions else
                    "Enter a valid Kodi directory path such as:[CR][CR]"
                    "[COLOR gold]plugin://plugin.video.example/[/COLOR]"
                )
                dialog.ok("Invalid Entry", example)
                return self.path_browser(label=label, file=file, thumbnail=thumbnail, allow_no_path=allow_no_path, allow_actions=allow_actions, allow_dialogs=allow_dialogs)

            return {
                "label": manual_entry,
                "file": manual_entry,
                "thumbnail": "",
            }

        if choice["file"] == file:
            return choice

        return self.path_browser(label=choice["label"], file=choice["file"], thumbnail=choice["thumbnail"], allow_no_path=allow_no_path, allow_actions=allow_actions, allow_dialogs=allow_dialogs)


    # -------------------------------------------------
    # GENERATE XMLs
    # -------------------------------------------------
    def make_main_menu_xml(self, active_cpaths, reload_skin=True, prepare_only=False):
        if not self.refresh_cpaths:
            return
        if not active_cpaths:
            return self.make_default_xml(reload_skin=reload_skin, prepare_only=prepare_only)
        media_types = {
            "movie": (movies_main_menu_xml, xmls.main_menu_movies_xml, "movie.main_menu",),
            "tvshow": (tvshows_main_menu_xml, xmls.main_menu_tvshows_xml, "tvshow.main_menu",),
            "custom1": (custom1_main_menu_xml, xmls.main_menu_custom1_xml, "custom1.main_menu",),
            "custom2": (custom2_main_menu_xml, xmls.main_menu_custom2_xml, "custom2.main_menu",),
            "custom3": (custom3_main_menu_xml, xmls.main_menu_custom3_xml, "custom3.main_menu",),
            "custom4": (custom4_main_menu_xml, xmls.main_menu_custom4_xml, "custom4.main_menu",),
            "custom5": (custom5_main_menu_xml, xmls.main_menu_custom5_xml, "custom5.main_menu",),
            "custom6": (custom6_main_menu_xml, xmls.main_menu_custom6_xml, "custom6.main_menu",),
        }
        media_values = media_types.get(self.media_type)
        if not media_values:
            return
        menu_xml_file, main_menu_xml, key = media_values
        xml_file = "special://skin/xml/%s.xml" % (menu_xml_file)
        main_menu_icon = get_main_menu_icon(self.media_type)

        cpath_entry = active_cpaths[key]
        main_menu_path = cpath_entry["cpath_path"]

        main_menu_onclick = get_activate_window(main_menu_path)

        final_format = main_menu_xml.format(
            main_menu_onclick=xml_text(main_menu_onclick),
            cpath_header=xml_text(cpath_entry.get("cpath_header", "")),
            main_menu_icon=xml_text(main_menu_icon))

        visible_settings = {
                "movie": "HomeMenuNoMoviesButton",
                "tvshow": "HomeMenuNoTVShowsButton",
                "custom1": "HomeMenuNoCustom1Button",
                "custom2": "HomeMenuNoCustom2Button",
                "custom3": "HomeMenuNoCustom3Button",
                "custom4": "HomeMenuNoCustom4Button",
                "custom5": "HomeMenuNoCustom5Button",
                "custom6": "HomeMenuNoCustom6Button",
        }

        visible_setting = visible_settings.get(self.media_type)

        if visible_setting:
                final_format = final_format.replace("<visible>Skin.HasSetting(%s)</visible>" % visible_setting, "<visible>!Skin.HasSetting(%s)</visible>" % visible_setting)

        if prepare_only:
            return xml_file, final_format
        self.write_xml(xml_file, final_format, reload_skin=False)
        self.update_skin_strings()
        if reload_skin:
            self.schedule_skin_reload()

    def make_widget_xml(self, active_cpaths, reload_skin=True, prepare_only=False):
        if not self.refresh_cpaths:
            return
        active_cpaths = {key: item for key, item in active_cpaths.items()
                         if not item.get("disabled")}
        # A tabbed widget with no enabled tabs has no content to render.
        active_cpaths = {key: item for key, item in active_cpaths.items()
                         if widget_has_active_content(item["cpath_type"], item["cpath_path"])}
        if not active_cpaths:
            return self.make_default_xml(reload_skin=reload_skin, prepare_only=prepare_only)
        media_type_to_xml = {
            "movie": movies_widgets_xml,
            "tvshow": tvshows_widgets_xml,
            "custom1": custom1_widgets_xml,
            "custom2": custom2_widgets_xml,
            "custom3": custom3_widgets_xml,
            "custom4": custom4_widgets_xml,
            "custom5": custom5_widgets_xml,
            "custom6": custom6_widgets_xml,
        }
        xml_filename = media_type_to_xml.get(self.media_type)
        xml_file = "special://skin/xml/%s.xml" % xml_filename
        media_type_id = {
            "movie": 19010,
            "tvshow": 22010,
            "custom1": 23010,
            "custom2": 24010,
            "custom3": 25010,
            "custom4": 26010,
            "custom5": 27010,
            "custom6": 28010,
        }
        list_id = media_type_id.get(self.media_type)
        final_format = xmls.media_xml_start.format(main_include=self.main_include)
        favourites_added = False
        for k, v in active_cpaths.items():
            if v["cpath_type"] in tabbed_widget_layouts:
                final_format += self.tabbed_widget_xml(v, list_id + k)
                continue
            original_path = v["cpath_path"]
            if is_favourites_path(original_path):
                if favourites_added:
                    continue
                favourites_added = True
            cpath_list_id = list_id + k
            cpath_path, cpath_header, cpath_type, cpath_label = (get_widget_content_path(original_path), v["cpath_header"], v["cpath_type"], v["cpath_label"],)
            body = (xmls.stacked_media_xml_body if "Stacked" in cpath_type else xmls.media_xml_body)
            body = body.format(cpath_type=xml_attribute(cpath_type), cpath_path=xml_attribute(cpath_path),
                               cpath_header=xml_attribute(cpath_header), cpath_list_id=cpath_list_id)
            body = add_widget_addon_visible_condition(body, get_widget_addon_visible_condition(cpath_path))
            final_format += body
        final_format += xmls.media_xml_end
        from modules.widget_configs import normalize_widget_xml

        section = {"movie": "movies", "tvshow": "tvshows"}.get(self.media_type, self.media_type)
        final_format = normalize_widget_xml(final_format, section, pretty=True)
        if prepare_only:
            return xml_file, final_format
        self.write_xml(xml_file, final_format, reload_skin=False)
        if xbmc.getCondVisibility("Skin.HasSetting(ConfluenceLookFeel)"):
            window.setProperty("fentastic.confluence.refresh", "true")
        if reload_skin:
            self.schedule_skin_reload()

    def tabbed_widget_xml(self, widget, list_id):
        # One static tab selector and one dynamic content container.
        tabs = enabled_tabs(json.loads(widget["cpath_path"]))
        tab_id = str(list_id) + "77"
        # The static selector is generated separately so no inactive source is loaded.
        selector = ET.Element("control", {"type": "list", "id": tab_id})
        for tag, value in (("left", "75"), ("top", "80"), ("width", "1350"),
                           ("height", "90"), ("orientation", "horizontal"),
                           ("onleft", tab_id), ("onright", tab_id),
                           ("ondown", str(list_id))):
            ET.SubElement(selector, tag).text = value
        ET.SubElement(selector, "onback", {"condition": "Skin.HasSetting(CinemaLookFeel)"}).text = "SetFocus(1700)"
        ET.SubElement(selector, "onback", {"condition": "!Skin.HasSetting(CinemaLookFeel)"}).text = "SetFocus(9000)"
        for layout in ("itemlayout", "focusedlayout"):
            node = ET.SubElement(selector, layout, {"width": "270", "height": "90"})
            include = ET.SubElement(node, "include", {"content": "WidgetTabLabel"})
            active = "true" if layout == "focusedlayout" else "String.IsEqual(ListItem.Property(tab_index),Container(%s).ListItem.Property(tab_index))" % tab_id
            ET.SubElement(include, "param", {"name": "active", "value": active})
            if layout == "focusedlayout":
                ET.SubElement(include, "param", {"name": "focused", "value": "true"})
        content = ET.SubElement(selector, "content")
        for index, tab in enumerate(tabs):
            item = ET.SubElement(content, "item")
            ET.SubElement(item, "property", {"name": "tab_index"}).text = str(index + 1)
            ET.SubElement(item, "label").text = tab["label"]
            ET.SubElement(item, "property", {"name": "path"}).text = get_widget_content_path(tab["path"])
            ET.SubElement(item, "onclick").text = "SetFocus(%s)" % list_id
            condition = get_widget_addon_visible_condition(tab["path"])
            if condition:
                ET.SubElement(item, "visible").text = condition
        kind = widget["cpath_type"]
        layout = tabbed_widget_layouts[kind]
        poster = ET.Element("include", {"content": "WidgetListTabbedPoster" if layout == "WidgetListPoster" else layout})
        if layout != "WidgetListPoster":
            ET.SubElement(poster, "param", {"name": "tabbed", "value": "true"})
        # LandscapeInfo and categories have less space above the artwork
        # than Poster; increase their top offset for the taller tab label.
        tabbed_top = {"WidgetListEpisodes": "116", "WidgetListBigEpisodes": "121", "WidgetListCategory": "125"}.get(layout)
        if tabbed_top:
            ET.SubElement(poster, "param", {"name": "list_top", "value": tabbed_top})
        for name, value in (("content_path", "$INFO[Container(%s).ListItem.Property(path)]" % tab_id),
                            ("widget_target", "videos"), ("list_id", str(list_id)), ("tab_id", tab_id)):
            ET.SubElement(poster, "param", {"name": name, "value": value})
        for node in (selector, poster):
            if hasattr(ET, "indent"):
                ET.indent(node, space="    ", level=2)
        return "\n        " + ET.tostring(selector, encoding="unicode") + "\n        " + ET.tostring(poster, encoding="unicode")

    def choose_tabbed_display_type(self, tabs, current=None):
        # Same supported display types as standard widgets. Favourites have
        # the same Poster/BigPoster restriction as the standard picker.
        options = tabbed_widget_types[:2] if any(is_favourites_path(t["path"]) for t in tabs) else tabbed_widget_types
        selected = next((index for index, (_, kind) in enumerate(options) if kind == current), 0)
        choice = dialog.select("Choose widget display type", [label for label, _ in options], preselect=selected)
        return options[choice][1] if 0 <= choice < len(options) else None

    def change_tabbed_display_type(self, setting, existing):
        tabs = json.loads(existing["cpath_path"])
        kind = self.choose_tabbed_display_type(tabs, existing["cpath_type"])
        if kind and kind != existing["cpath_type"]:
            title = existing["cpath_header"]
            self.update_cpath_in_database(setting, existing["cpath_path"], title,
                                          kind, tabbed_widget_label(title, tabs, kind))

    def edit_tabbed_widget(self, setting, existing=None):
        tabs = json.loads(existing["cpath_path"]) if existing else []
        original_tabs = json.dumps(tabs, ensure_ascii=False)
        kind = existing["cpath_type"] if existing else None
        title = existing["cpath_header"] if existing else dialog.input("Set widget label", defaultt="Tabbed widget")
        if not title:
            return
        while True:
            choices = ["Tab %s : %s" % (i + 1, status_label(t["label"], t.get("disabled"))) for i, t in enumerate(tabs)]
            if len(tabs) < MAX_WIDGET_TABS:
                choices.append("Add tab")
            choice = select_management("Manage widget tabs", choices)
            if choice == CANCEL:
                return
            if choice == SAVE:
                if len(tabs) < 2:
                    dialog.ok("Widget tabs", "At least two tabs are required.")
                    continue
                # Ask for the display type when creating tabs, or if a new
                # Favourites source requires one of its supported layouts.
                if kind is None or (any(is_favourites_path(t["path"]) for t in tabs)
                                    and kind not in dict(tabbed_widget_types[:2]).values()):
                    selected = self.choose_tabbed_display_type(tabs, kind)
                    if not selected:
                        continue
                    kind = selected
                serialized = json.dumps(tabs, ensure_ascii=False)
                if not existing or serialized != original_tabs or kind != existing["cpath_type"]:
                    self.add_cpath_to_database(setting, serialized, title, kind,
                                               tabbed_widget_label(title, tabs, kind))
                return
            if choice == len(tabs):
                if len(tabs) >= MAX_WIDGET_TABS:
                    continue
                result = self.path_browser()
                if result and result.get("file"):
                    label = self.widget_header(result.get("label", ""))
                    if label:
                        tabs.append({"label": label, "path": result["file"]})
                continue
            action = dialog.select("Tab options", list(MOVE_OPTIONS) + ["Rename", "Rebuild", toggle_label(tabs[choice].get("disabled")), "Remove"])
            if action in (0, 1):
                other = (choice + (-1 if action == 0 else 1)) % len(tabs)
                tabs[choice], tabs[other] = tabs[other], tabs[choice]
            elif action in (2, 3):
                target = 0 if action == 2 else len(tabs) - 1
                if choice != target:
                    tabs.insert(target, tabs.pop(choice))
            elif action == 4:
                label = self.widget_header(tabs[choice]["label"])
                if label:
                    tabs[choice]["label"] = label
            elif action == 5:
                result = self.path_browser()
                if result and result.get("file"):
                    tabs[choice]["path"] = result["file"]
            elif action == 6:
                tabs[choice]["disabled"] = not tabs[choice].get("disabled", False)
            elif action == 7:
                tabs.pop(choice)

    def write_xml(self, xml_file, final_format, reload_skin=True):
        atomic_xml_write(xml_file, final_format)
        if reload_skin:
            self.schedule_skin_reload()

    # -------------------------------------------------
    # MENU, WIDGET, AND SUBMENU MANAGEMENT
    # -------------------------------------------------
    def handle_path_browser_results(self, cpath_setting, context, stacked=False):
        result = self.path_browser(allow_no_path=(context == "main_menu"), allow_actions=(context in ("main_menu", "submenu")))
        if not result:
            return None
        cpath_path = result.get("file", None)
        if not cpath_path:
            return None
        default_header = result.get("label", None)
        if context == "widget":
            cpath_header = self.widget_header(default_header)
            if not cpath_header:
                return None
            return self.create_and_update_widget(cpath_setting, cpath_path, cpath_header, stacked=stacked)
        else:
            cpath_header = self.main_menu_header(default_header)
            if not cpath_header:
                return None
            self.add_cpath_to_database(cpath_setting, cpath_path, cpath_header, "", "")
        return True

    def manage_main_menu_path(self):
        with self.management_draft() as edit:
            while True:
                if self.fetch_one_cpath(self.cpath_setting):
                    choice = self.manage_action(self.cpath_setting, "main_menu", confirm=True)
                else:
                    choice = select_management("Main menu options", ["Set main menu path"])
                    if choice == 0:
                        self.handle_path_browser_results(self.cpath_setting, "main_menu")
                if choice in (SAVE, CANCEL):
                    edit["save"] = choice == SAVE
                    break
        if edit["committed"]:
            self.finish_management_update()

    def manage_widgets(self):
        with self.management_draft() as edit:
            edit["save"] = self._edit_widgets()
        if edit["committed"]:
            self.finish_management_update()

    def _edit_widgets(self):
        while True:
            active_cpaths = self.fetch_current_cpaths()
            widget_choices = ["Widget %s : %s" % (count, widget_management_label(active_cpaths.get(count, {}))) for count in range(1, 11)]
            choice = select_management(_management_heading(31765, "Manage widgets"), widget_choices)
            if choice in (SAVE, CANCEL):
                return choice == SAVE
            slot = choice + 1
            existing = active_cpaths.get(slot)
            setting = "%s.%s" % (self.cpath_setting, slot)
            if existing:
                if existing["cpath_type"] in tabbed_widget_layouts:
                    action = dialog.select("Widget options", list(MOVE_OPTIONS) + ["Manage tabs", "Display type", "Rename", "Rebuild", toggle_label(existing.get("disabled")), "Remove"])
                    if action in (0, 1):
                        other = ((slot - 1 + (-1 if action == 0 else 1)) % max_widgets) + 1
                        self.swap_widgets(setting.split("."), slot, other)
                    elif action in (2, 3):
                        self.move_item_to_edge(setting, to_top=action == 2)
                    elif action == 4:
                        self.edit_tabbed_widget(setting, existing)
                    elif action == 5:
                        self.change_tabbed_display_type(setting, existing)
                    elif action == 6:
                        title = self.widget_header(existing["cpath_header"])
                        if title and title.strip() and title != existing["cpath_header"]:
                            # Change only the heading; preserve the saved tab JSON and layout.
                            label = widget_config_label(dict(existing, cpath_header=title))
                            self.update_cpath_in_database(setting, existing["cpath_path"], title,
                                                          existing["cpath_type"], label)
                    elif action == 7:
                        # The existing widget remains in the draft until its replacement is complete.
                        self.choose_widget_kind(setting, existing["cpath_type"])
                    elif action == 8:
                        self.toggle_cpath_disabled(setting)
                    elif action == 9 and dialog.yesno("Widget tabs", "Remove this widget?"):
                        self.remove_cpath_from_database(setting)
                else:
                    self.manage_action(setting, "widget")
                continue
            self.choose_widget_kind(setting)

    def choose_widget_kind(self, setting, current_type=None):
        """Choose the widget family before selecting its source and layout."""
        if current_type in tabbed_widget_layouts:
            preselect = 1
        else:
            preselect = 2 if (current_type or "").endswith("Stacked") else 0
        kind = dialog.select("Choose widget type", ["Standard widget", "Tabbed widget", "Stacked widget"],
                             preselect=preselect)
        if kind == 0:
            self.handle_path_browser_results(setting, "widget")
        elif kind == 1:
            self.edit_tabbed_widget(setting)
        elif kind == 2:
            self.handle_path_browser_results(setting, "widget", stacked=True)

    def make_submenu_xml(self, active_cpaths, reload_skin=True, prepare_only=False):
        if not self.refresh_cpaths:
            return
        active_cpaths = {key: item for key, item in active_cpaths.items() if not item.get("disabled")}
        xml_name = submenu_xml_names.get(self.media_type)
        include_name = submenu_include_names.get(self.media_type)
        if not xml_name or not include_name:
            return
        xml_file = "special://skin/xml/%s.xml" % xml_name
        final_format = xmls.submenu_xml_start.format(include_name=include_name)
        if not active_cpaths:
            final_format += xmls.submenu_xml_empty
        for key in sorted(active_cpaths):
            item = active_cpaths[key]
            submenu_path = item.get("cpath_path", "")
            submenu_label = item.get("cpath_header", "")
            body = xmls.submenu_xml_body.format(submenu_label=xml_text(submenu_label),
                                                submenu_onclick=xml_text(get_activate_window(submenu_path)))
            final_format += body
        final_format += xmls.submenu_xml_end
        if prepare_only:
            return xml_file, final_format
        self.write_xml(xml_file, final_format, reload_skin=False)
        self.update_submenu_visibility(active_cpaths)
        if reload_skin:
            self.schedule_skin_reload()

    def update_submenu_visibility(self, active_cpaths):
        submenu_setting = "FENtastic.Submenu.%s" % self.media_type
        enabled = any(not item.get("disabled") for item in active_cpaths.values())
        xbmc.executebuiltin(("Skin.SetBool(%s)" if enabled else "Skin.Reset(%s)") % submenu_setting)

    def manage_submenu(self):
        with self.management_draft() as edit:
            edit["save"] = self._edit_submenu()
        if edit["committed"]:
            self.finish_management_update()

    def _edit_submenu(self):
        while True:
            active_cpaths = self.fetch_current_cpaths()
            submenu_choices = ["Submenu %s : %s" % (count, status_label(active_cpaths.get(count, {}).get("cpath_header", ""), active_cpaths.get(count, {}).get("disabled"))) for count in range(1, max_submenu_items + 1)]
            choice = select_management(_management_heading(31766, "Manage submenus"), submenu_choices)
            if choice in (SAVE, CANCEL):
                return choice == SAVE

            position = choice + 1
            cpath_setting = "%s.%s" % (self.cpath_setting, position)
            if position in active_cpaths:
                self.manage_action(cpath_setting, "submenu")
            else:
                result = self.path_browser(allow_actions=True, allow_dialogs=True)
                if result:
                    label = dialog.input("Set submenu label", defaultt=result.get("label", ""))
                    if label:
                        self.add_cpath_to_database(cpath_setting, result.get("file", ""), label, "", "")

    def make_topbar_custom_menu_xml(self, active_cpaths, reload_skin=True, topbar_icon=None, prepare_only=False):
        active_cpaths = {key: item for key, item in active_cpaths.items() if not item.get("disabled")}
        xml_file = "special://skin/xml/script-fentastic-topbar_custom_menu.xml"
        # Resolve the chosen filename and geometry now, rather than asking a
        # native radio texture to evaluate a dynamic $VAR expression.
        final_format = xmls.topbar_custom_menu_xml_start.format(
            radio_artwork=topbar_radio_artwork_xml(topbar_icon))
        dialog_helper_modes = {
            "open_search_dialog": 1107,
            "open_trakt_authorization_dialog": 1108,
            "open_authorization_dialog": 1111,
            "open_realdebrid_authorization_dialog": 1113,
            "open_premiumize_authorization_dialog": 1114,
            "open_alldebrid_authorization_dialog": 1115,
            "open_torbox_authorization_dialog": 1116,
            "open_offcloud_authorization_dialog": 1117,
            "open_maintenance_dialog": 1120,
            "open_addon_cache_dialog": 1122,
            "choose_lookfeel": 1152,
            "choose_color": 1154,
            "pre_config": 1158,
            "select_quick_preset": 1127,
            "manage_quick_presets": 1128,
        }

        if not active_cpaths:
            final_format += xmls.topbar_custom_menu_xml_empty
        for key in sorted(active_cpaths):
            item = active_cpaths[key]
            menu_path = item.get("cpath_path", "")
            menu_label = item.get("cpath_header", "")
            dialog_id = next((window_id for mode, window_id in dialog_helper_modes.items() if menu_path == "RunScript(script.fentastic.helper,mode=%s)" % mode), None)
            # Direct dialog paths returned by the FENtastic Dialogs chooser.
            if dialog_id is None and menu_path.startswith("ActivateWindow(") and menu_path.endswith(")"):
                window_id = menu_path[len("ActivateWindow("):-1].strip()
                if window_id.isdigit():
                    dialog_id = int(window_id)
            menu_close = "<onclick>Dialog.Close(all)</onclick>"

            if dialog_id:
                menu_close = (
                    "<onclick>SetProperty(FENtastic.DirectDialog%s,true,home)</onclick>\n"
                    "\t\t\t<onclick>Dialog.Close(1170)</onclick>"
                ) % dialog_id

            body = xmls.topbar_custom_menu_xml_body.format(menu_label=xml_text(menu_label), menu_close=menu_close,
                                                          menu_onclick=xml_text(get_activate_window(menu_path)))
            final_format += body

        final_format += xmls.topbar_custom_menu_xml_end
        if prepare_only:
            return xml_file, final_format
        self.write_xml(xml_file, final_format, reload_skin=reload_skin)

    def set_topbar_custom_menu_heading(self):
        current_heading = xbmc.getInfoLabel("Skin.String(TopBarCustomMenuLabel)") or "Custom Menu"
        heading = dialog.input("Set custom dialog heading", defaultt=current_heading).strip()
        if not heading:
            return
        xbmc.executebuiltin("Skin.SetString(TopBarCustomMenuLabel,%s)" % quoted_skin_string(heading))

    def manage_topbar_custom_menu_icon(self):
        default_icon = "icons/system.png"
        original = xbmc.getInfoLabel("Skin.String(TopBarCustomMenuIcon)") or default_icon
        icon, folder = original, None
        while True:
            choices = [Listitem("Change icon", offscreen=True),
                       Listitem("Restore default icon", offscreen=True)]
            choices[0].setArt({"icon": icon, "thumb": icon})
            choices[1].setArt({"icon": default_icon, "thumb": default_icon})
            choice = select_management("Custom menu icon", choices, use_details=True)
            if choice == CANCEL:
                return
            if choice == SAVE:
                break
            if choice == 0:
                last_folder = normalize_icon_path(folder or xbmc.getInfoLabel("Skin.String(fentastic.last_icon_folder)"))
                if not last_folder or not xbmcvfs.exists(last_folder):
                    last_folder = ICON_ROOT
                result = dialog.browse(2, "Select custom menu icon", "pictures", ".png|.jpg|.jpeg|.gif|.tbn", False, False, last_folder)
                if result and result.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".tbn")):
                    icon = normalize_icon_path(result)
                    folder = icon.replace("\\", "/").rsplit("/", 1)[0] + "/"
            elif choice == 1:
                icon = default_icon
        if folder:
            xbmc.executebuiltin("Skin.SetString(fentastic.last_icon_folder,%s)" % quoted_skin_string(folder))
        if icon != original:
            xbmc.executebuiltin("Skin.SetString(TopBarCustomMenuIcon,%s)" % quoted_skin_string(icon))
            self.make_topbar_custom_menu_xml(self.fetch_current_cpaths(), topbar_icon=icon)

    def manage_topbar_custom_menu(self):
        with self.management_draft() as edit:
            edit["save"] = self._edit_topbar_custom_menu()
        if edit["committed"]:
            self.finish_management_update()

    def _edit_topbar_custom_menu(self):
        while True:
            active_cpaths = self.fetch_current_cpaths()
            menu_choices = ["Custom menu %s : %s" % (count, status_label(active_cpaths.get(count, {}).get("cpath_header", ""), active_cpaths.get(count, {}).get("disabled"))) for count in range(1, max_topbar_custom_menu_items + 1)]

            heading = xbmc.getInfoLabel("Skin.String(TopBarCustomMenuLabel)") or "Custom Menu"
            choice = select_management("Manage %s" % heading, menu_choices)
            if choice in (SAVE, CANCEL):
                return choice == SAVE

            position = choice + 1
            cpath_setting = "%s.%s" % (self.cpath_setting, position)

            if position in active_cpaths:
                self.manage_action(cpath_setting, "topbar_custom_menu")
            else:
                result = self.path_browser(allow_actions=True, allow_dialogs=True)
                if result:
                    label = dialog.input("Set custom menu label", defaultt=result.get("label", ""))
                    if label:
                        self.add_cpath_to_database(cpath_setting, result.get("file", ""), label, "", "")

    # -------------------------------------------------
    # WIDGET CONFIGURATION
    # -------------------------------------------------
    def widget_header(self, default_header):
        header = dialog.input("Set widget label", defaultt=default_header)
        return header or None

    def main_menu_header(self, default_header):
        header = dialog.input("Set Main Menu label", defaultt=default_header)
        return header or None

    def get_widget_type(self, cpath_type):
        for widget_type, widget_list_type in widget_types:
            if widget_list_type == cpath_type:
                return widget_type
            elif "Stacked" in cpath_type and widget_list_type in cpath_type:
                return widget_type
        return None

    def widget_type(self, label="Choose widget display type", type_limit=7, cpath_path=None):
        available_widget_types = (widget_types[0:2] if is_favourites_path(cpath_path) else widget_types[0:type_limit])
        choice = dialog.select(label, [i[0] for i in available_widget_types])
        if choice == -1:
            return None
        return available_widget_types[choice]

    # -------------------------------------------------
    # SKIN SETTINGS AND ACTIONS
    # -------------------------------------------------
    def update_skin_strings(self):
        movie_cpath = self.fetch_one_cpath("movie.main_menu")
        tvshow_cpath = self.fetch_one_cpath("tvshow.main_menu")
        custom1_cpath = self.fetch_one_cpath("custom1.main_menu")
        custom2_cpath = self.fetch_one_cpath("custom2.main_menu")
        custom3_cpath = self.fetch_one_cpath("custom3.main_menu")
        custom4_cpath = self.fetch_one_cpath("custom4.main_menu")
        custom5_cpath = self.fetch_one_cpath("custom5.main_menu")
        custom6_cpath = self.fetch_one_cpath("custom6.main_menu")
        
        movie_cpath_header = movie_cpath.get("cpath_header") if movie_cpath else None
        tvshow_cpath_header = tvshow_cpath.get("cpath_header") if tvshow_cpath else None
        custom1_cpath_header = (custom1_cpath.get("cpath_header") if custom1_cpath else None)
        custom2_cpath_header = (custom2_cpath.get("cpath_header") if custom2_cpath else None)
        custom3_cpath_header = (custom3_cpath.get("cpath_header") if custom3_cpath else None)
        custom4_cpath_header = (custom4_cpath.get("cpath_header") if custom4_cpath else None)
        custom5_cpath_header = (custom5_cpath.get("cpath_header") if custom5_cpath else None)
        custom6_cpath_header = (custom6_cpath.get("cpath_header") if custom6_cpath else None)
        
        default_movie_string_id = 342
        default_tvshow_string_id = 20343
        default_custom1_string = "Custom 1"
        default_custom2_string = "Custom 2"
        default_custom3_string = "Custom 3"
        default_custom4_string = "Custom 4"
        default_custom5_string = "Custom 5"
        default_custom6_string = "Custom 6"
        
        default_movie_value = (xbmc.getLocalizedString(default_movie_string_id) if not movie_cpath_header else movie_cpath_header)
        default_tvshow_value = (xbmc.getLocalizedString(default_tvshow_string_id) if not tvshow_cpath_header else tvshow_cpath_header)
        default_custom1_value = (default_custom1_string if not custom1_cpath_header else custom1_cpath_header)
        default_custom2_value = (default_custom2_string if not custom2_cpath_header else custom2_cpath_header)
        default_custom3_value = (default_custom3_string if not custom3_cpath_header else custom3_cpath_header)
        default_custom4_value = (default_custom4_string if not custom4_cpath_header else custom4_cpath_header)
        default_custom5_value = (default_custom5_string if not custom5_cpath_header else custom5_cpath_header)
        default_custom6_value = (default_custom6_string if not custom6_cpath_header else custom6_cpath_header)
        from modules.backup_restore import load_all_menu_labels

        load_all_menu_labels()

        xbmc.executebuiltin("Skin.SetString(MenuMovieLabelDB,%s)" % quoted_skin_string(default_movie_value))
        xbmc.executebuiltin("Skin.SetString(MenuTVShowLabelDB,%s)" % quoted_skin_string(default_tvshow_value))
        xbmc.executebuiltin("Skin.SetString(MenuCustom1LabelDB,%s)" % quoted_skin_string(default_custom1_value))
        xbmc.executebuiltin("Skin.SetString(MenuCustom2LabelDB,%s)" % quoted_skin_string(default_custom2_value))
        xbmc.executebuiltin("Skin.SetString(MenuCustom3LabelDB,%s)" % quoted_skin_string(default_custom3_value))
        xbmc.executebuiltin("Skin.SetString(MenuCustom4LabelDB,%s)" % quoted_skin_string(default_custom4_value))
        xbmc.executebuiltin("Skin.SetString(MenuCustom5LabelDB,%s)" % quoted_skin_string(default_custom5_value))
        xbmc.executebuiltin("Skin.SetString(MenuCustom6LabelDB,%s)" % quoted_skin_string(default_custom6_value))

    def manage_action(self, cpath_setting, context="widget", confirm=False):
        choices = [("Rename", "rename_path"), ("Rebuild", "remake_path"), ("Remove", "clear_path"),]
        if context in ("widget", "submenu", "topbar_custom_menu"):
            choices = list(zip(MOVE_OPTIONS, ("move_up", "move_down", "move_to_top", "move_to_bottom"))) + choices
        if context == "widget":
            choices.insert(4, ("Display type", "display_type"))

        if context in ("widget", "submenu", "topbar_custom_menu"):
            existing = self.fetch_one_cpath(cpath_setting)
            choices.insert(-1, (toggle_label(existing.get("disabled")), "toggle_disabled"))

        heading = "%s options" % self.path_type.capitalize().replace("_", " ")
        labels = [i[0] for i in choices]
        choice = select_management(heading, labels) if confirm else dialog.select(heading, labels)
        if choice in (SAVE, CANCEL):
            return choice if confirm else None

        action = choices[choice][1]
        if action in ("move_to_top", "move_to_bottom"):
            self.move_item_to_edge(cpath_setting, to_top=action == "move_to_top")

        elif action in ["move_up", "move_down"]:
            parts = cpath_setting.split(".")
            if len(parts) < 3 or not parts[-1].isdigit():
                dialog.ok("FENtastic", "Cannot move this %s" % context)
                return None
            current_order = int(parts[-1])
            if context == "widget":
                max_items = max_widgets
            elif context == "submenu":
                max_items = max_submenu_items
            else:
                max_items = max_topbar_custom_menu_items
            if current_order == 1 and action == "move_up":
                new_order = max_items
            elif current_order == max_items and action == "move_down":
                new_order = 1
            else:
                new_order = (current_order - 1 if action == "move_up" else current_order + 1)
            self.swap_widgets(parts, current_order, new_order)

        elif action == "remake_path":
            if context == "widget":
                existing = self.fetch_one_cpath(cpath_setting)
                if existing:
                    # Keep the original widget until the new configuration is saved.
                    self.choose_widget_kind(cpath_setting, existing["cpath_type"])
                return None
            result = self.path_browser(allow_no_path=(context == "main_menu"), allow_actions=(context in ("main_menu", "submenu", "topbar_custom_menu")), allow_dialogs=(context in ("submenu", "topbar_custom_menu")))
            if result:
                cpath_path = result.get("file", None)
                if context == "submenu":
                    label = dialog.input("Set submenu label", defaultt=result.get("label", ""))
                    if label:
                        self.add_cpath_to_database(cpath_setting, cpath_path, label, "", "")
                elif context == "topbar_custom_menu":
                    label = dialog.input("Set custom menu label", defaultt=result.get("label", ""))
                    if label:
                        self.add_cpath_to_database(cpath_setting, cpath_path, label, "", "")
                elif context == "main_menu":
                    default_header = result.get("label", None)
                    cpath_header = self.main_menu_header(default_header)
                    if not cpath_header:
                        return None
                    self.add_cpath_to_database(cpath_setting, cpath_path, cpath_header, "", "")

        elif action == "rename_path":
            result = self.fetch_one_cpath(cpath_setting)
            if not result:
                return None
            cpath_path = result.get("cpath_path", None)
            cpath_type = result.get("cpath_type", None)
            cpath_label = result.get("cpath_label", None)
            if not cpath_path:
                return None
            default_header = result.get("cpath_header", None)
            if context == "widget":
                cpath_header = self.widget_header(default_header)
                if not cpath_header:
                    return None
                widget_type = self.get_widget_type(result["cpath_type"])
                if not widget_type:
                    return None
                if "Stacked" in cpath_type:
                    cpath_label = "%s | Stacked (%s) | Category" % (cpath_header, widget_type,)
                else:
                    cpath_label = "%s | %s" % (cpath_header, widget_type)
                self.update_cpath_in_database(cpath_setting, cpath_path, cpath_header, result["cpath_type"], cpath_label,)
            elif context == "submenu":
                cpath_header = dialog.input("Set submenu label", defaultt=default_header or "")
                if cpath_header:
                    self.update_cpath_in_database(cpath_setting, cpath_path, cpath_header, "", "")
            elif context == "topbar_custom_menu":
                cpath_header = dialog.input("Set custom menu label", defaultt=default_header or "")
                if cpath_header:
                    self.update_cpath_in_database(cpath_setting, cpath_path, cpath_header, "", "")
            elif context == "main_menu":
                cpath_header = self.main_menu_header(default_header)
                if not cpath_header or not cpath_header.strip():
                    return None
                self.update_cpath_in_database(cpath_setting, cpath_path, cpath_header, "", "")

        elif action == "display_type":
            result = self.fetch_one_cpath(cpath_setting)
            if not result:
                return None
            cpath_path = result.get("cpath_path", None)
            cpath_header = result.get("cpath_header", None)
            if not cpath_path:
                return None
            self.create_and_update_widget(cpath_setting, cpath_path, cpath_header, add_to_db=False,
                                          stacked=(result.get("cpath_type") or "").endswith("Stacked"))

        elif action == "toggle_disabled":
            self.toggle_cpath_disabled(cpath_setting)

        elif action == "clear_path":
            self.remove_cpath_from_database(cpath_setting)
        return None

    def move_item_to_edge(self, cpath_setting, to_top):
        """Move a configured item, preserving all other items and empty slots."""
        parts = cpath_setting.split(".")
        if (len(parts) != 3 or not parts[2].isdigit()
                or ".".join(parts[:2]) != self.cpath_setting):
            return
        if parts[1] == "widget":
            max_items, item_name = max_widgets, "widget"
        elif parts[1] == "submenu":
            max_items, item_name = max_submenu_items, "submenu item"
        elif self.cpath_setting == "topbar.custom_menu":
            max_items, item_name = max_topbar_custom_menu_items, "custom menu item"
        else:
            return
        current_slot = int(parts[2])
        if not 1 <= current_slot <= max_items:
            return
        slot_keys = ["%s.%d" % (self.cpath_setting, slot) for slot in range(1, max_items + 1)]
        if cpath_setting != slot_keys[current_slot - 1]:
            return

        try:
            # A single transaction avoids leaving partially moved items if a
            # database operation fails. Lock before reading the occupied slots.
            with self.dbcon:
                self.dbcon.execute("BEGIN IMMEDIATE")
                placeholders = ",".join("?" for _ in slot_keys)
                rows = self.dbcur.execute(
                    "SELECT cpath_setting FROM custom_paths WHERE cpath_setting IN (%s)" % placeholders,
                    slot_keys,
                ).fetchall()
                configured = {row[0] for row in rows}
                order = [key for key in slot_keys if key in configured]
                if cpath_setting not in configured:
                    return
                index = order.index(cpath_setting)
                destination = 0 if to_top else len(order) - 1
                if index == destination:
                    return

                # Reserve the moved item under a unique temporary key, then
                # shift the intervening occupied slots through the resulting gap.
                # The row's source, label, type and tab JSON are never modified.
                temporary = "%s.reorder.%s" % (self.cpath_setting, uuid.uuid4().hex)
                statement = "UPDATE custom_paths SET cpath_setting = ? WHERE cpath_setting = ?"
                self.dbcur.execute(statement, (temporary, cpath_setting))
                step = -1 if to_top else 1
                while index != destination:
                    self.dbcur.execute(statement, (order[index], order[index + step]))
                    index += step
                self.dbcur.execute(statement, (order[destination], temporary))
            self.refresh_cpaths = True
        except database.Error as exc:
            xbmc.log("FENtastic: unable to reorder %s: %s" % (item_name, exc), xbmc.LOGERROR)
            dialog.ok("FENtastic", "Unable to reorder this %s. No changes were saved." % item_name)

    def swap_widgets(self, parts, current_order, new_order):
        current_widget = f"{parts[0]}.{parts[1]}.{current_order}"
        adjacent_widget = f"{parts[0]}.{parts[1]}.{new_order}"
        self.refresh_cpaths = True
        self.dbcur.execute("UPDATE custom_paths SET cpath_setting = ? WHERE cpath_setting = ?", (f"{parts[0]}.{parts[1]}.temp", current_widget),)
        self.dbcur.execute("UPDATE custom_paths SET cpath_setting = ? WHERE cpath_setting = ?", (current_widget, adjacent_widget),)
        self.dbcur.execute("UPDATE custom_paths SET cpath_setting = ? WHERE cpath_setting = ?", (adjacent_widget, f"{parts[0]}.{parts[1]}.temp"),)
        self.dbcon.commit()

    def create_and_update_widget(self, cpath_setting, cpath_path, cpath_header, add_to_db=True, stacked=False):
        if not cpath_path or not cpath_header:
            return False
        # Favourites only support Poster and BigPoster; they cannot serve as
        # the category source for a stacked widget.
        if stacked and is_favourites_path(cpath_path):
            dialog.ok("Stacked widget", "Favourites cannot be used as a stacked widget source. Choose a category or folder listing instead.")
            return False
        label = "Choose stacked widget display type" if stacked else "Choose widget display type"
        widget_type = self.widget_type(label=label, cpath_path=cpath_path)
        if not widget_type:
            return False
        if stacked:
            cpath_type = "%sStacked" % widget_type[1]
            cpath_label = "%s | Stacked (%s) | Category" % (cpath_header, widget_type[0])
        else:
            cpath_type, cpath_label = widget_type[1], "%s | %s" % (cpath_header, widget_type[0])
        if add_to_db:
            self.add_cpath_to_database(cpath_setting, cpath_path, cpath_header, cpath_type, cpath_label)
        else:
            self.update_cpath_in_database(cpath_setting, cpath_path, cpath_header, cpath_type, cpath_label)
        return True

    # -------------------------------------------------
    # SKIN RELOAD AND REBUILD
    # -------------------------------------------------
    def schedule_skin_reload(self):
        from modules.skin_reload import in_skin_settings
        # Mark pending before returning from management dialogs. Outside
        # settings, retain asynchronous reload/widget initialization.
        if in_skin_settings():
            self.reload_skin()
        else:
            Thread(target=self.reload_skin).start()

    def reload_skin(self):
        from modules.skin_reload import request_skin_reload
        request_skin_reload(restart_widgets=True)

    def clean_header(self, header):
        return header.replace("[B]", "").replace("[/B]", "").replace(" >>", "")

    def remake_main_menus(self):
        self.refresh_cpaths = True
        active_cpaths = self.fetch_current_cpaths()
        if active_cpaths:
            self.make_main_menu_xml(active_cpaths)
        else:
            self.make_default_xml()

    def remake_widgets(self):
        self.refresh_cpaths = True
        active_cpaths = self.fetch_current_cpaths()
        if active_cpaths:
            self.make_widget_xml(active_cpaths)
        else:
            self.make_default_xml()

    def make_default_xml(self, reload_skin=True, prepare_only=False):
            item = default_xmls[self.cpath_setting]

            if self.path_type == "widget":
                final_format = '''<?xml version="1.0" encoding="UTF-8"?>
    <includes>
        <include name="%s">
            <control type="group">
                <width>1</width>
                <height>1</height>
                <visible>false</visible>
            </control>
        </include>
    </includes>''' % item[2]

            elif self.path_type == "main_menu":
                final_format = '''<?xml version="1.0" encoding="UTF-8"?>
    <includes>
        <include name="%s">
            <item>
                <label>Empty</label>
                <onclick>noop</onclick>
                <visible>false</visible>
            </item>
        </include>
    </includes>''' % item[2]

            else:
                final_format = item[1].format(includes_type=item[2])

            xml_file = "special://skin/xml/%s.xml" % item[0]

            if prepare_only:
                return xml_file, final_format
            atomic_xml_write(xml_file, final_format)

            if self.path_type == "widget" and xbmc.getCondVisibility("Skin.HasSetting(ConfluenceLookFeel)"):
                window.setProperty("fentastic.confluence.refresh", "true")
            self.update_skin_strings()

            if reload_skin:
                self.schedule_skin_reload()


# -------------------------------------------------
# MENU MANAGEMENT
# -------------------------------------------------
def _management_heading(string_id, fallback):
    return xbmc.getLocalizedString(string_id) or fallback


def _eligible_menu_types():
    from modules.main_menu_order import get_eligible_configurable_menu_types

    return get_eligible_configurable_menu_types()


def manage_submenus():
    menu_types = _eligible_menu_types()
    if not menu_types:
        dialog.ok("FENtastic", "No configured main menu items are available.")
        return
    choice = dialog.select(_management_heading(31984, "Manage all submenus"), [item[0] for item in menu_types])
    if choice == -1:
        return
    with closing(CPaths("%s.submenu" % menu_types[choice][1])) as cpaths:
        return cpaths.manage_submenu()


def manage_widget_menus():
    menu_types = _eligible_menu_types()
    if not menu_types:
        dialog.ok("FENtastic", "No configured main menu items are available.")
        return
    choice = dialog.select(_management_heading(31983, "Manage all widgets"), [item[0] for item in menu_types])
    if choice == -1:
        return
    with closing(CPaths("%s.widget" % menu_types[choice][1])) as cpaths:
        return cpaths.manage_widgets()


def set_topbar_custom_menu_heading():
    with closing(CPaths("topbar.custom_menu")) as cpaths:
        return cpaths.set_topbar_custom_menu_heading()


def manage_topbar_custom_menu_icon():
    with closing(CPaths("topbar.custom_menu")) as cpaths:
        return cpaths.manage_topbar_custom_menu_icon()


def manage_topbar_custom_menu():
    with closing(CPaths("topbar.custom_menu")) as cpaths:
        return cpaths.manage_topbar_custom_menu()


# -------------------------------------------------
# MAIN MENU ICON MANAGEMENT
# -------------------------------------------------
def manage_main_menu_icon(cpath_setting):
    # Popup UI to manage main menu icon
    media_type = cpath_setting.split(".")[0]
    heading_map = {
        "movie": "Movies main menu icon",
        "tvshow": "TV Shows main menu icon",
        "custom1": "Custom 1 main menu icon",
        "custom2": "Custom 2 main menu icon",
        "custom3": "Custom 3 main menu icon",
        "custom4": "Custom 4 main menu icon",
        "custom5": "Custom 5 main menu icon",
        "custom6": "Custom 6 main menu icon",
    }
    heading = heading_map.get(media_type, "Main menu icon")

    original = xbmc.getInfoLabel("Skin.String(%s)" % cpath_setting)
    icon, folder = original, None
    while True:
        items = [Listitem("Change icon", offscreen=True),
                 Listitem("Restore default icon", offscreen=True)]
        if icon:
            for item in items:
                item.setArt({"icon": icon, "thumb": icon})
        choice = select_management(heading, items, use_details=True)
        if choice == CANCEL:
            return
        if choice == SAVE:
            break
        if choice == 0:
            last_folder = normalize_icon_path(folder or xbmc.getInfoLabel("Skin.String(fentastic.last_icon_folder)"))
            if not last_folder or not xbmcvfs.exists(last_folder):
                last_folder = "special://skin/extras/icons/"
            result = dialog.browse(2, "Select icon image", "pictures", ".png|.jpg|.jpeg|.gif|.tbn", False, False, last_folder)
            if result and result.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".tbn")):
                icon = normalize_icon_path(result)
                folder = icon.replace("\\", "/").rsplit("/", 1)[0] + "/"
        elif choice == 1:
            icon = ""
    if folder:
        xbmc.executebuiltin("Skin.SetString(fentastic.last_icon_folder,%s)" % quoted_skin_string(folder))
    if icon == original:
        return
    xbmc.executebuiltin("Skin.SetString(%s,%s)" % (cpath_setting, quoted_skin_string(icon)))
    xbmcgui.Dialog().notification("FENtastic", "Main menu icon updated" if icon else "Main menu icon cleared", icon, 3000)

    xbmc.sleep(150)
    main_menu_key = "%s.main_menu" % media_type
    with closing(CPaths(main_menu_key)) as cpaths:
        cpaths.remake_main_menus()

    
# -------------------------------------------------
# REBUILD MENUS/WIDGETS
# -------------------------------------------------
def restore_missing_search_history_include():
    name = "script-fentastic-search_history.xml"
    destination = xbmcvfs.translatePath("special://skin/xml/" + name)
    if xbmcvfs.exists(destination):
        return False
    source = xbmcvfs.translatePath("special://skin/resources/default_configs/" + name)
    with open(source, encoding="utf-8-sig") as stream:
        atomic_xml_write(destination, stream.read())
    return True


def remake_all_cpaths(silent=False, inherit_menu_order=True):
    restore_missing_search_history_include()
    repair_search_history_include()
    for item in (
        "movie.widget",
        "tvshow.widget",
        "custom1.widget",
        "custom2.widget",
        "custom3.widget",
        "custom4.widget",
        "custom5.widget",
        "custom6.widget",
    ):
        with closing(CPaths(item)) as cpaths:
            cpaths.refresh_cpaths = True
            active_cpaths = cpaths.fetch_current_cpaths()
            if active_cpaths:
                cpaths.make_widget_xml(active_cpaths, reload_skin=False)
            else:
                cpaths.make_default_xml(reload_skin=False)

    for item in (
        "movie.main_menu",
        "tvshow.main_menu",
        "custom1.main_menu",
        "custom2.main_menu",
        "custom3.main_menu",
        "custom4.main_menu",
        "custom5.main_menu",
        "custom6.main_menu",
    ):
        with closing(CPaths(item)) as cpaths:
            cpaths.refresh_cpaths = True
            active_cpaths = cpaths.fetch_current_cpaths()
            if active_cpaths:
                cpaths.make_main_menu_xml(active_cpaths, reload_skin=False)
            else:
                cpaths.make_default_xml(reload_skin=False)

    for media_type in submenu_types:
        with closing(CPaths("%s.submenu" % media_type)) as submenu:
            submenu.refresh_cpaths = True
            submenu.make_submenu_xml(submenu.fetch_current_cpaths(), reload_skin=False)

    with closing(CPaths("topbar.custom_menu")) as topbar_menu:
        topbar_menu.refresh_cpaths = True
        topbar_menu.make_topbar_custom_menu_xml(
            topbar_menu.fetch_current_cpaths(),
            reload_skin=False,
        )

    from modules.main_menu_order import restore_saved_main_menu_order
    restore_saved_main_menu_order(inherit_current=inherit_menu_order)

    from modules.skin_reload import request_skin_reload
    request_skin_reload(restart_widgets=True)

    if not silent:
        xbmcgui.Dialog().ok("FENtastic", "Menus and widgets rebuilt")


# -------------------------------------------------
# WIDGET STARTUP
# -------------------------------------------------
STACKED_WIDGET_SECTIONS = {
    "movie": 19010,
    "tvshow": 22010,
    "custom1": 23010,
    "custom2": 24010,
    "custom3": 25010,
    "custom4": 26010,
    "custom5": 27010,
    "custom6": 28010,
}


def enabled_widget_sections():
    return tuple(section for section in STACKED_WIDGET_SECTIONS if not home_menu_disabled(section))


def configured_stacked_sources(enabled_sections):
    """Read stacked sources once, without holding SQLite open during provider calls."""
    enabled = set(enabled_sections)
    with closing(CPaths("movie.widget")) as paths:
        rows = paths.dbcur.execute(
            "SELECT cpath_setting, cpath_path, cpath_type FROM custom_paths "
            "WHERE cpath_setting LIKE '%.widget.%'" + enabled_sql(paths.dbcon)
        ).fetchall()
    sources = {}
    for setting, source, kind in rows:
        if "Stacked" not in (kind or "") or not source:
            continue
        parts = setting.split(".")
        if len(parts) != 3 or parts[0] not in enabled or not parts[2].isdigit():
            continue
        slot = int(parts[2])
        if 1 <= slot <= max_widgets:
            sources.setdefault(parts[0], {})[slot] = source
    return sources


def invalidate_stacked_widgets():
    """Discard only ephemeral stacked-widget state after a configuration restore."""
    window = xbmcgui.Window(10000)
    key = "fentastic.starting_widgets"
    window.clearProperty(key + ".generation")
    window.clearProperty(key)
    window.clearProperty(key + ".sections")
    for base in STACKED_WIDGET_SECTIONS.values():
        for slot in range(1, max_widgets + 1):
            for suffix in ("path", "label"):
                prop = "fentastic.%s.%s" % (base + slot, suffix)
                if window.getProperty(prop):
                    window.clearProperty(prop)


def starting_widgets(only_new=False):
    if xbmc.getCondVisibility("Skin.HasSetting(ConfluenceLookFeel)"):
        return
    window = xbmcgui.Window(10000)
    key = "fentastic.starting_widgets"
    sections_key = key + ".sections"
    if window.getProperty(key) == "running":
        return
    sections = enabled_widget_sections()
    generation_key = key + ".generation"
    generation = uuid.uuid4().hex
    previous = set(window.getProperty(sections_key).split(","))
    if only_new and window.getProperty(key) == "finished":
        targets = [section for section in sections if section not in previous]
        if not targets:
            enabled = ",".join(sections)
            if window.getProperty(sections_key) != enabled:
                window.setProperty(sections_key, enabled)
            return
    else:
        targets = sections

    window.setProperty(generation_key, generation)
    window.setProperty(key, "running")
    monitor = xbmc.Monitor()
    first_items = {}

    def cancelled():
        return (monitor.abortRequested() or window.getProperty(generation_key) != generation
                or xbmc.getCondVisibility("Skin.HasSetting(ConfluenceLookFeel)"))
    try:
        sources = configured_stacked_sources(targets)
        for section in targets:
            if cancelled():
                return
            try:
                base_list_id = STACKED_WIDGET_SECTIONS[section]
                for count, source in sorted(sources.get(section, {}).items()):
                    if cancelled():
                        return
                    addon_id = get_plugin_addon_id(source)
                    if addon_id and not xbmc.getCondVisibility("System.HasAddon(%s)" % addon_id):
                        continue
                    list_id = base_list_id + count
                    path_key = "fentastic.%s.path" % list_id
                    label_key = "fentastic.%s.label" % list_id
                    previous_path = window.getProperty(path_key)
                    if source not in first_items:
                        items = files_get_directory(source) or []
                        first = items[0] if items else {}
                        if first.get("label") and first.get("file"):
                            first_items[source] = (first["label"], first["file"])
                    if source not in first_items:
                        continue
                    label, path = first_items[source]
                    if cancelled():
                        return
                    if window.getProperty(path_key) != previous_path:
                        continue
                    if window.getProperty(label_key) != label:
                        window.setProperty(label_key, label)
                    if window.getProperty(path_key) != path:
                        window.setProperty(path_key, path)
            except (OSError, database.Error, RuntimeError, ValueError, TypeError, KeyError) as exc:
                xbmc.log("FENtastic: stacked widget initialization failed for %s (%s)" % (section, type(exc).__name__), xbmc.LOGWARNING)
    except (OSError, database.Error, RuntimeError, ValueError, TypeError) as exc:
        xbmc.log("FENtastic: stacked widget preparation failed (%s)" % type(exc).__name__, xbmc.LOGWARNING)
        if window.getProperty(generation_key) == generation:
            window.clearProperty(key)
        return
    finally:
        if window.getProperty(generation_key) != generation:
            pass
        elif monitor.abortRequested():
            window.clearProperty(key)
        elif window.getProperty(key) == "running":
            window.setProperty(sections_key, ",".join(sections))
            window.setProperty(key, "finished")
