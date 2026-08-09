import hashlib
from unittest.mock import AsyncMock, patch

import pytest

import audio.resolver as resolver


def test_cache_stats_and_selective_clear(tmp_path, monkeypatch):
    monkeypatch.setattr(resolver, "MANAGED_CACHE_ROOTS", (tmp_path,))
    bili = tmp_path / "bilibili"
    other = tmp_path / "yt-dlp"
    bili.mkdir()
    other.mkdir()
    active = bili / "active.mp3"
    removable = bili / "old.mp3"
    youtube = other / "video.webm"
    active.write_bytes(b"a" * 100)
    removable.write_bytes(b"b" * 200)
    youtube.write_bytes(b"c" * 300)

    stats = resolver.cache_stats()
    assert stats["total"] == {"files": 3, "bytes": 600}

    result = resolver.clear_cache("bili", [active])
    assert result["files"] == 1
    assert active.exists()
    assert not removable.exists()
    assert youtube.exists()


@pytest.mark.asyncio
async def test_download_track_reuses_deterministic_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(resolver, "CACHE_DIR", str(tmp_path))
    webpage_url = "https://example.com/watch/123"
    uid = hashlib.md5(webpage_url.encode()).hexdigest()[:12]
    cached = tmp_path / f"{uid}.mp3"
    cached.write_bytes(b"x" * 2048)
    progress = AsyncMock()

    with patch.object(resolver, "_download_ytdlp", AsyncMock()) as download:
        result = await resolver.download_track(
            {"webpage_url": webpage_url, "url": "https://cdn.example/audio.mp3"},
            progress,
        )

    assert result == str(cached)
    download.assert_not_awaited()
    progress.assert_awaited_once_with(100)
