"""Reopen the local TS capture path after a stable console/RDP transition.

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
    """Restart only the local music desktop client, retaining its channel."""
    nickname = os.getenv("TS_AUDIO_CLIENT_NICKNAME", "MusicBotAudio")
    clients = (await client.get_clients()).get("body", [])
    matches = [c for c in clients if c.get("client_nickname") == nickname]
    if len(matches) != 1:
        raise RuntimeError("音乐客户端不在线或名称不唯一，未执行自动重连")
    current = matches[0]
    detail = (await client.get("clientinfo", {"clid": current["clid"]}))["body"][0]
    if detail.get("connection_client_ip") not in ("127.0.0.1", "::1"):
        raise RuntimeError("音乐客户端不在本机，拒绝重启")
    exe = Path(os.environ["LOCALAPPDATA"]) / "Programs/TeamSpeak/TeamSpeak.exe"
    if not exe.is_file():
        raise RuntimeError("未找到现有 TeamSpeak 客户端")
    sid = process_session_id()
    # Restrict termination to this executable and this interactive session.
    escaped_exe = str(exe).replace("'", "''")
    script = (
        "$ErrorActionPreference='Stop'; "
        "Get-Process -Name TeamSpeak -ErrorAction SilentlyContinue | "
        f"Where-Object {{ $_.SessionId -eq {sid} -and $_.Path -eq '{escaped_exe}' }} | "
        "Stop-Process -Force"
    )
    log.warning("Reopening local TS audio client after session transition (cid=%s)", current["cid"])
    # Disconnect only our verified loopback audio client first. This removes
    # the old UDP identity immediately, instead of waiting for its timeout.
    response = await client.post("clientkick", {
        "clid": current["clid"], "reasonid": 5,
        "reasonmsg": "MusicBot audio session recovery",
    })
    if int(response.get("status", {}).get("code", -1)) != 0:
        raise RuntimeError("无法断开旧音乐连接，未重启客户端")
    await asyncio.to_thread(
        subprocess.run,
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        check=True, timeout=15, capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    # A killed UDP client can remain visible briefly; do not immediately create
    # a duplicate identity and run into the server's clone limit.
    for _ in range(45):
        if await client.find_client_id_by_nickname(nickname) is None:
            break
        await asyncio.sleep(1)
    else:
        raise RuntimeError("旧音乐连接未退出，未创建重复身份连接")
    await asyncio.sleep(3)
    uri = "ts3server://127.0.0.1?" + urlencode({
        "port": "9987", "nickname": nickname, "cid": current["cid"],
    })
    subprocess.Popen([str(exe), uri], creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(45):
        await asyncio.sleep(1)
        clid = await client.find_client_id_by_nickname(nickname)
        if clid is not None:
            await client.move_client(clid, current["cid"])
            log.info("Local TS audio client reconnected successfully (clid=%s, cid=%s)", clid, current["cid"])
            return
    raise RuntimeError("TS 客户端已启动，但未在 45 秒内重新加入服务器")


async def watch_audio_session(client):
    if os.name != "nt":
        return
    previous = console_session_id()
    handled = previous
    changed_at = time.monotonic()
    while True:
        await asyncio.sleep(1)
        state = console_session_id()
        if state != previous:
            previous, changed_at = state, time.monotonic()
        if state == handled or time.monotonic() - changed_at < 5:
            continue
        # Mark before recovery: one attempt per settled transition, never a
        # restart loop, and never a tscon call capable of stealing an RDP login.
        handled = state
        try:
            await reopen_audio_client(client)
        except Exception:
            log.exception("Audio session recovery failed")
