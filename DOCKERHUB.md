# Hoarder Downloader

A self-hosted web app that downloads videos from **pornhoarder.tv** through a
clean, modern UI. Paste a video link, and the app resolves the underlying host
(DoodStream mirrors, Streamtape, VidHide, Mixdrop, …), captures the real media
stream, and saves an MP4 — fast, with live progress.

Built for unattended/automation use (e.g. a **Whisparr** blackhole): name files
before download, control the folder layout, and never import partial files.

---

## Features

- 🎬 **Paste-and-go** — give it a pornhoarder.tv video URL; it does the rest.
- 🧩 **Host resolution** — drives a real headless Chromium (Playwright) through
  the Cloudflare-protected, click-gated player to grab the true stream URL.
- ⚡ **Fast downloads** — direct files use **aria2c** with 16 parallel
  connections; HLS uses **yt-dlp** + **ffmpeg**.
- ✏️ **Custom filenames** — set the exact filename (e.g. a Whisparr/scene ID)
  *before* downloading, or rename after the fact.
- 📁 **Folder control** — save each video in a folder named after its title, or
  drop files flat into `/downloads`.
- 🛡️ **Safe for importers** — files download to a hidden temp location and are
  only **atomically moved** into place when complete, so tools like Whisparr
  never import a half-finished file.
- 🔢 **Concurrency control** — set how many downloads run at once (UI or env).
- 📊 **Live progress** — per-job speed, size, ETA, and logs.

---

## Quick start

```bash
docker run -d \
  --name hoarderdownloader \
  -p 8000:8000 \
  -v "$(pwd)/downloads:/downloads" \
  --shm-size=1g \
  -e MAX_CONCURRENT_DOWNLOADS=2 \
  --restart unless-stopped \
  pantelis98765/hoarderdownloader:latest
```

Then open **http://localhost:8000**. Files land in `./downloads` on the host.

> `--shm-size=1g` is recommended — headless Chromium needs shared memory.

### docker-compose

```yaml
services:
  downloader:
    image: pantelis98765/hoarderdownloader:latest
    ports:
      - "8000:8000"
    volumes:
      - ./downloads:/downloads
    environment:
      - MAX_CONCURRENT_DOWNLOADS=2
    shm_size: "1gb"
    restart: unless-stopped
```

---

## Configuration

| Env var | Default | Description |
|---|---|---|
| `MAX_CONCURRENT_DOWNLOADS` | `2` | Simultaneous downloads (also adjustable live in the UI). |
| `DOWNLOAD_DIR` | `/downloads` | Where files are saved inside the container. |

---

## Whisparr blackhole tips

- Set the **filename** field to the scene/release ID before downloading.
- Point Whisparr's import at the `downloads` folder (or use **flat** mode to
  drop files directly into it).
- Partial downloads stay in hidden `.dl-*` temp folders and only appear at the
  final path when 100% complete — Whisparr won't import early.

---

## Tags

- `latest` — multi-arch (`linux/amd64`, `linux/arm64`).

---

## Notes & disclaimer

For **personal use** with content you are legally permitted to download. Respect
the source site's terms and applicable copyright law. Job state is in-memory and
resets on container restart; downloaded files persist in the mounted volume.
