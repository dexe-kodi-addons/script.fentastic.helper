# -*- coding: utf-8 -*-
"""Text and monochrome icon appearance settings."""
import xbmc
import xbmcgui

SETTINGS = {'colour': ('TextAppearanceColour', 31217, 'Skin text color', (('Default', 31228, 'Default'), ('White', 31222, 'White'), ('Black', 31223, 'Black'), ('LightGrey', 31224, 'Light grey'), ('DarkGrey', 31225, 'Dark grey')), 'Default'), 'scope': ('TextAppearanceScope', 31218, 'Apply text appearance to', (('Home', 31226, 'Home screen'), ('Entire', 31227, 'Entire skin')), 'Entire'), 'shadow': ('TextAppearanceShadow', 31219, 'Text shadow', (('Default', 31228, 'Default'), ('Disabled', 31229, 'Disabled'), ('Subtle', 31230, 'Subtle'), ('Strong', 31231, 'Strong')), 'Disabled'), 'icons': ('TextAppearanceIcons', 31220, 'Monochrome icon color', (('Default', 31228, 'Default'), ('Match', 31232, 'Match text')), 'Default'), 'focus': ('TextAppearanceFocus', 31221, 'Focused text color', (('Default', 31228, 'Default'), ('White', 31222, 'White'), ('Black', 31223, 'Black'), ('Accent', 31233, 'Skin accent color')), 'Default')}


def choose(setting):
    config = SETTINGS.get(setting)
    if not config:
        return
    name, heading_id, heading, options, default = config
    keys = [key for key, _, _ in options]
    value = xbmc.getInfoLabel("Skin.String(%s)" % name)
    current = next((key for key in keys if key.casefold() == value.casefold()), default)
    index = xbmcgui.Dialog().select(
        xbmc.getLocalizedString(heading_id) or heading,
        [xbmc.getLocalizedString(sid) or label for _, sid, label in options],
        preselect=keys.index(current))
    if not 0 <= index < len(keys) or keys[index] == current:
        return
    xbmc.executebuiltin("Skin.SetString(%s,%s)" % (name, keys[index]), True)
