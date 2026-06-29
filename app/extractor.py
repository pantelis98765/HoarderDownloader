"""
Media extractor for pornhoarder.tv (and the host embeds it uses).

A pornhoarder.tv video page embeds a Cloudflare-protected, click-gated player
iframe (``pornhoarder.net/player.php?video=...``). Clicking play injects the
real host embed (DoodStream mirrors such as playmogo.com, plus streamtape /
vidhide / mixdrop / ...). The actual media URL is then produced by that host's
own JavaScript.

We drive a real headless Chromium with Playwright through that chain and resolve
the stream in two ways, in priority order:

1. **DoodStream family** — detected when the embed fires a ``/pass_md5/`` request.
   We intercept its response and rebuild the direct CDN MP4 URL using
   DoodStream's well-known algorithm (base + 10 random chars + token + expiry).
2. **Generic** — for hosts that simply request a ``.m3u8`` / ``.mp4`` over the
   network (streamtape, vidhide, mixdrop, ...), we capture that URL directly.

The resolved URL + Referer are then handed to yt-dlp for the actual download.
"""

import asyncio
import random
import re
import string
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

from playwright.async_api import async_playwright

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

MEDIA_RE = re.compile(r"\.(m3u8|mp4|mpd|m4s)(\?|#|$)", re.I)
MEDIA_CONTENT_TYPES = (
    "application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl",
    "application/dash+xml", "video/mp4", "video/webm",
)

# Domains that are part of the site/CDN plumbing, never the host embed itself.
SITE_DOMAINS = ("pornhoarder.tv", "pornhoarder.net", "pornhoarder.pictures")
EMBED_SKIP = SITE_DOMAINS + (
    "cloudflare", "google", "doubleclick", "gstatic", "googletagmanager",
    "facebook", "challenges.cloudflare.com",
)

BLOCKLIST = (
    "google", "doubleclick", "adservice", "analytics", "facebook", "/ads/",
    "popunder", "histats", "sentry", ".jpg", ".jpeg", ".png", ".webp", ".gif",
    ".css", ".woff", ".svg", ".ico", "favicon", "thumbnail", "preview",
)


@dataclass
class ExtractResult:
    media_url: str
    referer: str
    title: str
    host: str
    candidates: list = field(default_factory=list)


def _host(url: str) -> str:
    try:
        return urlparse(url).netloc
    except Exception:
        return ""


def _is_media(url: str, content_type: str) -> bool:
    u = url.lower()
    if any(b in u for b in BLOCKLIST):
        return False
    if MEDIA_RE.search(u):
        return True
    return any(ct in content_type.lower() for ct in MEDIA_CONTENT_TYPES)


def _build_dood_url(pass_md5_url: str, base: str) -> str:
    """Rebuild the direct DoodStream CDN URL from a pass_md5 response."""
    base = base.strip()
    token = pass_md5_url.rstrip("/").split("/")[-1]
    rand = "".join(random.choice(string.ascii_letters + string.digits) for _ in range(10))
    return f"{base}{rand}?token={token}&expiry={int(time.time() * 1000)}"


async def _click_play(frameish):
    selectors = (
        "#play", ".play-button", ".vjs-big-play-button", ".jw-icon-display",
        "button[aria-label*=play i]", "video",
    )
    for sel in selectors:
        try:
            loc = frameish.locator(sel).first
            if await loc.count() > 0:
                await loc.click(timeout=1200, force=True)
        except Exception:
            pass
    try:
        body = frameish.locator("body").first
        if await body.count() > 0:
            await body.click(timeout=1200, force=True, position={"x": 300, "y": 200})
    except Exception:
        pass


async def extract_media(target_url: str, log=lambda m: None, timeout: int = 75) -> ExtractResult:
    state = {
        "title": "video",
        "embed_url": None,          # discovered host embed (playmogo/streamtape/...)
        "pass_md5_url": None,
        "pass_md5_base": None,
        "media": {},                # url -> referer  (generic direct media)
    }

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox", "--disable-setuid-sandbox",
                "--disable-blink-features=AutomationControlled",
                "--autoplay-policy=no-user-gesture-required", "--mute-audio",
            ],
        )
        context = await browser.new_context(
            user_agent=USER_AGENT, viewport={"width": 1280, "height": 720},
            ignore_https_errors=True,
        )
        page = await context.new_page()

        def note_embed(url, resource_type):
            if state["embed_url"]:
                return
            if resource_type not in ("document", "sub_frame"):
                return
            host = _host(url).lower()
            if not host or any(s in host for s in EMBED_SKIP):
                return
            state["embed_url"] = url
            log(f"  host embed: {url[:110]}")

        def on_request(req):
            note_embed(req.url, req.resource_type)
            if _is_media(req.url, req.resource_type):
                state["media"].setdefault(req.url, req.headers.get("referer", ""))

        async def on_response(resp):
            url = resp.url
            if "pass_md5" in url and not state["pass_md5_base"]:
                try:
                    state["pass_md5_url"] = url
                    state["pass_md5_base"] = await resp.text()
                    log("  captured DoodStream pass_md5 token")
                except Exception as e:
                    log(f"  pass_md5 read error: {e}")
            try:
                ct = resp.headers.get("content-type", "")
            except Exception:
                ct = ""
            if _is_media(url, ct):
                ref = ""
                try:
                    ref = resp.request.headers.get("referer", "")
                except Exception:
                    pass
                state["media"].setdefault(url, ref)

        page.on("request", on_request)
        page.on("response", lambda r: asyncio.create_task(on_response(r)))

        # --- Stage 1: load the target page ---
        log(f"Loading page: {target_url}")
        try:
            await page.goto(target_url, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            log(f"  navigation warning: {e}")

        try:
            t = await page.title()
            if t:
                state["title"] = re.sub(r"\s*[-|–]\s*PornHoarder.*$", "", t, flags=re.I).strip() or t
        except Exception:
            pass

        # --- Stage 2: descend into pornhoarder's player.php ---
        player_url = None
        if "player.php" in (page.url or ""):
            player_url = page.url
        else:
            try:
                for f in page.frames:
                    if "player.php" in f.url:
                        player_url = f.url
                        break
                if not player_url:
                    el = await page.query_selector("iframe[src*=player.php]")
                    if el:
                        src = await el.get_attribute("src")
                        if src:
                            player_url = src if src.startswith("http") else f"https://pornhoarder.net{src}"
            except Exception:
                pass

        if player_url and player_url != page.url:
            log("Entering player and clicking play…")
            try:
                await page.goto(player_url, wait_until="domcontentloaded", timeout=45000)
            except Exception as e:
                log(f"  player navigation warning: {e}")

        # Click play on the player to make it inject the host embed.
        for _ in range(6):
            if state["embed_url"]:
                break
            await _click_play(page)
            for f in page.frames:
                await _click_play(f)
            await page.wait_for_timeout(1500)

        # --- Stage 3: go straight into the host embed and resolve the stream ---
        if state["embed_url"]:
            log(f"Resolving host embed: {_host(state['embed_url'])}")
            try:
                await page.goto(state["embed_url"], wait_until="domcontentloaded", timeout=45000)
            except Exception as e:
                log(f"  embed navigation warning: {e}")

        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            if state["pass_md5_base"] or state["media"]:
                # one more beat in case a better candidate is mid-flight
                await page.wait_for_timeout(1200)
                break
            await _click_play(page)
            for f in page.frames:
                await _click_play(f)
            await page.wait_for_timeout(1800)

        await context.close()
        await browser.close()

    # --- Choose the best resolution ---
    if state["pass_md5_base"]:
        media_url = _build_dood_url(state["pass_md5_url"], state["pass_md5_base"])
        referer = state["embed_url"] or target_url
        log(f"Resolved DoodStream stream: {_host(media_url)}")
        return ExtractResult(media_url=media_url, referer=referer,
                             title=state["title"], host=_host(state["embed_url"] or media_url))

    if state["media"]:
        # Prefer m3u8 (full quality ladder), then mp4.
        def rank(item):
            u = item[0].lower()
            return (".m3u8" in u) * 2 + (".mp4" in u)
        url, ref = sorted(state["media"].items(), key=rank, reverse=True)[0]
        referer = ref or state["embed_url"] or target_url
        log(f"Resolved direct media: {url[:110]}")
        return ExtractResult(media_url=url, referer=referer,
                             title=state["title"], host=_host(state["embed_url"] or url))

    raise RuntimeError(
        "Couldn't resolve a video stream. The host may be temporarily "
        "captcha-gated or unsupported — try a different server tab on the "
        "video page (streamtape, vidhide, doodstream…) and paste that link."
    )
