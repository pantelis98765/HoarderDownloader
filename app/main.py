"""FastAPI app: job API + static UI for the PornHoarder downloader."""

import asyncio
import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import stashdb, whisparr
from .jobs import manager, DOWNLOAD_DIR

app = FastAPI(title="PornHoarder Downloader")

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")


class JobRequest(BaseModel):
    url: str
    name: str | None = None
    flat: bool = False


class RenameRequest(BaseModel):
    name: str


class SettingsRequest(BaseModel):
    max_concurrent: int | None = None
    whisparr_enabled: bool | None = None
    whisparr_url: str | None = None
    whisparr_api_key: str | None = None
    whisparr_path: str | None = None
    import_mode: str | None = None
    stashdb_enabled: bool | None = None
    stashdb_endpoint: str | None = None
    stashdb_api_key: str | None = None
    write_nfo: bool | None = None


class WhisparrTestRequest(BaseModel):
    url: str
    api_key: str


class StashdbTestRequest(BaseModel):
    endpoint: str
    api_key: str


@app.get("/api/settings")
async def get_settings():
    return manager.settings()


@app.post("/api/settings")
async def update_settings(req: SettingsRequest):
    patch = {k: v for k, v in req.model_dump().items() if v is not None}
    return manager.update_settings(patch)


@app.post("/api/whisparr/test")
async def whisparr_test(req: WhisparrTestRequest):
    loop = asyncio.get_event_loop()
    ok, message = await loop.run_in_executor(
        None, whisparr.test_connection, req.url.strip(), req.api_key.strip()
    )
    return {"ok": ok, "message": message}


@app.post("/api/stashdb/test")
async def stashdb_test(req: StashdbTestRequest):
    loop = asyncio.get_event_loop()
    ok, message = await loop.run_in_executor(
        None, stashdb.test_connection, req.endpoint.strip(), req.api_key.strip()
    )
    return {"ok": ok, "message": message}


@app.post("/api/jobs")
async def create_job(req: JobRequest):
    url = (req.url or "").strip()
    if not url.lower().startswith("http"):
        raise HTTPException(status_code=400, detail="Please enter a valid http(s) URL.")
    job = await manager.create(url, name=req.name or "", flat=req.flat)
    return job.to_dict()


@app.post("/api/jobs/clear-completed")
async def clear_completed():
    return {"removed": manager.clear_completed()}


@app.get("/api/jobs")
async def list_jobs():
    return manager.list()


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str):
    job = manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job.to_dict()


@app.post("/api/jobs/{job_id}/rename")
async def rename_job(job_id: str, req: RenameRequest):
    name = (req.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name cannot be empty.")
    job = manager.rename(job_id, name)
    if not job:
        raise HTTPException(status_code=400, detail="Could not rename (file not ready or missing).")
    return job.to_dict()


@app.post("/api/jobs/{job_id}/import")
async def import_job(job_id: str):
    if not manager.get(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    ok, message = await manager.reimport(job_id)
    return {"ok": ok, "message": message}


@app.delete("/api/jobs/{job_id}")
async def delete_job(job_id: str):
    if not manager.delete(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    return JSONResponse({"ok": True})


@app.get("/api/download/{job_id}")
async def download_file(job_id: str):
    job = manager.get(job_id)
    if not job or job.status != "completed" or not job.filename:
        raise HTTPException(status_code=404, detail="File not ready")
    path = os.path.join(DOWNLOAD_DIR, job.folder, job.filename)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="File missing on disk")
    return FileResponse(path, filename=job.filename, media_type="application/octet-stream")


@app.get("/api/health")
async def health():
    return {"ok": True}


# Static UI (mounted last so it doesn't shadow the API routes).
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
