"""Dynamic MCP plugin registry supporting built-in and custom JSON-RPC stdio plugins."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PLUGINS_FILE = Path(os.environ.get("LIFEANCHOR_PLUGINS_FILE", str(ROOT / "data" / "mcp_plugins.json")))

BUILTIN_PLUGINS: dict[str, dict[str, Any]] = {
    "gmail_read": {
        "id": "gmail_read",
        "name": "Gmail (Read-Only)",
        "description": "Search and read Gmail messages using OAuth2 gmail.readonly.",
        "transport": "stdio",
        "command": sys.executable,
        "args": [str(ROOT / "backend" / "mcp_servers" / "gmail_read.py")],
        "default_tool": "search_messages",
        "default_args": {"query": "refund OR return OR order", "max_results": 10},
        "builtin": True,
        "enabled": True,
    },
    "google_calendar": {
        "id": "google_calendar",
        "name": "Google Calendar",
        "description": "Fetch upcoming appointments, deadlines, and event reminders via Google Calendar API.",
        "transport": "stdio",
        "command": sys.executable,
        "args": [str(ROOT / "backend" / "mcp_servers" / "google_calendar.py")],
        "default_tool": "list_events",
        "default_args": {"max_results": 10},
        "builtin": True,
        "enabled": True,
    },
    "amazon_orders": {
        "id": "amazon_orders",
        "name": "Amazon Order Tracking",
        "description": "Track Amazon order, shipment, and refund emails/feeds via Gmail or configured order feed.",
        "transport": "stdio",
        "command": sys.executable,
        "args": [str(ROOT / "backend" / "mcp_servers" / "amazon_orders.py")],
        "default_tool": "list_orders",
        "default_args": {"max_results": 10},
        "builtin": True,
        "enabled": True,
    },
}


def _plugins_path() -> Path:
    return Path(os.environ.get("LIFEANCHOR_PLUGINS_FILE", str(PLUGINS_FILE)))


def _load_custom_plugins() -> dict[str, dict[str, Any]]:
    path = _plugins_path()
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_custom_plugins(data: dict[str, dict[str, Any]]) -> None:
    path = _plugins_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def list_plugins() -> list[dict[str, Any]]:
    """Return all built-in and custom MCP plugins."""
    merged = {k: dict(v) for k, v in BUILTIN_PLUGINS.items()}
    for pid, cfg in _load_custom_plugins().items():
        merged[pid] = {**cfg, "id": pid, "builtin": False}
    return list(merged.values())


def get_plugin(plugin_id: str) -> dict[str, Any] | None:
    """Look up a single plugin definition by ID."""
    if plugin_id in BUILTIN_PLUGINS:
        return dict(BUILTIN_PLUGINS[plugin_id])
    custom = _load_custom_plugins().get(plugin_id)
    if custom:
        return {**custom, "id": plugin_id, "builtin": False}
    return None


def register_plugin(plugin: dict[str, Any]) -> dict[str, Any]:
    """Register or update a custom stdio MCP plugin."""
    pid = str(plugin["id"]).strip()
    if pid in BUILTIN_PLUGINS or pid in ("lifeledger", "gmail_write"):
        raise ValueError(f"Cannot overwrite built-in server ID: {pid}")
    custom = _load_custom_plugins()
    entry = {
        "id": pid,
        "name": str(plugin.get("name") or pid).strip(),
        "description": str(plugin.get("description") or "").strip(),
        "transport": "stdio",
        "command": str(plugin["command"]).strip(),
        "args": list(plugin.get("args") or []),
        "env": dict(plugin.get("env") or {}),
        "default_tool": str(plugin.get("default_tool") or "").strip() or None,
        "default_args": dict(plugin.get("default_args") or {}),
        "enabled": bool(plugin.get("enabled", True)),
        "builtin": False,
    }
    custom[pid] = entry
    _save_custom_plugins(custom)
    return entry


def remove_plugin(plugin_id: str) -> bool:
    """Delete a custom plugin definition by ID."""
    if plugin_id in BUILTIN_PLUGINS:
        raise ValueError("Cannot delete a built-in MCP plugin")
    custom = _load_custom_plugins()
    if plugin_id not in custom:
        return False
    del custom[plugin_id]
    _save_custom_plugins(custom)
    return True
