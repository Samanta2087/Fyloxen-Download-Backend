import asyncio
import os
import re
import yt_dlp
from typing import Any

# ── Cookie file path from env ─────────────────────────────────────────────────
# Export cookies from your browser (logged into YouTube, Instagram, Facebook)
# using the "Get cookies.txt LOCALLY" Chrome/Firefox extension.
# Upload cookies.txt to your VPS and set COOKIES_FILE=/app/cookies.txt
COOKIES_FILE = os.getenv("COOKIES_FILE", "")
PROXY_URL    = os.getenv("PROXY_URL", "")


# ── Platform detection ───────────────────────────────────────────────────────
def _is_youtube(url: str) -> bool:
    return "youtube.com" in url or "youtu.be" in url


# ── Shared yt-dlp options ─────────────────────────────────────────────────────
def _build_opts(extra: dict = {}, url: str = "") -> dict:
    """
    Build yt-dlp options. YouTube only — uses desktop Chrome UA
    and player_client bypass to avoid bot detection.
    """
    opts: dict = {
        "quiet":            True,
        "no_warnings":      True,
        "skip_download":    True,
        "noplaylist":       True,
        "socket_timeout":   30,
        "retries":          5,
        "fragment_retries": 5,

        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
            "Accept":          "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Sec-Fetch-Mode":  "navigate",
        },

        # YouTube: force direct mp4/m4a, skip DASH/HLS manifests
        "extractor_args": {
            "youtube": {
                "player_client": ["web", "ios"],
                "skip":          ["hls", "dash"],
            }
        },

        "cookiefile": COOKIES_FILE if COOKIES_FILE and os.path.exists(COOKIES_FILE) else None,
        "proxy":      PROXY_URL if PROXY_URL else None,
    }
    opts.update(extra)
    return opts


# ── Format helpers ────────────────────────────────────────────────────────────
def _format_filesize(size: int | None) -> str | None:
    if not size:
        return None
    for unit in ["B", "KB", "MB", "GB"]:
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _parse_height_from_note(format_note: str) -> int | None:
    """Extract resolution from format_note strings like '720p', '1080p60', 'HD'."""
    match = re.search(r'(\d{3,4})p', str(format_note or ""))
    if match:
        return int(match.group(1))
    # Handle common labels
    for label, h in {"4k": 2160, "fhd": 1080, "full hd": 1080, "hd": 720, "sd": 480}.items():
        if label in str(format_note or "").lower():
            return h
    return None


def _parse_formats(raw_formats: list) -> list[dict]:
    """
    Extract clean, usable download formats from yt-dlp's raw format list.

    Handles:
      - YouTube: direct MP4/M4A (no manifest_url)
      - Instagram: DASH formats (have manifest_url, but direct URLs still work)
      - Facebook: HLS/DASH formats (same as Instagram)
      - Fallback: includes any downloadable format if above checks return nothing
    """
    seen_qualities: set[str] = set()
    formats: list[dict] = []

    # Sort best quality first (by height, then bitrate)
    sorted_formats = sorted(
        raw_formats,
        key=lambda f: (
            f.get("height") or _parse_height_from_note(f.get("format_note", "")) or 0,
            f.get("tbr") or f.get("vbr") or f.get("abr") or 0,
        ),
        reverse=True,
    )

    for f in sorted_formats:
        ext      = (f.get("ext") or "").lower()
        vcodec   = f.get("vcodec") or "none"
        acodec   = f.get("acodec") or "none"
        # ✅ KEY FIX: also parse height from format_note (Instagram often omits height field)
        height   = f.get("height") or _parse_height_from_note(f.get("format_note", ""))
        abr      = f.get("abr") or f.get("tbr")
        fmt_id   = f.get("format_id") or ""
        protocol = (f.get("protocol") or "").lower()

        # Skip subtitle / metadata files only
        if ext in ("mhtml", "vtt", "srt", "json", "xml"):
            continue
        # Skip raw playlist index files (not streamable directly)
        if protocol == "mhtml":
            continue
        # ✅ KEY FIX: DO NOT skip formats just because they have manifest_url.
        # Instagram/Facebook DASH formats have manifest_url but are fully downloadable
        # via yt-dlp's internal HLS/DASH handler when piped with --output -

        # ── Video formats (includes video+audio combined) ──────────────────
        if vcodec != "none" and height:
            label = f"{height}p"
            if label in seen_qualities:
                continue
            seen_qualities.add(label)
            out_ext = ext if ext in ("mp4", "webm", "mkv") else "mp4"
            formats.append({
                "format_id": fmt_id,
                "quality":   label,
                "ext":       out_ext,
                "type":      "video",
                "filesize":  _format_filesize(f.get("filesize") or f.get("filesize_approx")),
                "fps":       f.get("fps"),
            })

        # ── Audio-only formats ─────────────────────────────────────────────
        elif acodec != "none" and vcodec == "none" and "audio" not in seen_qualities:
            seen_qualities.add("audio")
            out_ext = ext if ext in ("mp3", "m4a", "aac", "opus", "ogg") else "m4a"
            formats.append({
                "format_id": fmt_id,
                "quality":   "Audio",
                "ext":       out_ext,
                "type":      "audio",
                "filesize":  _format_filesize(f.get("filesize") or f.get("filesize_approx")),
                "abr":       f"{int(abr)}kbps" if abr else None,
            })

    # ── Fallback: no formats matched above filters ─────────────────────────────
    # This covers edge cases where all formats are manifest-only or have no codec info.
    # yt-dlp can still download these — we just expose them with generic labels.
    if not formats:
        for f in sorted_formats[:5]:
            fmt_id = f.get("format_id") or ""
            if not fmt_id:
                continue
            height  = f.get("height") or _parse_height_from_note(f.get("format_note", ""))
            note    = f.get("format_note") or fmt_id
            label   = f"{height}p" if height else note
            if label in seen_qualities:
                continue
            seen_qualities.add(label)
            ext_out = f.get("ext") or "mp4"
            ext_out = ext_out if ext_out in ("mp4", "m4a", "webm", "mp3") else "mp4"
            vc      = f.get("vcodec") or "none"
            formats.append({
                "format_id": fmt_id,
                "quality":   label,
                "ext":       ext_out,
                "type":      "video" if vc != "none" else "audio",
                "filesize":  _format_filesize(f.get("filesize") or f.get("filesize_approx")),
                "fps":       f.get("fps"),
            })

    return formats[:8]


# ── Error message helpers ─────────────────────────────────────────────────────
def _friendly_error(e: Exception, url: str = "") -> str:
    err = str(e).lower()
    if any(k in err for k in ("login", "sign in", "cookie", "authentication", "not a bot")):
        return "YouTube requires login cookies. Please upload a fresh cookies.txt to the server."
    if "private" in err:
        return "This video is private and cannot be downloaded."
    if "age" in err and ("restrict" in err or "gate" in err):
        return "Age-restricted content requires login cookies to be configured on the server."
    if "rate" in err or "too many request" in err:
        return "YouTube is rate-limiting the server. Wait a moment and try again."
    if "unavailable" in err or "not available" in err or "removed" in err:
        return "This video is unavailable or has been removed."
    if "no video formats" in err or "no formats" in err:
        return "No downloadable formats found. The video may be a live stream."
    return f"Could not fetch video. {str(e)[:180]}"


# ── Sync extraction functions (run in thread pool) ────────────────────────────
def _extract_info_sync(url: str) -> dict[str, Any]:
    opts = _build_opts(url=url)

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as e:
        raise ValueError(_friendly_error(e, url))
    except Exception as e:
        raise ValueError(_friendly_error(e, url))

    if not info:
        raise ValueError("No video found at this URL.")

    # Handle playlists — take the first item
    if info.get("_type") == "playlist":
        entries = info.get("entries") or []
        if not entries:
            raise ValueError("Playlist is empty or private.")
        info = entries[0]

    parsed_formats = _parse_formats(info.get("formats") or [])
    if not parsed_formats:
        raise ValueError(
            "No downloadable video formats found. "
            "The content may require login or may be a Stories/Live post."
        )

    return {
        "id":          info.get("id"),
        "title":       info.get("title"),
        "thumbnail":   info.get("thumbnail"),
        "duration":    info.get("duration"),
        "uploader":    info.get("uploader") or info.get("channel"),
        "view_count":  info.get("view_count"),
        "upload_date": info.get("upload_date"),
        "webpage_url": info.get("webpage_url") or url,
        "platform":    info.get("extractor_key", "").lower(),
        "formats":     parsed_formats,
    }


def _get_download_url_sync(url: str, format_id: str) -> dict[str, Any]:
    opts = _build_opts({"format": format_id}, url=url)

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as e:
        raise ValueError(_friendly_error(e, url))
    except Exception as e:
        raise ValueError(_friendly_error(e, url))

    if not info:
        raise ValueError("Video not found.")

    formats = info.get("formats") or [info]
    target  = next((f for f in formats if f.get("format_id") == format_id), None)

    if not target:
        raise ValueError(f"Format '{format_id}' is no longer available. Please refresh the page.")

    direct_url = target.get("url")
    if not direct_url:
        raise ValueError("Could not get a direct download URL for this format.")

    ext        = (target.get("ext") or "mp4").lower()
    title_safe = re.sub(r"[^\w\s\-]", "", info.get("title") or "video")[:60].strip()
    filename   = f"{title_safe}.{ext}"

    return {
        "download_url": direct_url,
        "filename":     filename,
        "ext":          ext,
        "expires_in":   300,
    }


# ── Async wrappers ────────────────────────────────────────────────────────────
async def get_video_info(url: str) -> dict:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _extract_info_sync, url)


async def get_download_url(url: str, format_id: str) -> dict:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _get_download_url_sync, url, format_id)


# ── Direct streaming (production-grade, no CDN URL expiry) ────────────────────
def _build_stream_cmd(url: str, format_id: str) -> list[str]:
    """
    Build a yt-dlp subprocess command that pipes video/audio bytes to stdout.
    """
    cmd = [
        "yt-dlp",
        "--format",           format_id,
        "--output",           "-",   # pipe to stdout
        "--no-playlist",
        "--no-part",
        "--socket-timeout",   "30",
        "--retries",          "5",
        "--fragment-retries", "5",
        "--extractor-args",   "youtube:player_client=web,ios",
        "--http-header",
        (
            "User-Agent:Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
        ),
        "--http-header", "Accept-Language:en-US,en;q=0.9",
    ]
    if COOKIES_FILE and os.path.exists(COOKIES_FILE):
        cmd.extend(["--cookies", COOKIES_FILE])
    if PROXY_URL:
        cmd.extend(["--proxy", PROXY_URL])
    cmd.append(url)
    return cmd


async def stream_video(url: str, format_id: str):
    """
    Stream video bytes directly via yt-dlp subprocess.

    Returns (async_generator, filename, content_type).
    Yields 64 KB chunks — no temp files, no size limit, handles HLS/DASH.
    """
    # Get filename from download URL lookup (usually cached)
    dl_info  = await get_download_url(url, format_id)
    filename = dl_info["filename"]
    ext      = dl_info["ext"]
    ctype    = "audio/mp4" if ext in ("m4a", "mp3", "aac", "opus") else "video/mp4"

    cmd = _build_stream_cmd(url, format_id)

    async def _generate():
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            while True:
                chunk = await proc.stdout.read(65536)   # 64 KB per chunk
                if not chunk:
                    break
                yield chunk
        finally:
            try:
                proc.kill()
            except Exception:
                pass
            await proc.wait()

    return _generate(), filename, ctype
