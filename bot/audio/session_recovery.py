"""Reconnect the local TS audio client after a kick or RDP transition.

This deliberately never changes Windows sessions, drivers, or audio services.
WASAPI reports hardware present even when TS's old capture stream is dead.
"""
import asyncio
import ctypes
import logging
import os
from pathlib import Path
import subprocess
import time
from urllib.parse import urlencode

log = logging.getLogger(__name__)


def console_session_id():
    if os.name != "nt":
        return None
    fn = ctypes.windll.kernel32.WTSGetActiveConsoleSessionId
    fn.restype = ctypes.c_uint32
    return fn()


def process_session_id():
    result = ctypes.c_uint32()
    if not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(result)):
        raise ctypes.WinError()
    return result.value


async def reopen_audio_client(client):
    """Reconnect only when the local music client has actually been kicked."""
    nickname = os.getenv("TS_AUDIO_CLIENT_NICKNAME", "MusicBotAudio")
    clients = (await client.get_clients()).get("body", [])
    matches = [c for c in clients if c.get("client_nickname") == nickname]
    if len(matches) > 1:
        log.warning("Multiple %s clients online; refusing duplicate reconnect", nickname)
        return False
    if matches:
        return False
    channel_id = os.getenv("TS_CHANNEL_ID", "1").strip()
    if not channel_id.isdigit():
        channel_id = await client.find_channel_id(os.getenv("TS_CHANNEL", ""))
    if not channel_id:
        raise RuntimeError("无法确定音乐客户端应加入的频道")
    exe = Path(os.environ["LOCALAPPDATA"]) / "Programs/TeamSpeak/TeamSpeak.exe"
    if not exe.is_file():
        raise RuntimeError("未找到现有 TeamSpeak 客户端")
    uri = "ts3server://127.0.0.1?" + urlencode({
        "port": "9987", "nickname": nickname, "cid": str(channel_id),
    })
    log.warning("Music audio client was kicked; reconnecting to cid=%s", channel_id)
    subprocess.Popen([str(exe), uri], creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(45):
        await asyncio.sleep(1)
        clid = await client.find_client_id_by_nickname(nickname)
        if clid is not None:
            await client.move_client(clid, channel_id)
            log.info("Local TS audio client reconnected successfully (clid=%s, cid=%s)", clid, channel_id)
            return True
    raise RuntimeError("TS 客户端已启动，但未在 45 秒内重新加入服务器")


async def watch_audio_session(client):
    if os.name != "nt":
        return
    previous = console_session_id()
    handled = previous
    changed_at = time.monotonic()
    while True:
        await asyncio.sleep(5)
        state = console_session_id()
        if state != previous:
            previous, changed_at = state, time.monotonic()
        transition_ready = state != handled and time.monotonic() - changed_at >= 5
        if state != handled and not transition_ready:
            continue
        # RDP can kick the client without changing the console session ID.
        # Poll the TS client list as the source of truth; do not restart a
        # connected client or create a second identity.
        try:
            reconnected = await reopen_audio_client(client)
            if transition_ready:
                handled = state
            if reconnected:
                await asyncio.sleep(30)  # avoid retry storms if TS is unavailable
        except Exception:
            log.exception("Audio session recovery failed")
