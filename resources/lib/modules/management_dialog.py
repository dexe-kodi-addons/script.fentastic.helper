# -*- coding: utf-8 -*-
"""Selection dialog with separate Save (OK) and Cancel actions."""
import xbmc
import xbmcgui
import xbmcvfs

SAVE = -2
CANCEL = -1

# Keep movement labels and order identical across management dialogs.
MOVE_OPTIONS = ("Move up", "Move down", "Move to top", "Move to bottom")


class ManagementDialog(xbmcgui.WindowXMLDialog):
    def onInit(self):
        try:
            self.getControl(1).setLabel(self.heading)
            # A standalone XML dialog does not necessarily have a registered
            # media-window view. Bind directly to its actual list control.
            self.list_control = self.getControl(50)
            self.list_control.reset()
            self.list_control.addItems(self.items)
            if self.list_control.size() != len(self.items):
                raise RuntimeError("Management list did not receive its items")
            if self.items:
                self.list_control.selectItem(max(0, min(self.preselect, len(self.items) - 1)))
                self.setFocusId(50)
            else:
                self.setFocusId(5)
        except (RuntimeError, ValueError, AttributeError) as exc:
            # Kodi invokes onInit asynchronously. Handle callback failures
            # here so the caller can fall back to a usable native selector.
            self.initialization_error = str(exc)
            self.close()

    def onClick(self, control_id):
        if control_id == 50:
            position = self.list_control.getSelectedPosition()
            if 0 <= position < len(self.items):
                self.result = position
                self.close()
        elif control_id == 5:
            self.result = SAVE
            self.close()
        elif control_id == 7:
            self.close()

    def onAction(self, action):
        if action.getId() in (9, 10, 92):
            self.close()


def select_management(heading, options, preselect=0, use_details=False):
    """Return an item index, SAVE on OK, or CANCEL on Cancel/Back."""
    items = [xbmcgui.ListItem(label=item, offscreen=True) if isinstance(item, str) else item
             for item in options]
    try:
        dialog = ManagementDialog("script-fentastic-management.xml",
                                  xbmcvfs.translatePath("special://home/addons/script.fentastic.helper/"),
                                  "Default", "1080i")
        dialog.heading, dialog.items, dialog.preselect = heading, items, preselect
        dialog.result = CANCEL
        dialog.initialization_error = None
        dialog.doModal()
        result = dialog.result
        initialization_error = dialog.initialization_error
        del dialog
        if initialization_error is not None:
            raise RuntimeError(initialization_error)
        return result
    except (RuntimeError, ValueError) as exc:
        # Safe fallback if the skin XML is missing or the list cannot initialize.
        xbmc.log("FENtastic management dialog unavailable: %s" % exc, xbmc.LOGWARNING)
        fallback = items + [xbmcgui.ListItem(label="OK", offscreen=True)]
        choice = xbmcgui.Dialog().select(heading, fallback, useDetails=use_details,
                                        preselect=max(0, min(preselect, len(fallback) - 1)))
        return SAVE if choice == len(items) else choice
