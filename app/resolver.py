"""
Routes a submitted URL to the right resolution strategy.

- **PornHoarder** keeps its dedicated Playwright resolver (player.php → host
  embed → DoodStream ``pass_md5`` / stream sniff). Unchanged and isolated.
- **Everything else** is first offered to **yt-dlp's native extractors**, which
  already support Pornhub, xHamster, XVideos, YouJizz, Eporner, Beeg, TNAFlix,
  Txxx, Upornia, PlayVids, PeekVids and many more. yt-dlp then handles the whole
  download itself (best quality, HLS merge, correct headers).
- If yt-dlp has no extractor (aggregator sites that merely embed a host), we fall
  back to the generic in-browser stream sniffer.

The function returns a ``Resolved`` describing *what* to download and *how*.
"""

import asyncio
from dataclasses import dataclass
from urllib.parse import urlparse

from yt_dlp import YoutubeDL

from .extractor import extract_media, USER_AGENT


@dataclass
class Resolved:
    title: str
    host: str = ""
    referer: str = ""
    target: str = ""          # direct media URL, or a page URL for yt-dlp
    via: str = "direct"       # "direct" (aria2/sniffed stream) | "ytdlp" (page URL)


def _netloc(url: str) -> str:
    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return ""


def _ytdlp_probe(url: str):
    """Return a title if yt-dlp has a (non-generic) extractor for ``url``."""
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "http_headers": {"User-Agent": USER_AGENT},
    }
    try:
        with YoutubeDL(opts) as ydl:
            ie_key = ydl.extract_info(url, download=False, process=False)
    except Exception:
        return None
    if not ie_key:
        return None
    # The generic extractor is a last-resort HTML scraper; we'd rather use our
    # own browser sniffer for unknown sites, so don't accept generic matches.
    if (ie_key.get("extractor_key") or "").lower() in ("generic", ""):
        return None
    info = ie_key
    if info.get("_type") in ("playlist", "multi_video"):
        entries = info.get("entries") or []
        info = entries[0] if entries else info
    return info.get("title") or "video"


async def resolve(url: str, log=lambda m: None) -> Resolved:
    host = _netloc(url)

    if "pornhoarder" in host:
        log("Detected PornHoarder — resolving host embed…")
        r = await extract_media(url, log=log)
        return Resolved(title=r.title, host=r.host, referer=r.referer,
                        target=r.media_url, via="direct")

    loop = asyncio.get_event_loop()
    log("Checking yt-dlp native support…")
    title = await loop.run_in_executor(None, _ytdlp_probe, url)
    if title:
        log(f"Supported natively by yt-dlp — “{title}”")
        return Resolved(title=title, host=host, referer="", target=url, via="ytdlp")

    log("No native extractor — capturing the stream in a browser…")
    r = await extract_media(url, log=log)
    return Resolved(title=r.title, host=r.host or host, referer=r.referer,
                    target=r.media_url, via="direct")
