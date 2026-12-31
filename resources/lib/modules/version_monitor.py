# -*- coding: utf-8 -*-
import xbmc, xbmcaddon
import json
import os
from xbmcgui import Window
from xbmc import sleep, getInfoLabel, executebuiltin
from xbmcvfs import translatePath, exists

# from modules.logger import logger

window = Window(10000)

PROFILE_PATH = os.path.join(
    translatePath("special://userdata/addon_data/script.fentastic.helper"),
    "current_profile.json",
)


# Enable Main Menu Toggles
def enable_home_menu_toggles():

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

    for setting in enabled_settings:
        if xbmc.getCondVisibility(f"Skin.HasSetting({setting})"):
            xbmc.executebuiltin(f"Skin.Reset({setting})")
            xbmc.sleep(50)
            
def generated_xml_missing():
    xml_path = translatePath("special://skin/xml/")

    required_files = (
        "script-fentastic-widget_movies.xml",
        "script-fentastic-widget_tvshows.xml",
        "script-fentastic-widget_custom1.xml",
        "script-fentastic-widget_custom2.xml",
        "script-fentastic-widget_custom3.xml",
        "script-fentastic-widget_custom4.xml",
        "script-fentastic-widget_custom5.xml",
        "script-fentastic-widget_custom6.xml",
        "script-fentastic-main_menu_movies.xml",
        "script-fentastic-main_menu_tvshows.xml",
        "script-fentastic-main_menu_custom1.xml",
        "script-fentastic-main_menu_custom2.xml",
        "script-fentastic-main_menu_custom3.xml",
        "script-fentastic-main_menu_custom4.xml",
        "script-fentastic-main_menu_custom5.xml",
        "script-fentastic-main_menu_custom6.xml",
        "script-fentastic-submenu_movie.xml",
        "script-fentastic-submenu_tvshow.xml",
        "script-fentastic-submenu_custom1.xml",
        "script-fentastic-submenu_custom2.xml",
        "script-fentastic-submenu_custom3.xml",
        "script-fentastic-submenu_custom4.xml",
        "script-fentastic-submenu_custom5.xml",
        "script-fentastic-submenu_custom6.xml",
        "script-fentastic-topbar_custom_menu.xml",
        "script-fentastic-search_history.xml",
    )

    for file_name in required_files:
        if not exists(os.path.join(xml_path, file_name)):
            return True

    return False


def check_for_update():
    key = "fentastic.startup_running"
    if window.getProperty(key) == "true":
        return
    window.setProperty(key, "true")
    try:
        _check_for_update()
    finally:
        window.clearProperty(key)

def _check_for_update():
    skin_id = "skin.fentastic"
    skin_addon = xbmcaddon.Addon(skin_id)
    current_version = skin_addon.getAddonInfo("version")
    stored_version = xbmc.getInfoLabel("Skin.String(installed_version)")

    from modules.menu_icons import migrate_live_icon_settings
    icons_migrated = migrate_live_icon_settings()
    missing_xml = generated_xml_missing()
    version_changed = stored_version != current_version

    if version_changed:
        from modules.custom_actions import apply_saved_color

        apply_saved_color(reload_skin=False)
    current_profile = getInfoLabel("System.ProfileName")
    try:
        with open(PROFILE_PATH, "r", encoding="utf-8") as f:
            saved_profile = json.load(f)
    except (OSError, ValueError):
        saved_profile = None
    profile_changed = bool(saved_profile and saved_profile != current_profile)
    submenu_check_key = "fentastic.menu_includes_checked_v4"
    submenu_check_value = "checked:%s" % current_profile
    widget_check_key = "fentastic.widget_configs_checked_v10"
    if missing_xml or version_changed or profile_changed:
        from modules.cpath_maker import remake_all_cpaths

        remake_all_cpaths(silent=True, inherit_menu_order=not profile_changed)
        window.setProperty(submenu_check_key, submenu_check_value)
        window.setProperty(widget_check_key, submenu_check_value)
    else:
        from modules.main_menu_order import restore_saved_main_menu_order

        # Also migrate profiles that install the helper without a skin update.
        repaired = restore_saved_main_menu_order() or icons_migrated
        if icons_migrated or window.getProperty(submenu_check_key) != submenu_check_value:
            from modules.cpath_maker import repair_generated_menu_includes

            repaired = repair_generated_menu_includes() or repaired
            window.setProperty(submenu_check_key, submenu_check_value)
        else:
            # Native radio artwork is a literal filename. Detect stale XML
            # after profile/preset changes or manual setting edits.
            from modules.cpath_maker import repair_topbar_custom_menu_include
            repaired = repair_topbar_custom_menu_include() or repaired
        if window.getProperty(widget_check_key) != submenu_check_value:
            from modules.widget_configs import repair_native_widget_includes

            repaired = repair_native_widget_includes() or repaired
            window.setProperty(widget_check_key, submenu_check_value)
        if repaired:
            executebuiltin("ReloadSkin()", True)
    if version_changed:
        executebuiltin("Skin.SetString(installed_version,%s)" % current_version)
    if saved_profile != current_profile:
        set_current_profile(skin_id, current_profile)
    from modules.cpath_maker import starting_widgets, enabled_widget_sections
    state = window.getProperty("fentastic.starting_widgets")
    previous = window.getProperty("fentastic.starting_widgets.sections")
    if state != "running" and (state != "finished" or previous != ",".join(enabled_widget_sections())):
        starting_widgets(only_new=True)


def set_current_profile(skin_id, current_profile):
    dir_path = os.path.dirname(PROFILE_PATH)
    if not os.path.exists(dir_path):
        os.makedirs(dir_path)
    with open(PROFILE_PATH, "w") as f:
        json.dump(current_profile, f)
    window.setProperty("%s.current_profile" % skin_id, current_profile)


def check_for_profile_change(skin_id):
    current_profile = getInfoLabel("System.ProfileName")
    saved_profile = window.getProperty("%s.current_profile" % skin_id)
    try:
        with open(PROFILE_PATH, "r") as f:
            saved_profile = json.load(f)
    except (OSError, ValueError):
        saved_profile = None
    if not saved_profile:
        set_current_profile(skin_id, current_profile)
        return
    if saved_profile == current_profile:
        return
    from modules.cpath_maker import remake_all_cpaths

    set_current_profile(skin_id, current_profile)
    sleep(200)
    remake_all_cpaths(silent=True, inherit_menu_order=False)
