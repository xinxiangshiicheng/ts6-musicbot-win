from sources.netease import TrackInfo, _extract_playlist_id, is_netease_playlist


def test_netease_playlist_url_variants():
    urls = [
        "https://music.163.com/playlist?id=3778678",
        "https://music.163.com/#/playlist?id=3778678",
        "https://y.music.163.com/m/playlist?id=3778678",
    ]
    for url in urls:
        assert is_netease_playlist(url)
        assert _extract_playlist_id(url) == "3778678"


def test_netease_short_share_link_is_recognized():
    assert is_netease_playlist("分享歌单 https://163cn.tv/abc123")


def test_track_display_marks_vip():
    track = TrackInfo(
        id="1", name="Song", artist="Artist", source="tencent",
        duration=61, requires_vip=True,
    )
    assert track.display() == "Song - Artist (1:01) [VIP]"
