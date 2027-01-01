import os
import json
import shutil
import sqlite3
import tempfile
import xbmc, xbmcaddon, xbmcgui, xbmcvfs
import xml.etree.ElementTree as ET
from modules.skin_reload import in_skin_settings, queue_skin_color, request_skin_reload



translatePath   = xbmcvfs.translatePath
dialog          = xbmcgui.Dialog()
addon_id        = xbmcaddon.Addon().getAddonInfo('id')
addon           = xbmcaddon.Addon(addon_id)
addon_info      = addon.getAddonInfo
addon_path      = translatePath(addon_info('path'))
addon_icon      = os.path.join(addon_path, 'resources', 'icon.png')
home            = translatePath('special://home/')
addon_data      = translatePath('special://profile/addon_data/')
addons_path     = os.path.join(home, 'addons/')
user_path       = os.path.join(home, 'userdata/')
resources       = os.path.join(addon_path, 'resources/')
packages        = os.path.join(addons_path, 'packages/')
db_path         = translatePath('special://database/')
packages        = os.path.join(addons_path, 'packages/')
thumbnails      = os.path.join(user_path, 'Thumbnails')
skin_path       = translatePath('special://skin/')

#Backup/Restore Variables
data_path = os.path.join(user_path, 'addon_data/')
skin_path = translatePath('special://skin/')
skin = ET.parse(os.path.join(skin_path, 'addon.xml'))
root = skin.getroot()
skin_id = root.attrib['id']


# -------------------------------------------------
# Helpers
# -------------------------------------------------  
#Create directory if it doesn't exist
def ensure_dir(path):
    if not xbmcvfs.exists(path):
        xbmcvfs.mkdirs(path)

#Copy file
def copy_file(src, dst):
    try:
        ensure_dir(os.path.dirname(dst))
        xbmcvfs.copy(src, dst)
    except Exception as e:
        dialog.notification("Backup Error", str(e), xbmcgui.NOTIFICATION_ERROR, 3000)

# Fix black screen  
def fix_black_screen():
    if xbmc.getCondVisibility("Skin.HasSetting(TrailerPlaying)"):
        xbmc.executebuiltin("Skin.Reset(TrailerPlaying)")

# Force close Kodi
def force_close():
    os._exit(1)

     
# -------------------------------------------------
# Keymap Backup Helpers
# -------------------------------------------------
def modify_keymap():
    from modules.keymaps import modify_keymap as update_keymap

    return update_keymap()


# -------------------------------------------------
# Select artwork (None, bundled images or custom files)
# -------------------------------------------------
ARTWORK_NONE = "None"
ARTWORK_DEFAULT = "Default"
ARTWORK_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp")


def _artwork_directory(path):
    return path if path.endswith(("/", "\\")) else path + "/"


def _bundled_artwork_path(path, default_dir):
    """Return a portable special:// path for artwork inside the bundled folder."""
    if not path:
        return None
    base = os.path.normpath(xbmcvfs.translatePath(default_dir))
    candidate = os.path.normpath(xbmcvfs.translatePath(path))
    try:
        relative = os.path.relpath(candidate, base)
    except ValueError:
        # A different drive on Windows, for example.
        return None
    if relative == ".":
        return default_dir
    if relative == os.pardir or relative.startswith(os.pardir + os.sep):
        return None
    return default_dir + relative.replace(os.sep, "/")


def _artwork_listitem(label, image):
    item = xbmcgui.ListItem(label)
    item.setArt({"icon": image, "thumb": image})
    return item


def _choose_artwork(dialog_title, default_dir, last_dir, default_entry=None):
    """Show None first in every folder, with thumbnails and external browsing."""
    bundled_last = _bundled_artwork_path(last_dir, default_dir)
    current_dir = _artwork_directory(bundled_last or default_dir)
    if not xbmcvfs.exists(current_dir):
        current_dir = default_dir
    while True:
        entries = [
            (ARTWORK_NONE, "none", None, "DefaultAddonNone.png"),
            ("Browse...", "browse", None, "DefaultAddSource.png"),
        ]
        if default_entry:
            default_label, default_image = default_entry
            entries.insert(0, (default_label, "default", None, default_image))
        if current_dir != default_dir:
            parent_dir = current_dir.rstrip("/").rsplit("/", 1)[0] + "/"
            entries.append(("..", "folder", parent_dir, "DefaultFolderBack.png"))

        folders, files = xbmcvfs.listdir(current_dir)
        for folder in sorted(folders, key=str.casefold):
            folder = folder.rstrip("/\\")
            if folder not in (".", ".."):
                entries.append((folder, "folder", current_dir + folder + "/", "DefaultFolder.png"))
        for filename in sorted(files, key=str.casefold):
            if filename.lower().endswith(ARTWORK_EXTENSIONS):
                path = current_dir + filename
                if default_entry and path == default_entry[1]:
                    continue
                entries.append((filename, "image", path, path))

        items = [_artwork_listitem(label, image) for label, _, _, image in entries]
        choice = dialog.select(dialog_title, items, useDetails=True)
        if choice < 0 or choice >= len(entries):
            return None
        _, action, path, _ = entries[choice]
        if action == "none":
            return ARTWORK_NONE
        if action == "default":
            return ARTWORK_DEFAULT
        if action == "folder":
            current_dir = path
            continue
        if action == "image":
            return path

        # Keep Kodi's native file browser for local, network and other sources.
        start_dir = current_dir if bundled_last or not last_dir else _artwork_directory(last_dir)
        selected = dialog.browse(2, dialog_title, "files", "|".join(ARTWORK_EXTENSIONS),
                                 False, False, start_dir, False)
        if selected and selected.lower().endswith(ARTWORK_EXTENSIONS):
            return selected
        # Cancelling the browser returns to the artwork chooser.


def _set_artwork(skin_string, last_dir_string, dialog_title, default_dir, default_entry=None):
    last_dir = xbmc.getInfoLabel(f"Skin.String({last_dir_string})")
    image_file = _choose_artwork(dialog_title, default_dir, last_dir, default_entry)
    if image_file is None:
        return
    if image_file in (ARTWORK_NONE, ARTWORK_DEFAULT):
        # None is explicit, while Default activates the layout's own default artwork.
        xbmc.executebuiltin(f"Skin.SetString({skin_string},{image_file})", True)
        return

    # Store bundled paths portably; preserve custom local or network paths.
    bundled_file = _bundled_artwork_path(image_file, default_dir)
    stored_path = bundled_file or xbmcvfs.translatePath(image_file)
    if "://" in stored_path:
        folder = stored_path.rsplit("/", 1)[0] + "/"
    else:
        folder = _artwork_directory(os.path.dirname(stored_path))

    if default_entry:
        # Keep file path arguments literal, including commas and quotes.
        def set_path(name, value):
            safe = value.replace('\\', '\\\\').replace('"', '\\"').replace('\r', '').replace('\n', '')
            xbmc.executebuiltin('Skin.SetString(%s,"%s")' % (name, safe), True)
        set_path(last_dir_string, folder)
        set_path(skin_string, stored_path)
    else:
        xbmc.executebuiltin(f"Skin.SetString({last_dir_string},{folder})")
        xbmc.executebuiltin(f"Skin.SetString({skin_string},{stored_path})")


def set_image(target="other"):
    default_background_dir = "special://skin/extras/backgrounds/"
    settings = {
        "home": ("HomeCustomBackground", "LastHomeBackgroundDir",
                 "Choose Home Screen Background Image", default_background_dir),
        "other": ("CustomBackground", "LastBackgroundDir",
                  "Choose Background Image for Other Windows", default_background_dir),
        "search": ("SearchResultsBackground", "LastSearchBackgroundDir",
                   "Choose Search Results Background", "special://skin/extras/search_backgrounds/"),
    }
    return _set_artwork(*settings.get(target, settings["other"]))


def set_image_logo():
    return _set_artwork("CustomLogo", "LastLogoDir", "Choose Custom Home Screen Logo",
                        "special://skin/extras/logos/")


def set_icons_only_logo():
    title = xbmc.getLocalizedString(31234) or "Choose Icons only menu logo"
    default_label = xbmc.getLocalizedString(31235) or "Default (Kodi logo)"
    return _set_artwork("IconsOnlyLogo", "LastIconsOnlyLogoDir", title,
                        "special://skin/extras/logos/icons_only/",
                        (default_label, "special://skin/extras/logos/icons_only/K-logo.png"))


# -------------------------------------------------
# Color Map
# -------------------------------------------------
COLOR_OPTIONS = [
	('FENtastic Plus', 'FENtastic Plus.xml'),
	('FENtastic Hybrid', 'FENtastic Hybrid.xml'),
	('Classic FENtastic', 'Classic FENtastic.xml'),
	('Amber', 'Amber.xml'),
	('Aqua', 'Aqua.xml'),
	('Brown', 'Brown.xml'),
	('Charcoal', 'Charcoal.xml'),
	('Chartreuse', 'Chartreuse.xml'),
	('Cobalt', 'Cobalt.xml'),
	('Concrete', 'Concrete.xml'),
	('Copper', 'Copper.xml'),
	('Crimson', 'Crimson.xml'),
	('Emerald', 'Emerald.xml'),
        ('Estuary', 'Estuary.xml'),
	('Gold', 'Gold.xml'),
	('Green', 'Green.xml'),
	('Indigo', 'Indigo.xml'),
	('Lavender', 'Lavender.xml'),
	('Midnight', 'Midnight.xml'),
        ('Monochrome', 'Monochrome.xml'),
	('Orange', 'Orange.xml'),
	('Pink', 'Pink.xml'),
	('Purple', 'Purple.xml'),
	('Rose', 'Rose.xml'),
	('Sapphire', 'Sapphire.xml'),
	('Slate', 'Slate.xml'),
	('Tangerine', 'Tangerine.xml'),
	('Teal', 'Teal.xml'),
	('Violet', 'Violet.xml')
]


def _normalize_color_name(value):
	return str(value or '').strip().lower().replace('.xml', '').replace('_', ' ').replace('-', ' ')


def _get_color_option(color):
	normalized = _normalize_color_name(color)
	aliases = {'fentastic classic': 'Classic FENtastic', 'fentastic plus': 'FENtastic Plus'}
	normalized = _normalize_color_name(aliases.get(normalized, normalized))

	for label, filename in COLOR_OPTIONS:
	    if normalized in (_normalize_color_name(label), _normalize_color_name(filename)):
		    return label, filename

	return None, None


def set_skin_color(color=None, reload_skin=True, show_notification=False, *, stage_only=False):
	try:
            if not color:
                    color = xbmc.getInfoLabel('Skin.String(CurrentSkinColor)')

            color_label, color_filename = _get_color_option(color)

            if not color_filename:
                    xbmc.log(f'FENtastic: Colour preset not found {color}', xbmc.LOGERROR)
                    return False

            color_path = os.path.join(skin_path, 'colors', color_filename)

            if not xbmcvfs.exists(color_path):
                    xbmc.log(f'FENtastic: Colour file not found {color_path}', xbmc.LOGERROR)
                    return False

            if stage_only or in_skin_settings():
                    xbmc.executebuiltin(f'Skin.SetString(CurrentSkinColor,{color_label})', True)
                    queue_skin_color(color_filename)
                    if reload_skin and not stage_only:
                            request_skin_reload()
                    if show_notification:
                            dialog.notification('FENtastic Plus', f'{color_label} color selected', addon_icon, 3000)
                    return True

            request = {'jsonrpc': '2.0', 'method': 'Settings.SetSettingValue', 'params': {'setting': 'lookandfeel.skincolors', 'value': color_filename}, 'id': 1}

            response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))

            if 'error' in response:
                    xbmc.log(f'FENtastic: Failed to set colour preset {response["error"]}', xbmc.LOGERROR)
                    return False

            xbmc.executebuiltin(f'Skin.SetString(CurrentSkinColor,{color_label})')

            if reload_skin:
                    xbmc.executebuiltin('ReloadSkin()')

            if show_notification:
                    dialog.notification('FENtastic Plus', f'{color_label} color applied', addon_icon, 3000)

            return True

	except Exception as e:
		xbmc.log(f'FENtastic: Failed to set colour preset {e}', xbmc.LOGERROR)
		return False


# Used by version monitoring (version_monitor.py)
def apply_saved_color(color_label=None, reload_skin=False):
	return set_skin_color(color=color_label, reload_skin=reload_skin, show_notification=False)


# -------------------------------------------------
# Preview Colors
# -------------------------------------------------
BUTTON_FOCUS_COLORS = {
	'FENtastic Plus': 'FFC40300',
	'FENtastic Hybrid': 'FFFF8A00',
        'Classic FENtastic': 'FFEAECED',
	'Amber': 'FFFFB300',
	'Aqua': 'FF00D7F5',
	'Brown': 'FF83513F',
	'Charcoal': 'FFA2A2A2',
	'Chartreuse': 'FF4FAF00',
	'Cobalt': 'FF4E86FF',
	'Concrete': 'FFB0BEC5',
	'Copper': 'FFC87533',
	'Crimson': 'FFE51E4F',
	'Emerald': 'FF00A86B',
        'Estuary': 'FF12A0C7',
	'Gold': 'FFCFA700',
	'Green': 'FF24CA7A',
	'Indigo': 'FF6C5CE7',
	'Lavender': 'FFB497FF',
	'Midnight': 'FF2866A4',
        'Monochrome': 'FF3A3D3D',
	'Orange': 'FFCC6E14',
	'Pink': 'FFE91E63',
	'Purple': 'FF845BFB',
	'Rose': 'FFFF8EC4',
	'Sapphire': 'FF0F8BFF',
	'Slate': 'FF6F8FA3',
	'Tangerine': 'FFFFA726',
	'Teal': 'FF009688',
	'Violet': 'FFC050FF'
}

# -------------------------------------------------
# Choose Color Preset
# -------------------------------------------------
def choose_color():
	xbmc.executebuiltin('ActivateWindow(1154)')
	return True


# ----------------------------------------------------------
# FENtastic Look & Feel Experience
# ----------------------------------------------------------
def apply_lookfeel(lookfeel, keep_artwork=False, keep_color=False):
	lookfeel = str(lookfeel or '').strip().lower()
	# A manual Look & Feel change invalidates the previously active quick preset.
	# Preset restoration does not call apply_lookfeel(), so it remains active.
	valid_lookfeels = ('fenplus', 'hybrid', 'cinema', 'classic', 'estuary', 'confluence')
	if lookfeel in valid_lookfeels:
		from modules.quick_presets import clear_active_preset
		clear_active_preset()
		# Applying a built-in look & feel restores its panel defaults.
		# FENtastic Plus uses 40% opacity; Estuary remains opt-out and other
		# compatible layouts remain opt-in, with the original opacity default.
		xbmc.executebuiltin('Skin.Reset(UseEstuaryMainMenuPanel)', True)
		xbmc.executebuiltin('Skin.Reset(DisableEstuaryMainMenuPanel)', True)
		if lookfeel == 'fenplus':
			xbmc.executebuiltin('Skin.SetBool(UseEstuaryMainMenuPanel)', True)
			xbmc.executebuiltin('Skin.SetString(MainMenuPanelOpacity,40%)', True)
		else:
			xbmc.executebuiltin('Skin.Reset(MainMenuPanelOpacity)', True)
		if lookfeel != "confluence":
			xbmc.executebuiltin("Skin.Reset(ConfluenceLookFeel)", True)
	if not keep_artwork and lookfeel in SEARCH_BACKGROUND_DEFAULTS:
		xbmc.executebuiltin('Skin.SetString(SearchResultsBackground,%s)' % search_background_path(SEARCH_BACKGROUND_DEFAULTS[lookfeel]))
		xbmc.executebuiltin('Skin.SetString(SearchBackgroundBrightness,Medium)')
		xbmc.executebuiltin('Skin.SetString(SearchBackgroundOpacity,Off)')

	if lookfeel == 'fenplus':
		if not keep_artwork:
			xbmc.executebuiltin('Skin.SetString(homecustombackground,special://skin/extras/backgrounds/redblur.jpg)')
			xbmc.executebuiltin('Skin.SetString(custombackground,special://skin/extras/backgrounds/redblur.jpg)')
			xbmc.executebuiltin('Skin.SetString(DefaultHomeBackgroundBrightness,Medium)')
			xbmc.executebuiltin('Skin.SetString(DefaultHomeBackgroundDiffuseBrightness,Off)')
			xbmc.executebuiltin('Skin.SetString(DefaultBackgroundBrightness,Medium)')
			xbmc.executebuiltin('Skin.SetString(DefaultBackgroundDiffuseBrightness,Off)')
			xbmc.executebuiltin('Skin.SetString(customlogo,special://skin/extras/logos/fentastic.png)')

		xbmc.executebuiltin('Skin.SetBool(noiconmainmenu)')
		xbmc.executebuiltin('Skin.Reset(NoHighlightMainMenu)')
		xbmc.executebuiltin('Skin.Reset(no_slide_animations)')
		xbmc.executebuiltin('Skin.Reset(HideMainMenuDivider)')
		xbmc.executebuiltin('Skin.SetBool(noiconsilhouettes)')
		xbmc.executebuiltin('Skin.Reset(FENtasticHybrid)')
		xbmc.executebuiltin('Skin.Reset(CinemaLookFeel)')
		xbmc.executebuiltin('Skin.Reset(ClassicFENtastic)')
		xbmc.executebuiltin('Skin.Reset(EstuaryLookFeel)')
		xbmc.executebuiltin('Skin.Reset(StockEstuaryVideoOSD)')
		xbmc.executebuiltin('Skin.Reset(CinemaDefaultEnabled)')

		if not keep_color:
                    set_skin_color(color='FENtastic Plus', reload_skin=False, show_notification=False, stage_only=True)

	elif lookfeel == 'hybrid':
		xbmc.executebuiltin('Skin.Reset(CinemaLookFeel)')
		if not keep_artwork:
			xbmc.executebuiltin('Skin.SetString(homecustombackground,special://skin/extras/backgrounds/pattern3.png)')
			xbmc.executebuiltin('Skin.SetString(custombackground,special://skin/extras/backgrounds/pattern3.png)')
			xbmc.executebuiltin('Skin.SetString(DefaultHomeBackgroundBrightness,Medium)')
			xbmc.executebuiltin('Skin.SetString(DefaultHomeBackgroundDiffuseBrightness,Off)')
			xbmc.executebuiltin('Skin.SetString(DefaultBackgroundBrightness,Medium)')
			xbmc.executebuiltin('Skin.SetString(DefaultBackgroundDiffuseBrightness,Off)')
			xbmc.executebuiltin('Skin.SetString(customlogo,Default)')

		xbmc.executebuiltin('Skin.Reset(noiconmainmenu)')
		xbmc.executebuiltin('Skin.SetBool(NoHighlightMainMenu)')
		xbmc.executebuiltin('Skin.Reset(no_slide_animations)')
		xbmc.executebuiltin('Skin.Reset(HideMainMenuDivider)')
		xbmc.executebuiltin('Skin.SetBool(noiconsilhouettes)')
		xbmc.executebuiltin('Skin.SetBool(FENtasticHybrid)')
		xbmc.executebuiltin('Skin.Reset(CinemaLookFeel)')
		xbmc.executebuiltin('Skin.Reset(ClassicFENtastic)')
		xbmc.executebuiltin('Skin.Reset(EstuaryLookFeel)')
		xbmc.executebuiltin('Skin.Reset(StockEstuaryVideoOSD)')
		xbmc.executebuiltin('Skin.Reset(CinemaDefaultEnabled)')

		if not keep_color:
                    set_skin_color(color='FENtastic Hybrid', reload_skin=False, show_notification=False, stage_only=True)

	elif lookfeel == 'cinema':
		if not keep_artwork:
			xbmc.executebuiltin('Skin.SetString(homecustombackground,"special://skin/extras/backgrounds/various/background (12).jpg")')
			xbmc.executebuiltin('Skin.SetString(custombackground,special://skin/extras/backgrounds/various/background (12).jpg)')
			xbmc.executebuiltin('Skin.SetString(DefaultHomeBackgroundBrightness,Medium)')
			xbmc.executebuiltin('Skin.SetString(DefaultHomeBackgroundDiffuseBrightness,Off)')
			xbmc.executebuiltin('Skin.SetString(DefaultBackgroundBrightness,Medium)')
			xbmc.executebuiltin('Skin.SetString(DefaultBackgroundDiffuseBrightness,Off)')
			xbmc.executebuiltin('Skin.Reset(customlogo)')
			
		xbmc.executebuiltin('Skin.SetBool(no_slide_animations)')
		xbmc.executebuiltin('Skin.SetBool(CinemaLookFeel)')
		xbmc.executebuiltin('Skin.Reset(FENtasticHybrid)')
		xbmc.executebuiltin('Skin.Reset(ClassicFENtastic)')
		xbmc.executebuiltin('Skin.Reset(EstuaryLookFeel)')
		
		if not keep_color:
                    set_skin_color(color='Monochrome', reload_skin=False, show_notification=False, stage_only=True)
	    
	elif lookfeel == 'classic':
		if not keep_artwork:
			xbmc.executebuiltin('Skin.SetString(homecustombackground,special://skin/extras/backgrounds/redblur.jpg)')
			xbmc.executebuiltin('Skin.SetString(custombackground,special://skin/extras/backgrounds/redblur.jpg)')
			xbmc.executebuiltin('Skin.SetString(DefaultHomeBackgroundBrightness,Medium)')
			xbmc.executebuiltin('Skin.SetString(DefaultHomeBackgroundDiffuseBrightness,Off)')
			xbmc.executebuiltin('Skin.SetString(DefaultBackgroundBrightness,Medium)')
			xbmc.executebuiltin('Skin.SetString(DefaultBackgroundDiffuseBrightness,Off)')
			xbmc.executebuiltin('Skin.SetString(customlogo,Default)')

		xbmc.executebuiltin('Skin.Reset(noiconmainmenu)')
		xbmc.executebuiltin('Skin.SetBool(HideMainMenuDivider)')
		xbmc.executebuiltin('Skin.SetBool(NoHighlightMainMenu)')
		xbmc.executebuiltin('Skin.SetBool(noiconsilhouettes)')
		xbmc.executebuiltin('Skin.SetBool(no_slide_animations)')
		xbmc.executebuiltin('Skin.Reset(FENtasticHybrid)')
		xbmc.executebuiltin('Skin.Reset(CinemaLookFeel)')
		xbmc.executebuiltin('Skin.SetBool(ClassicFENtastic)')
		xbmc.executebuiltin('Skin.Reset(EstuaryLookFeel)')
		xbmc.executebuiltin('Skin.Reset(StockEstuaryVideoOSD)')
		xbmc.executebuiltin('Skin.Reset(CinemaDefaultEnabled)')

		if not keep_color:
                    set_skin_color(color='Classic FENtastic', reload_skin=False, show_notification=False, stage_only=True)

	elif lookfeel == 'estuary':
		if not keep_artwork:
			xbmc.executebuiltin('Skin.SetString(homecustombackground,special://skin/extras/backgrounds/estuary.jpg)')
			xbmc.executebuiltin('Skin.SetString(custombackground,special://skin/extras/backgrounds/estuary.jpg)')
			xbmc.executebuiltin('Skin.SetString(DefaultHomeBackgroundBrightness,Medium)')
			xbmc.executebuiltin('Skin.SetString(DefaultHomeBackgroundDiffuseBrightness,100%)')
			xbmc.executebuiltin('Skin.SetString(DefaultBackgroundBrightness,Medium)')
			xbmc.executebuiltin('Skin.SetString(DefaultBackgroundDiffuseBrightness,100%)')
			xbmc.executebuiltin('Skin.SetString(customlogo,Default)')

		xbmc.executebuiltin('Skin.SetBool(noiconmainmenu)')
		xbmc.executebuiltin('Skin.SetBool(HideMainMenuDivider)')
		xbmc.executebuiltin('Skin.Reset(NoHighlightMainMenu)')
		xbmc.executebuiltin('Skin.SetBool(noiconsilhouettes)')
		xbmc.executebuiltin('Skin.SetBool(no_slide_animations)')
		xbmc.executebuiltin('Skin.Reset(FENtasticHybrid)')
		xbmc.executebuiltin('Skin.Reset(CinemaLookFeel)')
		xbmc.executebuiltin('Skin.Reset(ClassicFENtastic)')
		xbmc.executebuiltin('Skin.SetBool(EstuaryLookFeel)')
		xbmc.executebuiltin('Skin.SetBool(StockEstuaryVideoOSD)')
		xbmc.executebuiltin('Skin.Reset(HomeNoSearchButton)')
		xbmc.executebuiltin('Skin.Reset(CinemaDefaultEnabled)')

		if not keep_color:
                    set_skin_color(color='Estuary', reload_skin=False, show_notification=False, stage_only=True)


	elif lookfeel == 'confluence':
		if not keep_artwork:
			xbmc.executebuiltin('Skin.SetString(custombackground,special://skin/extras/backgrounds/confluence_settings.jpg)')
			xbmc.executebuiltin('Skin.SetString(DefaultBackgroundBrightness,Medium)')
			xbmc.executebuiltin('Skin.SetString(DefaultBackgroundDiffuseBrightness,Off)')
			xbmc.executebuiltin('Skin.SetString(homecustombackground,special://skin/extras/backgrounds/confluence.jpg)')
			xbmc.executebuiltin('Skin.SetString(DefaultHomeBackgroundBrightness,Highest)')
			xbmc.executebuiltin('Skin.SetString(DefaultHomeBackgroundDiffuseBrightness,Off)')
			xbmc.executebuiltin('Skin.SetString(customlogo,special://skin/extras/logos/kodi_logo.png)')
		for setting in ('FENtasticHybrid', 'CinemaLookFeel', 'ClassicFENtastic', 'EstuaryLookFeel'):
			xbmc.executebuiltin('Skin.Reset(%s)' % setting)
		xbmc.executebuiltin('Skin.Reset(StockEstuaryVideoOSD)', True)
		xbmc.executebuiltin('Skin.SetBool(ConfluenceLookFeel)', True)
		from modules.cpath_maker import invalidate_stacked_widgets
		invalidate_stacked_widgets()
		if not keep_color:
			set_skin_color(color='Sapphire', reload_skin=False, show_notification=False, stage_only=True)

	# All successful choices, including Keep Current Color, reload immediately.
	# Consume any already queued settings in the same reload.
	if lookfeel in valid_lookfeels:
		request_skin_reload(immediate=True)
		return True

	xbmc.log(f'FENtastic: Invalid Look & Feel style {lookfeel}', xbmc.LOGERROR)
	return False


SEARCH_BACKGROUND_DEFAULTS = {
    'fenplus': 'redblur.jpg',
    'classic': 'redblur.jpg',
    'hybrid': 'pattern6.png',
    'cinema': 'pattern6.png',
    'estuary': 'pattern6.png',
    'confluence': 'confluence.jpg',
}


def search_background_path(filename):
    folder = 'backgrounds' if filename in ('confluence.jpg', 'pattern6.png', 'redblur.jpg') else 'search_backgrounds'
    return 'special://skin/extras/%s/%s' % (folder, filename)


def current_search_background_default():
    for setting, preset in [('ConfluenceLookFeel', 'confluence'), ('CinemaLookFeel', 'cinema'), ('EstuaryLookFeel', 'estuary'),
                            ('FENtasticHybrid', 'hybrid'), ('ClassicFENtastic', 'classic')]:
        if xbmc.getCondVisibility('Skin.HasSetting(%s)' % setting):
            return SEARCH_BACKGROUND_DEFAULTS[preset]
    return SEARCH_BACKGROUND_DEFAULTS['fenplus']


def reset_search_background():
    filename = current_search_background_default()
    xbmc.executebuiltin('Skin.SetString(SearchResultsBackground,%s)' % search_background_path(filename))
    xbmc.executebuiltin('Skin.SetString(SearchBackgroundBrightness,Medium)')
    xbmc.executebuiltin('Skin.SetString(SearchBackgroundOpacity,Off)')
    return True


def choose_lookfeel():
	xbmc.executebuiltin('ActivateWindow(1152)')
	return True


def choose_cinema_section():
	return open_cinema_sections()


def focus_cinema_section():
	section_id = xbmc.getInfoLabel('Window(Home).Property(fentastic.cinema_section)').lower()
	menu_ids = {
		'movies': '19000', 'tvshows': '22000', 'custom1': '23000', 'custom2': '24000',
		'custom3': '25000', 'custom4': '26000', 'custom5': '27000', 'custom6': '28000',
		'music': '7000', 'disc': '21000', 'musicvideos': '16000', 'livetv': '12000',
		'radio': '13000', 'games': '17000', 'addons': '8000', 'pictures': '4000',
		'video': '11000', 'favorites': '14000', 'weather': '15000',
	}
	menu_id = menu_ids.get(section_id)
	if not menu_id:
		xbmc.executebuiltin('SetFocus(1700)')
		return False

	xbmc.executebuiltin('SetFocus(%s)' % menu_id)
	xbmc.sleep(150)
	if not xbmc.getCondVisibility('ControlGroup(%s).HasFocus' % menu_id):
		dialog.notification('Cinema', 'This section has no available widgets.', xbmcgui.NOTIFICATION_INFO, 3000)
		xbmc.executebuiltin('SetFocus(1700)')
		return False
	return True


def select_cinema_section(section_id):
	section_id = str(section_id or '').lower()
	valid_sections = (
		'movies', 'tvshows', 'custom1', 'custom2', 'custom3', 'custom4', 'custom5', 'custom6',
		'music', 'disc', 'musicvideos', 'livetv', 'radio', 'games', 'addons', 'pictures',
		'video', 'favorites', 'weather',
	)
	if section_id not in valid_sections:
		return False
	xbmc.executebuiltin('SetProperty(fentastic.cinema_section,%s,home)' % section_id)
	xbmc.executebuiltin('Dialog.Close(1160)')
	xbmc.sleep(100)
	return focus_cinema_section()


def open_cinema_sections():
	prepare_cinema_sections()
	xbmc.executebuiltin('ActivateWindow(1160)')
	return True


def prepare_cinema_sections():
	xbmc.executebuiltin('Skin.Reset(CinemaSectionsPrepared)')
	sections = (
		('movie', 'CinemaMoviesHasWidgets'),
		('tvshow', 'CinemaTVShowsHasWidgets'),
		('custom1', 'CinemaCustom1HasWidgets'),
		('custom2', 'CinemaCustom2HasWidgets'),
		('custom3', 'CinemaCustom3HasWidgets'),
		('custom4', 'CinemaCustom4HasWidgets'),
		('custom5', 'CinemaCustom5HasWidgets'),
		('custom6', 'CinemaCustom6HasWidgets'),
	)
	database_file = os.path.join(addon_data, 'script.fentastic.helper', 'cpath_cache.db')
	try:
		connection = sqlite3.connect(database_file)
		from modules.item_visibility import enabled_sql, widget_has_active_content
		cursor = connection.cursor()
		for section_id, setting_id in sections:
			result = cursor.execute(
				'SELECT cpath_type, cpath_path FROM custom_paths WHERE cpath_setting LIKE ?' + enabled_sql(connection),
				('%s.widget.%%' % section_id,),
			).fetchall()
			if any(widget_has_active_content(kind, path) for kind, path in result):
				xbmc.executebuiltin('Skin.SetBool(%s)' % setting_id)
			else:
				xbmc.executebuiltin('Skin.Reset(%s)' % setting_id)
	finally:
		if 'connection' in locals():
			connection.close()
	xbmc.executebuiltin('Skin.SetBool(CinemaSectionsPrepared)')
	return True

def get_latest_db(db_type: str) -> str:
    highest_number = -1
    highest_file = None
    for file in os.listdir(db_path):
        if file.startswith(db_type) and file.endswith('.db'):
            try:
                number = int(file[len(db_type):file.index('.db')])
                if number > highest_number:
                    highest_number = number
                    highest_file = file
            except ValueError:
                pass
    if highest_file is not None:
        return os.path.join(db_path, highest_file)

textures_db = get_latest_db('Textures')

#Purge database
def purge_db(db):
    if os.path.exists(db):
        try:
            conn = sqlite3.connect(db)
            cur = conn.cursor()
        except Exception as e:
            xbmc.log("DB Connection Error: %s" % str(e), xbmc.LOGDEBUG)
            return False
    else: 
        xbmc.log('%s not found.' % db, xbmc.LOGINFO)
        return False
    cur.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    for table in cur.fetchall():
        if table[0] == 'version': 
            xbmc.log('Data from table `%s` skipped.' % table[0], xbmc.LOGDEBUG)
        else:
            try:
                cur.execute("DELETE FROM %s" % table[0])
                conn.commit()
                xbmc.log('Data from table `%s` cleared.' % table[0], xbmc.LOGDEBUG)
            except Exception as e:
                xbmc.log("DB Remove Table `%s` Error: %s" % (table[0], str(e)), xbmc.LOGERROR)
    conn.execute('VACUUM')
    conn.close()
    xbmc.log('%s DB Purging Complete.' % db, xbmc.LOGINFO)

#Get size of directory
def get_dir_size(dir_path):
    
    # Get the uncompressed size of a directory
    size = 0
    size_mb = 0
    for path, dirs, files in os.walk(dir_path):
        for name in dirs:
            if name in ['cache', 'temp']:
                pass
        for f in files:
            fp = os.path.join(path, f)
            try:
                size += os.path.getsize(fp)
            except OSError as e:
                xbmc.log(f'Error reading file while getting directory size - {e}', xbmc.LOGINFO)
    size_mb = f"{int(size) / float(1 << 20):.2f}"
    return size_mb

#Kodi Maintenance Stats
packagesize = get_dir_size(packages)
thumbnailsize = get_dir_size(thumbnails)
thumbs = round(float(get_dir_size(thumbnails)), 2)
cleanup = round(float(packagesize) + float(thumbnailsize), 2)

#Clear thumbnails
def clear_thumbnails():
    yes_clear = dialog.yesno('Clear Thumbnails', f'Total Size: [COLOR gold]{thumbnailsize}[/COLOR]\n\nWould you like to clear thumbnails?', nolabel='No', yeslabel='Yes')  # Are you sure?
    if not yes_clear:
        quit()
    else:
        try:
            if os.path.exists(os.path.join(user_path, 'Thumbnails')):
                shutil.rmtree(os.path.join(user_path, 'Thumbnails'))
        except Exception as e:
                xbmc.log('Failed to delete %s. Reason: %s' % (os.path.join(user_path, 'Thumbnails'), e), xbmc.LOGINFO)
                return
        try:
            purge_db(textures_db)
        except:
            xbmc.log('%s DB Purging Failed.' % textures_db, xbmc.LOGINFO)
        xbmc.sleep(1000)
        xbmcgui.Dialog().ok('FENtastic Plus', 'Thumbnails Cleared!\n\nTo refresh thumbs, Kodi will now force close.')  # Thumbnails Deleted
        os._exit(1)

#Clear packages
def clear_packages():
    yes_clear = dialog.yesno('Clear Packages', f'Total Size: [COLOR gold]{packagesize}[/COLOR]\n\nWould you like to clear packages?', nolabel='No', yeslabel='Yes')  # Are you sure?
    if not yes_clear:
        quit()
    else:
        file_count = len([name for name in os.listdir(packages)])
        for filename in os.listdir(packages):
            file_path = os.path.join(packages, filename)
            try:
                   if os.path.isfile(file_path) or os.path.islink(file_path):
                       os.unlink(file_path)
                   elif os.path.isdir(file_path):
                       shutil.rmtree(file_path)
            except Exception as e:
                xbmc.log('Failed to delete %s. Reason: %s' % (file_path, e), xbmc.LOGINFO)
        xbmcgui.Dialog().ok('FENtastic Plus', f'[COLOR gold]{str(file_count)}[/COLOR] Packages Cleared!')  # Packages Deleted

#Set video cache settings    
def advanced_set(buffer, ram, read):
    xbmc.executeJSONRPC('{"jsonrpc":"2.0","method":"Settings.SetSettingValue","params":{"setting":"filecache.buffermode","value":%s},"id":1}' %(buffer))
    xbmc.executeJSONRPC('{"jsonrpc":"2.0","method":"Settings.SetSettingValue","params":{"setting":"filecache.memorysize","value":%s},"id":1}' %(ram))
    xbmc.executeJSONRPC('{"jsonrpc":"2.0","method":"Settings.SetSettingValue","params":{"setting":"filecache.readfactor","value":%s},"id":1}' %(read))
    xbmc.executeJSONRPC('{"jsonrpc":"2.0","method":"Settings.SetSettingValue","params":{"setting":"filecache.chunksize","value":131072},"id":1}')
    xbmc.executebuiltin('ActivateWindowAndFocus(servicesettings), True')
    xbmc.executebuiltin('Action(Back)')

def advanced_settings():
    selection = xbmcgui.Dialog().select('Select the Ram Size of your device', ['1GB Devices (E.g. 1st-3rd gen Firestick/Firestick Lite)','1.5GB Devices (E.g. 4k Firestick)','2GB+ Devices (E.g. Shield Pro/Shield Tube/FireTV Cube)','Default (Reset to Default)'])  # Select Ram Size
    if selection==0:
        advanced_set('2', '128', '0')
    elif selection==1:
        advanced_set('2', '192', '0')
    elif selection==2:
        advanced_set('2', '256', '0')
    elif selection==3:
        advanced_set('4', '20', '400')
    else:
        return
    xbmc.sleep(1000)
    xbmcgui.Dialog().notification('FENtastic Plus', 'Video Cache Settings updated!', addon_icon, 3000)

#Pretty print for xml files
def _pretty_print(current, parent=None, index=-1, depth=0):
    for i, node in enumerate(current):
        _pretty_print(node, current, i, depth + 1)
    if parent is not None:
        if index == 0:
            parent.text = '\n' + ('\t' * depth)
        else:
            parent[index - 1].tail = '\n' + ('\t' * depth)
        if index == len(parent) - 1:
            current.tail = '\n' + ('\t' * (depth - 1))

# Enable/disable Kodi splash using the effective advancedsettings.xml.
def _splash_path():
    profile = translatePath('special://profile/advancedsettings.xml')
    master = translatePath('special://masterprofile/advancedsettings.xml')
    # Kodi falls back to the master profile if the active profile has no file.
    return master if not os.path.exists(profile) and os.path.exists(master) else profile


def _read_splash_settings(path):
    if not os.path.exists(path):
        return ET.ElementTree(ET.Element('advancedsettings'))
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    tree = ET.parse(path, parser=parser)
    if tree.getroot().tag.lower() != 'advancedsettings':
        raise ValueError('Invalid advancedsettings.xml root')
    return tree


def _splash_disabled(tree):
    value = tree.getroot().findtext('splash', default='') or ''
    return value.strip().lower() in ('false', 'no', 'off', 'disabled', '0')


def _set_splash_skin_flag(disabled):
    action = 'Skin.SetBool(NoSplash)' if disabled else 'Skin.Reset(NoSplash)'
    xbmc.executebuiltin(action, True)


def sync_splash_setting():
    try:
        tree = _read_splash_settings(_splash_path())
        _set_splash_skin_flag(_splash_disabled(tree))
    except (OSError, ET.ParseError, ValueError) as exc:
        xbmc.log('FENtastic Plus: Cannot read splash setting: %s' % exc, xbmc.LOGWARNING)


def splash(on_off=None):
    temp_path = None
    try:
        path = _splash_path()
        tree = _read_splash_settings(path)
        root = tree.getroot()
        if on_off is None:
            on_off = 'true' if _splash_disabled(tree) else 'false'
        items = root.findall('splash')
        if not items:
            item = ET.Element('splash')
            item.tail = root.text if len(root) else '\n'
            root.insert(0, item)
            if not root.text or not root.text.strip():
                root.text = root.text if root.text and '\n' in root.text else '\n\t'
            items = [item]
        for item in items:
            item.text = on_off

        # Write atomically so an interrupted write cannot truncate the file.
        fd, temp_path = tempfile.mkstemp(prefix='.advancedsettings-', suffix='.xml', dir=os.path.dirname(path))
        with os.fdopen(fd, 'wb') as handle:
            tree.write(handle, encoding='utf-8', xml_declaration=True)
        if os.path.exists(path):
            shutil.copymode(path, temp_path)
        os.replace(temp_path, path)
        temp_path = None
        _set_splash_skin_flag(on_off == 'false')
        dialog.notification('FENtastic Plus', 'Splash Disabled!' if on_off == 'false' else 'Splash Enabled!', addon_icon, 3000)
    except (OSError, ET.ParseError, ValueError) as exc:
        xbmc.log('FENtastic Plus: Cannot update splash setting: %s' % exc, xbmc.LOGERROR)
        dialog.notification('FENtastic Plus', 'Unable to update advancedsettings.xml', addon_icon, 3000)
    finally:
        if temp_path is not None:
            try:
                os.remove(temp_path)
            except OSError:
                pass


#Focus addon settings
def openAddonSettings(addonId, id1=None, id2=None):
    xbmc.executebuiltin('Addon.OpenSettings(%s)' % addonId)
    if id1 != None and id2 != None:
        xbmc.executebuiltin('SetFocus(%i)' % (id1))
    if id2 != None:
        xbmc.executebuiltin('SetFocus(%i)' % (id2)) 

def tmdbh_mdblist_api():
        openAddonSettings('plugin.video.themoviedb.helper', -196, -175)
        
def rurl_settings_rd():
        openAddonSettings('script.module.resolveurl', -198, -162)

def rurl_settings_pm():
        openAddonSettings('script.module.resolveurl', -198, -173)

def rurl_settings_ad():
        openAddonSettings('script.module.resolveurl', -199, -174)
