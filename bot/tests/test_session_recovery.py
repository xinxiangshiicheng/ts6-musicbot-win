from unittest.mock import AsyncMock, patch
import asyncio

import pytest

from audio.session_recovery import reopen_audio_client, watch_audio_session


@pytest.mark.asyncio
async def test_missing_client_never_terminates_processes():
    client = AsyncMock()
    client.get_clients.return_value = {"body": []}
    with patch("audio.session_recovery.subprocess.run") as run:
        with pytest.raises(RuntimeError, match="不在线"):
            await reopen_audio_client(client)
        run.assert_not_called()


@pytest.mark.asyncio
async def test_remote_client_is_never_terminated():
    client = AsyncMock()
    client.get_clients.return_value = {"body": [{"client_nickname": "MusicBotAudio", "clid": 1}]}
    client.get.return_value = {"body": [{"connection_client_ip": "192.0.2.1"}]}
    with patch("audio.session_recovery.subprocess.run") as run:
        with pytest.raises(RuntimeError, match="不在本机"):
            await reopen_audio_client(client)
        run.assert_not_called()


@pytest.mark.asyncio
async def test_reopen_preserves_channel_and_waits_for_old_identity():
    client = AsyncMock()
    client.get_clients.return_value = {"body": [{"client_nickname": "MusicBotAudio", "clid": 1, "cid": 7}]}
    client.get.return_value = {"body": [{"connection_client_ip": "127.0.0.1"}]}
    client.post.return_value = {"status": {"code": 0}}
    client.find_client_id_by_nickname.side_effect = [1, None, 2]
    with patch("audio.session_recovery.Path.is_file", return_value=True), \
         patch("audio.session_recovery.process_session_id", return_value=2), \
         patch("audio.session_recovery.subprocess.run") as run, \
         patch("audio.session_recovery.subprocess.Popen") as start, \
         patch("audio.session_recovery.asyncio.sleep", new_callable=AsyncMock):
        await reopen_audio_client(client)
    assert "SessionId -eq 2" in run.call_args.args[0][-1]
    assert "cid=7" in start.call_args.args[0][1]
    client.move_client.assert_awaited_once_with(2, 7)


@pytest.mark.asyncio
async def test_session_watch_recovers_once_per_stable_transition():
    with patch("audio.session_recovery.os.name", "nt"), \
         patch("audio.session_recovery.console_session_id", side_effect=[1, 2, 2, 2]), \
         patch("audio.session_recovery.time.monotonic", side_effect=[0, 1, 1, 7, 8]), \
         patch("audio.session_recovery.asyncio.sleep", new_callable=AsyncMock,
               side_effect=[None, None, None, asyncio.CancelledError()]), \
         patch("audio.session_recovery.reopen_audio_client", new_callable=AsyncMock) as reopen:
        with pytest.raises(asyncio.CancelledError):
            await watch_audio_session(AsyncMock())
        reopen.assert_awaited_once()
