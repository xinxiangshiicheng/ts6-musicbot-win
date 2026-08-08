"""
Resolves a search query or URL to a streamable audio URL via yt-dlp.
Supports YouTube, SoundCloud, Bilibili, and any site yt-dlp handles (~1000+).
"""

import asyncio
import hashlib
import logging
import os
import shutil
import platform
import uuid
import yt_dlp

log = logging.getLogger(__name__)

if platform.system() == "Windows":
    CACHE_DIR = os.path.join(os.getenv("CACHE_DIR", "./cache"), "yt-dlp")
else:
    CACHE_DIR = "/tmp/musicbot_cache"

YDL_OPTS = {
    "format": "bestaudio",
    "noplaylist": True,
    "quiet": True,
    "no_warnings": True,
    "extract_flat": False,
    "socket_timeout": 10,
}

# Timeout for yt-dlp operations (seconds)
YT_DLP_TIMEOUT = 15


def clear_cache() -> None:
    if os.path.isdir(CACHE_DIR):
        shutil.rmtree(CACHE_DIR, ignore_errors=True)


def delete_track_file(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


async def download_track(track: dict, progress_cb=None) -> str:
    """Download track audio to local cache. Returns the file path.

    Tries yt-dlp first (with timeout), falls back to direct HTTP download.
    """
    os.makedirs(CACHE_DIR, exist_ok=True)
    uid = hashlib.md5(track["webpage_url"].encode()).hexdigest()[:12] + '-' + uuid.uuid4().hex[:8]

    # Try yt-dlp first (with timeout)
    try:
        path = await asyncio.wait_for(
            _download_ytdlp(track, uid, progress_cb),
            timeout=YT_DLP_TIMEOUT,
        )
        if path and os.path.exists(path):
            return path
    except asyncio.TimeoutError:
        log.warning("yt-dlp timed out after %ds, trying direct download", YT_DLP_TIMEOUT)
    except Exception as e:
        log.debug("yt-dlp failed: %s, trying direct download", e)

    # Fallback: direct HTTP download
    return await _download_direct(track, uid, progress_cb)


async def _download_ytdlp(track: dict, uid: str, progress_cb=None) -> str:
    out_tmpl = os.path.join(CACHE_DIR, uid + ".%(ext)s")
    loop = asyncio.get_running_loop()
    last_reported = [0]

    def _hook(d):
        if progress_cb is None:
            return
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate", 0)
            if total:
                pct = int(d.get("downloaded_bytes", 0) / total * 100)
                if pct - last_reported[0] >= 25:
                    last_reported[0] = pct
                    asyncio.run_coroutine_threadsafe(progress_cb(pct), loop)
        elif d["status"] == "finished":
            asyncio.run_coroutine_threadsafe(progress_cb(100), loop)

    result_holder = [None]

    def _download():
        opts = {
            **YDL_OPTS,
            "outtmpl": out_tmpl,
            "progress_hooks": [_hook],
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(track["webpage_url"], download=True)
            if "entries" in info:
                info = info["entries"][0]
            result_holder[0] = ydl.prepare_filename(info)

    await loop.run_in_executor(None, _download)
    return result_holder[0]


async def _download_direct(track: dict, uid: str, progress_cb=None) -> str:
    """Download via aiohttp with proper headers (for NetEase/QQ Music CDN)."""
    import aiohttp

    url = track["url"]

    # Determine output format — prefer mp3 for smaller size
    if ".flac" in url:
        ext = "flac"
    elif ".m4a" in url:
        ext = "m4a"
    else:
        ext = "mp3"

    out_path = os.path.join(CACHE_DIR, f"{uid}.{ext}")
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://music.163.com/",
    }

    log.info("Direct download: %s", url[:80])

    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers,
                               timeout=aiohttp.ClientTimeout(total=120)) as resp:
            if resp.status != 200:
                raise ValueError(f"Download failed: HTTP {resp.status}")
            total = int(resp.headers.get("Content-Length", 0))
            downloaded = 0
            last_pct = [0]

            with open(out_path, "wb") as f:
                async for chunk in resp.content.iter_chunked(131072):  # 128KB chunks
                    f.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb and total:
                        pct = int(downloaded / total * 100)
                        if pct - last_pct[0] >= 25:
                            last_pct[0] = pct
                            await progress_cb(pct)

    if progress_cb:
        await progress_cb(100)

    size_mb = os.path.getsize(out_path) / 1024 / 1024
    log.info("Downloaded: %s (%.1f MB)", out_path, size_mb)
    return out_path


async def resolve(query: str) -> dict:
    """Resolve a search query or URL to track metadata."""
    from sources.bilibili import is_bilibili_input, resolve_bilibili
    if is_bilibili_input(query):
        return await resolve_bilibili(query)

    import audio.resolver as _mod
    search_query = query if query.startswith("http") else f"ytsearch1:{query}"
    loop = asyncio.get_running_loop()

    try:
        info = await asyncio.wait_for(
            loop.run_in_executor(None, lambda: _mod._resolve_sync(search_query)),
            timeout=YT_DLP_TIMEOUT,
        )
    except asyncio.TimeoutError:
        raise ValueError(f"Search timed out: {query}")

    if info is None:
        raise ValueError(f"No results for: {query}")
    if "entries" in info:
        info = info["entries"][0]
    return {
        "url": info["url"],
        "title": info.get("title", "Untitled"),
        "duration": info.get("duration", 0),
        "webpage_url": info.get("webpage_url", query),
        "uploader": info.get("uploader", ""),
        "source": "youtube",
    }


async def re_resolve(webpage_url: str) -> str:
    """Re-fetch a fresh stream URL."""
    from sources.bilibili import is_bilibili_input, resolve_bilibili
    if is_bilibili_input(webpage_url):
        track = await resolve_bilibili(webpage_url)
        return track["url"]

    loop = asyncio.get_running_loop()
    info = await asyncio.wait_for(
        loop.run_in_executor(None, lambda: _resolve_sync(webpage_url)),
        timeout=YT_DLP_TIMEOUT,
    )
    if "entries" in info:
        info = info["entries"][0]
    return info["url"]


def _resolve_sync(query: str) -> dict:
    with yt_dlp.YoutubeDL(YDL_OPTS) as ydl:
        info = ydl.extract_info(query, download=False)
        if info is None:
            raise ValueError(f"No results for: {query}")
        return info
