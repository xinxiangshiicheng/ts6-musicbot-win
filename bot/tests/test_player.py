import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from audio.player import AudioDeviceUnavailable, AudioPlayer, MediaPlaybackError

TRACK = {"title": "Test Track", "url": "https://example.com/stream.m4a", "duration": 60}


@pytest.fixture
def player():
    return AudioPlayer()


@pytest.mark.asyncio
async def test_enqueue_returns_position(player):
    with patch.object(player, "_play_loop", new_callable=AsyncMock):
        pos = await player.enqueue(TRACK)
    assert pos == 1


@pytest.mark.asyncio
async def test_enqueue_multiple_tracks(player):
    with patch.object(player, "_play_loop", new_callable=AsyncMock):
        p1 = await player.enqueue(TRACK)
        p2 = await player.enqueue({**TRACK, "title": "Track 2"})
    assert p1 == 1
    assert p2 == 2


@pytest.mark.asyncio
async def test_shuffle_queue_only_reorders_pending_tracks(player):
    player._current_track = {**TRACK, "title": "Now Playing"}
    player.queue = [
        {**TRACK, "title": "Track 1"},
        {**TRACK, "title": "Track 2"},
        {**TRACK, "title": "Track 3"},
    ]
    with patch("audio.player.random.shuffle", side_effect=lambda items: items.reverse()):
        count = await player.shuffle_queue()

    assert count == 3
    assert [track["title"] for track in player.queue] == ["Track 3", "Track 2", "Track 1"]
    assert player.current_track()["title"] == "Now Playing"


@pytest.mark.asyncio
async def test_shuffle_mode_randomly_inserts_new_track(player):
    player.shuffle_enabled = True
    player.queue = [{**TRACK, "title": "Track 1"}]
    with patch("audio.player.random.randrange", return_value=0), \
         patch.object(player, "_play_loop", new_callable=AsyncMock):
        position = await player.enqueue({**TRACK, "title": "New Track"})

    assert position == 1
    assert [track["title"] for track in player.queue] == ["New Track", "Track 1"]


@pytest.mark.asyncio
async def test_stop_clears_queue(player):
    with patch.object(player, "_play_loop", new_callable=AsyncMock):
        await player.enqueue(TRACK)
        await player.enqueue(TRACK)
    mock_proc = MagicMock()
    mock_proc.poll.return_value = None
    player._current_process = mock_proc
    await player.stop()
    assert player.queue == []
    mock_proc.terminate.assert_called_once()


@pytest.mark.asyncio
async def test_skip_terminates_current(player):
    mock_proc = MagicMock()
    mock_proc.poll.return_value = None
    player._current_track = TRACK
    player._current_process = mock_proc
    await player.skip()
    mock_proc.terminate.assert_called_once()


@pytest.mark.asyncio
async def test_set_volume_clamps(player):
    with patch("audio.player.os") as mock_os:
        await player.set_volume(150)
        assert player.volume == 100
        await player.set_volume(-10)
        assert player.volume == 0


@pytest.mark.asyncio
async def test_play_loop_consumes_queue(player):
    async def fake_play_track(track, start_at=0):
        pass

    player.queue = [TRACK, {**TRACK, "title": "Track 2"}]
    with patch.object(player, "_play_track", side_effect=fake_play_track):
        await player._play_loop()

    assert player.queue == []
    assert player._playing is False


@pytest.mark.asyncio
async def test_play_loop_refills_queue_without_starting_second_worker(player):
    played = []

    async def fake_play_track(track, start_at=0):
        played.append(track["title"])

    player.queue = [{**TRACK, "title": "First cycle"}]
    player.queue_refill_callback = AsyncMock(side_effect=[
        [{**TRACK, "title": "Refilled cycle"}],
        [],
    ])
    with patch.object(player, "_play_track", side_effect=fake_play_track):
        await player._play_loop()

    assert played == ["First cycle", "Refilled cycle"]
    assert player.queue_refill_callback.await_count == 2
    assert player._loop_task is None


@pytest.mark.asyncio
async def test_concurrent_enqueue_uses_exactly_one_worker(player):
    active = 0
    max_active = 0
    played = []

    async def fake_play_track(track, start_at=0):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        played.append(track["title"])
        await asyncio.sleep(0.01)
        active -= 1

    with patch.object(player, "_play_track", side_effect=fake_play_track):
        await asyncio.gather(*(
            player.enqueue({**TRACK, "title": f"Track {i}"}) for i in range(8)
        ))
        await player._loop_task

    assert played == [f"Track {i}" for i in range(8)]
    assert max_active == 1


@pytest.mark.asyncio
async def test_skip_continues_with_next_track(player):
    first_started = asyncio.Event()
    second_started = asyncio.Event()
    release_second = asyncio.Event()
    played = []

    async def fake_play_track(track, start_at=0):
        played.append(track["title"])
        if track["title"] == "Track 1":
            first_started.set()
            while not player._track_abort.is_set():
                await asyncio.sleep(0)
        else:
            second_started.set()
            await release_second.wait()

    with patch.object(player, "_play_track", side_effect=fake_play_track):
        await player.enqueue({**TRACK, "title": "Track 1"})
        await player.enqueue({**TRACK, "title": "Track 2"})
        await first_started.wait()
        assert await player.skip() is True
        await asyncio.wait_for(second_started.wait(), timeout=1)
        release_second.set()
        await player._loop_task

    assert played == ["Track 1", "Track 2"]


@pytest.mark.asyncio
async def test_seek_restarts_current_track_without_consuming_queue(player):
    first_started = asyncio.Event()
    restarted = asyncio.Event()
    release = asyncio.Event()
    starts = []

    async def fake_play_track(track, start_at=0):
        starts.append(start_at)
        if len(starts) == 1:
            first_started.set()
            while not player._track_abort.is_set():
                await asyncio.sleep(0)
        else:
            restarted.set()
            await release.wait()

    with patch.object(player, "_play_track", side_effect=fake_play_track):
        await player.enqueue(TRACK)
        await first_started.wait()
        target = await player.seek(30)
        await asyncio.wait_for(restarted.wait(), timeout=1)
        release.set()
        await player._loop_task

    assert target == 30
    assert starts == [0.0, 30]


@pytest.mark.asyncio
async def test_pause_waits_and_resume_restarts_at_saved_position(player):
    first_started = asyncio.Event()
    resumed = asyncio.Event()
    release = asyncio.Event()
    starts = []

    async def fake_play_track(track, start_at=0):
        starts.append(start_at)
        if len(starts) == 1:
            first_started.set()
            while not player._track_abort.is_set():
                await asyncio.sleep(0)
        else:
            resumed.set()
            await release.wait()

    with patch.object(player, "_play_track", side_effect=fake_play_track):
        await player.enqueue(TRACK)
        await first_started.wait()
        player._position_base = 12
        assert await player.pause() is True
        await asyncio.sleep(0.02)
        assert player.playback_state() == "paused"
        assert starts == [0.0]
        assert await player.resume() is True
        await asyncio.wait_for(resumed.wait(), timeout=1)
        release.set()
        await player._loop_task

    assert starts == [0.0, 12]
    assert player.playback_state() == "stopped"


@pytest.mark.asyncio
async def test_seek_while_paused_changes_resume_position(player):
    first_started = asyncio.Event()
    resumed = asyncio.Event()
    release = asyncio.Event()
    starts = []

    async def fake_play_track(track, start_at=0):
        starts.append(start_at)
        if len(starts) == 1:
            first_started.set()
            while not player._track_abort.is_set():
                await asyncio.sleep(0)
        else:
            resumed.set()
            await release.wait()

    with patch.object(player, "_play_track", side_effect=fake_play_track):
        await player.enqueue(TRACK)
        await first_started.wait()
        await player.pause()
        assert await player.seek(40) == 40
        await player.resume()
        await asyncio.wait_for(resumed.wait(), timeout=1)
        release.set()
        await player._loop_task

    assert starts == [0.0, 40]


def test_persistent_download_is_not_deleted(player, tmp_path):
    cached = tmp_path / "cached.mp3"
    cached.write_bytes(b"audio")
    player._delete_download({"local_path": str(cached)})
    assert cached.exists()
    player._delete_download({"local_path": str(cached), "_delete_after_play": True})
    assert not cached.exists()


@pytest.mark.asyncio
async def test_stop_while_paused_unblocks_worker(player):
    started = asyncio.Event()

    async def fake_play_track(track, start_at=0):
        started.set()
        while not player._track_abort.is_set():
            await asyncio.sleep(0)

    with patch.object(player, "_play_track", side_effect=fake_play_track):
        await player.enqueue(TRACK)
        await started.wait()
        await player.pause()
        await asyncio.sleep(0.01)
        await asyncio.wait_for(player.stop(), timeout=1)

    assert player.playback_state() == "stopped"
    assert player.queue == []


@pytest.mark.asyncio
async def test_music_source_uses_persistent_cache_before_platform_lookup(player, tmp_path):
    cached = tmp_path / "song.mp3"
    cached.write_bytes(b"audio" * 300)
    track = {
        "title": "Cached Song",
        "source": "netease",
        "source_id": "123",
        "webpage_url": "https://music.163.com/#/song?id=123",
        "duration": 60,
    }

    with patch("audio.resolver.find_cached_track", return_value=str(cached)), \
         patch("sources.netease.get_url_by_source", AsyncMock()) as lookup:
        source = await player._resolve_source(track)

    assert source == str(cached)
    assert track["local_path"] == str(cached)
    lookup.assert_not_awaited()


@pytest.mark.asyncio
async def test_windows_device_invalidation_retries_from_saved_position(player):
    starts = []

    async def fake_once(source, track, start_at=0):
        starts.append(start_at)
        if len(starts) == 1:
            player._position_base = 17
            player._position_started_at = None
            raise AudioDeviceUnavailable("device invalidated")

    player._current_track = TRACK
    with patch.object(player, "_play_windows_once", side_effect=fake_once), \
         patch("audio.player._find_output_device", return_value=1), \
         patch("audio.player._reset_output_backend") as reset, \
         patch("audio.player.AUDIO_DEVICE_RETRY_DELAY", 0.001):
        await player._play_windows(TRACK["url"], TRACK)

    assert starts == [0.0, 17]
    reset.assert_called_once_with()


@pytest.mark.asyncio
async def test_remote_media_failure_refreshes_signed_url_before_retry(player):
    track = {
        **TRACK,
        "source": "netease",
        "source_id": "123",
        "url": "https://old.example/audio.mp3",
        "_url_resolved_at": 1,
    }
    sources = [
        "https://old.example/audio.mp3",
        "https://fresh.example/audio.mp3",
    ]
    play = AsyncMock(side_effect=[MediaPlaybackError("dns failed"), None])
    with patch.object(player, "_resolve_source", AsyncMock(side_effect=sources)) as resolve, \
         patch("audio.player.IS_WINDOWS", True), \
         patch.object(player, "_play_windows", play), \
         patch("audio.player.PLAYBACK_RETRY_DELAY", 0.001):
        await player._play_track(track)

    assert resolve.await_count == 2
    assert play.await_count == 2
    assert "url" not in track
    assert "_url_resolved_at" not in track


@pytest.mark.asyncio
async def test_history_report_includes_cached_track_metadata(player):
    track = {
        "title": "Cached NetEase Song",
        "uploader": "Artist",
        "source": "netease",
        "track_id": "123",
        "album_id": "456",
        "duration": 200,
        "local_path": "cache/song.mp3",
    }
    with patch("history_store.record_play", return_value=9) as record, \
         patch("history_store.finish_report") as finish, \
         patch("sources.netease.report_netease_play", AsyncMock(return_value=True)) as report:
        await player._report_history(track, 75)

    record.assert_called_once_with(track, 75)
    report.assert_awaited_once_with(
        "123", 75, "456", title="Cached NetEase Song", artist="Artist", duration=200
    )
    finish.assert_called_once_with(9, reported=True, verified=True)
