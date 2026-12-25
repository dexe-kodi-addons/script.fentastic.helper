# -*- coding: utf-8 -*-
"""Repair generated widget XML without changing user configurations."""
import hashlib
import os
import xml.etree.ElementTree as ET

GENERATED_SECTIONS = {
    "movies": "MovieWidgets",
    "tvshows": "TVShowWidgets",
    **{"custom%d" % n: "Custom%dWidgets" % n for n in range(1, 7)},
}
MAX_WIDGET_TABS = 10
PREFIX = "FENtasticDeferredWidget_"
EMPTY_FALLBACK = "$INFO[Window(Home).Property(fentastic.deferred_widget_empty)]"


def _indent_xml(root, level=0):
    """Pretty print on Kodi's Python versions without ElementTree.indent."""
    space = "\n" + "    " * level
    if len(root):
        if not root.text or not root.text.strip():
            root.text = space + "    "
        for child in root:
            _indent_xml(child, level + 1)
        if not child.tail or not child.tail.strip():
            child.tail = space
    if level and (not root.tail or not root.tail.strip()):
        root.tail = space



def _param(node, name):
    param = node.find("./param[@name='%s']" % name)
    return (param.get("value") or param.text) if param is not None else None


# Existing Poster tabs retain their original include for backwards compatibility.
# All other tabbed layouts reuse the standard widget include with tabbed=true.
TAB_CAPABLE_LAYOUTS = frozenset((
    "WidgetListBigPoster", "WidgetListLandscape", "WidgetListBigLandscape",
    "WidgetListEpisodes", "WidgetListBigEpisodes", "WidgetListCategory",
))


def _is_tabbed_widget(node):
    return node.tag == "include" and (
        node.get("content") == "WidgetListTabbedPoster"
        or (node.get("content") in TAB_CAPABLE_LAYOUTS and _param(node, "tabbed") == "true")
    )


def _add_param(node, name, value):
    ET.SubElement(node, "param", {"name": name, "value": value})


def tab_button_id(tab_id, number):
    """Keep the one-digit suffix used by the tab and its decoration IDs.

    Slots 1-9 retain their existing IDs. Slot 10 uses suffix 0 rather than
    appending two digits, which could overflow Kodi's signed 32-bit IDs
    when generating the tab's inline rating/details controls.
    """
    return tab_id + ("0" if number == 10 else str(number))


def _convert_tab_selectors(root, include, section):
    """Replace only generated fixed-width tab selectors, retaining their sources."""
    changed = False
    control_ids = {node.get("id") for node in root.iter("control")}
    variable_names = {node.get("name") for node in root.findall("variable")}
    # The helper generates the selector and poster as adjacent siblings.
    for parent in list(include.iter()):
        children = list(parent)
        for index, selector in enumerate(children[:-1]):
            poster = children[index + 1]
            if (selector.tag != "control" or selector.get("type") != "list"
                    or not _is_tabbed_widget(poster)):
                continue
            tab_id = selector.get("id", "")
            list_id = _param(poster, "list_id") or ""
            if (not list_id.isdigit() or tab_id != list_id + "77"
                    or _param(poster, "tab_id") != tab_id
                    or _param(poster, "content_path") != "$INFO[Container(%s).ListItem.Property(path)]" % tab_id):
                continue
            layouts = [selector.find(tag) for tag in ("itemlayout", "focusedlayout")]
            if any(layout is None or layout.find("./include[@content='WidgetTabLabel']") is None for layout in layouts):
                continue
            if any(child.tag not in {"left", "top", "width", "height", "orientation", "onleft",
                                     "onright", "ondown", "onback", "itemlayout", "focusedlayout", "content"}
                   for child in selector):
                continue
            content = selector.find("content")
            if content is None or not 2 <= len(content) <= MAX_WIDGET_TABS:
                continue

            tabs = []
            for number, item in enumerate(content, 1):
                label = item.findtext("label")
                path = item.findtext("./property[@name='path']")
                available = item.findtext("visible") or "true"
                if (item.tag != "item" or not label or not path
                        or item.findtext("./property[@name='tab_index']") != str(number)
                        or item.findtext("onclick") != "SetFocus(%s)" % list_id
                        or any(child.tag not in {"label", "property", "onclick", "visible"} for child in item)
                        or len(item.findall("label")) != 1 or len(item.findall("property")) != 2
                        or len(item.findall("visible")) > 1
                        or len(item.findall("onclick")) != 1):
                    break
                # Use opaque tokens in builtin commands: user labels and plugin URLs
                # can contain commas, brackets, quotes, and other special characters.
                token = hashlib.sha256(
                    ("%s\n%s\n%s\n%s\n%s" % (section, list_id, number, label, path)).encode("utf-8")
                ).hexdigest()[:24]
                tabs.append((label, path, available, tab_button_id(tab_id, number), token))
            if len(tabs) != len(content) or any(tab[3] in control_ids for tab in tabs):
                continue

            path_name = "FENtasticTabPath_" + list_id
            marker_names = ["FENtasticTabMarker_" + tab[3] for tab in tabs]
            if (any(name in variable_names for name in [path_name] + marker_names)
                    or any(param.get("name", "").startswith("tab_return_") for param in poster.findall("param"))):
                continue
            property_name = "fentastic.widgettab.%s.selected" % list_id
            matches = [
                "[%s + String.IsEqual(Window(Home).Property(%s),%s)]" % (tab[2], property_name, tab[4])
                for tab in tabs
            ]
            any_selected = "[" + " | ".join(matches) + "]"
            any_available = "[" + " | ".join(tab[2] for tab in tabs) + "]"
            path_variable = ET.Element("variable", {"name": path_name})

            group = ET.Element("control", {"type": "grouplist", "id": tab_id})
            for tag in ("left", "top", "width", "height", "orientation", "onleft", "onright", "ondown", "onback"):
                for child in selector.findall(tag):
                    duplicate = ET.SubElement(group, tag, child.attrib)
                    duplicate.text = child.text
            ET.SubElement(group, "itemgap").text = "10"
            ET.SubElement(group, "usecontrolcoords").text = "true"
            ET.SubElement(group, "scrolltime", {"tween": "cubic", "easing": "out"}).text = "100"
            ET.SubElement(group, "defaultcontrol").text = tabs[0][3]
            ET.SubElement(group, "visible").text = any_available

            # The same mutually exclusive condition controls the accent marker
            # and the one native poster content path. A missing/stale selection
            # falls back to the first available tab, including on cold startup.
            previous = []
            for number, (label, path, available, child_id, token) in enumerate(tabs):
                fallback = "[%s + !%s" % (available, any_selected)
                if previous:
                    fallback += " + ![" + " | ".join(previous) + "]"
                fallback += "]"
                active = "[%s | %s]" % (matches[number], fallback)
                previous.append(available)
                ET.SubElement(path_variable, "value", {"condition": active}).text = path

                marker_variable = ET.SubElement(root, "variable", {"name": marker_names[number]})
                ET.SubElement(marker_variable, "value", {"condition": active}).text = "colors/white.png"
                ET.SubElement(marker_variable, "value").text = "colors/tab-transparent.png"

                marker = ET.SubElement(group, "include", {"content": "WidgetTabAutoWidthMarker"})
                _add_param(marker, "marker", "$VAR[%s]" % marker_names[number])
                _add_param(marker, "available", available)
                button = ET.SubElement(group, "control", {"type": "button", "id": child_id})
                ET.SubElement(button, "label").text = label
                ET.SubElement(button, "visible").text = available
                style = ET.SubElement(button, "include", {"content": "WidgetTabAutoWidthButton"})
                for name, value in (
                    ("id", child_id), ("list_id", list_id),
                    ("select_action", "SetProperty(%s,%s,home)" % (property_name, token)),
                    ("select_condition", "!String.IsEqual(Window(Home).Property(%s),%s)" % (property_name, token)),
                ):
                    _add_param(style, name, value)
                # Explicitly skip both non-focusable spacing controls and disabled
                # add-on tabs, wrapping to the first/last available button.
                for direction, step in (("onleft", -1), ("onright", 1)):
                    earlier = []
                    for offset in range(1, len(tabs)):
                        other = tabs[(number + step * offset) % len(tabs)]
                        condition = other[2]
                        if earlier:
                            condition = "[%s + ![%s]]" % (condition, " | ".join(earlier))
                        ET.SubElement(button, direction, {"condition": condition}).text = other[3]
                        earlier.append(other[2])
                    ET.SubElement(button, direction, {"condition": "![" + " | ".join(earlier) + "]"}).text = child_id
                spacer = ET.SubElement(group, "include", {"content": "WidgetTabAutoWidthSpacer"})
                _add_param(spacer, "available", available)
                # Returning from the posters must focus the active tab, even
                # after a reload or if its original source became unavailable.
                _add_param(poster, "tab_return_condition_%d" % (number + 1), active)
                _add_param(poster, "tab_return_id_%d" % (number + 1), child_id)
            ET.SubElement(path_variable, "value").text = "$INFO[Window(Home).Property(fentastic.widgettab.empty)]"
            root.append(path_variable)
            param = poster.find("./param[@name='content_path']")
            param.set("value", "$VAR[%s]" % path_name)
            param.text = None
            # When a saved configuration is regenerated, an old choice is
            # only restored if its exact label/source token still exists.
            group.tail = selector.tail
            parent.remove(selector)
            parent.insert(index, group)
            control_ids.update(tab[3] for tab in tabs)
            variable_names.update([path_name] + marker_names)
            changed = True
    return changed



def _repair_tab_control_ids(root, include):
    """Give decoration controls valid IDs for Kodi's native grouplist navigation."""
    changed = False
    used_ids = {node.get("id") for node in root.iter("control")}
    for node in root.iter("include"):
        if node.get("content") in ("WidgetTabAutoWidthMarker", "WidgetTabAutoWidthSpacer"):
            existing = _param(node, "id")
            if existing:
                used_ids.add(existing)

    # Kodi links horizontal grouplist children by ID, overriding their numeric
    # onleft/onright targets. It walks through non-focusable controls until it
    # reaches the next focusable one; ID 0 breaks that walk. Keep the decorative
    # images non-focusable, but give each one a unique, nonzero control ID.
    for parent in list(include.iter()):
        siblings = list(parent)
        for index, group in enumerate(siblings[:-1]):
            poster = siblings[index + 1]
            if (group.tag != "control" or group.get("type") != "grouplist"
                    or not _is_tabbed_widget(poster)):
                continue
            list_id = _param(poster, "list_id") or ""
            tab_id = _param(poster, "tab_id") or ""
            if (not list_id.isdigit() or tab_id != list_id + "77"
                    or group.get("id") != tab_id
                    or _param(poster, "content_path") != "$VAR[FENtasticTabPath_%s]" % list_id
                    or group.findtext("orientation") != "horizontal"):
                continue

            controls = [node for node in group if node.tag in ("control", "include")]
            if len(controls) % 3 or not 2 <= len(controls) // 3 <= MAX_WIDGET_TABS:
                continue
            additions = []
            for number in range(1, len(controls) // 3 + 1):
                marker, button, spacer = controls[(number - 1) * 3:number * 3]
                button_id = tab_button_id(tab_id, number)
                if (marker.tag != "include" or marker.get("content") != "WidgetTabAutoWidthMarker"
                        or button.tag != "control" or button.get("type") != "button"
                        or button.get("id") != button_id
                        or button.find("./include[@content='WidgetTabAutoWidthButton']") is None
                        or spacer.tag != "include" or spacer.get("content") != "WidgetTabAutoWidthSpacer"):
                    break

                # Both IDs are derived from the existing button ID, retaining
                # the tab order and avoiding the shorter widget/container IDs.
                for decoration, suffix in ((marker, "1"), (spacer, "2")):
                    decoration_id = button_id + suffix
                    existing = _param(decoration, "id")
                    if existing == decoration_id:
                        continue
                    if ((existing and existing != "0") or decoration_id in used_ids
                            or int(decoration_id) > 2147483647):
                        break
                    additions.append((decoration, decoration_id))
                else:
                    continue
                break
            else:
                # Only touch complete, recognizable generated groups.
                for decoration, decoration_id in additions:
                    param = decoration.find("./param[@name='id']")
                    if param is None:
                        _add_param(decoration, "id", decoration_id)
                    else:
                        param.set("value", decoration_id)
                        param.text = None
                    used_ids.add(decoration_id)
                    changed = True
    return changed


def _add_inline_tab_details(root, include):
    """Attach focused details and collapse inactive tabs whenever the selector is unfocused.

    Keep generated selector triplets unchanged so native migration and
    keyboard navigation continue to work. The active condition is the same
    one that selects the content path and controls the accent marker.
    """
    changed = False
    used_ids = {node.get("id") for node in root.iter("control")}
    for node in root.iter("include"):
        if node.get("content") in ("WidgetTabAutoWidthMarker", "WidgetTabAutoWidthSpacer"):
            existing = _param(node, "id")
            if existing:
                used_ids.add(existing)

    for parent in list(include.iter()):
        siblings = list(parent)
        for index, group in enumerate(siblings[:-1]):
            poster = siblings[index + 1]
            if (group.tag != "control" or group.get("type") != "grouplist"
                    or not _is_tabbed_widget(poster)):
                continue
            list_id = _param(poster, "list_id") or ""
            tab_id = _param(poster, "tab_id") or ""
            if (not list_id.isdigit() or tab_id != list_id + "77"
                    or group.get("id") != tab_id
                    or _param(poster, "content_path") != "$VAR[FENtasticTabPath_%s]" % list_id
                    or group.findtext("orientation") != "horizontal"):
                continue

            controls = [node for node in group if node.tag in ("control", "include")]
            if len(controls) % 3 or not 2 <= len(controls) // 3 <= MAX_WIDGET_TABS:
                continue
            entries = []
            proposed_ids = set()
            # Use the tab grouplist's own focus state, rather than looking up
            # its individual (large-ID) child buttons. The selected button
            # always stays visible, so navigation can enter a collapsed row.
            selector_focused = "ControlGroup(%s).HasFocus" % tab_id
            for number in range(1, len(controls) // 3 + 1):
                marker, button, spacer = controls[(number - 1) * 3:number * 3]
                button_id = tab_button_id(tab_id, number)
                active = _param(poster, "tab_return_condition_%d" % number)
                if (marker.tag != "include" or marker.get("content") != "WidgetTabAutoWidthMarker"
                        or _param(marker, "id") != button_id + "1"
                        or button.tag != "control" or button.get("type") != "button"
                        or button.get("id") != button_id
                        or button.find("./include[@content='WidgetTabAutoWidthButton']") is None
                        or spacer.tag != "include" or spacer.get("content") != "WidgetTabAutoWidthSpacer"
                        or _param(spacer, "id") != button_id + "2"
                        or not active or _param(poster, "tab_return_id_%d" % number) != button_id):
                    break
                # Expand available tabs only while one of their labels has
                # focus. Otherwise retain just the selected tab and its marker.
                # Hide the other markers and spacers too, avoiding empty gaps.
                tab_visible = "[%s | %s]" % (selector_focused, active)
                values = {"inline_details": "true", "button_id": button_id,
                          "list_id": list_id, "active": active,
                          "tab_visible": tab_visible}
                ids = {button_id + str(suffix) for suffix in range(3, 10)}
                ids.update(("1" + button_id, "1" + button_id + "3"))
                if (ids & (used_ids | proposed_ids)
                        or any(int(control_id) > 2147483647 for control_id in ids)):
                    break
                proposed_ids.update(ids)
                entries.extend((
                    (marker, {"tab_visible": tab_visible, "marker": "colors/white.png", "active": active}),
                    (button.find("./include[@content='WidgetTabAutoWidthButton']"),
                     {"tab_visible": tab_visible}),
                    (spacer, values),
                ))
            else:
                # Upgrade only a fully recognized selector. Do not modify
                # labels, source paths, selected properties, or navigation.
                for node, values in entries + [(poster, {"inline_details": "true"})]:
                    for name, value in values.items():
                        if _param(node, name) == value:
                            continue
                        param = node.find("./param[@name='%s']" % name)
                        if param is None:
                            _add_param(node, name, value)
                        else:
                            param.set("value", value)
                            param.text = None
                        changed = True
                # Existing generated selectors also receive the shorter
                # scroll duration; leave manually customized timings alone.
                scrolltime = group.find("scrolltime")
                if scrolltime is not None and scrolltime.text == "200":
                    scrolltime.text = "100"
                    changed = True
                used_ids.update(proposed_ids)
    return changed


def _add_tab_load_delay(root, include):
    """Keep the displayed path stable while the latest selected tab settles."""
    changed = False
    for parent in list(include.iter()):
        siblings = list(parent)
        for index, group in enumerate(siblings[:-1]):
            poster = siblings[index + 1]
            if (group.tag != "control" or group.get("type") != "grouplist"
                    or not _is_tabbed_widget(poster)):
                continue
            list_id = _param(poster, "list_id") or ""
            tab_id = _param(poster, "tab_id") or ""
            if (not list_id.isdigit() or tab_id != list_id + "77"
                    or group.get("id") != tab_id
                    or _param(poster, "content_path") != "$VAR[FENtasticTabPath_%s]" % list_id):
                continue
            variable = root.find("./variable[@name='FENtasticTabPath_%s']" % list_id)
            if variable is None:
                continue
            controls = [node for node in group if node.tag in ("control", "include")]
            if len(controls) % 3 or not 2 <= len(controls) // 3 <= MAX_WIDGET_TABS:
                continue
            original = []
            entries = []
            for number in range(1, len(controls) // 3 + 1):
                marker, button, spacer = controls[(number - 1) * 3:number * 3]
                style = button.find("./include[@content='WidgetTabAutoWidthButton']")
                active = _param(poster, "tab_return_condition_%d" % number)
                available = _param(marker, "available")
                button_id = tab_button_id(tab_id, number)
                if (marker.get("content") != "WidgetTabAutoWidthMarker" or style is None
                        or button.get("id") != button_id
                        or _param(poster, "tab_return_id_%d" % number) != button_id
                        or not active or not available):
                    break
                action = _param(style, "select_action") or ""
                prefix = "SetProperty(fentastic.widgettab.%s.selected," % list_id
                if not action.startswith(prefix) or not action.endswith(",home)"):
                    break
                token = action[len(prefix):-6]
                if len(token) != 24 or any(char not in "0123456789abcdef" for char in token):
                    break
                matches = [value for value in variable.findall("value") if value.get("condition") == active]
                if len(matches) != 1 or not matches[0].text:
                    break
                original.append((active, matches[0].text))
                entries.append((style, token, available, matches[0].text))
            else:
                fallback_values = [value for value in variable.findall("value") if not value.attrib]
                if (len(fallback_values) != 1 or fallback_values[0].text != "$INFO[Window(Home).Property(fentastic.widgettab.empty)]"
                        or any(value.tag != "value" or set(value.attrib) - {"condition"} for value in variable)):
                    continue
                original.append((None, fallback_values[0].text))
                pending = "Window(Home).Property(fentastic.widgettab.pending)"
                ready = "Window(Home).Property(fentastic.widgettab.ready)"
                held = "[$EXP[TabWidgetDelayEnabled] + String.StartsWith(%s,%s:) + !String.IsEqual(%s,%s)]" % (pending, list_id, pending, ready)
                loaded = "Window(Home).Property(fentastic.widgettab.%s.loaded)" % list_id
                matches = ["[%s + String.IsEqual(%s,%s)]" % (available, loaded, token)
                           for _, token, available, _ in entries]
                any_loaded = "[" + " | ".join(matches) + "]"
                delayed = []
                previous = []
                for number, (_, token, available, path) in enumerate(entries):
                    fallback = "[%s + !%s" % (available, any_loaded)
                    if previous:
                        fallback += " + ![" + " | ".join(previous) + "]"
                    fallback += "]"
                    delayed.append(("%s + [%s | %s]" % (held, matches[number], fallback), path))
                    previous.append(available)
                wanted = delayed + original
                existing = [(value.get("condition"), value.text) for value in variable]
                # Do not rewrite custom or unrecognized path variables.
                if existing not in (original, wanted):
                    continue
                if existing != wanted:
                    for child in list(variable):
                        variable.remove(child)
                    for condition, path in wanted:
                        attrs = {"condition": condition} if condition else {}
                        ET.SubElement(variable, "value", attrs).text = path
                    changed = True
                for (style, token, _, _), (active, _) in zip(entries, original):
                    for name, value in (("delay_supported", "true"), ("tab_token", token),
                                        ("delay_condition", "!" + active)):
                        if _param(style, name) == value:
                            continue
                        param = style.find("./param[@name='%s']" % name)
                        if param is None:
                            _add_param(style, name, value)
                        else:
                            param.set("value", value)
                            param.text = None
                        changed = True
    return changed


def normalize_widget_xml(text, section, pretty=False):
    """Normalize generated widgets and upgrade tab selectors, preserving user data."""
    expected = GENERATED_SECTIONS.get(section)
    if expected is None:
        return text
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(text, parser=parser)
    if root.tag != "includes":
        return text
    include = root.find("./include[@name='%s']" % expected)
    if include is None:
        return text

    # Compatibility only: unwrap known aliases from experimental backup files.
    # New widget configurations always use native content paths.
    sources = {}
    for variable in root.findall("variable"):
        name = variable.get("name", "")
        values = variable.findall("value")
        if (name.startswith(PREFIX + section + "_")
                and len(values) == 2 and len(variable) == 2
                and values[0].text
                and values[0].get("condition", "").startswith(
                    "!Skin.HasSetting(LowerEndDeviceMode) | Skin.TimerIsRunning(fentastic_widget_")
                and values[1].text == EMPTY_FALLBACK
                and not values[1].attrib):
            sources["$VAR[%s]" % name] = (variable, values[0].text)

    changed = False
    for path in include.iter("param"):
        if path.get("name") != "content_path":
            continue
        if "value" in path.attrib:
            reference = path.get("value")
            if reference in sources:
                path.set("value", sources[reference][1])
                changed = True
        elif path.text in sources:
            path.text = sources[path.text][1]
            changed = True

    # If an older customized configuration still refers to an alias in a
    # different place, keep it as an unconditional variable instead of
    # breaking that reference. Ordinary generated aliases are removed.
    for reference, (variable, source) in sources.items():
        root.remove(variable)
        if reference in ET.tostring(root, encoding="unicode"):
            node = ET.SubElement(root, "variable", {"name": variable.get("name")})
            ET.SubElement(node, "value").text = source
        changed = True

    # Preserve the previous release's Cinema-aware tab Back navigation fix.
    tab_ids = set()
    for node in include.iter("include"):
        if not _is_tabbed_widget(node):
            continue
        param = node.find("./param[@name='tab_id']")
        if param is not None:
            tab_id = param.get("value") or param.text
            if tab_id:
                tab_ids.add(tab_id)
    for selector in include.iter("control"):
        if selector.get("id") not in tab_ids or selector.get("type") != "list":
            continue
        back = selector.findall("onback")
        if len(back) == 1 and not back[0].attrib and back[0].text == "SetFocus(9000)":
            back[0].set("condition", "!Skin.HasSetting(CinemaLookFeel)")
            cinema_back = ET.Element("onback", {"condition": "Skin.HasSetting(CinemaLookFeel)"})
            cinema_back.text = "SetFocus(1700)"
            selector.insert(list(selector).index(back[0]), cinema_back)
            changed = True

    changed = _convert_tab_selectors(root, include, section) or changed
    changed = _repair_tab_control_ids(root, include) or changed
    changed = _add_inline_tab_details(root, include) or changed
    changed = _add_tab_load_delay(root, include) or changed

    if not changed and not pretty:
        return text
    if hasattr(ET, "indent"):
        ET.indent(root, space="    ")
    else:
        _indent_xml(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def repair_native_widget_includes(xml_dir=None, strict=False):
    """Upgrade generated XML in place, leaving menu and widget databases intact."""
    import xbmc
    import xbmcvfs
    from modules.cpath_maker import atomic_xml_write

    changed = False
    for section in GENERATED_SECTIONS:
        path = os.path.join(xml_dir or xbmcvfs.translatePath("special://skin/xml/"),
                            "script-fentastic-widget_%s.xml" % section)
        try:
            with open(path, "r", encoding="utf-8-sig") as stream:
                original = stream.read()
            updated = normalize_widget_xml(original, section)
            if updated != original:
                atomic_xml_write(path, updated)
                changed = True
        except FileNotFoundError:
            continue
        except (OSError, ET.ParseError, ValueError) as exc:
            if strict:
                raise
            xbmc.log("FENtastic: could not migrate widget XML for %s (%s)" %
                     (section, type(exc).__name__), xbmc.LOGWARNING)
    if changed:
        xbmc.log("FENtastic: generated Home widget includes updated", xbmc.LOGINFO)
    return changed

