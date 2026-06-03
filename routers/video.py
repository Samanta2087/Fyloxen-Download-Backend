from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, HttpUrl
from slowapi import Limiter
from slowapi.util import get_remote_address

from services.extractor import get_video_info, get_download_url, stream_video
from services.cache import get_cached, set_cached
from middleware.rate_limit import limiter

import hashlib

router = APIRouter()

# ── Supported domains whitelist ───────────────────────────────────────────────
ALLOWED_DOMAINS = [
    "youtube.com", "www.youtube.com", "youtu.be",
    "m.youtube.com", "music.youtube.com", "youtube-nocookie.com",
]

def is_allowed_url(url: str) -> bool:
    try:
        from urllib.parse import urlparse
        hostname = urlparse(url).hostname or ""
        return any(hostname == d or hostname.endswith("." + d) for d in ALLOWED_DOMAINS)
    except Exception:
        return False


# ── Request / Response models ─────────────────────────────────────────────────
class InfoRequest(BaseModel):
    url: str

class DownloadRequest(BaseModel):
    url: str
    format_id: str


# ── POST /api/info ─────────────────────────────────────────────────────────────
@router.post("/info")
@limiter.limit("10/minute")
async def video_info(request: Request, body: InfoRequest):
    url = body.url.strip()

    # Validate URL is from an allowed platform
    if not is_allowed_url(url):
        return JSONResponse(
            status_code=400,
            content={"error": "Only YouTube URLs are supported."}
        )

    # Check Redis cache first
    cache_key = "info:" + hashlib.sha256(url.encode()).hexdigest()
    cached = get_cached(cache_key)
    if cached:
        cached["cached"] = True
        return JSONResponse(cached)

    # Fetch fresh from yt-dlp
    try:
        info = await get_video_info(url)
    except ValueError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    except Exception as e:
        return JSONResponse(status_code=502, content={"error": "Could not fetch video info. The video may be private or unavailable."})

    # Store in cache for 1 hour
    set_cached(cache_key, info, ttl=3600)

    return JSONResponse(info)


# ── POST /api/download ─────────────────────────────────────────────────────────
@router.post("/download")
@limiter.limit("5/minute")
async def video_download(request: Request, body: DownloadRequest):
    url = body.url.strip()

    if not is_allowed_url(url):
        return JSONResponse(
            status_code=400,
            content={"error": "Only YouTube URLs are supported."}
        ) 
    # Cache download links for 4 minutes (they expire after ~6 min on YouTube)
    cache_key = "dl:" + hashlib.sha256(f"{url}:{body.format_id}".encode()).hexdigest()

    cached = get_cached(cache_key)
    if cached:
        return JSONResponse(cached)

    try:
        result = await get_download_url(url, body.format_id)
    except ValueError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    except Exception as e:
        return JSONResponse(status_code=502, content={"error": "Could not generate download link. Please try again."})

    # Cache for 4 minutes (YouTube URLs expire ~6 minutes)
    set_cached(cache_key, result, ttl=240)

    return JSONResponse(result)


# ── GET /api/stream ───────────────────────────────────────────────────────────
@router.get("/stream")
@limiter.limit("3/minute")
async def stream_video_endpoint(request: Request, url: str, format_id: str):
    """
    Streams video bytes directly from yt-dlp subprocess → browser.
    No CDN URL involved, no file size limit, no expiry.
    Works for any format including 4K/2160p.
    """
    url = url.strip()

    if not is_allowed_url(url):
        return JSONResponse(
            status_code=400,
            content={"error": "Only YouTube URLs are supported."}
        )

    try:
        generator, filename, content_type = await stream_video(url, format_id)
    except ValueError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    except Exception:
        return JSONResponse(
            status_code=502,
            content={"error": "Failed to start video stream. Please try again."}
        )

    # Sanitize filename for Content-Disposition header
    safe_name = "".join(
        c if c.isalnum() or c in " -_.’" else "_" for c in filename
    ).strip("_")

    return StreamingResponse(
        generator,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "Cache-Control":       "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
