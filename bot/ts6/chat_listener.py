"""
Receives channel chat messages from TS6 via SSH ServerQuery (port 10012).

Connects with the dedicated query login (TS_QUERY_USERNAME / TS_QUERY_PASSWORD),
selects virtual server 1, moves into the target channel, and registers for
'textchannel' and 'textprivate' events.

TS6 event types for servernotifyregister:
  server | channel | textserver | textchannel | textprivate | bans

Notifications arrive as: notifytextmessage targetmode=2 msg=... invokername=...

Reconnects automatically on disconnect.
"""

import asyncio
import logging
import os
import re

import asyncssh

log = logging.getLogger(__name__)

_TS_UNESCAPE = {r'\s': ' ', r'\p': '|', r'\/': '/', r'\\': '\\'}


def _ts_decode(s: str) -> str:
    for k, v in _TS_UNESCAPE.items():
        s = s.replace(k, v)
    return s


_NOTIFY_RE = re.compile(
    r"notifytextmessage\b"
    r".*?\bmsg=(?P<msg>\S+)"
    r".*?\binvokername=(?P<sender>\S+)",
    re.IGNORECASE,
)


def _parse_notify(line: str) -> tuple[str, str] | None:
    """Parse a notifytextmessage line → (sender, message) or None."""
    m = _NOTIFY_RE.search(line)
    if not m:
        return None
    msg = _ts_decode(m.group("msg"))
    sender = _ts_decode(m.group("sender"))
    return (sender, msg) if sender and msg else None


class _TSQuerySession(asyncssh.SSHClientSession):
    """Event-based ServerQuery session — no Queue, avoids timeout accumulation."""

    def __init__(self):
        self._buf = ""
        self._ev = asyncio.Event()

    def data_received(self, data, datatype):
        self._buf += data
        self._ev.set()

    def connection_lost(self, exc):
        self._ev.set()

    async def cmd(self, chan, command: str, timeout: float = 5) -> str:
        """Send a command and return the full response (waits for 'msg=')."""
        self._ev.clear()
        chan.write(command + "\n")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            if "msg=" in self._buf:
                out = self._buf
                self._buf = ""
                return out.strip()
            remaining = max(0.05, deadline - loop.time())
            self._ev.clear()
            try:
                await asyncio.wait_for(self._ev.wait(), timeout=remaining)
            except asyncio.TimeoutError:
                break
        out = self._buf
        self._buf = ""
        return out.strip()

    async def wait_for_notify(self, timeout: float = 30) -> str | None:
        """Wait for a 'notify*' push event from the server."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            lines = self._buf.split("\n")
            for i, line in enumerate(lines):
                stripped = line.strip("\r ")
                if stripped.startswith("notify"):
                    self._buf = "\n".join(lines[i + 1 :])
                    return stripped
            remaining = max(0.05, deadline - loop.time())
            self._ev.clear()
            try:
                await asyncio.wait_for(self._ev.wait(), timeout=remaining)
            except asyncio.TimeoutError:
                return None


class ChatListener:
    def __init__(self, client, on_message_callback, poll_interval: float = 1.5):
        self.client = client  # WebQueryClient — used to look up channel ID
        self.on_message = on_message_callback
        self._running = False

        self._host = os.getenv("TS_SERVER_HOST", "localhost")
        self._port = int(os.getenv("TS_QUERY_PORT", "10012"))
        self._username = os.getenv("TS_QUERY_USERNAME", "musicbot")
        self._password = os.getenv("TS_QUERY_PASSWORD", "")
        self._channel = os.getenv("TS_CHANNEL", "")
        self._audio_nickname = os.getenv(
            "TS_AUDIO_CLIENT_NICKNAME", "MusicBotAudio"
        ).strip()

        # Exposed for live channel moves
        self._chan = None       # asyncssh channel
        self._session = None    # _TSQuerySession
        self._clid = None       # SSH query client ID

    async def start(self):
        self._running = True
        while self._running:
            try:
                await self._connect_and_listen()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("ServerQuery connection lost: %s — reconnecting in 5s", e)
                await asyncio.sleep(5)

    async def stop(self):
        self._running = False

    async def move_to_channel(self, channel_name: str) -> bool:
        """Move the SSH query session to a different channel at runtime.

        Also moves the TS6 desktop client (the audio source) via WebQuery
        and re-registers for text events in the new channel.
        Returns True on success.
        """
        cid = await self.client.find_channel_id(channel_name)
        if cid is None:
            return False

        old_cid = getattr(self.client, "_channel_id", None)
        audio_clid = await self.client.find_client_id_by_nickname(
            self._audio_nickname
        )
        if audio_clid is None:
            log.error(
                "Refusing channel move: audio client %r is not online",
                self._audio_nickname,
            )
            return False

        web_clid = await self.client.get_own_client_id()
        ssh_moved = False
        try:
            # Keep all three participants together: desktop audio client,
            # WebQuery sender and SSH Query command listener.
            await self.client.move_client(audio_clid, cid)
            if web_clid != audio_clid:
                await self.client.move_client(web_clid, cid)

            if not (self._chan and self._session and self._clid):
                raise RuntimeError("SSH query listener is not ready")
            resp = await self._session.cmd(
                self._chan, f"clientmove clid={self._clid} cid={cid}"
            )
            if "error id=0" not in resp and "error id=770" not in resp:
                raise RuntimeError(f"SSH clientmove failed: {resp}")
            ssh_moved = True
            log.info("SSH query moved to %s (cid=%s): %s", channel_name, cid, resp)

            # Re-register for text events in the new channel
            await self._session.cmd(self._chan, "servernotifyregister event=textchannel")
            await self._session.cmd(self._chan, "servernotifyregister event=textprivate")
            log.info("Re-registered text events in %s", channel_name)
        except Exception as e:
            log.error("Channel move to %s failed, rolling back: %s", channel_name, e)
            if old_cid:
                for clid in (audio_clid, web_clid):
                    try:
                        await self.client.move_client(clid, old_cid)
                    except Exception as rollback_error:
                        log.error("Client rollback failed for clid=%s: %s", clid, rollback_error)
                if ssh_moved:
                    try:
                        await self._session.cmd(
                            self._chan, f"clientmove clid={self._clid} cid={old_cid}"
                        )
                        await self._session.cmd(
                            self._chan, "servernotifyregister event=textchannel"
                        )
                        await self._session.cmd(
                            self._chan, "servernotifyregister event=textprivate"
                        )
                    except Exception as rollback_error:
                        log.error("SSH query rollback failed: %s", rollback_error)
            return False

        self._channel = channel_name
        self.client._channel_id = cid
        return True

    async def _connect_and_listen(self):
        log.info(
            "Connecting to SSH ServerQuery at %s:%d as %s",
            self._host, self._port, self._username,
        )
        conn, _ = await asyncssh.create_connection(
            asyncssh.SSHClient,
            self._host,
            self._port,
            username=self._username,
            password=self._password,
            known_hosts=None,
        )
        async with conn:
            chan, session = await conn.create_session(_TSQuerySession)
            self._chan = chan
            self._session = session

            # Let banner arrive then discard it
            await asyncio.sleep(0.5)
            session._buf = ""

            resp = await session.cmd(chan, "use 1")
            log.debug("use 1: %s", resp)

            whoami = await session.cmd(chan, "whoami")
            log.debug("whoami: %s", whoami)
            self._clid = None
            for part in whoami.split():
                if part.startswith("client_id="):
                    self._clid = part.split("=", 1)[1]
                    break

            # Resolve channel ID via WebQueryClient (already cached after join_channel)
            cid = getattr(self.client, "_channel_id", None)
            if cid is None and self._channel:
                try:
                    cid = await self.client.find_channel_id(self._channel)
                except Exception:
                    pass

            if self._clid and cid:
                resp = await session.cmd(chan, f"clientmove clid={self._clid} cid={cid}")
                log.info("Moved to channel %s (cid=%s): %s", self._channel, cid, resp)
            else:
                log.warning("Could not move to channel (clid=%s cid=%s)", self._clid, cid)

            r1 = await session.cmd(chan, "servernotifyregister event=textchannel")
            log.info("Register textchannel: %s", r1)
            r2 = await session.cmd(chan, "servernotifyregister event=textprivate")
            log.info("Register textprivate: %s", r2)
            log.info("ChatListener ready — waiting for messages in %s...", self._channel)

            while self._running:
                notify = await session.wait_for_notify(timeout=30)
                if notify is None:
                    # keepalive
                    await session.cmd(chan, "version", timeout=5)
                    continue
                log.debug("Event: %s", notify)
                parsed = _parse_notify(notify)
                if parsed:
                    sender, text = parsed
                    log.debug("Chat from %s: %s", sender, text)
                    await self.on_message(sender, text)

            chan.close()
