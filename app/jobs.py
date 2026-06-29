"""In-memory job manager with background worker tasks."""

import asyncio
import os
import time
import uuid
from dataclasses import dataclass, field, asdict

from . import config, stashdb, whisparr
from .resolver import resolve
from .downloader import download_media, _safe_filename

DOWNLOAD_DIR = os.environ.get("DOWNLOAD_DIR", "/downloads")


@dataclass
class Job:
    id: str
    url: str
    custom_name: str = ""           # user-supplied filename (e.g. a Whisparr ID)
    flat: bool = False              # save directly in /downloads (no per-title folder)
    status: str = "queued"          # queued|extracting|downloading|processing|completed|error
    title: str = ""
    folder: str = ""                # subfolder the file lives in ("" when flat)
    host: str = ""
    percent: float = 0.0
    downloaded: int = 0
    total: int = 0
    speed: float = 0.0
    eta: int = 0
    filename: str = ""
    matched: bool = False           # identified against StashDB
    imported: bool = False          # successfully sent to Whisparr
    error: str = ""
    log: list = field(default_factory=list)
    created_at: float = field(default_factory=time.time)

    def to_dict(self):
        d = asdict(self)
        d["log"] = self.log[-50:]
        return d


class JobManager:
    # A job occupies a concurrency slot while in one of these states.
    ACTIVE_STATES = ("extracting", "downloading", "processing")

    def __init__(self):
        self._jobs: dict[str, Job] = {}
        self._active = 0

    def list(self):
        return sorted(
            (j.to_dict() for j in self._jobs.values()),
            key=lambda j: j["created_at"], reverse=True,
        )

    def get(self, job_id: str):
        return self._jobs.get(job_id)

    def settings(self):
        return {**config.get(), "active": self._active}

    def update_settings(self, patch: dict):
        config.update(patch)
        self._pump()  # may release more queued jobs if the limit was raised
        return self.settings()

    def _pump(self):
        """Start queued jobs (oldest first) up to the concurrency limit."""
        limit = config.get()["max_concurrent"]
        if self._active >= limit:
            return
        queued = sorted(
            (j for j in self._jobs.values() if j.status == "queued"),
            key=lambda j: j.created_at,
        )
        for job in queued:
            if self._active >= limit:
                break
            self._active += 1
            job.status = "extracting"  # claim the slot before scheduling
            asyncio.create_task(self._run(job))

    async def create(self, url: str, name: str = "", flat: bool = False) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], url=url.strip(),
                  custom_name=(name or "").strip(), flat=bool(flat))
        self._jobs[job.id] = job
        self._pump()  # starts now if a slot is free, otherwise stays queued
        return job

    def delete(self, job_id: str):
        job = self._jobs.pop(job_id, None)
        if job and job.filename:
            folder = os.path.join(DOWNLOAD_DIR, job.folder)  # job.folder may be ""
            try:
                path = os.path.join(folder, job.filename)
                if os.path.exists(path):
                    os.remove(path)
                nfo = os.path.splitext(path)[0] + ".nfo"  # remove sidecar too
                if os.path.exists(nfo):
                    os.remove(nfo)
                # Remove the per-title folder if it's now empty (never the root).
                if job.folder and os.path.isdir(folder) and not os.listdir(folder):
                    os.rmdir(folder)
            except OSError:
                pass
        return job is not None

    def rename(self, job_id: str, new_name: str):
        job = self._jobs.get(job_id)
        if not job or job.status != "completed" or not job.filename:
            return None
        old_path = os.path.join(DOWNLOAD_DIR, job.folder, job.filename)
        if not os.path.exists(old_path):
            return None

        old_ext = os.path.splitext(job.filename)[1]
        # _safe_filename strips path separators, so traversal is impossible.
        safe = _safe_filename(new_name)
        if not os.path.splitext(safe)[1]:
            safe += old_ext  # keep the original extension if none was given
        if not safe or safe == job.filename:
            return job

        new_path = os.path.join(DOWNLOAD_DIR, job.folder, safe)
        os.rename(old_path, new_path)
        job.filename = os.path.basename(new_path)
        self._log(job, f"Renamed to {job.filename}")
        return job

    def _log(self, job: Job, msg: str):
        job.log.append(f"{time.strftime('%H:%M:%S')}  {msg}")

    async def _maybe_identify(self, job: Job, scraped: str):
        """Identify the scene via StashDB. Returns (output_name, nfo_xml)."""
        fallback = job.custom_name or scraped
        cfg = config.get()
        if not (cfg["stashdb_enabled"] and cfg["stashdb_api_key"]):
            return fallback, None
        hint = job.custom_name or scraped
        loop = asyncio.get_event_loop()
        try:
            scene, conf = await loop.run_in_executor(
                None, stashdb.identify,
                cfg["stashdb_endpoint"], cfg["stashdb_api_key"], hint,
            )
        except Exception as e:  # noqa: BLE001
            self._log(job, f"StashDB lookup error: {e}")
            return fallback, None
        if scene:
            name = stashdb.format_filename(scene)
            job.matched = True
            self._log(job, f"StashDB matched: {name}  (id {scene.get('id')}, confidence {conf:.2f})")
            nfo = stashdb.build_nfo(scene) if cfg["write_nfo"] else None
            return name, nfo
        self._log(job, "No confident StashDB match — using the title. "
                       "Paste a StashDB scene ID/URL in the filename field to force one.")
        return fallback, None

    async def _maybe_import(self, job: Job, final_path: str, loop):
        """Trigger a Whisparr import for a finished file. Returns (ok, message)."""
        cfg = config.get()
        if not cfg["whisparr_enabled"]:
            return False, "Whisparr auto-import is disabled."
        if not (cfg["whisparr_url"] and cfg["whisparr_api_key"]):
            return False, "Whisparr URL/API key not set."
        # Translate our path to the one Whisparr sees on its filesystem.
        base = cfg["whisparr_path"].strip() or DOWNLOAD_DIR
        rel = os.path.relpath(final_path, DOWNLOAD_DIR)
        wpath = os.path.join(base, rel)
        self._log(job, f"Sending to Whisparr: {wpath}")
        try:
            ok, msg = await loop.run_in_executor(
                None,
                lambda: whisparr.trigger_import(
                    cfg["whisparr_url"], cfg["whisparr_api_key"], wpath, cfg["import_mode"],
                ),
            )
        except Exception as e:  # noqa: BLE001
            ok, msg = False, str(e)
        job.imported = ok
        self._log(job, ("Whisparr: " + msg) if ok else f"Whisparr import failed: {msg}")
        return ok, msg

    async def reimport(self, job_id: str):
        """Re-send an already-downloaded job to Whisparr. Returns (ok, message)."""
        job = self._jobs.get(job_id)
        if not job or job.status != "completed" or not job.filename:
            return False, "Not a completed download."
        final_path = os.path.join(DOWNLOAD_DIR, job.folder, job.filename)
        if not os.path.exists(final_path):
            return False, "File is no longer on disk (it may have been moved into Whisparr)."
        loop = asyncio.get_event_loop()
        return await self._maybe_import(job, final_path, loop)

    def clear_completed(self) -> int:
        """Delete all completed jobs (and their files). Returns how many."""
        ids = [jid for jid, j in self._jobs.items() if j.status == "completed"]
        for jid in ids:
            self.delete(jid)
        return len(ids)

    async def _run(self, job: Job):
        try:
            job.status = "extracting"  # already set by _pump; kept for safety
            self._log(job, "Resolving video source…")
            result = await resolve(job.url, log=lambda m: self._log(job, m))
            job.host = result.host
            scraped = result.title or "video"
            # Optional StashDB identification → canonical "Studio - Date - Title"
            # name + .nfo. Falls back to the custom name / scraped title.
            output_name, nfo_xml = await self._maybe_identify(job, scraped)
            job.title = output_name
            # Flat mode drops the file straight into /downloads; otherwise it goes
            # in a folder named after the scraped title.
            job.folder = "" if job.flat else _safe_filename(scraped)
            dest = f"{job.folder}/{output_name}" if job.folder else output_name
            self._log(job, f"Host: {result.host or 'unknown'}  |  Saving as: {dest}")

            job.status = "downloading"
            out_dir = os.path.join(DOWNLOAD_DIR, job.folder)

            loop = asyncio.get_event_loop()

            def progress_cb(d):
                job.status = d.get("status", job.status)
                job.percent = d.get("percent", job.percent)
                job.downloaded = d.get("downloaded", job.downloaded)
                job.total = d.get("total", job.total)
                job.speed = d.get("speed", job.speed)
                job.eta = d.get("eta", job.eta)

            final_path = await loop.run_in_executor(
                None,
                lambda: download_media(
                    result.target, result.referer, output_name,
                    out_dir, progress_cb, via=result.via,
                ),
            )
            job.filename = os.path.basename(final_path)
            job.percent = 100.0
            job.status = "completed"
            self._log(job, f"Completed: {job.filename}")

            if nfo_xml:
                try:
                    nfo_path = os.path.splitext(final_path)[0] + ".nfo"
                    with open(nfo_path, "w", encoding="utf-8") as f:
                        f.write(nfo_xml)
                    self._log(job, f"Wrote {os.path.basename(nfo_path)}")
                except OSError as e:
                    self._log(job, f"NFO write failed: {e}")

            # Optional Whisparr auto-import. Never fails the download itself.
            await self._maybe_import(job, final_path, loop)
        except Exception as e:  # noqa: BLE001
            job.status = "error"
            job.error = str(e)
            self._log(job, f"ERROR: {e}")
        finally:
            # Release the slot and let the next queued job start.
            self._active = max(0, self._active - 1)
            self._pump()


manager = JobManager()
