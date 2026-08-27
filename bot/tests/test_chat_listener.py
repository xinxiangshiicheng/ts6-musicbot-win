import asyncio
import unittest.mock
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ts6.chat_listener import ChatListener, _TSQuerySession, _parse_notify


def test_parse_notify_decodes_teamspeak_escapes():
    line = (
        r"notifytextmessage targetmode=2 msg=!play\shello\sworld "
        r"invokerid=3 invokername=Alice\sMusic invokeruid=xxx"
    )
    assert _parse_notify(line) == ("Alice Music", "!play hello world")


def test_parse_notify_non_message_returns_none():
    assert _parse_notify("error id=0 msg=ok") is None
    assert _parse_notify("") is None


@pytest.mark.asyncio
async def test_query_session_reads_buffered_notification():
    session = _TSQuerySession()
    session.data_received(
        r"notifytextmessage targetmode=2 msg=!skip invokername=TestUser" + "\n",
        None,
    )
    notify = await session.wait_for_notify(timeout=0.1)
    assert notify is not None
    assert _parse_notify(notify) == ("TestUser", "!skip")


@pytest.mark.asyncio
async def test_query_command_does_not_consume_interleaved_chat_notification():
    session = _TSQuerySession()
    session.data_received(
        r"notifytextmessage targetmode=2 msg=!status invokername=Alice" + "\n"
        + "version=6.0\nerror id=0 msg=ok\n",
        None,
    )
    channel = MagicMock()

    response = await session.cmd(channel, "version", timeout=0.1)
    notify = await session.wait_for_notify(timeout=0.1)

    assert "version=6.0" in response
    assert response.endswith("error id=0 msg=ok")
    assert _parse_notify(notify) == ("Alice", "!status")


@pytest.mark.asyncio
async def test_listener_stop_terminates_loop():
    listener = ChatListener(MagicMock(), AsyncMock())

    async def fake_connect_and_listen():
        while listener._running:
            await asyncio.sleep(0)

    with patch.object(listener, "_connect_and_listen", side_effect=fake_connect_and_listen):
        task = asyncio.create_task(listener.start())
        await asyncio.sleep(0.01)
        await listener.stop()
        await asyncio.wait_for(task, timeout=1)


@pytest.mark.asyncio
async def test_move_to_channel_updates_both_clients():
    client = MagicMock()
    client.find_channel_id = AsyncMock(return_value="7")
    client.find_client_id_by_nickname = AsyncMock(return_value="6")
    client.get_own_client_id = AsyncMock(return_value="2")
    client.move_client = AsyncMock()
    client._channel_id = "1"
    session = MagicMock()
    session.cmd = AsyncMock(return_value="error id=0 msg=ok")
    listener = ChatListener(client, AsyncMock())
    listener._chan = MagicMock()
    listener._conn = MagicMock()
    listener._session = session
    listener._clid = "9"

    assert await listener.move_to_channel("Music") is True
    assert client.move_client.await_args_list[:2] == [
        unittest.mock.call("6", "7"),
        unittest.mock.call("2", "7"),
    ]
    assert session.cmd.await_count == 0
    assert client.move_client.await_args_list[:3] == [
        unittest.mock.call("6", "7"),
        unittest.mock.call("2", "7"),
        unittest.mock.call("9", "7"),
    ]
    listener._conn.abort.assert_called_once()
    assert client._channel_id == "7"


@pytest.mark.asyncio
async def test_channel_watchdog_repairs_silent_query_drift():
    client = MagicMock()
    client._channel_id = "4"
    client.get = AsyncMock(return_value={"body": [{"cid": "1"}]})
    session = MagicMock()
    listener = ChatListener(client, AsyncMock())
    listener._chan = MagicMock()
    listener._conn = MagicMock()
    listener._session = session
    listener._clid = "9"

    await listener._ensure_listener_channel()

    client.get.assert_awaited_once_with("clientinfo", {"clid": "9"})
    listener._conn.abort.assert_called_once()


@pytest.mark.asyncio
async def test_move_refuses_to_split_clients_when_audio_client_is_offline():
    client = MagicMock()
    client.find_channel_id = AsyncMock(return_value="7")
    client.find_client_id_by_nickname = AsyncMock(return_value=None)
    client.move_client = AsyncMock()
    listener = ChatListener(client, AsyncMock())

    assert await listener.move_to_channel("Music") is False
    client.move_client.assert_not_awaited()
