# -*- coding: utf-8 -*-
"""Read-only, full-backup add-on inventory. Never used by quick presets."""
import base64
import binascii
import json
import os
import re
import sqlite3
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote


MANIFEST_JSON = "required_addons.json"
MANIFEST_TEXT = "required_addons.txt"
SCHEMA_VERSION = 1

_ID = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}"
_ID_RE = re.compile(r"^" + _ID + r"$")
_URI = re.compile(r"(?:plugin|script)://(" + _ID + r")(?=[/?,&#\s\"')\]]|$)", re.I)
_ADDON_URI = re.compile(r"addons://(?:execute|sources/[^/\s\"')]+)/(" + _ID + r")(?=[/?,&#\s\"')\]]|$)", re.I)
_RUN = re.compile(r"\bRun(?:Addon|Script)\(\s*[\"']?(" + _ID + r")[\"']?\s*(?=[,)])", re.I)
_SCRIPT_FILE = re.compile(r"\bRunScript\(\s*[\"']?[^,\r\n]*?[/\\]addons[/\\](" + _ID + r")[/\\]", re.I)
_INTERNAL = {"script.fentastic.helper", "skin.fentastic", "xbmc.python"}
_XML_SECTION = re.compile(r"^script-fentastic-(main_menu|widget|submenu)_(movies?|tvshows?|custom[1-6])\.xml$", re.I)
_DB_SCOPE = re.compile(r"^(movie|tvshow|custom[1-6])\.(main_menu|widget|submenu)(?:\.([1-9][0-9]*))?$", re.I)
_SECTION = {"movie": "Movies", "movies": "Movies", "tvshow": "TV Shows", "tvshows": "TV Shows"}
_PROVIDER = {
    "0": ("plugin.video.themoviedb.helper", "TMDb Helper"),
    "1": ("plugin.video.fenlight", "Fen Light"),
    "2": ("plugin.video.umbrella", "Umbrella"),
    "3": ("plugin.video.pov", "POV"),
    "4": ("plugin.video.gears", "The Gears"),
    "5": ("plugin.video.redlight", "Red Light"),
    "6": ("plugin.video.seren", "Seren"),
    "7": ("plugin.video.prism", "Prism"),
}
_NAMES = {addon_id: name for addon_id, name in _PROVIDER.values()}
_NAME_MARKUP = re.compile(
    r"\[/?(?:COLOR[^\]]*|B|I|LIGHT|UPPERCASE|LOWERCASE|CAPITALIZE|MONO)\]", re.I)
# Previous manifests stripped brackets without removing the formatting itself.
_LEGACY_COLOR = re.compile(r"COLOR[^\[\]]*/COLOR", re.I)


def addon_ids(action):
    """Read targets, not URL arguments, labels, artwork or account information."""
    if not isinstance(action, str):
        return set()
    # Kodi favourites and nested plug-in URLs may be percent encoded.
    values = [action]
    for _ in range(2):
        decoded = unquote(values[-1])
        if decoded == values[-1]:
            break
        values.append(decoded)
    found = set()
    for value in values:
        for pattern in (_URI, _ADDON_URI, _RUN, _SCRIPT_FILE):
            for match in pattern.finditer(value):
                addon_id = match.group(1).lower()
                if (addon_id not in _INTERNAL and not addon_id.endswith((".py", ".pyw", ".zip"))
                        and not addon_id.startswith("xbmc.")):
                    found.add(addon_id)
    return found


def _section_name(section):
    return _SECTION.get(section, "Custom " + section[-1])


def _usage(kind, section, widget_type=""):
    if kind == "widget":
        if "tabbed" in widget_type.lower():
            label = "Tabbed Widgets"
        elif "stacked" in widget_type.lower():
            label = "Stacked Widgets"
        else:
            label = "Widgets"
    else:
        label = {"main_menu": "Main Menu", "submenu": "Submenus"}[kind]
    return "%s - %s" % (_section_name(section), label)


def _xml_sources(node, kind, section, widget_type=""):
    """Walk generated XML only, extracting executable/content fields."""
    tag = node.tag
    name = node.get("name", "").lower()
    widget_type = node.get("content", "") if tag == "include" and node.get("content", "").startswith("WidgetList") else widget_type
    if tag == "item" and node.find("./property[@name='tab_index']") is not None:
        widget_type = "Tabbed"
    if tag == "variable" and name.startswith("fentastictabpath_"):
        widget_type = "Tabbed"
    if kind == "custom_menu":
        usage = "Custom Menu (Top Bar / Floor Menu)"
    else:
        usage = _usage(kind, section, widget_type)
    if tag in ("onclick", "onselect", "content", "path", "value"):
        yield node.text or "", usage
    elif tag in ("param", "property") and name in ("onclick", "action", "content_path", "path", "file"):
        yield node.get("value", node.text or ""), usage
    for child in node:
        yield from _xml_sources(child, kind, section, widget_type)


def _database_sources(path):
    # This is the archived database, not the live helper cache. Query read-only;
    # no schema migrations, and no dependence on the disabled-column version.
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        for scope, action, widget_type in db.execute(
                "SELECT cpath_setting, cpath_path, cpath_type FROM custom_paths"):
            if not isinstance(scope, str):
                continue
            scope = scope.lower()
            if re.fullmatch(r"topbar\.custom_menu\.[1-9][0-9]*", scope):
                yield action, "Custom Menu (Top Bar / Floor Menu)"
                continue
            match = _DB_SCOPE.fullmatch(scope)
            if not match:
                continue
            section, kind, index = match.groups()
            if (kind == "main_menu") != (index is None):
                continue
            widget_type = widget_type or ""
            usage = _usage(kind, section, widget_type)
            if kind == "widget" and "tabbed" in widget_type.lower():
                try:
                    tabs = json.loads(action)
                    if not isinstance(tabs, list):
                        raise ValueError("Invalid tabs")
                    for tab in tabs:
                        if isinstance(tab, dict):
                            yield tab.get("path", ""), usage
                except (ValueError, TypeError):
                    # Preserve detection even if an older tab format cannot be
                    # interpreted; the report must not claim a complete scan.
                    yield action, usage
                    yield None, "Tabbed widget configuration"
            else:
                yield action, usage


def _settings_sources(settings_file):
    root = ET.parse(settings_file).getroot()
    if root.tag != "settings":
        raise ValueError("Invalid settings XML")
    settings = {node.get("id", "").lower(): node.text or ""
                for node in root.iter("setting")}
    # Shelf actions are base64 strings so Kodi can preserve commas and quotes.
    for slot in range(1, 13):
        value = settings.get("confluenceshortcut%d.action" % slot, "")
        if not value:
            continue
        try:
            action = base64.b64decode(value, altchars=b"-_", validate=True).decode("utf-8")
        except (ValueError, UnicodeError, binascii.Error):
            yield None, "Confluence Mod Shelf configuration"
            continue
        yield action, "Confluence Mod Shelf"
    # Include the explicitly saved search provider, not every supported provider.
    provider = _PROVIDER.get(settings.get("current_search_provider", ""))
    if provider:
        yield "plugin://" + provider[0] + "/", "Search Provider"


def scan(backup_dir, settings_file, favourites_file=None):
    """Return deduplicated add-on IDs, usage categories and scan warnings.

    Include all saved items (also hidden/disabled ones) for full functionality
    if the recipient later uses them. Never change their configuration.
    """
    dependencies, warnings = {}, set()

    def record(sources):
        for action, usage in sources:
            if action is None:
                warnings.add(usage)
                continue
            for addon_id in addon_ids(action):
                dependencies.setdefault(addon_id, set()).add(usage)

    folder = os.path.join(backup_dir, "skin_files")
    try:
        files = sorted(os.listdir(folder))
    except OSError:
        files = []
        warnings.add("Menu and widget XML")
    for filename in files:
        match = _XML_SECTION.fullmatch(filename)
        if match:
            kind, section = (part.lower() for part in match.groups())
        elif filename.lower() == "script-fentastic-topbar_custom_menu.xml":
            kind, section = "custom_menu", ""
        else:
            # Includes_MainMenu is an order template; search history and
            # installed/static skin definitions are deliberately not scanned.
            continue
        try:
            root = ET.parse(os.path.join(folder, filename)).getroot()
            record(_xml_sources(root, kind, section))
        except (OSError, ET.ParseError, ValueError):
            warnings.add(filename)

    db_path = os.path.join(backup_dir, "cpath_cache.db")
    if os.path.isfile(db_path):
        try:
            record(_database_sources(db_path))
        except (OSError, sqlite3.Error, ValueError, TypeError):
            warnings.add("Menu and widget configuration database")
    try:
        record(_settings_sources(settings_file))
    except (OSError, ET.ParseError, ValueError, TypeError):
        warnings.add("Saved skin settings")
    if favourites_file and os.path.isfile(favourites_file):
        try:
            root = ET.parse(favourites_file).getroot()
            record((node.text or "", "Kodi Favourites") for node in root.iter("favourite"))
        except (OSError, ET.ParseError, ValueError):
            warnings.add("Kodi Favourites")
    return dependencies, sorted(warnings)


def _safe_name(value):
    # Metadata is display-only. Do not allow Kodi markup, control characters,
    # or URLs in names copied from an imported backup or the installed inventory.
    if not isinstance(value, str):
        return ""
    value = _NAME_MARKUP.sub("", value)
    value = re.sub(r"\[CR\]", " ", value, flags=re.I)
    if "://" in value or _LEGACY_COLOR.search(value):
        # An already-mangled name cannot reliably be reconstructed. Fall back
        # to a clean name from another source, the known provider name or ID.
        return ""
    value = "".join(c for c in value if c.isprintable() and c not in "[]$")
    return value.strip()[:120]


def _safe_version(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.+~-]{1,64}", value) else ""


def _inventory():
    """Query only local installed add-ons, including installed-but-disabled.

    If Kodi cannot provide a complete inventory, do not incorrectly report
    absent results as missing. No execution, installation or enabling occurs.
    """
    import xbmc

    inventory = {}
    complete = True
    for enabled in (False, True):
        try:
            response = json.loads(xbmc.executeJSONRPC(json.dumps({
                "jsonrpc": "2.0", "id": 1, "method": "Addons.GetAddons",
                "params": {"installed": True, "enabled": enabled,
                           "properties": ["name", "version"]}
            })))
            result = response["result"]
            rows = result.get("addons", [])
            if not isinstance(rows, list) or result.get("limits", {}).get("total", len(rows)) > len(rows):
                raise ValueError("Incomplete add-on inventory")
            for row in rows:
                addon_id = row.get("addonid")
                if not isinstance(addon_id, str) or not _ID_RE.fullmatch(addon_id):
                    continue
                inventory[addon_id.lower()] = {
                    "name": _safe_name(row.get("name")),
                    "version": _safe_version(row.get("version")),
                    "status": "Installed" if enabled else "Installed but disabled",
                }
        except (ValueError, TypeError, KeyError, AttributeError, RuntimeError, OSError):
            complete = False
    return inventory, complete


def _manifest_metadata(backup_dir):
    """Use archived metadata only for names/versions of independently scanned IDs."""
    path = os.path.join(backup_dir, MANIFEST_JSON)
    try:
        if os.path.getsize(path) > 1024 * 1024:
            return {}
        with open(path, encoding="utf-8") as f:
            manifest = json.load(f)
        if manifest.get("schema_version") != SCHEMA_VERSION or not isinstance(manifest.get("addons"), list):
            return {}
        result = {}
        for row in manifest["addons"]:
            if not isinstance(row, dict):
                continue
            addon_id = row.get("id")
            if isinstance(addon_id, str) and _ID_RE.fullmatch(addon_id):
                result[addon_id.lower()] = {"name": _safe_name(row.get("name")),
                                            "version": _safe_version(row.get("version_at_backup"))}
        return result
    except (OSError, ValueError, TypeError, AttributeError):
        # Old backups, malformed or future metadata: scan the payload anyway.
        return {}


def _entries(dependencies, inventory, archived=None, complete=True):
    archived = archived or {}
    entries = []
    for addon_id, usage in sorted(dependencies.items()):
        local = inventory.get(addon_id, {})
        previous = archived.get(addon_id, {})
        entries.append({
            "id": addon_id,
            "name": local.get("name") or previous.get("name") or _NAMES.get(addon_id) or addon_id,
            "version_at_backup": previous.get("version", ""),
            "installed_version": local.get("version", ""),
            "status": local.get("status", "Missing" if complete else "Unable to verify"),
            "used_by": sorted(usage),
        })
    return entries


def _restore_rows(entries):
    return [(row["name"], "Not installed" if row["status"] == "Missing" else row["status"])
            for row in entries]


def _report(entries, warnings, restoring=False):
    lines = ["Required add-ons: %d" % len(entries), ""]
    if restoring:
        # The on-screen report is intentionally concise. Keep the underlying
        # manifest, scan diagnostics and restore confirmation summary intact.
        for name, status in _restore_rows(entries):
            lines.append("%s  -  %s" % (name, status))
        return "\n".join(lines).rstrip()

    # Preserve the detailed text manifest supplied inside portable backups.
    if not entries:
        lines.extend(["No external add-on IDs were detected.", ""])
    for row in entries:
        lines.append(row["name"])
        lines.append("ID: " + row["id"])
        if row["version_at_backup"]:
            lines.append("Version at backup: " + row["version_at_backup"])
        lines.extend(["Used by: " + "; ".join(row["used_by"]), ""])
    if warnings:
        lines.extend(["Scan incomplete. Some requirements may not have been detected:",
                      "; ".join(warnings), ""])
    lines.extend(["Includes all saved shortcuts and widgets, including hidden items.",
                  "Only directly referenced add-ons are listed. Versions are informational;",
                  "add-on dependencies, accounts, authorizations and provider availability",
                  "may also be needed for full functionality.",
                  "No add-ons are installed, enabled, disabled or modified by this check."])
    return "\n".join(lines)


def write_manifest(backup_dir, settings_file, favourites_file=None):
    """Write portable requirements inside a *full* backup's staging root."""
    dependencies, warnings = scan(backup_dir, settings_file, favourites_file)
    inventory, complete = _inventory() if dependencies else ({}, True)
    entries = _entries(dependencies, inventory, complete=complete)
    for row in entries:
        row["version_at_backup"] = row.pop("installed_version")
        row.pop("status")
    with open(os.path.join(backup_dir, MANIFEST_JSON), "w", encoding="utf-8") as f:
        json.dump({"schema_version": SCHEMA_VERSION, "addons": entries,
                   "scan_complete": not warnings, "scan_warnings": warnings}, f,
                  indent=2, ensure_ascii=False)
        f.write("\n")
    with open(os.path.join(backup_dir, MANIFEST_TEXT), "w", encoding="utf-8") as f:
        f.write("FENtastic Plus - Backup Add-on Requirements\n\n" +
                _report(entries, warnings) + "\n")
    return len(entries), bool(warnings)


def show_restore_requirements(dialog, backup_dir, settings_file, favourites_file=None):
    """Re-scan the staged payload, even for old backups or stale manifests."""
    dependencies, warnings = scan(backup_dir, settings_file, favourites_file)
    inventory, complete = _inventory() if dependencies else ({}, True)
    entries = _entries(dependencies, inventory, _manifest_metadata(backup_dir), complete)
    missing = sum(row["status"] == "Missing" for row in entries)
    disabled = sum(row["status"] == "Installed but disabled" for row in entries)
    unknown = sum(row["status"] == "Unable to verify" for row in entries)
    # Structured display rows are for this informational dialog only. The
    # text report remains the fallback and the portable manifest is unchanged.
    heading = "Backup Add-on Requirements"
    fallback = _report(entries, warnings, restoring=True)
    requirements = getattr(dialog, "requirements", None)
    if callable(requirements):
        requirements(heading, _restore_rows(entries), fallback)
    else:
        dialog.textviewer(heading, fallback)
    summary = ("Required add-ons: %d | Missing: %d | Disabled: %d"
               % (len(entries), missing, disabled))
    if unknown:
        summary += " | Unable to verify: %d" % unknown
    if warnings:
        summary += "[CR]The requirements scan was incomplete."
    if missing or disabled or unknown or warnings:
        summary += "[CR]Some configured features may not function until their requirements are met."
    return summary
