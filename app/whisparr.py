"""Minimal Whisparr (Servarr V3) REST client — stdlib only, no extra deps."""

import json
import urllib.error
import urllib.request


def _request(url: str, api_key: str, path: str, method: str = "GET",
             body=None, timeout: int = 20):
    full = url.rstrip("/") + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(full, data=data, method=method)
    req.add_header("X-Api-Key", api_key)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
        parsed = json.loads(raw) if raw.strip() else None
        return resp.status, parsed


def test_connection(url: str, api_key: str):
    """Return (ok, message). Verifies the URL + API key against /system/status."""
    if not url or not api_key:
        return False, "Server URL and API key are required."
    try:
        status, data = _request(url, api_key, "/api/v3/system/status")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return False, "Unauthorized — check the API key."
        return False, f"HTTP {e.code} from Whisparr."
    except urllib.error.URLError as e:
        return False, f"Could not reach Whisparr: {e.reason}"
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    if status == 200 and isinstance(data, dict):
        name = data.get("appName") or "Whisparr"
        return True, f"Connected to {name} v{data.get('version', '?')}"
    return False, f"Unexpected response (HTTP {status})."


def trigger_import(url: str, api_key: str, path: str, import_mode: str = "Copy"):
    """
    Ask Whisparr to scan a downloaded file/folder and import it.

    Uses the Servarr ``DownloadedMoviesScan`` command (Whisparr is a Radarr
    fork). Returns (ok, message). Fire-and-forget: Whisparr processes the import
    asynchronously and matches the file to a monitored scene by its name.
    """
    body = {"name": "DownloadedMoviesScan", "path": path, "importMode": import_mode}
    try:
        status, data = _request(url, api_key, "/api/v3/command", method="POST", body=body)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        return False, f"HTTP {e.code} from Whisparr. {detail}".strip()
    except urllib.error.URLError as e:
        return False, f"Could not reach Whisparr: {e.reason}"
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    if status in (200, 201):
        return True, f"Import command queued (id {data.get('id')})" if isinstance(data, dict) else "Import command queued"
    return False, f"Unexpected response (HTTP {status})."
