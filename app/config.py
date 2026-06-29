"""Persisted app settings (survives restarts via a JSON file on a volume)."""

import json
import os
import threading

CONFIG_DIR = os.environ.get("CONFIG_DIR", "/config")
CONFIG_PATH = os.path.join(CONFIG_DIR, "settings.json")

MAX_CONCURRENT_LIMIT = 20

_DEFAULTS = {
    "max_concurrent": int(os.environ.get("MAX_CONCURRENT_DOWNLOADS", "2") or "2"),
    # Whisparr auto-import
    "whisparr_enabled": False,
    "whisparr_url": "",
    "whisparr_api_key": "",
    # The downloads directory as *Whisparr* sees it (for path translation when
    # the two run in different containers). Blank = identical to ours.
    "whisparr_path": "",
    "import_mode": "Copy",  # "Move" | "Copy"
    # StashDB scene identification / canonical naming
    "stashdb_enabled": False,
    "stashdb_endpoint": "https://stashdb.org/graphql",
    "stashdb_api_key": "",
    "write_nfo": True,
}

_lock = threading.Lock()
_data = dict(_DEFAULTS)


def _clamp(d: dict) -> dict:
    n = d.get("max_concurrent", _DEFAULTS["max_concurrent"])
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = _DEFAULTS["max_concurrent"]
    d["max_concurrent"] = max(1, min(n, MAX_CONCURRENT_LIMIT))
    if d.get("import_mode") not in ("Move", "Copy"):
        d["import_mode"] = "Copy"
    return d


def load():
    global _data
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            _data = _clamp({**_DEFAULTS, **json.load(f)})
    except Exception:
        _data = dict(_DEFAULTS)
    return dict(_data)


def get() -> dict:
    return dict(_data)


def update(patch: dict) -> dict:
    """Merge a partial settings patch and persist. Unknown keys are ignored."""
    with _lock:
        for k, v in patch.items():
            if k in _DEFAULTS and v is not None:
                _data[k] = v
        _clamp(_data)
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(_data, f, indent=2)
        except OSError:
            pass
    return dict(_data)


load()
