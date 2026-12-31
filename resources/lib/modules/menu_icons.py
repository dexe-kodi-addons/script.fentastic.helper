# -*- coding: utf-8 -*-
"""Shared menu icon paths and migration from the retired topbar directory."""
import xbmc
import xbmcvfs
import xml.etree.ElementTree as ET

ICON_ROOT = "special://skin/extras/icons/"
OLD_ROOT = "special://skin/extras/topbar/"
ICON_SETTINGS = (
    "TopBarCustomMenuIcon", "fentastic.last_icon_folder",
    "movie.main_menu_icon", "tvshow.main_menu_icon",
) + tuple("custom%d.main_menu_icon" % n for n in range(1, 7)) + tuple(
    "ConfluenceShortcut%d.%s" % (n, field)
    for n in range(1, 13) for field in ("Icon", "DefaultIcon")
)
_ICON_KEYS = frozenset(key.casefold() for key in ICON_SETTINGS)


def is_icon_setting(key):
    return bool(key and key.casefold() in _ICON_KEYS)


def normalize_icon_path(value):
    """Make bundled icon paths portable; leave unrelated/external artwork alone."""
    if not value:
        return value
    path = value.replace("\\", "/")
    folded = path.casefold()
    for old, root in ((True, OLD_ROOT), (False, ICON_ROOT)):
        prefix = root.casefold()
        if folded.startswith(prefix):
            suffix = path[len(prefix):]
        else:
            marker = "/skin.fentastic/extras/%s/" % ("topbar" if old else "icons")
            index = folded.rfind(marker)
            if index < 0:
                continue
            suffix = path[index + len(marker):]
        if any(part in (".", "..") for part in suffix.split("/")):
            return value
        if not suffix:
            return ICON_ROOT
        candidate = ICON_ROOT + suffix
        if xbmcvfs.exists(candidate):
            return candidate
        # Legacy bundled filenames were lowercase; preserve custom artwork
        # which was not supplied in the shared icon pack.
        if old and xbmcvfs.exists(ICON_ROOT + suffix.lower()):
            return ICON_ROOT + suffix.lower()
        return value
    return value


def migrate_settings_tree(root):
    for node in root.iter("setting"):
        if is_icon_setting(node.get("id")) and node.text:
            node.text = normalize_icon_path(node.text)


def migrate_live_icon_settings():
    changed = False
    for key in ICON_SETTINGS:
        original = xbmc.getInfoLabel("Skin.String(%s)" % key)
        normalized = normalize_icon_path(original)
        if normalized and normalized != original:
            # Treat the file path as a single literal builtin argument.
            safe = normalized.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", "")
            xbmc.executebuiltin('Skin.SetString(%s,"%s")' % (key, safe), True)
            changed = True
    return changed


# Native radio textures require a concrete filename and dimensions when the
# control is created. Image controls in the floor/icons-only lists can continue
# to resolve the skin variable dynamically.
DEFAULT_TOPBAR_ICON = "icons/system.png"
TOPBAR_RADIO_ARTWORK = "FENtasticTopBarCustomRadioArtwork"
_MEDIUM_ICONS = frozenset(("hbo.png", "lastseen.png", "mlb.png", "play2.png",
                           "plex.png", "steam.png", "update.png"))
_POWER_RECTS = {
    "logoff.png": (40, 30),
    "reboot.png": (40, 35), "restart.png": (40, 35),
    "reboot_android.png": (40, 35), "reboot_emmc.png": (40, 35),
    "updatemusic.png": (40, 39), "updatevideo.png": (40, 39),
}
_SPORTS_RECTS = {
    "ncaaf.png": (73, 80), "ncaab.png": (73, 80), "ncaa.png": (73, 80),
    "nba.png": (80, 78), "nfl1.png": (73, 100), "wrestling1.png": (83, 100),
}


def resolved_topbar_icon(value=None):
    """Distinguish an explicit empty restored setting from the live setting."""
    if value is None:
        value = xbmc.getInfoLabel("Skin.String(TopBarCustomMenuIcon)")
    icon = normalize_icon_path(value or "")
    if not icon or icon.startswith(("$VAR[", "$INFO[")):
        return DEFAULT_TOPBAR_ICON
    if icon.casefold().startswith((ICON_ROOT.casefold(), OLD_ROOT.casefold())):
        if not xbmcvfs.exists(icon) or icon.endswith("/"):
            return DEFAULT_TOPBAR_ICON
    return icon


def topbar_radio_dimensions(icon):
    """Fit the bundled artwork's canvas in the original 120 x 120 button."""
    path = icon.casefold()
    if not path.startswith(ICON_ROOT.casefold()):
        return 40, 40
    relative = path[len(ICON_ROOT):]
    if relative.startswith("power menu/"):
        return _POWER_RECTS.get(relative.rsplit("/", 1)[-1], (40, 40))
    if relative == "plutotv.png":
        return 40, 40
    if relative == "plex.png":
        return 58, 60
    if relative in _MEDIUM_ICONS:
        return 60, 60
    if relative.startswith(("sports icons/colored/", "sports icons/monochrome/")):
        return _SPORTS_RECTS.get(relative.rsplit("/", 1)[-1], (80, 80))
    return 80, 80


def topbar_radio_artwork_xml(value=None):
    """Render literal native radio texture tags; escape filenames as XML text."""
    icon = resolved_topbar_icon(value)
    width, height = topbar_radio_dimensions(icon)
    artwork = ET.Element("include", {"name": TOPBAR_RADIO_ARTWORK})
    for tag, number in (
        ("radioposx", (120 - width) / 2),
        ("radioposy", (120 - height) / 2),
        ("radiowidth", width),
        ("radioheight", height),
    ):
        ET.SubElement(artwork, tag).text = "%g" % number
    for tag, color in (
        ("textureradioonfocus", "$VAR[AppearanceIconOpenFocusedtextSolidAppearanceTopIconMono]"),
        ("textureradioonnofocus", "$VAR[AppearanceIconMenuGreyAppearanceTopIconMono]"),
        ("textureradioofffocus", "$VAR[AppearanceIconOpenFocusedtextSolidAppearanceTopIconMono]"),
        ("textureradiooffnofocus", "$VAR[AppearanceIconMenuGreyAppearanceTopIconMono]"),
    ):
        ET.SubElement(artwork, tag, {"colordiffuse": color}).text = icon
    artwork.text = "\n\t\t"
    for i, child in enumerate(artwork):
        child.tail = "\n\t" if i == len(artwork) - 1 else "\n\t\t"
    return "\t" + ET.tostring(artwork, encoding="unicode")
