# -*- coding: utf-8 -*-
"""Content-sized, backup-only modal messages. Native dialogs remain the fallback."""

import re
import unicodedata

import xbmc
import xbmcgui
import xbmcvfs


# Approximate glyph advances (32..126) from the bundled 30 px Noto Sans.
# Keep this independent of Pillow/system fonts on Kodi devices. Extra width is
# reserved for alternate fonts, bold text and differences in Kodi word wrapping.
_ASCII_ADVANCES = (
    8, 8, 12, 19, 17, 25, 22, 7, 9, 9, 17, 17, 8, 10, 8, 11,
    17, 17, 17, 17, 17, 17, 17, 17, 17, 17, 8, 8, 17, 17, 17, 13,
    27, 19, 20, 19, 22, 17, 16, 22, 22, 10, 8, 19, 16, 27, 23, 23,
    18, 23, 19, 17, 17, 22, 18, 28, 18, 17, 17, 10, 11, 10, 17, 13,
    8, 17, 18, 14, 18, 17, 10, 18, 19, 8, 8, 16, 8, 28, 19, 18,
    18, 18, 12, 14, 11, 19, 15, 24, 16, 15, 14, 11, 17, 11, 17,
)
# Styling tags do not consume horizontal space. Preserve all line breaks.
_STYLE_TAG = re.compile(r"\[/?(?:COLOR(?:[ =][^\]]*)?|B|I|UPPERCASE|LOWERCASE|CAPITALIZE)\]", re.I)

# Use fixed XML geometry: Kodi can load a skin scrollbar but it cannot reliably
# expose it as a resizable Python control. No control is resized at runtime.
# All dimensions are in 1920x1080 skin coordinates. The XML files share these
# body/footer insets and the same font27 as the previous working report.
_BODY_TOP = 96
_BODY_INSET = 45
_BODY_RIGHT = 60
_LINE_HEIGHT = 40
_BODY_PADDING = 10
_BUTTON_HEIGHT = 67
_BUTTON_GAP = 20
_BOTTOM_PADDING = 26

# The smallest layout that fits is used, not a single fullscreen fallback.
# (XML filename, panel width, panel height).
_LAYOUTS = (
    ("Includes_BackupDialog.xml", 920, 270),
    ("Includes_BackupDialogShort.xml", 920, 350),
    ("Includes_BackupDialogMedium.xml", 1000, 430),
    ("Includes_BackupDialogStandard.xml", 1000, 510),
    ("Includes_BackupDialogWide.xml", 1160, 470),
    ("Includes_BackupDialogList.xml", 1000, 550),
    ("Includes_BackupDialogTall.xml", 1240, 670),
    ("Includes_BackupReport.xml", 1360, 830),
)


def _body_height(height):
    return height - _BODY_TOP - _BUTTON_GAP - _BUTTON_HEIGHT - _BOTTOM_PADDING


def _plain(message):
    return _STYLE_TAG.sub("", re.sub(r"\[CR\]", "\n", str(message), flags=re.I)).replace("\r\n", "\n").replace("\r", "\n")


def _advance(char):
    value = ord(char)
    if 32 <= value <= 126:
        return _ASCII_ADVANCES[value - 32]
    if char == "\t":
        return 36
    if unicodedata.category(char) in ("Mn", "Me", "Cf"):
        return 0
    if unicodedata.east_asian_width(char) in ("F", "W"):
        return 33
    # Conservative estimate for accented, Cyrillic and other fallback glyphs.
    return 23


def _text_width(text):
    return sum(_advance(char) for char in text)


def _normalize(message):
    return re.sub(r"\[CR\]", "\n", str(message), flags=re.I).replace("\r\n", "\n").replace("\r", "\n")


def _wrap_message(message, available_width):
    """Wrap using conservative glyph widths, preserving Kodi styling tags.

    Explicit line breaks keep long filesystem paths and error strings visible,
    even when there is no normal word boundary. Prefer whitespace or directory
    separators instead of breaking a word. Never remove visible characters.
    """
    wrapped = []
    line_count = 0
    for raw in _normalize(message).split("\n"):
        # Map visible glyph indices back to raw text so colour/bold tags stay
        # intact, including when a coloured path spans multiple lines.
        offsets = []
        pos = 0
        for tag in _STYLE_TAG.finditer(raw):
            offsets.extend(range(pos, tag.start()))
            pos = tag.end()
        offsets.extend(range(pos, len(raw)))
        chars = [raw[i] for i in offsets]
        breaks = []
        first = 0
        while first < len(chars):
            end = first
            used = 0
            boundary = first
            while end < len(chars):
                advance = _advance(chars[end])
                if end > first and used + advance > available_width:
                    break
                used += advance
                # Prefer existing space, slash or backslash boundaries.
                if chars[end].isspace() or chars[end] in "/\\":
                    boundary = end + 1
                end += 1
            if end == len(chars):
                break
            # Avoid an extremely short line before a long unbroken token.
            split = boundary if boundary > first and boundary - first >= (end - first) // 3 else end
            breaks.append(offsets[split])
            first = split
        for index in reversed(breaks):
            raw = raw[:index] + "\n" + raw[index:]
        wrapped.append(raw)
        line_count += len(breaks) + 1
    return "\n".join(wrapped), line_count


def _layout(heading, message):
    """Choose the smallest fixed panel that fits the wrapped message.

    Only unusually long content uses the bounded, scrollable report layout.
    """
    title_width = _text_width(_plain(heading)) * 1.15 + 180
    last = None
    for xml, width, height in _LAYOUTS:
        wrapped, lines = _wrap_message(message, width - _BODY_INSET - _BODY_RIGHT - 24)
        last = (xml, wrapped)
        if title_width <= width and lines * _LINE_HEIGHT + _BODY_PADDING <= _body_height(height):
            return last
    return last


class BackupMessageDialog(xbmcgui.WindowXMLDialog):
    """Set text and focus only; the selected skin XML owns all geometry."""

    def onInit(self):
        try:
            self.getControl(1).setLabel(self.heading)
            self.getControl(9).setText(self.message)
            accept = self.getControl(10)
            decline = self.getControl(11)
            accept.setLabel(self.accept_label)
            decline.setLabel(self.decline_label)
            decline.setVisible(self.confirm)
            decline.setEnabled(self.confirm)
            self.setFocusId(11 if self.confirm else 10)
            self.initialized = True
        except (RuntimeError, ValueError, AttributeError, TypeError, ReferenceError) as exc:
            self.initialization_error = str(exc)
            self.close()

    def onClick(self, control_id):
        if control_id == 10:
            self.result = True
            self.close()
        elif control_id in (11, 12, 13):
            self.close()

    def onAction(self, action):
        if action.getId() in (9, 10, 92):  # Back/previous menu never confirms.
            self.close()


# Requirements use real list columns, not a proportional-font text table.
# Fixed XML layouts keep the reliable content-sized approach for all messages.
_REQUIREMENT_LAYOUTS = (
    (3, "Includes_BackupRequirementsSmall.xml"),
    (6, "Includes_BackupRequirements.xml"),
    (10, "Includes_BackupRequirementsTall.xml"),
    (14, "Includes_BackupRequirementsReport.xml"),
)


# Status colours stay readable on the skin's dark dialog backgrounds.
_REQUIREMENT_STATUS_COLOURS = {
    "Installed": "FF71DB89",
    "Not installed": "FFFF8888",
    "Installed but disabled": "FFFFC66D",
    "Unable to verify": "FFFFC66D",
}


def _requirement_status_label(status):
    colour = _REQUIREMENT_STATUS_COLOURS.get(status, "FFFFC66D")
    return "[COLOR %s][%s][/COLOR]" % (colour, status)


class BackupRequirementsDialog(BackupMessageDialog):
    """Read-only add-on requirements with independently aligned labels."""

    def onInit(self):
        try:
            self.getControl(1).setLabel(self.heading)
            self.getControl(9).setLabel("Required add-ons: %d" % len(self.rows))
            # Keep every status in the same compact column. Widen that column
            # offset for the whole list only when an unusually long name needs it.
            wide_names = any(_text_width(_plain(name)) > 218 for name, _ in self.rows)
            items = []
            for name, status in self.rows:
                item = xbmcgui.ListItem(label=name,
                                       label2=_requirement_status_label(status),
                                       offscreen=True)
                item.setProperty("RequirementsWideNames", "true" if wide_names else "false")
                items.append(item)
            list_control = self.getControl(50)
            list_control.reset()
            list_control.addItems(items)
            if list_control.size() != len(items):
                raise RuntimeError("Requirements list did not receive its items")
            self.getControl(10).setLabel(self.accept_label)
            self.setFocusId(10)
            self.initialized = True
        except (RuntimeError, ValueError, AttributeError, TypeError, ReferenceError) as exc:
            self.initialization_error = str(exc)
            self.close()


class BackupDialogs:
    """Only full/individual backup flows use this wrapper, never quick presets."""

    def __init__(self, native):
        self.native = native

    def __getattr__(self, name):
        # Browse, select, and notification use the original native controls.
        return getattr(self.native, name)

    def _show(self, heading, message, confirm=False, accept_label="OK", decline_label=""):
        xml, wrapped = _layout(heading, message)
        modal = None
        try:
            # Detect older skins before opening one of their legacy XMLs.
            # Both the helper and skin patch must be installed for these layouts.
            if not xbmcvfs.exists(xbmcvfs.translatePath("special://skin/xml/Includes_BackupDialogShort.xml")):
                return None
            if not xbmcvfs.exists(xbmcvfs.translatePath("special://skin/xml/" + xml)):
                return None
            modal = BackupMessageDialog(
                xml, xbmcvfs.translatePath("special://home/addons/script.fentastic.helper/"),
                "Default", "1080i")
            modal.heading = str(heading)
            modal.message = wrapped
            modal.confirm = confirm
            modal.accept_label = accept_label
            modal.decline_label = decline_label
            modal.result = False
            modal.initialized = False
            modal.initialization_error = None
            modal.doModal()
            if not modal.initialized or modal.initialization_error:
                raise RuntimeError(modal.initialization_error or "Backup dialog failed to initialize")
            return modal.result
        except (RuntimeError, ValueError, AttributeError, TypeError, ReferenceError) as exc:
            xbmc.log("FENtastic Plus: backup dialog unavailable: %s (%s)" % (xml, exc), xbmc.LOGWARNING)
        finally:
            if modal is not None:
                del modal
        # If a layout cannot load, use Kodi's native dialog rather than opening
        # a huge report. Retain the original message and confirmation semantics.
        return None

    def ok(self, heading, message):
        result = self._show(heading, message, accept_label=xbmc.getLocalizedString(186) or "OK")
        if result is None:
            return self.native.ok(heading, message)
        return result

    def yesno(self, heading, message, nolabel="", yeslabel=""):
        result = self._show(
            heading, message, confirm=True,
            accept_label=yeslabel or xbmc.getLocalizedString(107) or "Yes",
            decline_label=nolabel or xbmc.getLocalizedString(106) or "No")
        if result is None:
            return self.native.yesno(heading, message, nolabel=nolabel, yeslabel=yeslabel)
        return result

    def requirements(self, heading, rows, fallback_message):
        if not rows:
            return self.textviewer(heading, fallback_message)
        xml = next((name for capacity, name in _REQUIREMENT_LAYOUTS
                    if len(rows) <= capacity), _REQUIREMENT_LAYOUTS[-1][1])
        modal = None
        try:
            if xbmcvfs.exists(xbmcvfs.translatePath("special://skin/xml/" + xml)):
                modal = BackupRequirementsDialog(
                    xml, xbmcvfs.translatePath("special://home/addons/script.fentastic.helper/"),
                    "Default", "1080i")
                modal.heading = heading
                modal.rows = rows
                modal.accept_label = xbmc.getLocalizedString(186) or "OK"
                modal.result = False
                modal.initialized = False
                modal.initialization_error = None
                modal.doModal()
                if not modal.initialized or modal.initialization_error:
                    raise RuntimeError(modal.initialization_error or "Requirements dialog failed to initialize")
                return modal.result
        except (RuntimeError, ValueError, AttributeError, TypeError, ReferenceError) as exc:
            xbmc.log("FENtastic Plus: requirements dialog unavailable: %s (%s)" % (xml, exc), xbmc.LOGWARNING)
        finally:
            if modal is not None:
                del modal
        # Never block the restore if the dedicated skin XML is unavailable.
        return self.textviewer(heading, fallback_message)

    def textviewer(self, heading, message):
        result = self._show(heading, message, accept_label=xbmc.getLocalizedString(186) or "OK")
        if result is None:
            return self.native.textviewer(heading, message)
        return result
