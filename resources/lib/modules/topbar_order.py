from modules.skin_reload import request_skin_reload
import xbmc
import xbmcgui
from modules.management_dialog import select_management, SAVE, CANCEL, MOVE_OPTIONS

STANDARD = ['Power', 'Presets', 'Search', 'Favourites', 'Settings', 'Addons', 'Tools', 'Custom', 'Fullscreen']
CINEMA = ['Sections', 'Search', 'Favourites', 'Addons', 'Tools', 'Custom', 'Presets', 'Settings', 'Power']
LABELS = {'Power':'Power', 'Presets':'My Presets', 'Search':'Search', 'Favourites':'Favourites', 'Settings':'Settings', 'Addons':'Add-on Browser', 'Tools':'Maintenance & Tools', 'Custom':'Custom Menu', 'Fullscreen':'Fullscreen Video', 'Sections':'Sections'}

# Match the visibility settings used by the home screen top bar.
VISIBILITY = {
    'Presets': 'Skin.HasSetting(Enable.TopBarMyPresets)',
    'Search': '!Skin.HasSetting(HomeNoSearchButton)',
    'Favourites': 'Skin.HasSetting(Enable.Favourites)',
    'Addons': 'Skin.HasSetting(Enable.AddonBrowser)',
    'Tools': 'Skin.HasSetting(Enable.MaintenanceTools)',
    'Custom': 'Skin.HasSetting(Enable.TopBarCustomMenu)',
    'Fullscreen': 'Player.HasMedia',
}


def menu_label(item):
    if item == 'Custom':
        return xbmc.getInfoLabel('Skin.String(TopBarCustomMenuLabel)') or LABELS[item]
    return LABELS[item]


def visible_items(order, mode):
    enabled = [item for item in order if item not in VISIBILITY
               or xbmc.getCondVisibility(VISIBILITY[item])]
    # Estuary uses a dedicated three-button group in this configuration.
    if mode == 'Estuary' and set(enabled) - {'Fullscreen'} == {'Power', 'Settings', 'Search'}:
        enabled = [item for item in enabled if item != 'Fullscreen']
    return enabled


def manage_order(reset=False):
    mode = next((name for name, setting in [('Cinema','CinemaLookFeel'), ('Estuary','EstuaryLookFeel'), ('Hybrid','FENtasticHybrid'), ('Classic','ClassicFENtastic')] if xbmc.getCondVisibility('Skin.HasSetting(%s)' % setting)), 'Plus')
    floor = xbmc.getCondVisibility('Skin.HasSetting(ConfluenceLookFeel)')
    bar_name = 'Floor Menu' if floor else 'Top Bar'
    default = CINEMA if mode == 'Cinema' else STANDARD
    keys = ['TopBarOrder%s%d' % (mode, i+1) for i in range(len(default))]
    order = [xbmc.getInfoLabel('Skin.String(%s)' % key) for key in keys]
    if sorted(order) != sorted(default):
        order = list(default)
        if mode == 'Estuary' and xbmc.getCondVisibility('!Skin.HasSetting(HomeNoSearchButton) + !Skin.HasSetting(Enable.Favourites) + !Skin.HasSetting(Enable.AddonBrowser) + !Skin.HasSetting(Enable.MaintenanceTools) + !Skin.HasSetting(Enable.TopBarMyPresets) + !Skin.HasSetting(Enable.TopBarCustomMenu)'):
            order.remove('Settings')
            order.insert(order.index('Search'), 'Settings')
    dialog = xbmcgui.Dialog()
    if reset:
        if not dialog.yesno(bar_name, 'Restore the default order for this Look & Feel?'):
            return
        for key in keys:
            xbmc.executebuiltin('Skin.Reset(%s)' % key)
    else:
        visible = visible_items(order, mode)
        slots = [i for i, item in enumerate(order) if item in visible]
        if not visible:
            dialog.ok('FENtastic', 'No %s items are currently enabled.' % bar_name.lower())
            return
        original_visible = list(visible)
        selected = 0
        while True:
            labels = ['Menu Item %d : %s' % (index + 1, menu_label(item))
                      for index, item in enumerate(visible)]
            selected = select_management('Manage floor menu order' if floor else 'Manage top bar menu order', labels, preselect=selected)
            if selected == CANCEL:
                return
            if selected == SAVE:
                if visible == original_visible:
                    return
                break
            action = dialog.select('Floor menu item options' if floor else 'Top bar menu item options', list(MOVE_OPTIONS))
            if action in (0, 1):
                target = selected + (-1 if action == 0 else 1)
                if 0 <= target < len(visible):
                    visible[selected], visible[target] = visible[target], visible[selected]
                    selected = target
            elif action in (2, 3):
                target = 0 if action == 2 else len(visible) - 1
                if selected != target:
                    visible.insert(target, visible.pop(selected))
                    selected = target
        # Keep hidden items in their saved slots for when they are enabled again.
        for slot, item in zip(slots, visible):
            order[slot] = item
        for key, item in zip(keys, order):
            xbmc.executebuiltin('Skin.SetString(%s,%s)' % (key, item), True)
    request_skin_reload()


def open_topbar_menu():
    mode = next((name for name, setting in [('Estuary', 'EstuaryLookFeel'), ('Hybrid', 'FENtasticHybrid'), ('Classic', 'ClassicFENtastic')] if xbmc.getCondVisibility('Skin.HasSetting(%s)' % setting)), 'Plus')
    order = [xbmc.getInfoLabel('Skin.String(TopBarOrder%s%d)' % (mode, i + 1)) for i in range(len(STANDARD))]
    if sorted(order) != sorted(STANDARD):
        order = list(STANDARD)
        if mode == 'Estuary' and xbmc.getCondVisibility('!Skin.HasSetting(HomeNoSearchButton) + !Skin.HasSetting(Enable.Favourites) + !Skin.HasSetting(Enable.AddonBrowser) + !Skin.HasSetting(Enable.MaintenanceTools) + !Skin.HasSetting(Enable.TopBarMyPresets) + !Skin.HasSetting(Enable.TopBarCustomMenu)'):
            order.remove('Settings')
            order.insert(order.index('Search'), 'Settings')
    actions = {
        'Power': {'Force Close': 'RunScript(script.fentastic.helper,mode=force_close)', 'Quit Kodi': 'Quit()', 'Show Shutdown Menu': 'ActivateWindow(shutdownmenu)'}.get(xbmc.getInfoLabel('Skin.String(PowerButtonMode)'), 'ActivateWindow(shutdownmenu)'),
        'Search': {'0': 'ActivateWindow(1107)', '1': 'RunScript(script.fentastic.helper,mode=search_input)', '2': 'RunScript(script.fentastic.helper,mode=open_search_window)'}.get(xbmc.getInfoLabel('Skin.String(SearchBehavior)'), 'ActivateWindow(1107)'),
        'Presets': 'RunScript(script.fentastic.helper,mode=select_quick_preset_topbar)',
        'Favourites': 'ActivateWindow(favouritesbrowser)',
        'Settings': 'ActivateWindow(settings)',
        'Addons': 'ActivateWindow(1100)',
        'Tools': 'ActivateWindow(1106)',
        'Custom': 'ActivateWindow(1170)',
        'Fullscreen': 'Fullscreen',
    }
    items = visible_items(order, mode)
    labels = [menu_label(item) for item in items]
    selected = xbmcgui.Dialog().select('Top Bar', labels)
    if 0 <= selected < len(items):
        xbmc.executebuiltin(actions[items[selected]])
