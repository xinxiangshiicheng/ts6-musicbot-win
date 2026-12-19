from unittest.mock import AsyncMock, patch

import pytest

from audio.session_recovery import reopen_audio_client


@pytest.mark.asyncio
async def test_kicked_client_is_launched_back_into_configured_channel(monkeypatch):
    monkeypatch.setenv("TS_CHANNEL_ID", "7")
    monkeypatch.setenv("LOCALAPPDATA", "C:/Users/Test/AppData/Local")
    client = AsyncMock()
    client.get_clients.return_value = {"body": []}
    client.find_client_id_by_nickname.return_value = "22"
    with patch("audio.session_recovery.Path.is_file", return_value=True), \
         patch("audio.session_recovery.subprocess.Popen") as launch, \
         patch("audio.session_recovery.asyncio.sleep", new_callable=AsyncMock):
        result = await reopen_audio_client(client)
    assert result is True
    assert "cid=7" in launch.call_args.args[0][1]
    client.move_client.assert_awaited_once_with("22", "7")


@pytest.mark.asyncio
async def test_connected_client_is_left_alone():
    client = AsyncMock()
    client.get_clients.return_value = {
        "body": [{"client_nickname": "MusicBotAudio", "clid": "22"}]
    }
    with patch("audio.session_recovery.subprocess.Popen") as launch:
        result = await reopen_audio_client(client)
    assert result is False
    launch.assert_not_called()


@pytest.mark.asyncio
async def test_multiple_matching_clients_do_not_create_duplicate():
    client = AsyncMock()
    client.get_clients.return_value = {
        "body": [
            {"client_nickname": "MusicBotAudio", "clid": "22"},
            {"client_nickname": "MusicBotAudio", "clid": "23"},
        ]
    }
    with patch("audio.session_recovery.subprocess.Popen") as launch:
        result = await reopen_audio_client(client)
    assert result is False
    launch.assert_not_called()
