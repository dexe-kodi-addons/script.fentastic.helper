# -*- coding: utf-8 -*-
"""Choose a background animation without changing the user's artwork or skin colour."""
import xbmc
import xbmcgui

THEMES = (
    # None, then holiday/seasonal themes in calendar order (Northern Hemisphere).
    ("None", "None", 16018),
    ("NewYear", "New Year", 31985),
    ("Snowfall", "Snowfall", 31895),
    ("LunarNewYear", "Lunar New Year", 31986),
    ("Valentine", "Valentine's Day", 31886),
    ("StPatricks", "St. Patrick's Day", 31894),
    ("Spring", "Spring", 31987),
    ("Easter", "Easter", 31885),
    ("Summer", "Summer", 31988),
    ("CanadaDay", "Canada Day", 31989),
    ("IndependenceDay", "Independence Day (USA)", 31990),
    ("Autumn", "Autumn", 31887),
    ("Thanksgiving", "Thanksgiving", 31991),
    ("Halloween", "Halloween", 31884),
    ("Diwali", "Diwali", 31992),
    ("Hanukkah", "Hanukkah", 31993),
    ("Christmas", "Christmas", 31883),
    # General-purpose themes in alphabetical order.
    ("Bubbles", "Bubbles", 31893),
    ("Celebration", "Celebration", 31888),
    ("DigitalRain", "Digital Rain", 31892),
    ("Embers", "Embers", 31995),
    ("Fireflies", "Fireflies", 31891),
    ("MeteorShower", "Meteor Shower", 31996),
    ("NeonWaves", "Neon Waves", 31997),
    ("NorthernLights", "Northern Lights", 31994),
    ("Particles", "Particles", 31890),
    ("Raindrops", "Raindrops", 31882),
    ("Space", "Space", 31889),
)
BRIGHTNESS = ("Low", "Medium", "High", "Highest")


def current_theme():
    value = xbmc.getInfoLabel("Skin.String(AnimatedTheme)")
    if not value and xbmc.getCondVisibility("Skin.HasSetting(ShowRainDrops)"):
        return "Raindrops"
    return next((key for key, _, _ in THEMES if key.casefold() == value.casefold()), "None")


def choose_theme():
    current = current_theme()
    keys = [key for key, _, _ in THEMES]
    selected = xbmcgui.Dialog().select(
        xbmc.getLocalizedString(31861) or "Choose animated theme",
        [xbmc.getLocalizedString(sid) or label for _, label, sid in THEMES],
        preselect=keys.index(current))
    if not 0 <= selected < len(THEMES):
        return
    theme = keys[selected]

    # Preserve the old raindrop behaviour: animated themes and media fanart
    # are mutually exclusive. Do not turn on fanart if None was already selected.
    if theme != "None":
        xbmc.executebuiltin("Skin.SetBool(no_fanart)", True)
        for setting in ("EnableWidgetFanart", "EnableCategoryWidgetFanart", "EnableAddonWidgetFanart"):
            xbmc.executebuiltin("Skin.Reset(%s)" % setting, True)
    xbmc.executebuiltin("Skin.SetString(AnimatedTheme,%s)" % theme, True)
    xbmc.executebuiltin("Skin.Reset(ShowRainDrops)", True)
    if theme == "None" and current != "None":
        xbmc.executebuiltin("Skin.Reset(no_fanart)", True)


def cycle_brightness():
    value = xbmc.getInfoLabel("Skin.String(DefaultRainDropBrightness)")
    current = next((v for v in BRIGHTNESS if v.casefold() == value.casefold()), "Medium")
    value = BRIGHTNESS[(BRIGHTNESS.index(current) + 1) % len(BRIGHTNESS)]
    xbmc.executebuiltin("Skin.SetString(DefaultRainDropBrightness,%s)" % value, True)
