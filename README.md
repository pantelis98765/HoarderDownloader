# PornHoarder Downloader

A self-hosted, Dockerized web app for downloading videos from
[pornhoarder.tv](https://pornhoarder.tv) **and many other tube/host sites**.
Paste a video link and the app resolves the real media stream and saves an
`.mp4` to your machine — all from a clean, modern UI.

## Supported sites

Each URL is routed automatically:

- **PornHoarder** uses a dedicated resolver (see below).
- **Natively via yt-dlp:** Pornhub, xHamster, XVideos, YouJizz, Eporner, Beeg,
  TNAFlix, Txxx, PlayVids, PeekVids — and the hundreds of other sites yt-dlp
  supports. These get best-quality selection and HLS merging for free.
- **Everything else** (aggregators like fullporner, pornve, fpo.xxx, pornzog,
  upornia, hqporner, porntrex, pornmedium, pornoeggs …) falls back to an
  in-browser stream sniffer that captures the underlying `.m3u8` / `.mp4`.

If a site ever stops working, it's almost always yt-dlp needing an update — the
image installs the latest yt-dlp on each build, so just rebuild.

## How it works

A small **router** ([app/resolver.py](app/resolver.py)) decides how to handle
each URL:

1. **PornHoarder** — these pages embed a Cloudflare-protected, click-gated
   player (`pornhoarder.net/player.php?video=…`) that only reveals the host
   embed (DoodStream mirrors, streamtape, vidhide …) after JavaScript runs.
   **Playwright** drives a headless Chromium through it and rebuilds the direct
   CDN URL (DoodStream's `pass_md5` algorithm) or sniffs the stream.
2. **yt-dlp-supported sites** — handed straight to yt-dlp's native extractor.
3. **Unknown sites** — Playwright loads the page, clicks play, and intercepts
   the actual media network request.

The resolved stream is then downloaded fast: direct files go through **aria2c**
with 16 parallel connections (bypasses per-connection throttling); HLS and
yt-dlp-native sources go through **yt-dlp** + **ffmpeg** (parallel fragments,
merged to MP4). Downloads land in a hidden temp dir and are **atomically moved**
into place only when complete (so watchers like Whisparr never import a partial
file). A **FastAPI** backend exposes a job API; the UI polls it for live
progress, and finished files can be **renamed**.

```
Browser UI ──POST /api/jobs──▶ FastAPI ──▶ resolver ─┬─▶ Playwright (PornHoarder / sniff)
     ▲                                               └─▶ yt-dlp native extractor
     └──── poll /api/jobs ◀── job state ◀─── aria2c / yt-dlp + ffmpeg (download)
```

## Run it

Requires Docker + Docker Compose.

```bash
docker compose up --build
```

Then open **http://localhost:8000**. Downloaded files appear both in the UI
(*Save file*) and in the `./downloads` folder on your host.

To stop: `Ctrl-C`, or `docker compose down`.

## Usage

1. On pornhoarder.tv, open the video you want and copy its page URL
   (`https://pornhoarder.tv/pornvideo/…`).
2. Paste it into the app and click **Download**.
3. Watch progress; when complete, click **Save file** (or grab it from the
   `./downloads` folder). Click **Rename** to give the file a friendlier name —
   the extension is preserved automatically.

### Filenames & folders (Whisparr blackhole)

- **Optional filename** field: set it (e.g. a Whisparr / scene ID) and the file
  is saved with that exact name *before* downloading, ready for Whisparr to
  import. Leave it blank to use the scraped video title.
- By default each video lands in its own folder named after the scraped title:
  `downloads/<scraped title>/<your filename>.mp4`.
- Tick **"Save directly in /downloads"** to skip the per-title folder and drop
  the file straight into `downloads/<your filename>.mp4` — handy for a flat
  blackhole watch folder.

### Scene identification & naming (StashDB, optional)

Tube files have meaningless names, and Whisparr matches scenes **by filename**
(it doesn't read embedded video metadata). So to get reliable Whisparr matches —
and clean names for Stash — the app can identify each scene against **StashDB**
and rename it canonically.

Open the **Scene matching (StashDB)** panel, enter your StashDB **API key**
(StashDB → your account → API key), **Test connection**, and **Save**. Then:

- When a download finishes, the app searches StashDB by the video title and, on a
  confident match, renames the file to **`Studio - YYYY-MM-DD - Title`** and (if
  enabled) writes a Kodi/Jellyfin-style **`.nfo`** sidecar carrying the StashDB
  scene id. Matched jobs show a blue **StashDB ✓** chip.
- **Manual fallback:** if the auto-match is uncertain, paste the **StashDB scene
  URL or ID** into the *filename* field when adding the URL to force the exact
  scene.
- Works against any stash-box instance (the endpoint is configurable).

> For **Stash** itself, you usually don't even need this — Stash's *Identify*
> task matches by perceptual hash (phash) against StashDB regardless of filename.
> This feature mainly helps **Whisparr** (filename matching) and keeps your
> library tidy. A bad key or no match never breaks a download — it just falls
> back to the video title.

### Whisparr auto-import (optional)

Instead of waiting for a folder scan, the app can push finished downloads into
Whisparr automatically. Open the **Whisparr auto-import** panel and fill in:

| Field | Meaning |
|-------|---------|
| Server URL | e.g. `http://localhost:6969` (Whisparr's address) |
| API Key | Whisparr → Settings → General → API Key |
| Downloads path as Whisparr sees it | The path that maps to this app's `downloads` folder *inside Whisparr's container*. Leave blank if both see the same path. |
| Import mode | `Copy` (keep a copy here) or `Move` (hand it to Whisparr's library) |

Click **Test connection**, then **Save**. When a download finishes, the app
calls Whisparr's `DownloadedMoviesScan` command pointed at the file; Whisparr
scans, matches it to a monitored scene (by filename — so set the **filename to
the scene ID**), and imports it. A green **→ Whisparr** chip appears on jobs
that were sent successfully.

Each completed job also gets an **Import now** button (when Whisparr is enabled)
to re-send it — handy after fixing config or if an import failed. The
**Clear completed** button in the Downloads header removes all finished jobs and
deletes their files from this app in one click.

Notes:
- Settings persist in `./config/settings.json` across restarts.
- Both apps must see the file on a **shared volume**; the path-mapping field
  bridges different container paths.
- A Whisparr error never fails the download — it's logged on the job and the
  file is still saved.

You can also paste a direct host embed URL (e.g. a doodstream/streamtape embed)
if you already have one.

### If a download fails (captcha)

The player is occasionally captcha-gated for a given host. Open the video page,
switch to a different **server** tab (streamtape, vidhide, doodstream…), and
paste *that* link — a different host usually resolves cleanly.

## Project layout

| Path | Purpose |
|------|---------|
| `app/extractor.py`  | Playwright stream interception |
| `app/downloader.py` | yt-dlp download + progress |
| `app/jobs.py`       | In-memory job manager / background workers |
| `app/main.py`       | FastAPI routes + static mount |
| `static/`           | UI (HTML/CSS/JS, no build step) |
| `Dockerfile` / `docker-compose.yml` | Container setup |

## Notes & disclaimer

- For **personal use** with content you are legally permitted to download.
  Respect the source site's terms and applicable copyright law.
- State is in-memory: the job list resets if the container restarts, but
  already-saved files remain in `./downloads`.
