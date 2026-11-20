from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from sources.netease import (
    TrackInfo,
    _extract_playlist_id,
    _extract_song_id,
    classify_netease_input,
    classify_tencent_input,
    get_playlist_tracks,
    get_netease_track,
    get_netease_login_status,
    get_url_netease,
    is_netease_playlist,
    is_netease_song,
)
from sources.bilibili import is_bilibili_input


@pytest.mark.asyncio
async def test_netease_login_status_is_not_cached(monkeypatch):
    monkeypatch.setenv("NETEASE_MUSIC_U", "test-cookie")
    http = MagicMock()
    session = http.__aenter__.return_value
    session.get = MagicMock()
    response = session.get.return_value.__aenter__.return_value
    response.raise_for_status = MagicMock()
    response.json = AsyncMock(side_effect=[
        {"code": 200, "profile": {"userId": 42, "vipType": 11}},
        {"code": 200, "profile": None, "account": None},
        {"code": 200, "profile": {"userId": 42, "vipType": 0}},
    ])
    with patch("sources.netease.aiohttp.ClientSession", return_value=http):
        assert await get_netease_login_status() == "vip"
        assert await get_netease_login_status() == "logged_out"
        assert await get_netease_login_status() == "standard"
    assert session.get.call_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "message"), [
    ("logged_out", "登录已失效"),
    ("vip", "账号已登录"),
])
async def test_netease_missing_url_explains_current_login(status, message):
    http = MagicMock()
    session = http.__aenter__.return_value
    session.post = MagicMock()
    response = session.post.return_value.__aenter__.return_value
    response.raise_for_status = MagicMock()
    response.json = AsyncMock(return_value={"data": [{"url": None}]})
    with patch("sources.netease._init_netease_session"), \
         patch("pyncm.apis.track.GetTrackAudio", return_value={"data": [{"url": None}]}), \
         patch("sources.netease.aiohttp.ClientSession", return_value=http), \
         patch("sources.netease.get_netease_login_status", AsyncMock(return_value=status)):
        with pytest.raises(ValueError, match=message):
            await get_url_netease("2065281614")


@pytest.mark.parametrize("value", [
    "BV1VJ8S6BEPn",
    "av170001",
    "ss116324",
    "ep2609318",
    "md28237119",
    "https://www.bilibili.com/video/BV1VJ8S6BEPn?p=2",
    "https://www.bilibili.com/bangumi/play/ss116324",
    "https://www.bilibili.com/bangumi/play/ep2609318",
    "https://b23.tv/example",
])
def test_bilibili_input_variants(value):
    assert is_bilibili_input(value)


def test_bilibili_input_rejects_unrelated_text():
    assert not is_bilibili_input("play some music")
    assert not is_bilibili_input("https://example.com/video/123")


@pytest.mark.parametrize("url", [
    "https://music.163.com/playlist?id=3778678",
    "https://music.163.com/#/playlist?id=3778678",
    "https://y.music.163.com/m/playlist?id=3778678",
    "https://music.163.com/playlist/3778678",
    "分享 https://music.163.com/my/m/music/playlist?id=3778678&uct2=abc/=",
])
def test_netease_playlist_url_variants(url):
    assert classify_netease_input(url) == ("playlist", "3778678")
    assert is_netease_playlist(url)
    assert not is_netease_song(url)
    assert _extract_playlist_id(url) == "3778678"
    assert _extract_song_id(url) is None


@pytest.mark.parametrize("url", [
    "https://music.163.com/song?id=1824454151&uct2=example/abc=",
    "https://music.163.com/#/song?id=1824454151",
    "https://y.music.163.com/m/song?id=1824454151",
    "https://music.163.com/song/1824454151",
])
def test_netease_song_url_variants_are_never_playlists(url):
    assert classify_netease_input(url) == ("song", "1824454151")
    assert is_netease_song(url)
    assert not is_netease_playlist(url)
    assert _extract_song_id(url) == "1824454151"
    assert _extract_playlist_id(url) is None


def test_netease_classifier_rejects_ambiguous_and_lookalike_inputs():
    assert classify_netease_input("1824454151") is None
    assert classify_netease_input("https://evil.example/song?id=1824454151") is None
    assert classify_netease_input("https://music.163.com/artist?id=123") == ("artist", "123")
    assert classify_netease_input("分享链接 https://163cn.tv/abc123") == ("short", None)
    assert not is_netease_playlist("分享链接 https://163cn.tv/abc123")


@pytest.mark.parametrize(("url", "expected"), [
    ("https://y.qq.com/n/ryqq/songDetail/000PkQHA3lkTlH", ("song", "000PkQHA3lkTlH")),
    ("https://i.y.qq.com/v8/playsong.html?songmid=000PkQHA3lkTlH", ("song", "000PkQHA3lkTlH")),
    ("https://evil.example/n/ryqq/songDetail/000PkQHA3lkTlH", None),
])
def test_tencent_song_url_variants(url, expected):
    assert classify_tencent_input(url) == expected


@pytest.mark.asyncio
async def test_get_netease_track_normalizes_direct_song_detail():
    response = {
        "code": 200,
        "songs": [{
            "id": 1824454151,
            "name": "吉祥话",
            "ar": [{"name": "Hanser"}, {"name": "泠鸢yousa"}],
            "al": {"name": "吉祥话"},
            "dt": 268800,
            "fee": 1,
        }],
    }
    with patch("pyncm.apis.track.GetTrackDetail", return_value=response):
        track = await get_netease_track("1824454151")
    assert track.id == "1824454151"
    assert track.name == "吉祥话"
    assert track.artist == "Hanser/泠鸢yousa"
    assert track.duration == 268
    assert track.requires_vip is True


def test_track_display_marks_vip():
    track = TrackInfo(
        id="1", name="Song", artist="Artist", source="tencent",
        duration=61, requires_vip=True,
    )
    assert track.display() == "Song - Artist (1:01) [VIP]"


@pytest.mark.asyncio
async def test_large_playlist_fetches_metadata_missing_from_embedded_first_twenty():
    embedded = [{
        "id": index, "name": f"Song {index}", "ar": [{"name": "Artist"}],
        "al": {"id": 1, "name": "Album"}, "dt": 60000,
    } for index in range(1, 21)]
    detail = {
        "code": 200,
        "playlist": {
            "name": "Huge Playlist",
            "tracks": embedded,
            "trackIds": [{"id": index} for index in range(1, 251)],
        },
    }
    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.json = AsyncMock(return_value=detail)
    request_context = MagicMock()
    request_context.__aenter__ = AsyncMock(return_value=response)
    request_context.__aexit__ = AsyncMock(return_value=None)
    session = MagicMock()
    session.post.return_value = request_context
    session_context = MagicMock()
    session_context.__aenter__ = AsyncMock(return_value=session)
    session_context.__aexit__ = AsyncMock(return_value=None)

    def details(ids):
        return {
            "code": 200,
            "songs": [{
                "id": int(song_id), "name": f"Song {song_id}",
                "ar": [{"name": "Artist"}],
                "al": {"id": 1, "name": "Album"}, "dt": 60000,
            } for song_id in ids],
        }

    with patch("sources.netease.aiohttp.ClientSession", return_value=session_context), \
         patch("sources.netease._init_netease_session"), \
         patch("pyncm.apis.track.GetTrackDetail", side_effect=details) as fetch:
        name, tracks = await get_playlist_tracks("123", limit=500)

    assert name == "Huge Playlist"
    assert len(tracks) == 250
    assert tracks[0].id == "1"
    assert tracks[-1].id == "250"
    assert fetch.call_count == 2  # 230 missing tracks, fetched as 200 + 30


@pytest.mark.asyncio
async def test_playlist_handles_null_song_and_artist_names():
    detail = {
        "code": 200,
        "playlist": {
            "name": None,
            "tracks": [{
                "id": 123,
                "name": None,
                "ar": [{"name": None}, {"name": "歌手"}],
                "al": {"name": None},
                "dt": None,
            }],
            "trackIds": [],
        },
    }
    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.json = AsyncMock(return_value=detail)
    request_context = MagicMock()
    request_context.__aenter__ = AsyncMock(return_value=response)
    request_context.__aexit__ = AsyncMock(return_value=None)
    session = MagicMock()
    session.post.return_value = request_context
    session_context = MagicMock()
    session_context.__aenter__ = AsyncMock(return_value=session)
    session_context.__aexit__ = AsyncMock(return_value=None)

    with patch("sources.netease.aiohttp.ClientSession", return_value=session_context):
        name, tracks = await get_playlist_tracks("123")

    assert name == "Unknown"
    assert len(tracks) == 1
    assert tracks[0].name == "Unknown"
    assert tracks[0].artist == "歌手"
    assert tracks[0].album == ""


@pytest.mark.asyncio
async def test_playlist_refetches_embedded_song_when_name_is_null():
    detail = {
        "code": 200,
        "playlist": {
            "name": "Playlist",
            "tracks": [{
                "id": 123,
                "name": None,
                "ar": [{"name": None}],
                "al": {},
                "dt": 60000,
            }],
            "trackIds": [{"id": 123}],
        },
    }
    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.json = AsyncMock(return_value=detail)
    request_context = MagicMock()
    request_context.__aenter__ = AsyncMock(return_value=response)
    request_context.__aexit__ = AsyncMock(return_value=None)
    session = MagicMock()
    session.post.return_value = request_context
    session_context = MagicMock()
    session_context.__aenter__ = AsyncMock(return_value=session)
    session_context.__aexit__ = AsyncMock(return_value=None)

    def fetch_missing(ids):
        assert ids == ["123"]
        return {
            "code": 200,
            "songs": [{
                "id": 123,
                "name": "补回的歌名",
                "ar": [{"name": "歌手"}],
                "al": {"id": 9, "name": "专辑"},
                "dt": 123000,
            }],
        }

    with patch("sources.netease.aiohttp.ClientSession", return_value=session_context), \
         patch("sources.netease._init_netease_session"), \
         patch("pyncm.apis.track.GetTrackDetail", side_effect=fetch_missing):
        name, tracks = await get_playlist_tracks("123")

    assert name == "Playlist"
    assert len(tracks) == 1
    assert tracks[0].name == "补回的歌名"
    assert tracks[0].artist == "歌手"
