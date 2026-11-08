"""
Orchestrator entry point. Wires all modules and runs the async event loop.

TS6 Music Bot - Windows Edition
Supports: YouTube, Bilibili (BV/AV), Netease Cloud Music, QQ Music
"""

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

# Keep redirected Windows logs readable instead of using the active ANSI code
# page. ``reconfigure`` is unavailable under some test capture streams.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

# Add bot directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
load_dotenv()

from ts6.webquery import WebQueryClient
from ts6.chat_listener import ChatListener
from audio.player import AudioPlayer
from commands.parser import CommandParser
import commands.parser as parser_module

# Verbose mode: set VERBOSE=1 in .env for debug logs
_verbose = os.getenv("VERBOSE", "0").strip() in ("1", "true", "yes")
_log_level = logging.DEBUG if _verbose else logging.INFO
logging.basicConfig(
    level=_log_level,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
)
log = logging.getLogger("main")
if _verbose:
    log.info("Verbose logging enabled")


async def main():
    parser_module.BOT_NICKNAME = os.getenv("TS_BOT_NICKNAME", "MusicBot")

    ts_client = WebQueryClient()
    await ts_client.start()

    player = AudioPlayer()

    # Check VIP status for Bilibili and NetEase
    vip_lines = []
    try:
        from sources.bilibili import check_vip_status
        async with __import__('aiohttp').ClientSession() as _s:
            bili_vip = await check_vip_status(_s)
        vip_lines.append(f"Bilibili: {'大会员' if bili_vip else '访客'}")
    except Exception:
        vip_lines.append("Bilibili: 访客")
    try:
        from sources.netease import check_netease_vip
        netease_vip = await check_netease_vip()
        vip_lines.append(f"网易云: {'VIP' if netease_vip else '访客'}")
    except Exception:
        vip_lines.append("网易云: 访客")
    log.info("VIP 状态 — %s", " | ".join(vip_lines))

    # ChatListener created first so the parser can reference it for !move
    listener = ChatListener(ts_client, None)
    cmd_parser = CommandParser(player, ts_client, listener)

    async def on_message(sender: str, message: str):
        await cmd_parser.handle(sender, message)

    listener.on_message = on_message

    channel = os.getenv("TS_CHANNEL", "")
    channel_id = os.getenv("TS_CHANNEL_ID", "").strip()
    log.info("Bot started. Channel: %s (cid=%s)", channel, channel_id or "auto")

    # Move the serverquery session into the target channel so messages route correctly
    if channel_id or channel:
        try:
            ok = (
                await ts_client.join_channel_id(channel_id)
                if channel_id
                else await ts_client.join_channel(channel)
            )
            if ok:
                if channel_id:
                    try:
                        channel_info = await ts_client.get_channel_info(int(channel_id))
                        resolved = channel_info.get("body", [{}])[0].get("channel_name")
                        if resolved:
                            channel = resolved
                    except Exception:
                        pass
                listener._channel = channel or f"cid={channel_id}"
                log.info("Query session joined channel: %s (cid=%s)", channel, ts_client._channel_id)
                # A previous !move or a desktop-client reconnect can leave the
                # WebQuery sender, SSH listener, and actual audio client split
                # across channels. Align the desktop audio client at every
                # startup; the SSH listener joins immediately below.
                audio_nickname = os.getenv(
                    "TS_AUDIO_CLIENT_NICKNAME", "MusicBotAudio"
                ).strip()
                audio_clid = await ts_client.find_client_id_by_nickname(
                    audio_nickname
                )
                if audio_clid is not None:
                    await ts_client.move_client(audio_clid, ts_client._channel_id)
                    log.info(
                        "Audio client %s aligned to cid=%s",
                        audio_nickname, ts_client._channel_id,
                    )
                else:
                    log.warning("Audio client is not online: %s", audio_nickname)
            else:
                log.warning("Channel not found: %s (cid=%s)", channel, channel_id)
        except Exception as e:
            log.warning("Could not join channel: %s", e)

    try:
        await ts_client.send_channel_message(
            "MusicBot 已启动！输入 !help 查看命令列表。\n"
            "支持: YouTube / Bilibili / 网易云 / QQ音乐 / 本地音乐"
        )
    except Exception as e:
        log.warning("Could not send startup message: %s", e)

    # A maintenance restart can stage the in-memory queue here.  Consume the
    # file only after every track has been accepted, so a failed startup never
    # silently loses the user's pending music.
    try:
        from audio.resolver import CACHE_ROOT
        restore_path = Path(CACHE_ROOT) / 'restart_queue.json'
        if restore_path.is_file():
            tracks = json.loads(restore_path.read_text(encoding='utf-8'))
            if not isinstance(tracks, list) or not all(
                isinstance(track, dict) and track.get('title') for track in tracks
            ):
                raise ValueError('restart_queue.json 格式无效')
            restored = await player.enqueue_many(tracks)
            if restored != len(tracks):
                raise ValueError(f'只恢复了 {restored}/{len(tracks)} 首')
            restore_path.unlink()
            log.info("Restored %d queued tracks after maintenance", restored)
            await ts_client.send_channel_message(
                f":repeat: 维护重启完成，已恢复 **{restored}** 首待播歌曲。"
            )
    except Exception as exc:
        log.error("Could not restore maintenance queue: %s", exc)

    try:
        await cmd_parser.restore_background_modes()
    except Exception as exc:
        log.error("Could not restore background playback modes: %s", exc)

    from audio.session_recovery import watch_audio_session
    audio_session_task = asyncio.create_task(watch_audio_session(ts_client))
    try:
        await listener.start()
    except asyncio.CancelledError:
        log.info("Shutting down...")
    finally:
        audio_session_task.cancel()
        await asyncio.gather(audio_session_task, return_exceptions=True)
        await player.stop()
        await ts_client.stop()


if __name__ == "__main__":
    asyncio.run(main())
