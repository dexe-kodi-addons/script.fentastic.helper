"""Visibility of user-authored menu and widget items."""
import json
def enabled_sql(connection):
    """Read-only compatibility with databases created before visibility support."""
    columns = {row[1] for row in connection.execute("PRAGMA table_info(custom_paths)")}
    return " AND COALESCE(cpath_disabled, 0) = 0" if "cpath_disabled" in columns else ""


def status_label(label, disabled):
    return "%s [Disabled]" % label if disabled else label


def toggle_label(disabled):
    return "Enable" if disabled else "Disable"


def enabled_tabs(tabs):
    return [tab for tab in tabs if isinstance(tab, dict) and not tab.get("disabled", False)] if isinstance(tabs, list) else []


def widget_has_active_content(kind, path):
    if not (kind or "").startswith("WidgetListTabbed"):
        return True
    try:
        return bool(enabled_tabs(json.loads(path)))
    except (ValueError, TypeError):
        return False
