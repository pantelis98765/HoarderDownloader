"""
Download a resolved media URL.

Direct files (the common DoodStream / streamtape case) are fetched with
**aria2c** using 16 parallel connections — the host CDN supports HTTP range
requests, and splitting the file bypasses per-connection throttling, which is
dramatically faster than a single stream. We parse aria2c's summary output so
the UI still gets live progress.

HLS (``.m3u8``) streams are handled by **yt-dlp** (parallel fragments, merged to
MP4 via ffmpeg). yt-dlp is also the fallback if aria2c is unavailable or fails.
"""

import glob
import os
import re
import shutil
import subprocess
import tempfile

from yt_dlp import YoutubeDL

from .extractor import USER_AGENT

ARIA2_CONNECTIONS = 16


def _safe_filename(name: str) -> str:
    name = re.sub(r"[^\w\s.\-()\[\]]+", "", name, flags=re.UNICODE).strip()
    name = re.sub(r"\s+", " ", name)
    name = name.lstrip(". ")  # avoid hidden / dot-prefixed files
    return name[:150] or "video"


VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".ts", ".avi"}


def _guess_ext(url: str) -> str:
    m = re.search(r"\.(mp4|mkv|webm|mov|m4v|ts)(?:\?|#|$)", url, re.I)
    return "." + m.group(1).lower() if m else ".mp4"


def _split_base_ext(safe: str):
    """Split a sanitized name into (base, ext), treating only real video
    extensions as extensions so custom names like ``SceneID.mp4`` aren't
    doubled and names with dots like ``My.Video.2026`` stay intact."""
    base, ext = os.path.splitext(safe)
    if ext.lower() in VIDEO_EXTS:
        return base, ext.lower()
    return safe, ""


# aria2c summary lines look like:
#   [#a1b2c3 123MiB/456MiB(27%) CN:16 DL:5.0MiB ETA:1m5s]
_ARIA_RE = re.compile(
    r"([\d.]+\w*B)/([\d.]+\w*B)\((\d+)%\).*?DL:\s*([\d.]+\w*B)(?:.*?ETA:\s*(\S+?)\])?",
    re.I,
)
_SIZE_RE = re.compile(r"([\d.]+)\s*([KMGT]?)i?B", re.I)
_UNIT = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}


def _to_bytes(s: str) -> int:
    m = _SIZE_RE.match(s.strip())
    if not m:
        return 0
    return int(float(m.group(1)) * _UNIT.get(m.group(2).upper(), 1))


def _eta_to_sec(s: str) -> int:
    if not s:
        return 0
    total = 0
    for num, unit in re.findall(r"(\d+)\s*([hms])", s):
        total += int(num) * {"h": 3600, "m": 60, "s": 1}[unit]
    return total


def _download_aria2(url, referer, filename, out_dir, progress_cb) -> str:
    cmd = [
        "aria2c",
        f"-x{ARIA2_CONNECTIONS}", f"-s{ARIA2_CONNECTIONS}", "-k", "1M",
        f"--max-connection-per-server={ARIA2_CONNECTIONS}",
        "--min-split-size=1M",
        "--summary-interval=1",
        "--console-log-level=warn",
        "--allow-overwrite=true",
        "--auto-file-renaming=false",
        "--check-certificate=false",
        # Resilience: hosts may briefly refuse connections under load (e.g. when
        # several downloads run at once). Back off and retry instead of failing.
        "--max-tries=8",
        "--retry-wait=3",
        "--connect-timeout=30",
        "--timeout=30",
        f"--header=User-Agent: {USER_AGENT}",
        f"--referer={referer}",
        "-d", out_dir, "-o", filename,
        url,
    ]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
    )
    for line in proc.stdout:
        m = _ARIA_RE.search(line)
        if m:
            downloaded, total, percent, speed, eta = m.groups()
            progress_cb({
                "status": "downloading",
                "percent": float(percent),
                "downloaded": _to_bytes(downloaded),
                "total": _to_bytes(total),
                "speed": _to_bytes(speed),
                "eta": _eta_to_sec(eta or ""),
            })
    proc.wait()
    path = os.path.join(out_dir, filename)
    if proc.returncode != 0 or not os.path.exists(path):
        raise RuntimeError(f"aria2c exited with code {proc.returncode}")
    progress_cb({"status": "processing", "percent": 100})
    return path


def _download_ytdlp(url, referer, filename_base, out_dir, progress_cb) -> str:
    outtmpl = os.path.join(out_dir, filename_base + ".%(ext)s")

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            progress_cb({
                "status": "downloading",
                "percent": round(downloaded / total * 100, 1) if total else 0,
                "downloaded": downloaded,
                "total": total,
                "speed": d.get("speed") or 0,
                "eta": d.get("eta") or 0,
            })
        elif d.get("status") == "finished":
            progress_cb({"status": "processing", "percent": 100})

    headers = {"User-Agent": USER_AGENT}
    if referer:
        headers["Referer"] = referer  # omit for page URLs so yt-dlp uses its own

    ydl_opts = {
        "outtmpl": outtmpl,
        "http_headers": headers,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "merge_output_format": "mp4",
        "concurrent_fragment_downloads": 16,
        "retries": 5,
        "fragment_retries": 10,
        "progress_hooks": [hook],
        "format": "best/bestvideo+bestaudio",
    }
    with YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        final = ydl.prepare_filename(info)
        if not os.path.exists(final):
            matches = sorted(glob.glob(os.path.splitext(final)[0] + ".*"),
                             key=os.path.getmtime)
            if matches:
                final = matches[-1]
    return final


def download_media(target: str, referer: str, title: str, out_dir: str,
                   progress_cb=lambda d: None, via: str = "direct") -> str:
    """
    Download ``target`` into ``out_dir``; returns the final file path.

    ``via="ytdlp"`` means ``target`` is a page URL handled entirely by yt-dlp's
    native extractor. ``via="direct"`` means ``target`` is a direct media URL
    (sniffed stream / DoodStream CDN), downloaded with aria2 (or yt-dlp for HLS).
    """
    os.makedirs(out_dir, exist_ok=True)
    base, ext_in = _split_base_ext(_safe_filename(title))

    # Download into a hidden temp dir, then atomically move the finished file
    # into place. This guarantees folder-watching importers (e.g. Whisparr)
    # never see a partial, complete-looking file and import it early — the file
    # only appears at its final path once it is fully downloaded.
    tmp_dir = tempfile.mkdtemp(prefix=".dl-", dir=out_dir)
    try:
        if via == "ytdlp":
            # Let yt-dlp's native extractor do everything from the page URL.
            produced = _download_ytdlp(target, referer, base, tmp_dir, progress_cb)
        elif ".m3u8" in target.lower() or ".mpd" in target.lower():
            # HLS must be reassembled by yt-dlp/ffmpeg, not range-downloaded.
            produced = _download_ytdlp(target, referer, base, tmp_dir, progress_cb)
        else:
            # Direct file: parallel aria2c, falling back to yt-dlp on failure.
            filename = base + (ext_in or _guess_ext(target))
            try:
                produced = _download_aria2(target, referer, filename, tmp_dir, progress_cb)
            except Exception:
                produced = _download_ytdlp(target, referer, base, tmp_dir, progress_cb)

        final_path = os.path.join(out_dir, os.path.basename(produced))
        os.replace(produced, final_path)  # atomic within the same filesystem
        return final_path
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
