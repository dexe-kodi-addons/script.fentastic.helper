# -*- coding: utf-8 -*-
"""One-click trailer keymap management for the active Kodi profile."""
import os
import shutil
import tempfile
import xml.etree.ElementTree as ET
from xml.dom import minidom

import xbmc
import xbmcvfs

KEYMAP_LOCATION = "special://profile/keymaps/"
POSSIBLE_KEYMAP_NAMES = ["gen.xml", "keyboard.xml", "keymap.xml"]


def make_backup(keymap_path):
    backup_path = f"{keymap_path}.backup"
    if not os.path.exists(backup_path):
        # Do not modify the user's original file if its backup fails.
        fd, temporary = tempfile.mkstemp(prefix=".fentastic-", dir=os.path.dirname(keymap_path))
        os.close(fd)
        try:
            shutil.copy2(keymap_path, temporary)
            os.replace(temporary, backup_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def restore_from_backup(keymap_path):
    backup_path = f"{keymap_path}.backup"
    if not os.path.exists(backup_path):
        return False
    # Validate and restore atomically. A failed restore leaves both files intact.
    ET.parse(backup_path)
    os.replace(backup_path, keymap_path)
    return True


# -------------------------------------------------
# Keymaps
# -------------------------------------------------
def get_all_existing_keymap_paths():
    existing_paths = []
    for name in POSSIBLE_KEYMAP_NAMES:
        path = xbmcvfs.translatePath(f"{KEYMAP_LOCATION}{name}")
        if os.path.exists(path) or os.path.exists(f"{path}.backup"):
            existing_paths.append(path)
    return existing_paths


def _write_keymap(keymap_path, root):
    xml_string = ET.tostring(root, encoding="utf-8")
    pretty_xml = minidom.parseString(xml_string).toprettyxml(indent="  ")
    pretty_xml = "\n".join(line for line in pretty_xml.split("\n") if line.strip())
    fd, temporary = tempfile.mkstemp(prefix=".fentastic-", dir=os.path.dirname(keymap_path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(pretty_xml)
        os.replace(temporary, keymap_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def modify_keymap():
    keymap_paths = get_all_existing_keymap_paths()
    setting_value = xbmc.getCondVisibility("Skin.HasSetting(Enable.OneClickTrailers)")
    changed = False
    if setting_value and not keymap_paths:
        path = xbmcvfs.translatePath(f"{KEYMAP_LOCATION}gen.xml")
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _write_keymap(path, ET.Element("keymap"))
            keymap_paths = [path]
            changed = True
        except OSError as exc:
            xbmc.log("FENtastic: unable to create trailer keymap: %s" % exc, xbmc.LOGWARNING)

    for keymap_path in keymap_paths:
        try:
            if not setting_value:
                changed = restore_from_backup(keymap_path) or changed
                continue
            # Recover a missing original before installing mappings.
            if not os.path.exists(keymap_path):
                changed = restore_from_backup(keymap_path) or changed

            parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
            root = ET.parse(keymap_path, parser=parser).getroot()
            if root.tag != "keymap":
                continue
            original = ET.tostring(root)
            global_tag = root.find("global")
            if global_tag is None:
                global_tag = ET.SubElement(root, "global")
            keyboard_tag = global_tag.find("keyboard")
            if keyboard_tag is None:
                keyboard_tag = ET.SubElement(global_tag, "keyboard")

            action = "RunScript(script.fentastic.helper, mode=play_trailer)"
            for tag_name, attributes in (("t", {}), ("play_pause", {"mod": "longpress"})):
                # Only touch global keyboard bindings. Window-specific or
                # modified keys must keep their own actions.
                matches = [
                    tag for tag in keyboard_tag.findall(tag_name)
                    if tag.attrib == attributes
                ]
                if not matches:
                    matches = [ET.SubElement(keyboard_tag, tag_name, attributes)]
                matches[0].text = action
                for duplicate in matches[1:]:
                    keyboard_tag.remove(duplicate)

            if ET.tostring(root) == original:
                continue
            make_backup(keymap_path)
            _write_keymap(keymap_path, root)
            changed = True
        except (OSError, ET.ParseError, ValueError) as exc:
            xbmc.log("FENtastic: unable to update trailer keymap: %s" % exc, xbmc.LOGWARNING)

    if changed:
        xbmc.executebuiltin("Action(reloadkeymaps)")


