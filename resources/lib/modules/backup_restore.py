# -*- coding: utf-8 -*-
import os
import shutil
import xbmc, xbmcaddon, xbmcgui, xbmcvfs
import sqlite3
import zipfile
import tempfile
import json
from contextlib import closing
import xml.etree.ElementTree as ET

dialog = xbmcgui.Dialog()
translatePath = xbmcvfs.translatePath
addon_id = xbmcaddon.Addon().getAddonInfo('id')
addon = xbmcaddon.Addon(addon_id)
addon_info = addon.getAddonInfo
addon_path = translatePath(addon_info('path'))
addon_data = translatePath('special://profile/addon_data/')
addon_icon = translatePath('special://home/addons/script.fentastic.helper/resources/icon.png')

#Skin Backup/Restore Variables
db_dst_dir = xbmcvfs.translatePath("special://profile/addon_data/script.fentastic.helper/")
home = translatePath('special://home/')
user_path = os.path.join(home, 'userdata/')
data_path = os.path.join(user_path, 'addon_data/')
skin_path = translatePath('special://skin/')
skin = ET.parse(os.path.join(skin_path, 'addon.xml'))
root = skin.getroot()
skin_id = root.attrib['id']

#GUI/FAV Variables
gui_file = 'guisettings.xml'
fav_file = 'favourites.xml'
advanced_file = 'advancedsettings.xml'

#Menu/Widget Default Configs
dst_cfg = xbmcvfs.translatePath('special://skin/xml/')
dst_db = os.path.join(addon_data, 'script.fentastic.helper/')

fen_cfg = os.path.join(skin_path, 'resources/pre_configs/Fen_Light_Basic/menus_widgets/')
fen_db = os.path.join(skin_path, 'resources/pre_configs/Fen_Light_Basic/database/')

fen_tk_cfg = os.path.join(skin_path, 'resources/pre_configs/Fen_Light_Trakt/menus_widgets/')
fen_tk_db = os.path.join(skin_path, 'resources/pre_configs/Fen_Light_Trakt/database/')

fen_anime_cfg = os.path.join(skin_path, 'resources/pre_configs/Fen_Light_Anime/menus_widgets/')
fen_anime_db = os.path.join(skin_path, 'resources/pre_configs/Fen_Light_Anime/database/')

red_cfg = os.path.join(skin_path, 'resources/pre_configs/Red_Light_Basic/menus_widgets/')
red_db = os.path.join(skin_path, 'resources/pre_configs/Red_Light_Basic/database/')

red_tk_cfg = os.path.join(skin_path, 'resources/pre_configs/Red_Light_Trakt/menus_widgets/')
red_tk_db = os.path.join(skin_path, 'resources/pre_configs/Red_Light_Trakt/database/')

red_anime_cfg = os.path.join(skin_path, 'resources/pre_configs/Red_Light_Anime/menus_widgets/')
red_anime_db = os.path.join(skin_path, 'resources/pre_configs/Red_Light_Anime/database/')

pov_cfg = os.path.join(skin_path, 'resources/pre_configs/POV_Basic/menus_widgets/')
pov_db = os.path.join(skin_path, 'resources/pre_configs/POV_Basic/database/')

pov_tk_cfg = os.path.join(skin_path, 'resources/pre_configs/POV_Trakt/menus_widgets/')
pov_tk_db = os.path.join(skin_path, 'resources/pre_configs/POV_Trakt/database/')

pov_anime_cfg = os.path.join(skin_path, 'resources/pre_configs/POV_Anime/menus_widgets/')
pov_anime_db = os.path.join(skin_path, 'resources/pre_configs/POV_Anime/database/')

umb_cfg = os.path.join(skin_path, 'resources/pre_configs/Umbrella_Basic/menus_widgets/')
umb_db = os.path.join(skin_path, 'resources/pre_configs/Umbrella_Basic/database/')

umb_tk_cfg = os.path.join(skin_path, 'resources/pre_configs/Umbrella_Trakt/menus_widgets/')
umb_tk_db = os.path.join(skin_path, 'resources/pre_configs/Umbrella_Trakt/database/')

gears_cfg = os.path.join(skin_path, 'resources/pre_configs/The_Gears_Basic/menus_widgets/')
gears_db = os.path.join(skin_path, 'resources/pre_configs/The_Gears_Basic/database/')

gears_tk_cfg = os.path.join(skin_path, 'resources/pre_configs/The_Gears_Trakt/menus_widgets/')
gears_tk_db = os.path.join(skin_path, 'resources/pre_configs/The_Gears_Trakt/database/')

tmdbh_cfg = os.path.join(skin_path, 'resources/pre_configs/TMDbH/menus_widgets/')
tmdbh_db = os.path.join(skin_path, 'resources/pre_configs/TMDbH/database/')


# Only these files are user configuration, not installed skin definitions.
_CONFIG_SECTIONS = ("movies", "tvshows") + tuple("custom%d" % i for i in range(1, 7))
_SUBMENU_SECTIONS = ("movie", "tvshow") + tuple("custom%d" % i for i in range(1, 7))
GENERATED_CONFIG_XMLS = frozenset(
    ["script-fentastic-%s_%s.xml" % (kind, section)
     for kind in ("widget", "main_menu") for section in _CONFIG_SECTIONS]
    + ["script-fentastic-submenu_%s.xml" % section for section in _SUBMENU_SECTIONS]
    + ["script-fentastic-topbar_custom_menu.xml", "script-fentastic-search_history.xml"]
)
CONFIG_XML_NAMES = {name.lower(): name for name in GENERATED_CONFIG_XMLS | {"Includes_MainMenu.xml"}}
# Versions affected by the old broad filename filter may have archived this
# static dialog. Accept those backups, but ignore that member entirely.
LEGACY_STATIC_XMLS = frozenset({"script-fentastic-management.xml"})


def config_xml_name(name):
    return CONFIG_XML_NAMES.get(name.lower())


def fill_missing_generated_xmls(folder):
    """Use installed defaults for includes absent from a legacy configuration."""
    defaults = os.path.join(skin_path, "resources", "default_configs")
    for name in sorted(GENERATED_CONFIG_XMLS):
        dest = os.path.join(folder, name)
        if not os.path.isfile(dest):
            shutil.copy2(os.path.join(defaults, name), dest)


# -------------------------------------------------
# HELPERS
# -------------------------------------------------
def get_keyboard_text(default=""): #Open Kodi keyboard and return input
    kb = xbmc.Keyboard(default, "Enter name for your backup")
    kb.doModal()
    if kb.isConfirmed():
        text = kb.getText().strip()
        return text if text else None
    return None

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

# Check if an addon is installed
def addon_installed(addon_id):
    try:
        xbmcaddon.Addon(addon_id)
        return True
    except:
        return False

# Copy all files from source to destination
def copy_all_files(src_dir, dst_dir, skip=()):
    # Make sure destination exists
    os.makedirs(dst_dir, exist_ok=True)

    # Loop through items in source directory
    for item in os.listdir(src_dir):
        src_path = os.path.join(src_dir, item)
        dst_path = os.path.join(dst_dir, item)

        # Copy only files (skip subdirectories)
        if os.path.isfile(src_path) and item not in skip:
            shutil.copy2(src_path, dst_path)
            
# Delete files starting with
def delete_files_starting_with(directory, prefix):
    # Ensure directory ends with slash
    if not directory.endswith(("/", "\\")):
        directory += "/"

    # List the directory contents
    try:
        dirs, files = xbmcvfs.listdir(directory)
    except Exception as e:
        xbmc.log(f"Error reading directory: {e}", xbmc.LOGERROR)
        return

    # Loop through files and delete those starting with prefix
    for file_name in files:
        if file_name.startswith(prefix):
            full_path = os.path.join(directory, file_name)
            xbmcvfs.delete(full_path)

# Apply Default Config XML files
def apply_default_config_xmls():
    src = xbmcvfs.translatePath('special://skin/resources/default_configs/')
    dst = xbmcvfs.translatePath('special://skin/xml/')

    if not src.endswith(("/", "\\")):
        src += "/"

    if not dst.endswith(("/", "\\")):
        dst += "/"

    if not xbmcvfs.exists(src):
        xbmc.log(f"FENtastic Plus: default config path missing: {src}", xbmc.LOGERROR)
        return False

    dirs, files = xbmcvfs.listdir(src)

    for file_name in files:
        if file_name in GENERATED_CONFIG_XMLS:
            src_file = src + file_name
            dst_file = dst + file_name
            xbmcvfs.copy(src_file, dst_file)

    return True

# Write Main Menu icons to settings
def write_pre_config_main_menu_icons(cfg_src):
    icon_settings = {
        "script-fentastic-main_menu_movies.xml": "movie.main_menu_icon",
        "script-fentastic-main_menu_tvshows.xml": "tvshow.main_menu_icon",
        "script-fentastic-main_menu_custom1.xml": "custom1.main_menu_icon",
        "script-fentastic-main_menu_custom2.xml": "custom2.main_menu_icon",
        "script-fentastic-main_menu_custom3.xml": "custom3.main_menu_icon",
        "script-fentastic-main_menu_custom4.xml": "custom4.main_menu_icon",
        "script-fentastic-main_menu_custom5.xml": "custom5.main_menu_icon",
        "script-fentastic-main_menu_custom6.xml": "custom6.main_menu_icon",
    }

    for file_name, skin_key in icon_settings.items():
        xml_path = os.path.join(cfg_src, file_name)

        if not os.path.exists(xml_path):
            continue

        try:
            with open(xml_path, "r", encoding="utf-8") as f:
                data = f.read()

            start = data.find("<thumb>")
            end = data.find("</thumb>", start)

            if start == -1 or end == -1:
                continue

            icon = data[start + len("<thumb>"):end].strip().replace('"', "'")

            if icon:
                xbmc.executebuiltin(f'Skin.SetString({skin_key},"{icon}")')
                xbmc.sleep(50)

        except Exception as e:
            xbmc.log(f"FENtastic Plus: failed to read pre-config icon from {xml_path}. Reason: {e}",xbmc.LOGERROR)

# Apply Pre-Config XML files
def apply_pre_config(cfg_src, db_src, search_provider):
    from modules.main_menu_order import order_from_xml, render_order, _persist_order
    from modules.cpath_maker import repair_generated_menu_includes
    from modules.widget_configs import repair_native_widget_includes

    # Compose and validate the new configuration away from the live skin.
    # In particular, never keep the destination XML open during os.replace()
    # (Windows rejects that operation with WinError 5).
    defaults = os.path.join(skin_path, "resources", "default_configs")
    with tempfile.TemporaryDirectory(prefix="fentastic_featured_") as staged:
        fill_missing_generated_xmls(staged)
        for name in os.listdir(cfg_src):
            canonical = config_xml_name(name)
            source = os.path.join(cfg_src, name)
            if canonical in GENERATED_CONFIG_XMLS and os.path.isfile(source):
                shutil.copy2(source, os.path.join(staged, canonical))

        # Apply the preset's order to the current skin's definitions. For a
        # legacy preset without an order, use the shipped default, not the
        # current user's order.
        order_src = os.path.join(cfg_src, "Includes_MainMenu.xml")
        if not os.path.isfile(order_src):
            order_src = os.path.join(defaults, "Includes_MainMenu.xml")
        with open(order_src, encoding="utf-8-sig") as f:
            order = order_from_xml(f.read())
        with open(os.path.join(dst_cfg, "Includes_MainMenu.xml"), encoding="utf-8-sig") as f:
            menu_text = f.read()
        updated = render_order(menu_text, order)
        ET.fromstring(updated)
        with open(os.path.join(staged, "Includes_MainMenu.xml"), "w", encoding="utf-8") as f:
            f.write(updated)

        repair_generated_menu_includes(staged, strict=True)
        repair_native_widget_includes(staged, strict=True)
        plan = []
        for name in sorted(os.listdir(staged)):
            src = os.path.join(staged, name)
            if not os.path.isfile(src):
                continue
            if name.endswith(".xml"):
                ET.parse(src)
            plan.append((src, os.path.join(dst_cfg, name)))
        for name in sorted(os.listdir(db_src)):
            src = os.path.join(db_src, name)
            if os.path.isfile(src):
                plan.append((src, os.path.join(dst_db, name)))
        # The existing restore transaction snapshots all destinations and
        # rolls back every applied file if a write fails.
        _apply_restore_plan(plan)

    # Change in-memory skin settings only after the complete file plan succeeds.
    enable_pre_config_home_menu_toggles()
    xbmc.executebuiltin(f'Skin.SetString(current_search_provider,"{search_provider}")')
    _persist_order(order)
    write_pre_config_main_menu_icons(dst_cfg)


# -------------------------------------------------
# BACKUP HELPERS
# -------------------------------------------------
def choose_backup_directory():
    path = xbmcgui.Dialog().browseSingle(3, "Choose Backup Directory", "")

    if not path:
        return

    xbmc.executebuiltin('Skin.SetString(backup_directory,"%s")' % path)
    dialog.ok("FENtastic Plus", "Backup directory saved.[CR][CR]Location:[CR][COLOR=gold]%s[/COLOR]" % os.path.normpath(path))

def get_backup_directory():
    path = xbmc.getInfoLabel("Skin.String(backup_directory)")

    if path:
        return xbmcvfs.translatePath(path)

    return xbmcvfs.translatePath("special://home/backups/FENtastic_Plus/")

def get_backup_subdir(folder_name):
    path = os.path.join(get_backup_directory(), folder_name)
    ensure_dir(path)
    return path

def backup_file(src, dst, backup_name):
    if not xbmcvfs.exists(src):
        xbmcgui.Dialog().notification("FENtastic Plus", "No %s file found." % backup_name, addon_icon, 3000)
        return False

    if xbmcvfs.exists(dst):
        if not xbmcgui.Dialog().yesno("FENtastic Plus", "A %s backup already exists.\n\nDo you want to overwrite it?" % backup_name):
            return False

        if not xbmcvfs.delete(dst):
            xbmc.log("Failed to delete existing %s backup: %s" % (backup_name, dst), xbmc.LOGERROR)
            xbmcgui.Dialog().notification("FENtastic Plus", "Failed to overwrite existing backup.", addon_icon, 3000)
            return False

    if not xbmcvfs.copy(src, dst):
        xbmc.log("Failed to backup %s from %s to %s" % (backup_name, src, dst), xbmc.LOGERROR)
        xbmcgui.Dialog().notification("FENtastic Plus", "Backup Failed", addon_icon, 3000)
        return False

    xbmcgui.Dialog().notification("FENtastic Plus", "Backup Complete", addon_icon, 3000)
    return True

def restore_file(src, dst, backup_name):
    if not xbmcvfs.exists(src):
        xbmcgui.Dialog().notification("FENtastic Plus", "No %s backup found." % backup_name, addon_icon, 3000)
        return False

    if not xbmcgui.Dialog().yesno("FENtastic Plus", "Are you sure?"):
        return False

    if xbmcvfs.exists(dst):
        if not xbmcvfs.delete(dst):
            xbmc.log("Failed to delete existing %s file: %s" % (backup_name, dst), xbmc.LOGERROR)
            xbmcgui.Dialog().notification("FENtastic Plus", "Restore Failed", addon_icon, 3000)
            return False

    if not xbmcvfs.copy(src, dst):
        xbmc.log("Failed to restore %s from %s to %s" % (backup_name, src, dst), xbmc.LOGERROR)
        xbmcgui.Dialog().notification("FENtastic Plus", "Restore Failed", addon_icon, 3000)
        return False

    return True

def import_backup(folder_name, file_name, backup_name):
    src = dialog.browseSingle(1, "Select %s" % backup_name, "")
    if not src:
        return

    dst = os.path.join(get_backup_subdir(folder_name), file_name)

    if os.path.exists(dst):
        if not dialog.yesno("FENtastic Plus", "A %s backup already exists.\n\nOverwrite it?" % backup_name):
            return

        xbmcvfs.delete(dst)

    copy_file(src, dst)

    if dialog.yesno("FENtastic Plus", "%s imported successfully.\n\nRestore it now?" % backup_name):
        if folder_name == "gui_bkup":
            restore_gui()
        else:
            restore_favs()
            
def export_backup(folder_name, backup_name):
    backup_dir = get_backup_subdir(folder_name)

    files = xbmcvfs.listdir(backup_dir)[1]
    if not files:
        dialog.ok("Export Error", "No %s backup found." % backup_name)
        return

    backup_file = files[0]
    src = os.path.join(backup_dir, backup_file)

    dest_dir = dialog.browseSingle(3, "Choose Export Location", "")
    if not dest_dir:
        return

    dst = os.path.join(dest_dir, backup_file)

    copy_file(src, dst)

    dialog.notification("FENtastic Plus", "%s exported." % backup_name, addon_icon, 3000)


# -------------------------------------------------
# GUI & FAVS BACKUP/RESTORE FUNCTIONS
# -------------------------------------------------
# Backup GUI settings
def backup_gui():
    if not xbmcgui.Dialog().yesno("FENtastic Plus", "Are you sure?"):
        return

    src = os.path.join(user_path, gui_file)
    dst = os.path.join(get_backup_subdir("gui_bkup"), gui_file)

    backup_file(src, dst, "GUI settings")

# Restore GUI settings
def restore_gui(gui_save=None):
    if gui_save is None:
        gui_save = get_backup_subdir("gui_bkup")

    src = os.path.join(gui_save, gui_file)
    dst = os.path.join(user_path, gui_file)

    if not restore_file(src, dst, "GUI settings"):
        return
    
    xbmcgui.Dialog().notification("FENtastic Plus", "Restore Complete", addon_icon, 3000)
    xbmcgui.Dialog().ok("FENtastic Plus", "To save changes you now need to force close Kodi.\n\nPress OK to force close Kodi.")
    os._exit(1)

# Backup Favourites
def backup_favs():
    if not xbmcgui.Dialog().yesno("FENtastic Plus", "Are you sure?"):
        return

    src = os.path.join(user_path, fav_file)
    dst = os.path.join(get_backup_subdir("favs_bkup"), fav_file)

    backup_file(src, dst, "favourites")

# Restore Favourites
def restore_favs():
    src = os.path.join(get_backup_subdir("favs_bkup"), fav_file)
    dst = os.path.join(user_path, fav_file)

    if not restore_file(src, dst, "favourites"):
        return

    xbmcgui.Dialog().notification("FENtastic Plus", "Restore Complete", addon_icon, 3000)
    xbmcgui.Dialog().ok("FENtastic Plus", "To save changes you now need to force close Kodi.\n\nPress OK to force close Kodi.")
    os._exit(1)

# Advanced settings backup / restore
# Kodi reads advancedsettings.xml at startup, so a restart is required.
def backup_advanced():
    if not dialog.yesno("FENtastic Plus", "Backup Kodi advancedsettings.xml?"):
        return

    src = translatePath("special://profile/advancedsettings.xml")
    dst = os.path.join(get_backup_subdir("advanced_bkup"), advanced_file)
    if not xbmcvfs.exists(src):
        dialog.notification("FENtastic Plus", "No advancedsettings.xml file found.", addon_icon, 3000)
        return
    try:
        ET.parse(src)
    except Exception as exc:
        dialog.ok("Backup Failed", "Invalid advancedsettings.xml:[CR]%s" % exc)
        return
    backup_file(src, dst, "advanced settings")


def restore_advanced():
    src = os.path.join(get_backup_subdir("advanced_bkup"), advanced_file)
    dst = translatePath("special://profile/advancedsettings.xml")
    if not xbmcvfs.exists(src):
        dialog.notification("FENtastic Plus", "No advanced settings backup found.", addon_icon, 3000)
        return
    try:
        ET.parse(src)
    except Exception as exc:
        dialog.ok("Restore Failed", "Backup is not valid XML:[CR]%s" % exc)
        return
    if not dialog.yesno(
        "Restore Advanced Settings",
        "Replace your current advancedsettings.xml?[CR][CR]"
        "[COLOR=yellow]Warning:[/COLOR] This file may contain device-specific "
        "paths, credentials and playback settings.[CR][CR]"
        "Kodi must be restarted for changes to take effect.",
        nolabel="Cancel", yeslabel="Restore"
    ):
        return

    try:
        _apply_restore_plan([(src, dst)])
    except Exception as exc:
        xbmc.log("FENtastic Plus: advanced settings restore failed: %s" % exc, xbmc.LOGERROR)
        dialog.ok("Restore Failed", "Could not restore advanced settings:[CR]%s" % exc)
        return

    dialog.ok("Restore Complete", "Advanced settings restored.[CR][CR]"
              "Restart Kodi to apply the restored settings.")


def import_advanced():
    src = dialog.browseSingle(1, "Select advancedsettings.xml", "", ".xml")
    if not src:
        return
    try:
        ET.parse(src)
    except Exception as exc:
        dialog.ok("Import Failed", "Selected file is not valid XML:[CR]%s" % exc)
        return
    dst = os.path.join(get_backup_subdir("advanced_bkup"), advanced_file)
    if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dst)):
        dialog.ok("Import Backup", "This file is already the advanced settings backup.")
        return
    if not backup_file(src, dst, "advanced settings"):
        return
    if dialog.yesno("Import Complete", "Advanced settings imported.[CR][CR]Restore them now?",
                    nolabel="No", yeslabel="Yes"):
        restore_advanced()


def export_advanced():
    export_backup("advanced_bkup", "advanced settings")


# Restore Skin Settings
def restore_skin(skin_save):
    if not os.path.exists(skin_save):
        xbmcgui.Dialog().notification("FENtastic Plus", "No default skin settings found.", addon_icon, 3000)
        return

    if not xbmcgui.Dialog().yesno("FENtastic Plus", "Restore the default skin settings.\nAre you sure?"):
        return

    skin_data = os.path.join(data_path, skin_id)
    base_path = translatePath("special://home/addons/skin.fentastic/")
    src = os.path.join(base_path, "resources", "default_colors", "fentastic_plus", "defaults.xml")
    dst = os.path.join(base_path, "colors", "defaults.xml")

    try:
        shutil.copytree(skin_save, skin_data, dirs_exist_ok=True)
        copy_file(src, dst)
    except Exception as e:
        xbmc.log("Failed to restore %s. Reason: %s" % (skin_data, e), xbmc.LOGERROR)
        xbmcgui.Dialog().notification("FENtastic Plus", "Restore Failed", addon_icon, 3000)
        return

    xbmcgui.Dialog().notification("FENtastic Plus", "Restore Complete", addon_icon, 3000)
    xbmcgui.Dialog().ok("FENtastic Plus", "To save changes you now need to force close Kodi.\n\nPress OK to force close Kodi.")
    os._exit(1)


# -------------------------------------------------
# USER-CONFIG BACKUP FUNCTION
# -------------------------------------------------
def backup_config():
    backup_name = get_keyboard_text()
    if not backup_name:
        dialog.ok("Backup Canceled", "No backup name was entered.")
        return

    if (backup_name in (".", "..") or backup_name.endswith((".", " "))
            or any(c in backup_name for c in '\\/:*?"<>|') or any(ord(c) < 32 for c in backup_name)):
        dialog.ok("Backup Canceled", "Invalid backup name.")
        return

    # Backup Gui Settings & Favourites (Optional)
    include_gui = dialog.yesno(
        "Backup GUI Settings",
        "Include Kodi GUI settings in this backup?[CR][CR]"
        "[COLOR=yellow]Warning:[/COLOR] These settings include device-specific "
        "audio, display and hardware options.[CR][CR]"
        "Restoring them on a different device may cause audio, display or playback problems. "
        "Select No if you plan to use this backup on another device.",
        nolabel="No", yeslabel="Yes"
    )

    favs_source = translatePath("special://profile/favourites.xml")
    include_favs = os.path.isfile(favs_source) and dialog.yesno(
        "Backup Favourites", "Include Kodi favourites in this backup?",
        nolabel="No", yeslabel="Yes"
    )

    advanced_source = translatePath("special://profile/advancedsettings.xml")
    include_advanced = os.path.isfile(advanced_source) and dialog.yesno(
        "Backup Advanced Settings",
        "Include Kodi advancedsettings.xml in this backup?[CR][CR]"
        "[COLOR=yellow]Warning:[/COLOR] Advanced settings can contain "
        "device-specific paths, network credentials and playback settings.[CR][CR]"
        "Only restore them on a compatible Kodi installation.",
        nolabel="No", yeslabel="Yes"
    )

    base_backup_dir = get_backup_subdir("User_Configs")
    zip_path = os.path.join(base_backup_dir, backup_name + ".zip")
    if os.path.exists(zip_path) and not dialog.yesno(
            "Backup Exists", "A backup with this name exists.[CR][CR]Overwrite it?"):
        return
    backup_dir = tempfile.mkdtemp(prefix="fentastic_backup_")
    skin_backup_dir = os.path.join(backup_dir, "skin_files")
    skin_settings_backup_dir = os.path.join(backup_dir, "skin_settings")

    try:
        os.makedirs(skin_backup_dir)
        os.makedirs(skin_settings_backup_dir)

        def backup_copy(src, dst):
            if not os.path.isfile(src):
                raise IOError("Required backup source missing: %s" % src)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)

        xml_dir = translatePath("special://skin/xml/")
        for filename in os.listdir(xml_dir):
            canonical = config_xml_name(filename)
            if canonical and os.path.isfile(os.path.join(xml_dir, filename)):
                backup_copy(os.path.join(xml_dir, filename), os.path.join(skin_backup_dir, canonical))

        db_src = translatePath("special://profile/addon_data/script.fentastic.helper/cpath_cache.db")
        if os.path.isfile(db_src):
            with closing(sqlite3.connect(db_src, timeout=10)) as source:
                with closing(sqlite3.connect(os.path.join(backup_dir, "cpath_cache.db"))) as dest:
                    source.backup(dest)

        skin_data_src = os.path.join(addon_data, skin_id)
        if not os.path.isdir(skin_data_src):
            raise IOError("Skin settings directory not found: %s" % skin_data_src)
        shutil.copytree(skin_data_src, os.path.join(skin_settings_backup_dir, skin_id))

        # Capture newly edited shelf settings without waiting for Kodi's disk flush.
        from modules.confluence_shortcuts import snapshot_settings
        shelf_settings = os.path.join(skin_settings_backup_dir, skin_id, "settings.xml")
        with open(shelf_settings, "rb") as f:
            settings_snapshot = snapshot_settings(f.read())
        with open(shelf_settings, "wb") as f:
            f.write(settings_snapshot)

        result = json.loads(xbmc.executeJSONRPC(json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "Settings.GetSettingValue",
            "params": {"setting": "lookandfeel.skincolors"}
        })))
        color_name = result["result"]["value"]
        if not isinstance(color_name, str) or not color_name:
            raise ValueError("No active skin color scheme returned")
        with open(os.path.join(backup_dir, "skin_color.json"), "w", encoding="utf-8") as f:
            json.dump({"lookandfeel.skincolors": color_name}, f)

        # Backup if files exist
        if include_gui:
            backup_copy(translatePath("special://profile/" + gui_file), os.path.join(backup_dir, gui_file))
        if include_favs:
            backup_copy(favs_source, os.path.join(backup_dir, fav_file))
        if include_advanced:
            backup_copy(advanced_source, os.path.join(backup_dir, advanced_file))

        temp_zip = zip_path + ".tmp"
        try:
            with zipfile.ZipFile(temp_zip, "w", zipfile.ZIP_DEFLATED) as zipf:
                for root_dir, dirs, files in os.walk(backup_dir):
                    for filename in files:
                        file_path = os.path.join(root_dir, filename)
                        zipf.write(file_path, os.path.relpath(file_path, backup_dir))
            os.replace(temp_zip, zip_path)
        finally:
            if os.path.exists(temp_zip):
                os.remove(temp_zip)

    except Exception as e:
        xbmc.log("FENtastic Plus: user config backup failed: %s" % e, xbmc.LOGERROR)
        dialog.ok("Backup Failed", "Could not create backup:[CR]%s" % e)
        return
    finally:
        if os.path.isdir(backup_dir):
            shutil.rmtree(backup_dir, ignore_errors=True)

    dialog.ok("Backup Completed",
              "Backup saved as: [COLOR=gold]%s.zip[/COLOR][CR]Location:[CR][COLOR=gold]%s[/COLOR]" %
              (backup_name, os.path.normpath(zip_path)))


def write_restored_skin_color(gui_path, color_name):
    if not os.path.isfile(gui_path):
        raise IOError("Kodi GUI settings file not found: %s" % gui_path)
    tree = ET.parse(gui_path)
    root = tree.getroot()
    setting = root.find(".//setting[@id='lookandfeel.skincolors']")
    if setting is None:
        settings = root.find("settings") if root.tag != "settings" else root
        if settings is None:
            raise ValueError("Unrecognized Kodi GUI settings XML structure")
        setting = ET.SubElement(settings, "setting", {"id": "lookandfeel.skincolors"})
    if "value" in setting.attrib:
        setting.set("value", color_name)
    else:
        setting.text = color_name
    # Write to a temporary file and replace the original only on success.
    temp_path = gui_path + ".fentastic_restore_tmp"
    try:
        tree.write(temp_path, encoding="utf-8", xml_declaration=True)
        os.replace(temp_path, gui_path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


# -------------------------------------------------
# USER-CONFIG RESTORE FUNCTION
# -------------------------------------------------
def _copy_atomic(src, dst):
    """Replace one local file without truncating the existing destination."""
    fd, staged = tempfile.mkstemp(prefix=".fentastic-restore-", suffix=".tmp",
                                 dir=os.path.dirname(dst))
    os.close(fd)
    try:
        shutil.copy2(src, staged)
        os.replace(staged, dst)
    finally:
        if os.path.isfile(staged):
            os.remove(staged)


def _apply_restore_plan(plan):
    """Snapshot all targets first; roll back every applied write/delete on failure.

    A source of None means remove that destination. Keep the recovery copies
    if rollback itself fails (for example, if the device runs out of storage).
    """
    recovery = tempfile.mkdtemp(prefix="fentastic_rollback_")
    originals = {}
    applied = []
    created_dirs = []
    preserve_recovery = False

    def make_parent(path):
        missing = []
        folder = os.path.dirname(path)
        while not os.path.isdir(folder):
            missing.append(folder)
            folder = os.path.dirname(folder)
        for folder in reversed(missing):
            os.mkdir(folder)
            created_dirs.append(folder)

    try:
        # Do not modify anything until every original has been preserved.
        for index, (src, dst) in enumerate(plan):
            if dst in originals:
                raise ValueError("Duplicate restore destination: %s" % dst)
            if os.path.lexists(dst):
                if not os.path.isfile(dst) or os.path.islink(dst):
                    raise IOError("Not a regular restoration target: %s" % dst)
                original = os.path.join(recovery, "%04d.bak" % index)
                shutil.copy2(dst, original)
            else:
                original = None
            originals[dst] = original
            if src is not None and not os.path.isfile(src):
                raise IOError("Missing staged file: %s" % src)

        with open(os.path.join(recovery, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(originals, f, indent=2)

        for src, dst in plan:
            if src is None:
                if originals[dst] is not None:
                    os.remove(dst)
                else:
                    continue
            else:
                make_parent(dst)
                _copy_atomic(src, dst)
            applied.append(dst)
    except Exception as exc:
        failures = []
        for dst in reversed(applied):
            try:
                original = originals[dst]
                if original is None:
                    if os.path.lexists(dst):
                        os.remove(dst)
                else:
                    _copy_atomic(original, dst)
            except Exception as rollback_exc:
                failures.append("%s: %s" % (dst, rollback_exc))
        for folder in reversed(created_dirs):
            try:
                os.rmdir(folder)
            except OSError as rollback_exc:
                failures.append("%s: %s" % (folder, rollback_exc))
        if failures:
            preserve_recovery = True
            xbmc.log("FENtastic Plus: rollback failed: %s" % "; ".join(failures), xbmc.LOGERROR)
            raise RuntimeError("Restore and rollback failed. Recovery files retained at:[CR]%s"
                               % recovery) from exc
        raise RuntimeError("No changes were kept.[CR]%s" % exc) from exc
    finally:
        if not preserve_recovery:
            try:
                shutil.rmtree(recovery)
            except OSError as exc:
                xbmc.log("FENtastic Plus: rollback folder cleanup failed: %s" % exc, xbmc.LOGWARNING)


def _valid_config_xml(name):
    return config_xml_name(name) is not None


def _prepare_config_xmls(backup_folder, xml_dir, settings_path):
    """Migrate archived generated XML, but never reinstall old static skin definitions."""
    from modules.main_menu_order import (ORDER_SETTING, DEFAULT_MENU_ORDER, MENU_ITEMS,
                                         order_from_xml, serialize_order, normalize_order, render_order)
    from modules.cpath_maker import repair_generated_menu_includes
    from modules.widget_configs import repair_native_widget_includes

    names = []
    for name in os.listdir(backup_folder):
        path = os.path.join(backup_folder, name)
        if not os.path.isfile(path):
            continue
        if name.lower() in LEGACY_STATIC_XMLS:
            # A previous release accidentally backed up the installed dialog.
            # Never parse or restore that static definition.
            continue
        canonical = config_xml_name(name)
        if not canonical or canonical in names:
            raise ValueError("Unexpected or duplicate menu/widget XML in backup")
        ET.parse(path)
        if name != canonical:
            os.replace(path, os.path.join(backup_folder, canonical))
        names.append(canonical)
    if not any(name in GENERATED_CONFIG_XMLS for name in names):
        raise ValueError("No generated menu/widget XML files found in backup")

    # Older backups may predate a generated include. Fill only allowlisted
    # configuration files from the installed defaults.
    fill_missing_generated_xmls(backup_folder)
    names = sorted(GENERATED_CONFIG_XMLS | set(names))
    settings_tree = ET.parse(settings_path)
    if settings_tree.getroot().tag != "settings":
        raise ValueError("Invalid skin settings XML")
    setting = next((n for n in settings_tree.getroot().iter("setting")
                    if n.get("id", "").lower() == ORDER_SETTING), None)
    main_member = next((n for n in names if n.lower() == "includes_mainmenu.xml"), None)
    live_main = os.path.join(xml_dir, "Includes_MainMenu.xml")
    with open(live_main, encoding="utf-8-sig") as f:
        live_text = f.read()
    if main_member:
        with open(os.path.join(backup_folder, main_member), encoding="utf-8-sig") as f:
            order = order_from_xml(f.read())
        # Use the actual archived order even if Kodi hadn't flushed the setting.
        os.remove(os.path.join(backup_folder, main_member))
        names.remove(main_member)
    else:
        known = [i for i in ((setting.text or "").split("|") if setting is not None else [])
                 if i in MENU_ITEMS]
        # An older backup without any saved order must not inherit the live menu.
        order = normalize_order(known or DEFAULT_MENU_ORDER)
    if setting is None:
        setting = ET.SubElement(settings_tree.getroot(), "setting", {"id": ORDER_SETTING, "type": "string"})
    setting.text = serialize_order(order)
    setting.set("id", ORDER_SETTING)
    setting.set("type", "string")
    settings_tree.write(settings_path, encoding="utf-8", xml_declaration=True)
    main_text = render_order(live_text, order)
    ET.fromstring(main_text)
    with open(os.path.join(backup_folder, "Includes_MainMenu.xml"), "w", encoding="utf-8") as f:
        f.write(main_text)
    names.append("Includes_MainMenu.xml")

    # All migrations happen in staging; any unexpected error aborts before
    # changing the live skin. Strict mode propagates failed writes/parses.
    repair_generated_menu_includes(backup_folder, strict=True)
    repair_native_widget_includes(backup_folder, strict=True)
    for name in names:
        ET.parse(os.path.join(backup_folder, name))
    return names


def restore_config(selected_filename=None):
    base_backup_dir = get_backup_subdir("User_Configs")
    backups = sorted((name for name in os.listdir(base_backup_dir)
                      if name.lower().endswith('.zip')
                      and os.path.isfile(os.path.join(base_backup_dir, name))),
                     key=str.casefold)
    if selected_filename is None:
        if not backups:
            dialog.ok("Restore Backup", "No backups found in User_Configs.[CR]Import a backup first.")
            return
        index = dialog.select("Choose Backup To Restore", backups)
        if index < 0:
            return
        selected_filename = backups[index]
    if selected_filename not in backups:
        dialog.ok("Restore Error", "Backup not found in User_Configs.")
        return
    zip_path = os.path.join(base_backup_dir, selected_filename)
    selected_backup = os.path.basename(zip_path)
    extract_path = tempfile.mkdtemp(prefix="fentastic_restore_")
    restored = False

    try:
        # Stage, validate and normalize everything before making live writes.
        with zipfile.ZipFile(zip_path, "r") as zipf:
            if zipf.testzip() is not None:
                raise ValueError("Backup ZIP failed its integrity check")
            base = os.path.realpath(extract_path)
            seen = set()
            for info in zipf.infolist():
                name = info.filename.rstrip("/")
                parts = name.split("/")
                target = os.path.realpath(os.path.join(base, name))
                if (not name or "\\" in name or ":" in name or any(p in ("", ".", "..") for p in parts)
                        or any(p.endswith((".", " ")) for p in parts)
                        or not target.startswith(base + os.sep) or name.casefold() in seen
                        or (info.external_attr >> 16) & 0o170000 == 0o120000):
                    raise ValueError("Unsafe or duplicate path in backup ZIP")
                seen.add(name.casefold())
            zipf.extractall(extract_path)

        skin_backup_path = os.path.join(extract_path, "skin_files")
        skin_settings_src = os.path.join(extract_path, "skin_settings", skin_id)
        settings_src = os.path.join(skin_settings_src, "settings.xml")
        if not os.path.isdir(skin_backup_path) or not os.path.isfile(settings_src):
            raise ValueError("Backup is missing skin configuration files")

        xml_dir = translatePath("special://skin/xml/")
        backup_xmls = _prepare_config_xmls(skin_backup_path, xml_dir, settings_src)

        saved_color = None
        color_metadata = os.path.join(extract_path, "skin_color.json")
        if os.path.isfile(color_metadata):
            with open(color_metadata, "r", encoding="utf-8") as f:
                saved_color = json.load(f).get("lookandfeel.skincolors")
            if not isinstance(saved_color, str) or not saved_color:
                raise ValueError("Invalid saved skin color setting")

        gui_src = os.path.join(extract_path, gui_file)
        if os.path.isfile(gui_src):
            ET.parse(gui_src)
            if not dialog.yesno(
                    "Restore GUI Settings",
                    "This backup includes guisettings.xml.[CR][CR]"
                    "[COLOR=yellow]Warning:[/COLOR] Restoring GUI settings will replace "
                    "your current Kodi-wide settings, including device-specific audio, "
                    "display and hardware options.[CR][CR]"
                    "Restoring settings from a different device may cause audio, display "
                    "or playback problems.[CR][CR]"
                    "Restore GUI settings? Select No to keep your current Kodi settings.",
                    nolabel="No", yeslabel="Yes"):
                gui_src = None
        else:
            gui_src = None

        fav_src = os.path.join(extract_path, fav_file)
        if os.path.isfile(fav_src):
            ET.parse(fav_src)
            if not dialog.yesno(
                    "Restore Favourites",
                    "This backup includes favourites.xml.[CR][CR]"
                    "Restoring it will replace your current Kodi favourites.[CR][CR]"
                    "Restore favourites?",
                    nolabel="No", yeslabel="Yes"):
                fav_src = None
        else:
            fav_src = None

        advanced_src = os.path.join(extract_path, advanced_file)
        if os.path.isfile(advanced_src):
            if ET.parse(advanced_src).getroot().tag.lower() != "advancedsettings":
                raise ValueError("Invalid advancedsettings.xml in backup")
            if not dialog.yesno(
                    "Restore Advanced Settings",
                    "This backup includes advancedsettings.xml.[CR][CR]"
                    "[COLOR=yellow]Warning:[/COLOR] This file can contain device-specific "
                    "paths, credentials and playback settings.[CR][CR]"
                    "Restore advanced settings? Select No to keep your current settings.",
                    nolabel="No", yeslabel="Yes"):
                advanced_src = None
        else:
            advanced_src = None

        db_src = os.path.join(extract_path, "cpath_cache.db")
        if os.path.isfile(db_src):
            with closing(sqlite3.connect(db_src)) as db:
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("Invalid menu/widget database")
                db.execute("SELECT cpath_setting, cpath_path, cpath_header, cpath_type, cpath_label "
                           "FROM custom_paths LIMIT 0")

        # Stage even the colour-only GUI change. Declining GUI restoration must
        # not discard the backed-up skin colour (the existing restore behaviour).
        gui_dst = translatePath("special://profile/" + gui_file)
        if saved_color is not None:
            if gui_src is None:
                gui_src = os.path.join(extract_path, "current_gui.xml")
                shutil.copy2(gui_dst, gui_src)
            write_restored_skin_color(gui_src, saved_color)

        plan = []
        for filename in sorted(os.listdir(xml_dir)):
            if (config_xml_name(filename) in GENERATED_CONFIG_XMLS
                    and filename not in backup_xmls):
                plan.append((None, os.path.join(xml_dir, filename)))
        for filename in backup_xmls:
            plan.append((os.path.join(skin_backup_path, filename), os.path.join(xml_dir, filename)))

        skin_settings_dst = os.path.join(addon_data, skin_id)
        for folder, _, files in os.walk(skin_settings_src):
            for filename in sorted(files):
                src = os.path.join(folder, filename)
                if filename.lower().endswith(".xml"):
                    ET.parse(src)
                plan.append((src, os.path.join(skin_settings_dst, os.path.relpath(src, skin_settings_src))))

        if os.path.isfile(db_src):
            db_dst = os.path.join(db_dst_dir, "cpath_cache.db")
            # Refuse to overwrite a database with an active transaction/WAL.
            if any(os.path.exists(db_dst + suffix) for suffix in ("-journal", "-wal", "-shm")):
                raise IOError("Menu/widget database is busy. Please try restoring again.")
            plan.append((db_src, db_dst))
        if fav_src:
            plan.append((fav_src, translatePath("special://profile/" + fav_file)))
        if advanced_src:
            plan.append((advanced_src, translatePath("special://profile/" + advanced_file)))
        if gui_src:
            plan.append((gui_src, gui_dst))

        if not dialog.yesno(
            "Restore Ready",
            "Backup: [COLOR=gold]%s[/COLOR][CR][CR]"
            "Select OK to apply the backup and force close Kodi.[CR][CR]"
            "Restart Kodi to load the restored configuration." % selected_backup,
            nolabel="Cancel", yeslabel="OK"
        ):
            return

        # Kodi's normal shutdown can overwrite the restored settings with
        # cached values. Force-close only after a successful transaction AND
        # after the extracted files have been cleaned up.
        _apply_restore_plan(plan)
        restored = True

    except Exception as e:
        xbmc.log("FENtastic Plus: user config restore failed: %s" % e, xbmc.LOGERROR)
        dialog.ok("Restore Failed", "Could not fully restore backup:[CR]%s" % e)
    finally:
        try:
            shutil.rmtree(extract_path)
        except OSError as e:
            xbmc.log("FENtastic Plus: restore folder cleanup failed: %s" % e, xbmc.LOGWARNING)
    if restored:
        xbmc.log("FENtastic Plus: restored user config '%s'; force closing Kodi" % selected_backup,
                 xbmc.LOGINFO)
        os._exit(1)

# -------------------------------------------------
# USER-CONFIG EXPORT FUNCTION
# -------------------------------------------------
def export_config():
    base_backup_dir = get_backup_subdir("User_Configs")

    backups = [f for f in xbmcvfs.listdir(base_backup_dir)[1] if f.lower().endswith(".zip")]
    if not backups:
        dialog.ok("Export Error", "No backups available to export.")
        return

    index = dialog.select("Select Backup To Export", backups)
    if index < 0:
        return

    backup_name = backups[index]
    backup_path = os.path.join(base_backup_dir, backup_name)

    dest_dir = dialog.browseSingle(3, "Choose Export Location", "") # Select directory

    if not dest_dir:
        return

    if not dest_dir.endswith(("/", "\\")):
        dest_dir += "/"

    export_path = os.path.join(dest_dir, backup_name)

    try:
        if os.path.exists(export_path):
            os.remove(export_path)

        copy_file(backup_path, export_path)

    except Exception as e:
        dialog.ok("Export Error", f"Failed to export backup:\n{e}")
        return

    dialog.notification("FENtastic Plus",f"Backup exported as:\n{backup_name}",addon_icon,3000)

    
# -------------------------------------------------
# USER-CONFIG IMPORT FUNCTION
# -------------------------------------------------
def import_config():
    zip_path = dialog.browseSingle(1, "Select FENtastic Plus Backup ZIP", "", ".zip", False, False)
    if not zip_path:
        return
    if not zip_path.lower().endswith(".zip"):
        dialog.ok("Import Error", "Selected file is not a ZIP archive.")
        return

    base_backup_dir = get_backup_subdir("User_Configs")
    backup_name = os.path.basename(zip_path.replace('\\', '/'))
    final_dst = os.path.join(base_backup_dir, backup_name)
    if os.path.normcase(os.path.abspath(zip_path)) == os.path.normcase(os.path.abspath(final_dst)):
        dialog.ok("Import Backup", "This backup is already in User_Configs.")
        return

    try:
        with zipfile.ZipFile(zip_path, 'r') as archive:
            if archive.testzip() is not None:
                raise ValueError('ZIP integrity check failed')
            names = set(archive.namelist())
            if not any(n.startswith('skin_files/') and n.lower().endswith('.xml') for n in names):
                raise ValueError('Missing skin configuration files')
            if not any(n.startswith('skin_settings/') for n in names):
                raise ValueError('Missing skin settings')

        if os.path.exists(final_dst) and not dialog.yesno(
                "Backup Exists", "A backup named '%s' already exists.[CR][CR]Overwrite it?" % backup_name):
            return

        staged = final_dst + '.import_tmp'
        try:
            if os.path.exists(staged):
                os.remove(staged)
            if not xbmcvfs.copy(zip_path, staged) or not os.path.isfile(staged):
                raise OSError('Unable to copy backup into User_Configs')
            with zipfile.ZipFile(staged) as archive:
                if archive.testzip() is not None:
                    raise ValueError('Copied ZIP failed integrity check')
            os.replace(staged, final_dst)
        finally:
            if os.path.exists(staged):
                os.remove(staged)
    except Exception as exc:
        xbmc.log('FENtastic Plus: import failed: %s' % exc, xbmc.LOGERROR)
        dialog.ok("Import Error", "Failed to import backup:[CR]%s" % exc)
        return

    if dialog.yesno("Import Complete",
                    "Backup '%s' saved in User_Configs.[CR][CR]Restore it now?" % backup_name,
                    nolabel="No", yeslabel="Yes"):
        restore_config(backup_name)


# -------------------------------------------------
# Enable Pre-Config Main Menu Toggles
# -------------------------------------------------
def enable_pre_config_home_menu_toggles():
    """
    Enables Movies, TV Shows, and Custom1-6
    Disables the default Kodi menu items not used by pre-configs
    """
    enabled_settings = [
        "HomeMenuNoMoviesButton",
        "HomeMenuNoTVShowsButton",
        "HomeMenuNoCustom1Button",
        "HomeMenuNoCustom2Button",
        "HomeMenuNoCustom3Button",
        "HomeMenuNoCustom4Button",
        "HomeMenuNoCustom5Button",
        "HomeMenuNoCustom6Button",
        "HomeMenuNoProgramsButton",
        "HomeMenuNoFavButton",
    ]

    disabled_settings = [
        "HomeMenuNoMusicButton",
        "HomeMenuNoMusicVideoButton",
        "HomeMenuNoTVButton",
        "HomeMenuNoRadioButton",
        "HomeMenuNoPicturesButton",
        "HomeMenuNoVideosButton",
        "HomeMenuNoGamesButton",
        "HomeMenuNoWeatherButton",
    ]

    for setting in enabled_settings:
        if xbmc.getCondVisibility(f"Skin.HasSetting({setting})"):
            xbmc.executebuiltin(f"Skin.Reset({setting})")
            xbmc.sleep(50)

    for setting in disabled_settings:
        if not xbmc.getCondVisibility(f"Skin.HasSetting({setting})"):
            xbmc.executebuiltin(f"Skin.SetBool({setting})")
            xbmc.sleep(50)


# -------------------------------------------------
# Main Menu Labels
# -------------------------------------------------
def load_all_menu_labels():
    """
    Reads all main menu labels from cpath_cache.db and assigns them
    to Skin.String() values for use in XML.
    """
    db_path = translatePath("special://profile/addon_data/script.fentastic.helper/cpath_cache.db")

    if not xbmcvfs.exists(db_path):
        return

    MENU_MAP = {
        "movie":   ("MenuMovieLabelDB",   "Movies"),
        "tvshow":  ("MenuTVShowLabelDB",  "TV Shows"),
        "custom1": ("MenuCustom1LabelDB", "Custom 1"),
        "custom2": ("MenuCustom2LabelDB", "Custom 2"),
        "custom3": ("MenuCustom3LabelDB", "Custom 3"),
        "custom4": ("MenuCustom4LabelDB", "Custom 4"),
        "custom5": ("MenuCustom5LabelDB", "Custom 5"),
        "custom6": ("MenuCustom6LabelDB", "Custom 6"),
    }

    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()

        for key, (skin_key, default_label) in MENU_MAP.items():

            setting_key = f"{key}.main_menu"

            cur.execute("SELECT cpath_header FROM custom_paths WHERE cpath_setting = ? LIMIT 1",(setting_key,))
            row = cur.fetchone()

            if row and row[0]:
                label = row[0]
                source = "DB"
            else:
                label = default_label
                source = "DEFAULT"

            from modules.cpath_maker import quoted_skin_string
            xbmc.executebuiltin("Skin.SetString(%s,%s)" % (skin_key, quoted_skin_string(label)))

        conn.close()

    except Exception as e:
        xbmc.log(f"DB Error loading menu labels: {e}", xbmc.LOGERROR)

        
# -------------------------------------------------
# PRE-MADE CONFIGURATIONS
# -------------------------------------------------
def preconfig_addon_notinstalled(addon):
	dialog.notification("FENtastic Plus", f"{addon} must be installed to use this preset.", addon_icon, 5000)
	
def run_pre_config_mode(config):
    config = str(config or "").strip().lower()

    configs = {
        "fenlight_basic":   {"label": "Fen Light Basic",    "cfg": fen_cfg,       "db": fen_db,       "search_provider": "1"},
        "fenlight_trakt":   {"label": "Fen Light Trakt",    "cfg": fen_tk_cfg,    "db": fen_tk_db,    "search_provider": "1"},
        "fenlight_anime":   {"label": "Fen Light Anime",    "cfg": fen_anime_cfg, "db": fen_anime_db, "search_provider": "1"},

        "redlight_basic":   {"label": "Red Light Basic",    "cfg": red_cfg,       "db": red_db,       "search_provider": "5"},
        "redlight_trakt":   {"label": "Red Light Trakt",    "cfg": red_tk_cfg,    "db": red_tk_db,    "search_provider": "5"},
        "redlight_anime":   {"label": "Red Light Anime",    "cfg": red_anime_cfg, "db": red_anime_db, "search_provider": "5"},

        "pov_basic":        {"label": "POV Basic",          "cfg": pov_cfg,       "db": pov_db,       "search_provider": "3"},
        "pov_trakt":        {"label": "POV Trakt",          "cfg": pov_tk_cfg,    "db": pov_tk_db,    "search_provider": "3"},
        "pov_anime":        {"label": "POV Anime",          "cfg": pov_anime_cfg, "db": pov_anime_db, "search_provider": "3"},

        "umbrella_basic":   {"label": "Umbrella Basic",     "cfg": umb_cfg,       "db": umb_db,       "search_provider": "2"},
        "umbrella_trakt":   {"label": "Umbrella Trakt",     "cfg": umb_tk_cfg,    "db": umb_tk_db,    "search_provider": "2"},

        "gears_basic":      {"label": "The Gears Basic",    "cfg": gears_cfg,     "db": gears_db,     "search_provider": "4"},
        "gears_trakt":      {"label": "The Gears Trakt",    "cfg": gears_tk_cfg,  "db": gears_tk_db,  "search_provider": "4"},

        "tmdbh":            {"label": "TMDb Helper",        "cfg": tmdbh_cfg,     "db": tmdbh_db,     "search_provider": "0"},
    }

    selected = configs.get(config)

    if not selected:
        dialog.ok("FENtastic Plus", "The selected preset is not available.")
        return

    mode_label = selected["label"]
    cfg_src = selected["cfg"]
    db_src = selected["db"]

    if not dialog.yesno("FENtastic Plus", f"Are you sure you want to apply the '[COLOR gold]{mode_label}[/COLOR]' preset?[CR][CR]This will overwrite your current menus and widgets.", nolabel="No", yeslabel="Yes"):
        return

    if not os.path.isdir(cfg_src) or not os.path.isdir(db_src):
        dialog.ok("FENtastic Plus", f"The files required for the '[COLOR gold]{mode_label}[/COLOR]' preset could not be found.")
        return

    try:
        apply_pre_config(cfg_src, db_src, selected["search_provider"])
    except Exception as exc:
        xbmc.log("FENtastic Plus: featured preset application failed: %s" % exc, xbmc.LOGERROR)
        dialog.ok("FENtastic Plus", "Unable to apply the featured preset.[CR][CR]%s" % exc)
        return
    from modules.cpath_maker import invalidate_stacked_widgets

    invalidate_stacked_widgets()
    load_all_menu_labels()
    xbmc.executebuiltin("Skin.SetBool(noiconsilhouettes)")
    xbmc.executebuiltin("ReloadSkin()")
    dialog.notification("FENtastic Plus", f"{mode_label} preset applied!", addon_icon, 3000)
