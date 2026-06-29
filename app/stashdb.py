"""
StashDB (stash-box) GraphQL client for scene identification.

Used to turn a messy tube-site title into a canonical scene so downloads can be
named `Studio - Date - Title` (which Whisparr can parse) and given an `.nfo`
sidecar. Works against stashdb.org or any stash-box instance (endpoint is
configurable). Auth uses the stash-box `ApiKey` header.

Matching: a StashDB scene ID/URL in the hint forces an exact lookup; otherwise
we full-text search and accept the top hit only if it's a confident match,
leaving a manual fallback (paste the scene ID) when it isn't.
"""

import json
import re
import urllib.error
import urllib.request
from difflib import SequenceMatcher
from xml.sax.saxutils import escape

_UUID_RE = re.compile(
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I
)

_SCENE_FIELDS = """
  id
  title
  details
  date
  code
  duration
  urls { url }
  studio { name }
  performers { performer { name gender } }
  tags { name }
"""

_SEARCH_Q = "query($t:String!){ searchScene(term:$t){" + _SCENE_FIELDS + "} }"
_FIND_Q = "query($id:ID!){ findScene(id:$id){" + _SCENE_FIELDS + "} }"
_PING_Q = 'query{ searchScene(term:"test"){ id } }'

CONFIDENCE_THRESHOLD = 0.45


def _gql(endpoint, api_key, query, variables=None, timeout=20):
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    req = urllib.request.Request(endpoint, data=body, method="POST")
    req.add_header("ApiKey", api_key)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    if data.get("errors"):
        raise RuntimeError(data["errors"][0].get("message", "GraphQL error"))
    return data.get("data") or {}


def test_connection(endpoint, api_key):
    if not endpoint or not api_key:
        return False, "Endpoint and API key are required."
    try:
        _gql(endpoint, api_key, _PING_Q)
        return True, "Connected to StashDB."
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return False, "Unauthorized — check the API key."
        return False, f"HTTP {e.code} from StashDB."
    except urllib.error.URLError as e:
        return False, f"Could not reach StashDB: {e.reason}"
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def _extract_scene_id(hint: str):
    m = _UUID_RE.search(hint or "")
    return m.group(1) if m else None


def _normalize(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower().replace("-", " ").replace("_", " "))


def _scene_text(scene: dict) -> str:
    studio = (scene.get("studio") or {}).get("name") or ""
    performers = " ".join(
        (p.get("performer") or {}).get("name", "") for p in scene.get("performers") or []
    )
    return _normalize(f"{studio} {performers} {scene.get('title','')}")


def _confidence(hint: str, scene: dict) -> float:
    term = _normalize(hint)
    if not term:
        return 0.0
    text = _scene_text(scene)
    ratio = SequenceMatcher(None, term, text).ratio()
    # Boost when the studio or a performer surname appears verbatim in the hint.
    bonus = 0.0
    studio = _normalize((scene.get("studio") or {}).get("name") or "")
    if studio and studio in term:
        bonus += 0.2
    for p in scene.get("performers") or []:
        name = _normalize((p.get("performer") or {}).get("name") or "")
        if name and name in term:
            bonus += 0.2
            break
    return min(1.0, ratio + bonus)


def identify(endpoint, api_key, hint):
    """Return (scene, confidence). scene is None when there's no good match."""
    if not (endpoint and api_key and hint):
        return None, 0.0
    sid = _extract_scene_id(hint)
    if sid:
        try:
            scene = _gql(endpoint, api_key, _FIND_Q, {"id": sid}).get("findScene")
        except Exception:
            scene = None
        return (scene, 1.0) if scene else (None, 0.0)

    term = re.sub(r"[-_]+", " ", hint).strip()
    try:
        results = _gql(endpoint, api_key, _SEARCH_Q, {"t": term}).get("searchScene") or []
    except Exception:
        return None, 0.0
    if not results:
        return None, 0.0
    best = max(results, key=lambda s: _confidence(hint, s))
    conf = _confidence(hint, best)
    return (best, conf) if conf >= CONFIDENCE_THRESHOLD else (None, conf)


def format_filename(scene: dict) -> str:
    """Canonical, Whisparr-parseable base name: 'Studio - YYYY-MM-DD - Title'."""
    studio = (scene.get("studio") or {}).get("name") or ""
    date = scene.get("date") or ""
    title = scene.get("title") or "Untitled"
    parts = [p for p in (studio, date, title) if p]
    return " - ".join(parts)


def build_nfo(scene: dict) -> str:
    """Kodi/Jellyfin-style .nfo with a StashDB uniqueid (cheap, widely readable)."""
    def tag(name, value):
        return f"  <{name}>{escape(str(value))}</{name}>\n" if value else ""

    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<movie>\n']
    out.append(tag("title", scene.get("title")))
    out.append(tag("studio", (scene.get("studio") or {}).get("name")))
    out.append(tag("premiered", scene.get("date")))
    out.append(tag("plot", scene.get("details")))
    if scene.get("id"):
        out.append(f'  <uniqueid type="stashdb" default="true">{escape(scene["id"])}</uniqueid>\n')
    for p in scene.get("performers") or []:
        name = (p.get("performer") or {}).get("name")
        if name:
            out.append(f"  <actor>\n    <name>{escape(name)}</name>\n  </actor>\n")
    for t in scene.get("tags") or []:
        out.append(tag("genre", t.get("name")))
    out.append("</movie>\n")
    return "".join(out)
