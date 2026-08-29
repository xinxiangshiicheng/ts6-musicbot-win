import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from commands.parser import CommandParser
import commands.parser as parser_module

TRACK = {"title": "Never Gonna Give You Up", "url": "x", "duration": 213, "uploader": "Rick Astley", "webpage_url": "x"}


@pytest.fixture
def setup():
    parser_module.BOT_NICKNAME = "testbot"
    parser_module._search_results.clear()
    parser_module._local_search_results.clear()
    parser_module._playlist_cache.clear()
    parser_module._selection_context.clear()
    parser_module._search_sessions.clear()
    parser_module._last_search_session = None
    player = MagicMock()
    player.enqueue = AsyncMock(return_value=1)
    player.skip = AsyncMock()
    player.pause = AsyncMock(return_value=True)
    player.resume = AsyncMock(return_value=True)
    player.stop = AsyncMock()
    player.set_volume = AsyncMock()
    player.seek = AsyncMock(return_value=30)
    player.current_position = MagicMock(return_value=0)
    player.playback_state = MagicMock(return_value="stopped")
    player.remove_queued = AsyncMock()
    player.clear_queue = AsyncMock(return_value=0)
    player.move_queued = AsyncMock()
    player.enqueue_many = AsyncMock(return_value=1)
    player.shuffle_queue = AsyncMock(return_value=3)
    player.set_shuffle = AsyncMock(return_value=3)
    player.shuffle_enabled = False
    player.volume = 85
    player.output_underflows = 0
    player.queue = []
    player.current_track = MagicMock(return_value=None)
    ts = MagicMock()
    ts.send_channel_message = AsyncMock()
    ts.get = AsyncMock()
    ts.find_channel_id = AsyncMock(return_value="1")
    ts._channel_id = "1"
    return CommandParser(player, ts), player, ts


@pytest.mark.asyncio
async def test_non_command_ignored(setup):
    parser, player, ts = setup
    await parser.handle("alice", "hello world")
    ts.send_channel_message.assert_not_called()


@pytest.mark.asyncio
async def test_bot_message_ignored(setup):
    parser, player, ts = setup
    await parser.handle("testbot", "!play something")
    player.enqueue.assert_not_called()


@pytest.mark.asyncio
async def test_play_resolves_and_enqueues(setup):
    parser, player, ts = setup
    with patch("commands.parser.resolve", AsyncMock(return_value=TRACK)), \
         patch("commands.parser.download_track", AsyncMock(return_value="cache/test.mp3")):
        await parser.handle("alice", "!play rick astley")
    player.enqueue.assert_awaited_once()
    assert ts.send_channel_message.call_count >= 1


@pytest.mark.asyncio
async def test_play_without_args_sends_error(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!play")
    ts.send_channel_message.assert_awaited_once()
    assert "用法" in ts.send_channel_message.call_args[0][0]


@pytest.mark.asyncio
async def test_play_netease_song_url_uses_direct_track_route(setup):
    from sources.netease import TrackInfo

    parser, player, ts = setup
    track = TrackInfo(
        id="1824454151", name="吉祥话", artist="Hanser", source="netease",
        url_id="1824454151", duration=268, requires_vip=True,
    )
    song_url = (
        "https://music.163.com/song?id=1824454151&"
        "uct2=example/abc="
    )
    with patch("sources.netease.get_netease_track", AsyncMock(return_value=track)), \
         patch.object(parser, "_enqueue_music_track", AsyncMock()) as enqueue, \
         patch.object(parser, "_handle_netease_playlist", AsyncMock()) as playlist, \
         patch("commands.parser.resolve", AsyncMock()) as generic_resolve:
        await parser.handle("alice", f"!play {song_url}")

    enqueue.assert_awaited_once_with(track, "alice")
    playlist.assert_not_awaited()
    generic_resolve.assert_not_awaited()


@pytest.mark.asyncio
async def test_play_netease_playlist_url_uses_playlist_route(setup):
    parser, player, ts = setup
    playlist_url = (
        "https://music.163.com/playlist?id=3778678&"
        "uct2=example/abc="
    )
    with patch.object(parser, "_handle_netease_playlist", AsyncMock()) as handler, \
         patch("commands.parser.resolve", AsyncMock()) as generic_resolve:
        await parser.handle("alice", f"!play {playlist_url}")

    handler.assert_awaited_once_with("alice", "3778678")
    generic_resolve.assert_not_awaited()


@pytest.mark.asyncio
async def test_play_qq_song_url_uses_direct_track_route(setup):
    from sources.netease import TrackInfo

    parser, player, ts = setup
    track = TrackInfo(
        id="300569115", name="吉祥话", artist="hanser", source="tencent",
        url_id="000PkQHA3lkTlH", duration=268,
    )
    url = "https://y.qq.com/n/ryqq/songDetail/000PkQHA3lkTlH"
    with patch("sources.netease.get_tencent_track", AsyncMock(return_value=track)), \
         patch.object(parser, "_enqueue_music_track", AsyncMock()) as enqueue, \
         patch("commands.parser.resolve", AsyncMock()) as generic_resolve:
        await parser.handle("alice", f"!play {url}")

    enqueue.assert_awaited_once_with(track, "alice")
    generic_resolve.assert_not_awaited()


@pytest.mark.asyncio
async def test_play_unsupported_netease_url_reports_type(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!play https://music.163.com/album?id=123")
    assert "暂不支持网易云 album" in ts.send_channel_message.await_args.args[0]


@pytest.mark.asyncio
async def test_playlist_command_rejects_song_url_without_network_call(setup):
    parser, player, ts = setup
    with patch("sources.netease.get_playlist_tracks", AsyncMock()) as get_playlist:
        await parser.handle(
            "alice", "!playlist https://music.163.com/song?id=1824454151"
        )
    get_playlist.assert_not_awaited()
    assert "无法解析歌单ID" in ts.send_channel_message.await_args.args[0]


@pytest.mark.asyncio
async def test_daily_recommendations_support_selection_and_all(setup):
    from sources.netease import TrackInfo

    parser, player, ts = setup
    tracks = [
        TrackInfo(id="1", name="Daily One", artist="Artist", source="netease", duration=60),
        TrackInfo(id="2", name="Daily Two", artist="Artist", source="netease", duration=90),
    ]
    with patch(
        "sources.netease.get_daily_recommendations",
        AsyncMock(return_value=("每日推荐", tracks)),
    ):
        await parser.handle("alice", "!日推")
        assert parser_module._selection_context["alice"] == ('playlist', tracks)
        assert "Daily One" in ts.send_channel_message.await_args.args[0]

        await parser.handle("alice", "!daily all")
    player.enqueue_many.assert_awaited_once()


@pytest.mark.asyncio
async def test_daily_loop_enables_persistent_refill_mode(setup):
    from sources.netease import TrackInfo

    parser, player, ts = setup
    tracks = [
        TrackInfo(id="1", name="Daily One", artist="Artist", source="netease", duration=60),
        TrackInfo(id="2", name="Daily Two", artist="Artist", source="netease", duration=90),
    ]
    with patch.object(parser, "_save_settings"), patch(
        "sources.netease.get_daily_recommendations",
        AsyncMock(return_value=("每日推荐", tracks)),
    ):
        await parser.handle("alice", "!daily loop")

    assert parser.infinite_daily_enabled is True
    assert parser._daily_tracks == tracks
    player.enqueue_many.assert_awaited_once()
    assert "无限日推已开启" in ts.send_channel_message.await_args.args[0]


@pytest.mark.asyncio
async def test_daily_refill_uses_cached_cycle_when_refresh_fails(setup):
    from sources.netease import TrackInfo

    parser, player, ts = setup
    track = TrackInfo(
        id="1", name="Cached Daily", artist="Artist", source="netease", duration=60
    )
    parser.infinite_daily_enabled = True
    parser._daily_tracks = [track]
    with patch(
        "sources.netease.get_daily_recommendations",
        AsyncMock(side_effect=RuntimeError("temporary network error")),
    ):
        result = await parser._refill_daily_queue()

    assert [item["title"] for item in result] == ["Cached Daily"]
    assert "日推续杯" in ts.send_channel_message.await_args.args[0]


@pytest.mark.asyncio
async def test_skip_delegates(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!skip")
    player.skip.assert_awaited_once()


@pytest.mark.asyncio
async def test_stop_delegates(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!stop")
    player.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_pause_and_resume_delegate(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!pause")
    player.pause.assert_awaited_once()
    await parser.handle("alice", "!resume")
    player.resume.assert_awaited_once()


@pytest.mark.asyncio
async def test_status_reports_stopped_and_empty(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!status")
    assert "已停止" in ts.send_channel_message.await_args.args[0]
    assert "队列为空" in ts.send_channel_message.await_args.args[0]


@pytest.mark.asyncio
async def test_vol_valid(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!vol 70")
    player.set_volume.assert_awaited_once_with(70)


@pytest.mark.asyncio
async def test_vol_invalid(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!vol abc")
    ts.send_channel_message.assert_awaited_once()
    assert "用法" in ts.send_channel_message.call_args[0][0]


@pytest.mark.asyncio
async def test_help_sends_message(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!help")
    ts.send_channel_message.assert_awaited_once()
    message = ts.send_channel_message.await_args.args[0]
    assert message.startswith("> ### :information_source: MusicBot 帮助")
    assert "| 分类 | 常用指令 |" in message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("category", "heading"),
    [
        ("播放", ":headphones: 播放与搜索"),
        ("控制", ":arrow_forward: 播放控制"),
        ("队列", ":repeat: 队列管理"),
        ("工具", ":wrench: 状态与工具"),
    ],
)
async def test_help_category_sends_compact_table(setup, category, heading):
    parser, player, ts = setup
    await parser.handle("alice", f"!help {category}")
    ts.send_channel_message.assert_awaited_once()
    message = ts.send_channel_message.await_args.args[0]
    assert message.startswith(f"> ### {heading}")
    assert "| 指令 | 功能 |" in message


@pytest.mark.asyncio
async def test_queue_empty(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!queue")
    msg = ts.send_channel_message.call_args[0][0]
    assert "空" in msg


@pytest.mark.asyncio
async def test_shuffle_enables_and_randomizes_pending_queue(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!shuffle")
    player.set_shuffle.assert_awaited_once_with(True)
    assert "开启" in ts.send_channel_message.await_args.args[0]


@pytest.mark.asyncio
async def test_shuffle_once_does_not_toggle_mode(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!shuffle once")
    player.shuffle_queue.assert_awaited_once()
    player.set_shuffle.assert_not_awaited()


@pytest.mark.asyncio
async def test_queue_shuffle_alias(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!queue shuffle")
    player.shuffle_queue.assert_awaited_once()


@pytest.mark.asyncio
async def test_shuffle_off_disables_mode(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!shuffle off")
    player.set_shuffle.assert_awaited_once_with(False)


@pytest.mark.asyncio
async def test_forward_defaults_to_30_seconds(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!forward")
    player.seek.assert_awaited_once_with(30.0, relative=True)


@pytest.mark.asyncio
async def test_seek_parses_minutes_and_seconds(setup):
    parser, player, ts = setup
    await parser.handle("alice", "!seek 1:30")
    player.seek.assert_awaited_once_with(90.0, relative=False)


@pytest.mark.asyncio
async def test_netstats_reports_server_loss_and_music_codec(setup):
    parser, player, ts = setup
    ts.get.side_effect = [
        {
            "body": [{
                "virtualserver_total_ping": "88.5",
                "virtualserver_total_packetloss_total": "1.25",
                "virtualserver_total_packetloss_speech": "2.5",
                "connection_bandwidth_sent_last_second_total": "12154",
            }]
        },
        {"body": [{"channel_codec": "5", "channel_codec_quality": "10"}]},
    ]

    await parser.handle("alice", "!netstats")

    message = ts.send_channel_message.await_args.args[0]
    assert "88.5ms" in message
    assert "语音丢包 2.500%" in message
    assert "Opus Music q10" in message


@pytest.mark.asyncio
async def test_pick_uses_latest_selection_instead_of_stale_local_cache(setup):
    from sources.netease import TrackInfo

    parser, player, ts = setup
    parser_module._local_search_results["alice"] = [MagicMock(title="stale local")]
    selected = TrackInfo(
        id="123", name="Fresh Result", artist="Artist", source="netease",
        url_id="123", duration=180,
    )
    parser_module._selection_context["alice"] = ("search", [selected])

    with patch("sources.netease.get_url", AsyncMock(return_value="https://example/audio.mp3")):
        await parser.handle("alice", "!pick 1")

    queued = player.enqueue.await_args.args[0]
    assert queued["title"] == "Fresh Result"
    assert queued["source_id"] == "123"


@pytest.mark.asyncio
async def test_search_pagination_keeps_query_and_source(setup):
    from sources.netease import TrackInfo

    parser, player, ts = setup
    first = [TrackInfo(id="1", name="First", artist="A", source="netease")]
    second = [TrackInfo(id="2", name="Second", artist="B", source="netease")]
    search = AsyncMock(side_effect=[first, second])
    with patch("sources.netease.search_music", search):
        await parser.handle("alice", "!search 洛天依 netease")
        await parser.handle("alice", "!page next")

    assert search.await_args_list[0].kwargs == {"page": 1, "count": 10}
    assert search.await_args_list[1].kwargs == {"page": 2, "count": 10}
    assert parser_module._selection_context["alice"] == ("search", second)


@pytest.mark.asyncio
async def test_bilibili_search_result_can_be_picked(setup):
    from sources.bilibili import BilibiliSearchResult

    parser, player, ts = setup
    result = BilibiliSearchResult(
        bvid="BV1VJ8S6BEPn", aid=1, title="Bili Song", author="UP",
        duration=180, play=12345, pubdate=1,
    )
    downloaded = {
        "title": "Bili Song", "duration": 180, "source": "bilibili",
        "_bvid": result.bvid, "_aid": 1, "_cid": 2,
    }
    with patch("sources.bilibili.search_bilibili", AsyncMock(return_value=[result])), \
         patch(
             "sources.bilibili.download_bilibili",
             AsyncMock(return_value=(downloaded, "cache/bili.mp3")),
         ):
        await parser.handle("alice", "!search Bili Song bili")
        await parser.handle("alice", "!pick 1")

    queued = player.enqueue.await_args.args[0]
    assert queued["_bvid"] == "BV1VJ8S6BEPn"
    assert queued["local_path"] == "cache/bili.mp3"


@pytest.mark.asyncio
async def test_bilibili_search_can_page_and_survive_sender_spelling_change(setup):
    from sources.bilibili import BilibiliSearchResult

    parser, player, ts = setup
    first = [BilibiliSearchResult(
        bvid="BV1VJ8S6BEPn", aid=1, title="Page One", author="UP",
        duration=60, play=1, pubdate=1,
    )]
    second = [BilibiliSearchResult(
        bvid="BV1Q541167Qg", aid=2, title="Page Two", author="UP",
        duration=60, play=2, pubdate=2,
    )]
    search = AsyncMock(side_effect=[first, second])
    with patch("sources.bilibili.search_bilibili", search):
        await parser.handle("Alice", "!search test bili")
        await parser.handle("Alice-Renamed", "!page next")

    assert search.await_args_list[0].kwargs == {"page": 1, "count": 10}
    assert search.await_args_list[1].kwargs == {"page": 2, "count": 10}
    assert "Page Two" in ts.send_channel_message.await_args.args[0]


@pytest.mark.asyncio
async def test_like_current_netease_track(setup):
    parser, player, ts = setup
    player.current_track.return_value = {
        "source": "netease", "track_id": "123", "title": "Liked Song",
    }
    with patch("sources.netease.like_netease", AsyncMock(return_value=True)) as like:
        await parser.handle("alice", "!like")
    like.assert_awaited_once_with("123", like=True)
    assert "已收藏" in ts.send_channel_message.await_args.args[0]


@pytest.mark.asyncio
async def test_lyric_sends_every_line_in_utf8_safe_pages(setup):
    parser, player, ts = setup
    track = {
        "title": "Long Song",
        "source": "netease",
        "track_id": "123456",
    }
    player.current_track.return_value = track
    lyric = "\n".join(
        f"[{index // 60:02d}:{index % 60:02d}.00]第{index:02d}行歌词内容"
        for index in range(1, 81)
    )

    with patch(
        "sources.netease.get_lyric_netease_bundle",
        AsyncMock(return_value={"lrc": lyric, "romanization": ""}),
    ):
        await parser.handle("alice", "!lyric")

    messages = [call.args[0] for call in ts.send_channel_message.await_args_list]
    assert len(messages) > 1
    assert all(len(message.encode("utf-8")) <= 900 for message in messages)
    combined = "\n".join(messages)
    assert all(message.startswith("> ### :notes: 歌词") for message in messages)
    assert "**Long Song**" in combined
    assert "第01行歌词内容" in combined
    assert "第80行歌词内容" in combined
    assert "[00:01.00]" not in combined


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["bilibili", "local", "youtube", "tencent"])
async def test_lyric_rejects_non_netease_track_even_with_stale_track_id(setup, source):
    parser, player, ts = setup
    player.current_track.return_value = {
        "title": "No Lyrics",
        "source": source,
        "track_id": "stale-netsase-id",
    }

    with patch("sources.netease.get_lyric_netease_bundle", AsyncMock()) as get_lyric:
        await parser.handle("alice", "!lyric")

    get_lyric.assert_not_awaited()
    ts.send_channel_message.assert_awaited_once_with(
        "当前曲目没有可用的网易云歌词。"
    )


@pytest.mark.asyncio
async def test_lyric_discards_result_if_track_changes_during_fetch(setup):
    parser, player, ts = setup
    netease_track = {
        "title": "Old Song",
        "source": "netease",
        "track_id": "123456",
    }
    bilibili_track = {
        "title": "New Video",
        "source": "bilibili",
    }
    player.current_track.side_effect = [netease_track, bilibili_track]

    with patch(
        "sources.netease.get_lyric_netease_bundle",
        AsyncMock(return_value={
            "lrc": "[00:01.00]不应发送的旧歌词", "romanization": ""
        }),
    ):
        await parser.handle("alice", "!lyric")

    messages = [call.args[0] for call in ts.send_channel_message.await_args_list]
    assert messages == ["曲目已切换，已取消发送上一首歌词。"]
    assert all("不应发送的旧歌词" not in message for message in messages)


@pytest.mark.asyncio
async def test_auto_lyric_sends_first_page_then_destination_page(setup):
    parser, player, ts = setup
    track = {
        "title": "Timed Song",
        "uploader": "Singer",
        "source": "netease",
        "track_id": "123456",
    }
    lyric = "\n".join(
        f"[{index // 60:02d}:{index % 60:02d}.00]第{index:03d}行自动歌词内容"
        for index in range(1, 121)
    )
    parser.auto_lyric_enabled = True
    player.current_track.return_value = track
    player.current_position.side_effect = [0, 200]

    with patch(
        "sources.netease.get_lyric_netease_bundle",
        AsyncMock(return_value={"lrc": lyric, "romanization": ""}),
    ), patch("commands.parser.asyncio.sleep", AsyncMock()):
        await parser._run_auto_lyric(track)

    messages = [call.args[0] for call in ts.send_channel_message.await_args_list]
    assert len(messages) == 2
    assert all(message.startswith("> ### :musical_score: 自动歌词") for message in messages)
    assert "第001行自动歌词内容" in messages[0]
    assert "第120行自动歌词内容" in messages[-1]
    assert all(len(message.encode("utf-8")) <= 900 for message in messages)


@pytest.mark.asyncio
async def test_auto_lyric_toggle_is_persisted_and_starts_current_track(setup):
    parser, player, ts = setup
    track = {"source": "netease", "track_id": "1", "title": "Current"}
    player.current_track.return_value = track
    with patch.object(parser, "_save_settings") as save, patch.object(
        parser, "_on_track_start", AsyncMock()
    ) as start:
        await parser.handle("alice", "!lyric auto on")

    assert parser.auto_lyric_enabled is True
    save.assert_called_once()
    start.assert_awaited_once_with(track)
    assert "自动歌词已开启" in ts.send_channel_message.await_args.args[0]


@pytest.mark.asyncio
async def test_lyric_displays_timestamp_matched_romanization(setup):
    parser, player, ts = setup
    track = {
        "title": "Japanese Song", "uploader": "Singer",
        "source": "netease", "track_id": "789",
    }
    player.current_track.return_value = track
    bundle = {
        "lrc": "[00:01.00]君の声\n[00:05.00]夢を見た",
        "romanization": "[00:01.02]kimi no koe\n[00:05.01]yume wo mita",
    }
    with patch(
        "sources.netease.get_lyric_netease_bundle", AsyncMock(return_value=bundle)
    ):
        await parser.handle("alice", "!lyric")

    message = "\n".join(
        call.args[0] for call in ts.send_channel_message.await_args_list
    )
    assert "君の声\n> *kimi no koe*" in message
    assert "夢を見た\n> *yume wo mita*" in message


def test_auto_lyric_page_turn_precedes_next_page_first_line(setup, monkeypatch):
    parser, _, _ = setup
    monkeypatch.setenv("TS_LYRIC_MESSAGE_BYTES", "256")
    monkeypatch.setenv("AUTO_LYRIC_PAGE_LEAD_SECONDS", "1.5")
    monkeypatch.setenv("AUTO_LYRIC_LAST_LINE_SECONDS", "3.0")
    timed = [
        (float(index * 4), f"第{index:02d}句很长很长的自动歌词内容")
        for index in range(1, 30)
    ]
    pages = parser._timed_lyric_pages(
        {"title": "Paged", "uploader": "Singer"}, timed
    )

    assert len(pages) > 1
    second_display_at = pages[1][0]
    second_card = pages[1][1]
    second_first_index = next(
        index for index in range(1, 30) if f"第{index:02d}句" in second_card
    )
    second_first_timestamp = float(second_first_index * 4)
    assert second_display_at < second_first_timestamp
    assert second_first_timestamp - second_display_at >= 1.5

    labels = [
        message.split('`')[1]
        for _, message in pages
        if '`' in message.splitlines()[0]
    ]
    assert labels == [f"{index}/{len(pages)}" for index in range(1, len(pages) + 1)]
