# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

import asyncio
import json
import logging
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import yt_dlp
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from artwork import square_artwork_url
from config import settings
from shared.refusals import reason_of
from shared.ytdlp_js import js_runtimes
from models.song import DownloadRequest
from youtube_links import canonical_watch_url
from ytm_client import ytm as _ytm

logger = logging.getLogger(__name__)
router = APIRouter()

_CHUNK_SIZE = 65536  # 64 KB


@dataclass
class DownloadJob:
    job_id: str
    tmp_dir: str
    loop: asyncio.AbstractEventLoop
    audio_file: Path | None = None
    meta: dict = field(default_factory=dict)
    queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    error: str | None = None
    # Set by DELETE /download/{job_id}; the download stops at its next step.
    cancelled: bool = False


_jobs: dict[str, DownloadJob] = {}

# The song's audio, kept as YouTube sends it: one of its Opus streams (High
# ~135 kbps, Normal ~70, Low ~50), AAC (m4a) when a song has no Opus. yt-dlp
# only takes it out of its video container (.webm -> .opus), so nothing is
# encoded again and nothing lost.
DOWNLOAD_FORMATS = {
    "high": "bestaudio[acodec=opus]/bestaudio/best",
    "normal": "bestaudio[acodec=opus][abr<=80]/worstaudio[acodec=opus]/bestaudio/best",
    "low": "bestaudio[acodec=opus][abr<=56]/worstaudio[acodec=opus]/bestaudio/best",
}
DOWNLOAD_FORMAT = DOWNLOAD_FORMATS["high"]
KEEP_AUDIO = {"key": "FFmpegExtractAudio", "preferredcodec": "best"}

_MEDIA_TYPES = {
    ".opus": "audio/ogg",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".webm": "audio/webm",
}


def media_type(path: Path) -> str:
    """The Content-Type for a downloaded file, by its extension."""
    return _MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")


def audio_file_of(tmp_dir: str, youtube_id: str) -> Path:
    """The audio yt-dlp left for a song (not the parts it started from)."""
    candidates = [
        p
        for p in Path(tmp_dir).glob(f"{youtube_id}.*")
        if p.suffix.lower() in _MEDIA_TYPES and not p.name.endswith(".part")
    ]
    if not candidates:
        raise FileNotFoundError(f"Audio file not found for {youtube_id}")
    # The extracted audio over the container it came in (.opus over .webm).
    candidates.sort(key=lambda p: p.suffix.lower() == ".webm")
    return candidates[0]


def _cleanup(tmp_dir: str) -> None:
    shutil.rmtree(tmp_dir, ignore_errors=True)


def _forget(job: DownloadJob) -> None:
    """Drops a job and its temporary files."""
    _cleanup(job.tmp_dir)
    _jobs.pop(job.job_id, None)


def _run_download(job: DownloadJob, url: str, quality: str = "high") -> None:
    def _progress_hook(d: dict) -> None:
        if job.cancelled:
            raise yt_dlp.utils.DownloadCancelled("Cancelled by the user")
        if d["status"] != "downloading":
            return
        total = d.get("total_bytes") or d.get("total_bytes_estimate", 0)
        downloaded = d.get("downloaded_bytes", 0)
        percent = round((downloaded / total) * 100) if total else 0
        asyncio.run_coroutine_threadsafe(
            job.queue.put({"stage": "downloading", "percent": percent}),
            job.loop,
        )

    opts = {
        "format": DOWNLOAD_FORMATS[quality],
        "postprocessors": [KEEP_AUDIO],
        "outtmpl": str(Path(job.tmp_dir) / "%(id)s.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        # No player_client: yt-dlp picks the YouTube clients that work today, and
        # any fixed here stops working sooner or later.
        "progress_hooks": [_progress_hook],
        # Never expand a link into a playlist (start_download already only
        # accepts single-video links; this is a second guard).
        "noplaylist": True,
        "js_runtimes": js_runtimes(),
    }
    if settings.cookies_file.exists():
        opts["cookiefile"] = str(settings.cookies_file)

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
        # Cancelled while converting (no more progress hooks by then).
        if job.cancelled:
            raise yt_dlp.utils.DownloadCancelled("Cancelled by the user")

        youtube_id: str = info["id"]
        job.audio_file = audio_file_of(job.tmp_dir, youtube_id)
        # Measured before it goes to the device: it plays level from the
        # first time. (Imported here: routers.library imports this module.)
        from routers.loudness import loudness

        loudness.measure_now(youtube_id, job.audio_file)
        job.meta = {
            "youtube_id": youtube_id,
            "title": info.get("track") or info.get("title", ""),
            "author": info.get("artist") or info.get("uploader", ""),
            "duration": info.get("duration", 0),
            # Square album cover for audio tracks; video thumbnail otherwise.
            "thumbnail_url": square_artwork_url(_ytm, youtube_id)
            or info.get("thumbnail", ""),
        }

        asyncio.run_coroutine_threadsafe(
            job.queue.put({"stage": "complete", "percent": 100, "meta": job.meta}),
            job.loop,
        )

    except Exception as exc:
        if job.cancelled:
            logger.info("Download cancelled: job %s", job.job_id)
            asyncio.run_coroutine_threadsafe(
                job.queue.put({"stage": "cancelled", "percent": 0}),
                job.loop,
            )
            job.loop.call_soon_threadsafe(_forget, job)
            return
        job.error = str(exc)
        logger.error("Download failed for job %s: %s", job.job_id, exc)
        asyncio.run_coroutine_threadsafe(
            job.queue.put(
                {
                    "stage": "error",
                    "percent": 0,
                    "message": str(exc),
                    "why": reason_of(exc),
                }
            ),
            job.loop,
        )

    finally:
        job.loop.call_soon_threadsafe(job.done.set)


@router.post("/download")
async def start_download(req: DownloadRequest) -> dict:
    url = canonical_watch_url(req.url)
    if url is None:
        raise HTTPException(
            status_code=400,
            detail="Only links to a single song are supported "
            "(not playlists, albums or channels).",
        )
    if req.quality not in DOWNLOAD_FORMATS:
        raise HTTPException(
            status_code=400,
            detail=f"Quality is one of: {', '.join(DOWNLOAD_FORMATS)}",
        )

    loop = asyncio.get_event_loop()
    tmp_dir = tempfile.mkdtemp()
    job_id = str(uuid.uuid4())

    job = DownloadJob(job_id=job_id, tmp_dir=tmp_dir, loop=loop)
    _jobs[job_id] = job

    loop.run_in_executor(None, _run_download, job, url, req.quality)

    return {"job_id": job_id}


@router.get("/progress/{job_id}")
async def progress_stream(job_id: str) -> StreamingResponse:
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    async def event_generator():
        while True:
            event = await job.queue.get()
            yield f"data: {json.dumps(event)}\n\n"
            if event["stage"] in ("complete", "error", "cancelled"):
                break

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.delete("/download/{job_id}")
async def cancel_download(job_id: str) -> dict:
    """Stops a download: yt-dlp stops at its next step and its temporary
    files go. A download already finished (waiting for /stream) is dropped
    at once."""
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    job.cancelled = True
    if job.done.is_set():
        _forget(job)
    return {"cancelled": True}


@router.get("/stream/{job_id}")
async def stream_file(job_id: str) -> StreamingResponse:
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    await job.done.wait()

    if job.cancelled:
        _forget(job)
        raise HTTPException(status_code=410, detail="Download cancelled")

    if job.error:
        _cleanup(job.tmp_dir)
        _jobs.pop(job_id, None)
        raise HTTPException(status_code=500, detail="Download failed")

    # The app saves it with this name's extension (.opus, or .m4a).
    name = f"{job.meta['youtube_id']}{job.audio_file.suffix.lower()}"
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}

    def cleanup_job():
        _cleanup(job.tmp_dir)
        _jobs.pop(job_id, None)

    async def stream():
        with open(job.audio_file, "rb") as f:
            while chunk := f.read(_CHUNK_SIZE):
                yield chunk

    return StreamingResponse(
        stream(),
        media_type=media_type(job.audio_file),
        headers=headers,
        background=BackgroundTask(cleanup_job),
    )
