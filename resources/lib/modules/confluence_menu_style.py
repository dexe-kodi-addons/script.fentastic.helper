# -*- coding: utf-8 -*-
"""Confluence main menu appearance settings."""
import xbmc
import xbmcgui

# key: (skin setting, heading id, fallback heading, options, default, reload)
SHOW_ICONS_SETTING = "ConfluenceMainMenuShowIcons"
OPACITY = tuple((f"{percent}%", 0, f"{percent}%") for percent in range(0, 101, 10))
SETTINGS = {
    "style": ("ConfluenceMainMenuBarStyle", 31200, "Main menu bar style",
              (("Classic", 31205, "Classic"), ("Floating", 31206, "Floating"),
               ("Minimal", 31207, "Minimal"), ("Glass", 31208, "Glass"),
               ("Segmented", 31209, "Segmented"), ("Outline", 31210, "Outline")),
              "Classic", False),
    "bar_opacity": ("ConfluenceMainMenuBarOpacity", 31201, "Main menu bar opacity",
                    OPACITY, "100%", False),
    "width": ("ConfluenceMainMenuBarWidth", 31202, "Main menu bar width",
              (("Full", 31211, "Full width"), ("Centred", 31212, "Centred")),
              "Full", True),
    "text_size": ("ConfluenceMainMenuTextSize", 31203, "Main menu text size",
                  (("Small", 31213, "Small"), ("Normal", 31214, "Normal"),
                   ("Large", 31215, "Large")), "Normal", True),
    "focus_opacity": ("ConfluenceMainMenuFocusOpacity", 31204, "Main menu focus highlight opacity",
                      OPACITY, "100%", False),
}


def choose(setting):
    config = SETTINGS.get(setting)
    if not config:
        return
    name, heading_id, heading, options, default, reload = config
    current = xbmc.getInfoLabel("Skin.String(%s)" % name)
    keys = [key for key, _, _ in options]
    current = next((key for key in keys if key.casefold() == current.casefold()), default)
    selected = xbmcgui.Dialog().select(
        xbmc.getLocalizedString(heading_id) or heading,
        [(xbmc.getLocalizedString(sid) or label) if sid else label
         for _, sid, label in options],
        preselect=keys.index(current))
    if not 0 <= selected < len(keys) or keys[selected] == current:
        return
    xbmc.executebuiltin("Skin.SetString(%s,%s)" % (name, keys[selected]), True)
    if reload:
        from modules.skin_reload import request_skin_reload
        request_skin_reload()
