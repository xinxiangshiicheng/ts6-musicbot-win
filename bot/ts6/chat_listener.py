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
        self._notifications: asyncio.Queue[str] = asyncio.Queue()
        self._cmd_lock = asyncio.Lock()
        self._command_pending = False
        self._closed_exc: Exception | None = None

    def data_received(self, data, datatype):
        self._buf += data
        self._ev.set()

    def connection_lost(self, exc):
        self._closed_exc = exc or ConnectionError("ServerQuery channel closed")
        self._ev.set()

    def _take_command_response(self) -> str | None:
        """Consume one response ending in ``error ...`` and retain pushes."""
        normalized = self._buf.replace("\r\n", "\n").replace("\r", "\n")
        lines = normalized.split("\n")
        error_index = next(
            (i for i, line in enumerate(lines) if line.strip().startswith("error ")),
            None,
        )
        if error_index is None:
            return None

        consumed = lines[:error_index + 1]
        self._buf = "\n".join(lines[error_index + 1:])
        response: list[str] = []
        for line in consumed:
            stripped = line.strip()
            if stripped.startswith("notify"):
                self._notifications.put_nowait(stripped)
            elif stripped:
                response.append(stripped)
        return "\n".join(response)

    def _collect_notifications(self) -> None:
        """Move complete push lines out of the shared stream buffer."""
        normalized = self._buf.replace("\r\n", "\n").replace("\r", "\n")
        lines = normalized.split("\n")
        trailing = lines.pop() if lines else ""
        keep: list[str] = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("notify"):
                self._notifications.put_nowait(stripped)
            elif stripped:
                if self._command_pending:
                    keep.append(stripped)
                else:
                    # No command is outstanding while waiting for a push. Drop
                    # stale prompts/banners instead of letting the buffer grow.
                    log.debug("Discarding unsolicited ServerQuery line: %s", stripped)
        if (
            trailing.strip().startswith("notify")
            and "invokername=" in trailing
        ):
            self._notifications.put_nowait(trailing.strip())
            trailing = ""
        self._buf = "\n".join(keep + ([trailing] if trailing else []))

    async def cmd(self, chan, command: str, timeout: float = 5) -> str:
        """Send one command and wait for its terminal ``error`` response."""
        async with self._cmd_lock:
            if self._closed_exc:
                raise ConnectionError("ServerQuery channel is closed") from self._closed_exc
            self._ev.clear()
            self._command_pending = True
            try:
                chan.write(command + "\n")
                loop = asyncio.get_running_loop()
                deadline = loop.time() + timeout
                while True:
                    # Clear before inspecting the buffer. If data arrives
                    # afterwards, data_received() sets the event and the wake
                    # cannot be lost between the check and await.
                    self._ev.clear()
                    response = self._take_command_response()
                    if response is not None:
                        return response
                    if self._closed_exc:
                        raise ConnectionError("ServerQuery channel closed") from self._closed_exc
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        raise asyncio.TimeoutError(
                            f"ServerQuery command timed out: {command.split()[0]}"
                        )
                    try:
                        await asyncio.wait_for(self._ev.wait(), timeout=remaining)
                    except asyncio.TimeoutError as exc:
                        raise asyncio.TimeoutError(
                            f"ServerQuery command timed out: {command.split()[0]}"
                        ) from exc
            finally:
                self._command_pending = False

    async def wait_for_notify(self, timeout: float = 30) -> str | None:
        """Wait for a push event while detecting half-dead SSH channels."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            # Same lost-wakeup protection as cmd(): arm first, inspect second.
            self._ev.clear()
            self._collect_notifications()
            try:
                return self._notifications.get_nowait()
            except asyncio.QueueEmpty:
                pass
            if self._closed_exc:
                raise ConnectionError("ServerQuery channel closed") from self._closed_exc
            remaining = deadline - loop.time()
            if remaining <= 0:
                return None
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
        self._conn = None       # asyncssh connection (for forced reconnect)
        self._clid = None       # SSH query client ID

    @staticmethod
    def _response_ok(response: str) -> bool:
        return any(line.strip().startswith("error id=0 ")
                   for line in response.splitlines())

    async def _register_events(self) -> None:
        """Atomically replace registrations so textchannel follows a move."""
        if not (self._chan and self._session):
            raise RuntimeError("SSH query listener is not ready")
        # Registrations are connection-local and textchannel is bound to the
        # current channel at registration time. Clear stale bindings first.
        await self._session.cmd(self._chan, "servernotifyunregister")
        for event in ("textchannel", "textprivate"):
            response = await self._session.cmd(
                self._chan, f"servernotifyregister event={event}"
            )
            if not self._response_ok(response):
                raise RuntimeError(
                    f"servernotifyregister {event} failed: {response}"
                )

    async def _ensure_listener_channel(self) -> None:
        """Check listener CID through the independent WebQuery transport."""
        if not (self._chan and self._session and self._clid):
            raise RuntimeError("SSH query listener is not ready")
        expected = str(getattr(self.client, "_channel_id", "") or "")
        if not expected:
            return
        result = await self.client.get("clientinfo", {"clid": self._clid})
        body = result.get("body", []) if isinstance(result, dict) else []
        actual = str(body[0].get("cid") or "") if body else ""
        if actual == expected:
            return

        log.warning(
            "SSH query channel drift detected: actual=%s expected=%s; reconnecting",
            actual or "unknown", expected,
        )
        if self._conn:
            self._conn.abort()

    async def _channel_watchdog(self, session: _TSQuerySession) -> None:
        """Independent watchdog which survives a slow command handler."""
        interval = max(
            5.0, float(os.getenv("TS_CHAT_WATCHDOG_SECONDS", "15"))
        )
        while self._running and self._session is session:
            await asyncio.sleep(interval)
            if not self._running or self._session is not session:
                return
            try:
                await self._ensure_listener_channel()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("SSH query watchdog failed: %s; forcing reconnect", exc)
                if self._conn:
                    self._conn.abort()
                return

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
            # Control the listener from the independent WebQuery transport.
            # The SSH stream remains notification-only after startup.
            await self.client.move_client(self._clid, cid)
            ssh_moved = True
            log.info("SSH query moved to %s (cid=%s)", channel_name, cid)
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
                        await self.client.move_client(self._clid, old_cid)
                    except Exception as rollback_error:
                        log.error("SSH query rollback failed: %s", rollback_error)
            return False

        self._channel = channel_name
        self.client._channel_id = cid
        # textchannel registration is bound to the channel at registration
        # time. Reconnect immediately so registration is rebuilt cleanly.
        if self._conn:
            self._conn.abort()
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
            self._conn = conn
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
            log.info("SSH query listener identity: clid=%s", self._clid)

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

            await self._register_events()
            log.info("Registered textchannel and textprivate events")
            log.info("ChatListener ready — waiting for messages in %s...", self._channel)

            watchdog_task = asyncio.create_task(self._channel_watchdog(session))
            try:
                while self._running:
                    notify = await session.wait_for_notify(timeout=5)
                    if notify is None:
                        continue
                    log.debug("Event: %s", notify)
                    parsed = _parse_notify(notify)
                    if parsed:
                        sender, text = parsed
                        log.debug("Chat from %s: %s", sender, text)
                        await self.on_message(sender, text)
            finally:
                watchdog_task.cancel()
                await asyncio.gather(watchdog_task, return_exceptions=True)

            chan.close()
