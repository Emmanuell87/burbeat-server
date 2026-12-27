from pydantic import BaseModel


class DownloadRequest(BaseModel):
    url: str
    # YouTube's Opus stream to keep: "high" (~135 kbps, the original's best),
    # "normal" (~70) or "low" (~50). Never encoded again.
    quality: str = "high"


class SongMeta(BaseModel):
    youtube_id: str
    title: str
    author: str
    duration_seconds: int | None
    # Flutter descarga el thumbnail directamente desde este URL (CDN de YouTube)
    thumbnail_url: str | None
