import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from audio.player import AudioPlayer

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
