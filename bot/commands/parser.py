"""
Chat command dispatcher.

Commands:
  !play <query|URL|BV号>     智能播放（自动识别来源、链接、歌单）
  !bili <BV号> [all|p2|p3]   播放B站视频，all=全部分P，p2=第2P
  !search <关键词> [source]  搜索网易云/QQ音乐
  !page <页码|next|prev>    搜索结果翻页
  !pick <序号>               选择搜索结果
  !playlist <链接/ID>        解析网易云歌单
  !daily [all]              网易云每日推荐
  !local [关键词]            列出/搜索本地音乐
  !vip                       查看VIP登录状态
  !like / !unlike            收藏/取消收藏网易云歌曲
  !skip                      跳过当前曲目
  !pause / !resume           暂停/恢复当前曲目
  !stop                      停止播放并清空队列
  !status                    查询播放、暂停或停止状态
  !queue                     显示播放队列
  !queue remove <序号>       移除队列中的歌曲
  !queue clear               清空队列
  !queue move <序号> <位置>  移动歌曲位置
  !shuffle [on|off|once]     随机播放后续队列
  !np                        显示当前播放
  !vol <0-100>               调整音量
  !seek <秒|mm:ss>           跳到指定进度
  !forward [秒] / !back [秒] 快进/后退（默认30秒）
  !lyric                     显示当前歌曲歌词
  !cache [clear 类型]        查看/清理远程歌曲缓存
  !netstats                  查看服务端丢包和频道音频模式
  !move <channel>            移动机器人到其他频道
  !help                      显示帮助信息
"""

import asyncio
import json
import logging
import os
import re
from pathlib import Path
from audio.player import AudioPlayer
from audio.resolver import CACHE_ROOT, resolve, download_track
from ts6.markdown import (
    escape_markdown,
    render_markdown_block_cards,
    render_markdown_cards,
)
from ts6.webquery import WebQueryClient

log = logging.getLogger(__name__)

BOT_NICKNAME: str | None = None

_search_results: dict = {}
_local_search_results: dict = {}
_playlist_cache: dict = {}  # {sender: (name, tracks)}
_selection_context: dict = {}  # {sender: ('search'|'playlist'|'local', tracks)}
_search_sessions: dict = {}  # {sender: {query, source, page, page_size}}
_last_search_session: dict | None = None
_local_tracks: list | None = None

_LRC_METADATA_RE = re.compile(
    r"^\[(?:ar|ti|al|by|offset|re|ve|length):.*\]$", re.IGNORECASE
)
_LRC_TIMESTAMP_RE = re.compile(
    r"^(?:\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\])+\s*"
)
_LRC_TIME_TAG_RE = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")


def _parse_timed_lyrics(lyric: str) -> list[tuple[float, str]]:
    """Return sorted LRC lines while retaining their playback timestamps."""
    timed: list[tuple[float, str]] = []
    for raw_line in lyric.splitlines():
        line = raw_line.strip()
        if not line or _LRC_METADATA_RE.fullmatch(line):
            continue
        tags = _LRC_TIME_TAG_RE.findall(line)
        text = _LRC_TIMESTAMP_RE.sub("", line).strip()
        if not tags or not text:
            continue
        for minutes, seconds, fraction in tags:
            frac_seconds = 0.0
            if fraction:
                frac_seconds = int(fraction) / (10 ** len(fraction))
            timed.append((int(minutes) * 60 + int(seconds) + frac_seconds, text))
    return sorted(timed, key=lambda item: item[0])


def _merge_romanized_lyrics(
    original: str, romanization: str
) -> list[tuple[float, str]]:
    """Pair each original LRC line with its timestamp-matched romanization."""
    primary = _parse_timed_lyrics(original)
    romanized = _parse_timed_lyrics(romanization)
    if not romanized:
        return primary

    # NetEase normally uses identical timestamps for lrc/romalrc, but some
    # tracks differ by a few centiseconds.  Match within 120 ms and keep the
    # pair as one logical line so pagination can never split it in half.
    merged: list[tuple[float, str]] = []
    for timestamp, text in primary:
        nearest = min(romanized, key=lambda item: abs(item[0] - timestamp))
        roma = nearest[1].strip() if abs(nearest[0] - timestamp) <= 0.12 else ""
        if roma and roma.casefold() != text.strip().casefold():
            merged.append((timestamp, f"{text}\n*{escape_markdown(roma)}*"))
        else:
            merged.append((timestamp, text))
    return merged


def _clean_lyric_text(lyric: str) -> str:
    """Remove LRC control tags while preserving every actual lyric line."""
    lines: list[str] = []
    for raw_line in lyric.splitlines():
        line = raw_line.strip()
        if not line or _LRC_METADATA_RE.fullmatch(line):
            continue
        line = _LRC_TIMESTAMP_RE.sub("", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _split_utf8_piece(text: str, max_bytes: int) -> list[str]:
    """Split one overlong line without cutting a multi-byte character."""
    pieces: list[str] = []
    current: list[str] = []
    current_bytes = 0
    for char in text:
        char_bytes = len(char.encode("utf-8"))
        if current and current_bytes + char_bytes > max_bytes:
            pieces.append("".join(current))
            current = []
            current_bytes = 0
        current.append(char)
        current_bytes += char_bytes
    if current:
        pieces.append("".join(current))
    return pieces or [""]


def _chunk_text_utf8(text: str, max_bytes: int) -> list[str]:
    """Page text on line boundaries and keep every page within max_bytes."""
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")

    chunks: list[str] = []
    current_lines: list[str] = []
    current_bytes = 0

    for line in text.splitlines():
        pieces = (
            [line]
            if len(line.encode("utf-8")) <= max_bytes
            else _split_utf8_piece(line, max_bytes)
        )
        for piece in pieces:
            separator_bytes = 1 if current_lines else 0
            piece_bytes = len(piece.encode("utf-8"))
            if current_lines and current_bytes + separator_bytes + piece_bytes > max_bytes:
                chunks.append("\n".join(current_lines))
                current_lines = []
                current_bytes = 0
                separator_bytes = 0
            current_lines.append(piece)
            current_bytes += separator_bytes + piece_bytes

    if current_lines:
        chunks.append("\n".join(current_lines))
    return chunks


class CommandParser:
    def __init__(self, player: AudioPlayer, ts_client: WebQueryClient,
                 listener=None):
        self.player = player
        self.ts = ts_client
        self.listener = listener
        self.default_source = os.getenv("DEFAULT_MUSIC_SOURCE", "netease")
        self._settings_path = Path(CACHE_ROOT) / "bot_settings.json"
        settings = self._load_settings()
        self.auto_lyric_enabled = bool(settings.get("auto_lyric", False))
        self.infinite_daily_enabled = bool(settings.get("infinite_daily", False))
        self._daily_tracks: list = []
        self._daily_cycle = 0
        self._auto_lyric_task: asyncio.Task | None = None
        self.player.on_track_start = self._on_track_start
        self.player.on_track_error = self._on_track_error
        self.player.queue_refill_callback = self._refill_daily_queue

    def _load_settings(self) -> dict:
        try:
            data = json.loads(self._settings_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _save_settings(self) -> None:
        self._settings_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._settings_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "auto_lyric": self.auto_lyric_enabled,
            "infinite_daily": self.infinite_daily_enabled,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._settings_path)

    async def handle(self, sender: str, message: str) -> None:
        msg = message.strip()
        # Support !, ！(full-width), and / as command prefixes
        if not msg:
            return
        first = msg[0]
        if first not in ('!', '！', '/'):
            return
        if sender == BOT_NICKNAME:
            return

        # Strip prefix (handle multi-byte ！ correctly)
        if first == '！':
            cmd_body = msg[len('！'):]
        else:
            cmd_body = msg[1:]

        parts = cmd_body.strip().split(maxsplit=1)
        if not parts:
            return
        cmd = "!" + parts[0].lower()
        args = parts[1] if len(parts) > 1 else ""

        handlers = {
            "!play": self._cmd_play,
            "!bili": self._cmd_bili,
            "!search": self._cmd_search,
            "!page": self._cmd_page,
            "!next": self._cmd_page,
            "!prev": self._cmd_prev,
            "!pick": self._cmd_pick,
            "!playlist": self._cmd_playlist,
            "!daily": self._cmd_daily,
            "!recommend": self._cmd_daily,
            "!日推": self._cmd_daily,
            "!local": self._cmd_local,
            "!vip": self._cmd_vip,
            "!like": self._cmd_like,
            "!favorite": self._cmd_like,
            "!收藏": self._cmd_like,
            "!unlike": self._cmd_unlike,
            "!skip": self._cmd_skip,
            "!pause": self._cmd_pause,
            "!resume": self._cmd_resume,
            "!stop": self._cmd_stop,
            "!status": self._cmd_status,
            "!state": self._cmd_status,
            "!queue": self._cmd_queue,
            "!shuffle": self._cmd_shuffle,
            "!random": self._cmd_shuffle,
            "!随机": self._cmd_shuffle,
            "!np": self._cmd_np,
            "!vol": self._cmd_vol,
            "!seek": self._cmd_seek,
            "!forward": self._cmd_forward,
            "!ff": self._cmd_forward,
            "!back": self._cmd_back,
            "!rewind": self._cmd_back,
            "!lyric": self._cmd_lyric,
            "!autolyric": self._cmd_auto_lyric,
            "!自动歌词": self._cmd_auto_lyric,
            "!cache": self._cmd_cache,
            "!clearcache": self._cmd_clearcache,
            "!move": self._cmd_move,
            "!netstats": self._cmd_netstats,
            "!help": self._cmd_help,
        }

        handler = handlers.get(cmd)
        if handler:
            await handler(sender, args)

    # ── 智能播放 ──────────────────────────────────────────────────

    async def _cmd_play(self, sender: str, args: str) -> None:
        if not args:
            await self.ts.send_channel_message("用法: !play <搜索词/URL/BV号/本地文件名>")
            return

        from sources.bilibili import is_bilibili_input, download_bilibili
        from sources.netease import (
            classify_tencent_input,
            get_netease_track,
            get_tencent_track,
            resolve_netease_input,
        )

        await self.ts.send_channel_message(f"正在解析: {args}...")

        try:
            # 1. NetEase links. Song and playlist routes are intentionally
            # mutually exclusive; a generic ``id=`` must never imply playlist.
            netease_ref = await resolve_netease_input(args)
            if netease_ref:
                kind, source_id = netease_ref
                if kind == 'playlist' and source_id:
                    await self._handle_netease_playlist(sender, source_id)
                    return
                if kind == 'song' and source_id:
                    track = await get_netease_track(source_id)
                    if not track.playable:
                        raise ValueError(f"网易云歌曲无版权或暂不可播放: {track.display()}")
                    await self._enqueue_music_track(track, sender)
                    return
                if kind == 'short':
                    raise ValueError("无法解析网易云短链，请发送展开后的 song/playlist 链接")
                if kind in ('album', 'artist', 'djradio', 'program'):
                    raise ValueError(f"暂不支持网易云 {kind} 链接，请发送单曲或歌单链接")
                raise ValueError("无法识别网易云链接类型，请发送 song/playlist 链接")

            # 2. QQ Music songDetail / playsong links.
            tencent_ref = classify_tencent_input(args)
            if tencent_ref:
                kind, source_id = tencent_ref
                if kind == 'song' and source_id:
                    track = await get_tencent_track(source_id)
                    if not track.playable:
                        raise ValueError(f"QQ 音乐歌曲无版权或暂不可播放: {track.display()}")
                    await self._enqueue_music_track(track, sender)
                    return
                raise ValueError("无法识别 QQ 音乐单曲链接，请发送 songDetail/<songmid> 链接")

            # 3. Bilibili
            if is_bilibili_input(args):
                track, local_path = await download_bilibili(args, self._make_progress_cb())
                track['local_path'] = local_path
                mins, secs = divmod(track['duration'], 60)
                pos = await self.player.enqueue(track)
                await self.ts.send_channel_message(
                    f"[{pos}] {track['title']} ({mins}:{secs:02d}) - Bilibili - {sender}"
                )
                return

            # 4. Local file
            local_track = self._try_find_local(args, sender)
            if local_track:
                track_dict = local_track.to_track_dict()
                mins, secs = divmod(int(local_track.duration), 60)
                pos = await self.player.enqueue(track_dict)
                await self.ts.send_channel_message(
                    f"[{pos}] {local_track.title} ({mins}:{secs:02d}) - 本地 - {sender}"
                )
                return

            # 5. yt-dlp (YouTube, etc.) or keyword search
            track = await resolve(args)
            mins, secs = divmod(track["duration"], 60)
            await self.ts.send_channel_message(
                f"找到: {track['title']} ({mins}:{secs:02d}) — 下载中..."
            )
            local_path = await download_track(track, self._make_progress_cb())
            track = {**track, "local_path": local_path}
            pos = await self.player.enqueue(track)
            await self.ts.send_channel_message(
                f"[{pos}] {track['title']} ({mins}:{secs:02d}) - {sender}"
            )
        except Exception as e:
            await self.ts.send_channel_message(f"播放失败: {e}")

    async def _handle_netease_playlist(self, sender: str, url: str) -> None:
        """Parse and enqueue a NetEase playlist."""
        from sources.netease import extract_playlist_id, get_playlist_tracks

        playlist_id = await extract_playlist_id(url)
        if not playlist_id:
            await self.ts.send_channel_message("无法解析歌单ID。")
            return

        limit = max(1, min(5000, int(os.getenv("NETEASE_PLAYLIST_LIMIT", "1000"))))
        name, tracks = await get_playlist_tracks(playlist_id, limit=limit)
        if not tracks:
            await self.ts.send_channel_message(f"歌单 \"{name}\" 为空。")
            return

        _playlist_cache[sender] = (name, tracks)
        _selection_context[sender] = ('playlist', tracks)
        total_dur = sum(t.duration for t in tracks)
        mins, secs = divmod(total_dur, 60)

        # Show first 10 tracks
        lines = []
        for i, t in enumerate(tracks[:10]):
            m, s = divmod(t.duration, 60)
            lines.append(f"{i+1}. {t.name} - {t.artist} ({m}:{s:02d})")
        if len(tracks) > 10:
            lines.append(f"... 共 {len(tracks)} 首 ({mins}分{secs:02d}秒)")

        await self.ts.send_channel_message(
            f"[歌单] {name} ({len(tracks)}首, {mins}分{secs:02d}秒)\n" +
            "\n".join(lines) +
            f"\n\n发送 !pick <序号> 播放单首，或 !pick all 全部加入队列"
        )

    async def _cmd_playlist(self, sender: str, args: str) -> None:
        if not args:
            await self.ts.send_channel_message("用法: !playlist <网易云歌单链接/ID>")
            return
        try:
            await self._handle_netease_playlist(sender, args)
        except Exception as e:
            await self.ts.send_channel_message(f"歌单解析失败: {e}")

    async def _cmd_daily(self, sender: str, args: str) -> None:
        """Show or enqueue the logged-in NetEase account's daily songs."""
        try:
            from sources.netease import get_daily_recommendations

            limit = max(1, min(100, int(os.getenv('NETEASE_DAILY_LIMIT', '30'))))
            mode = args.strip().lower()
            if mode in {'off', 'stop', '关闭', '停止'}:
                self.infinite_daily_enabled = False
                self._save_settings()
                await self.ts.send_channel_message(
                    ":stop_button: **无限日推已关闭**\n当前已经排队的歌曲会继续播放。"
                )
                return
            if mode in {'status', '状态'}:
                state = "开启" if self.infinite_daily_enabled else "关闭"
                await self.ts.send_channel_message(
                    f":repeat: **无限日推：{state}**\n已缓存 {len(self._daily_tracks)} 首日推。"
                )
                return

            name, tracks = await get_daily_recommendations(limit=limit)
            if not tracks:
                await self.ts.send_channel_message("今日暂无网易云日推。")
                return
            _playlist_cache[sender] = (name, tracks)
            _selection_context[sender] = ('playlist', tracks)

            if mode in {'loop', 'infinite', 'on', '循环', '无限'}:
                self.infinite_daily_enabled = True
                self._daily_tracks = [track for track in tracks if track.playable]
                self._daily_cycle = 1
                self._save_settings()
                count = await self.player.enqueue_many(
                    [self._music_track_dict(track) for track in self._daily_tracks]
                )
                await self.ts.send_channel_message(
                    f":repeat: **无限日推已开启**\n"
                    f"已加入今日推荐 **{count}** 首；播完会自动重新获取并续播。\n"
                    "发送 `!daily off` 可关闭自动续杯。"
                )
                return

            if mode == 'all':
                await self._pick_all_playlist(sender)
                return

            lines = []
            for i, track in enumerate(tracks[:10], 1):
                mins, secs = divmod(track.duration, 60)
                badge = " [VIP]" if track.requires_vip else ""
                lines.append(
                    f"{i}. {track.name} - {track.artist} ({mins}:{secs:02d}){badge}"
                )
            if len(tracks) > 10:
                lines.append(f"... 今日共 {len(tracks)} 首")
            await self.ts.send_channel_message(
                "[网易云日推]\n" + "\n".join(lines)
                + "\n\n发送 !pick <序号> 播放单首，!pick all 全部加入"
            )
        except Exception as e:
            await self.ts.send_channel_message(f"日推获取失败: {e}")

    async def _refill_daily_queue(self) -> list[dict]:
        """Supply another daily-recommendation cycle when the queue runs dry."""
        if not self.infinite_daily_enabled:
            return []
        try:
            from sources.netease import get_daily_recommendations

            limit = max(1, min(100, int(os.getenv('NETEASE_DAILY_LIMIT', '30'))))
            _, tracks = await get_daily_recommendations(limit=limit)
            playable = [track for track in tracks if track.playable]
            if playable:
                self._daily_tracks = playable
        except Exception as exc:
            log.warning("Could not refresh daily recommendations; using cached cycle: %s", exc)

        if not self._daily_tracks:
            await self.ts.send_channel_message(
                ":warning: 无限日推暂时无法续播：没有可用的日推缓存。"
            )
            return []
        self._daily_cycle += 1
        await self.ts.send_channel_message(
            f":repeat: **日推续杯 · 第 {self._daily_cycle} 轮**\n"
            f"已重新载入 {len(self._daily_tracks)} 首推荐。"
        )
        return [self._music_track_dict(track) for track in self._daily_tracks]

    async def restore_background_modes(self) -> None:
        """Resume persisted infinite radio after a process restart."""
        if not self.infinite_daily_enabled or self.player.queue or self.player.current_track():
            return
        tracks = await self._refill_daily_queue()
        if tracks:
            await self.player.enqueue_many(tracks)

    # ── Bilibili 直接播放 ─────────────────────────────────────────

    async def _cmd_bili(self, sender: str, args: str) -> None:
        if not args:
            await self.ts.send_channel_message(
                "用法: !bili <BV号> [选项]\n"
                "选项: 空=默认P1, all=全部分P, p2=第2P, p3=第3P..."
            )
            return

        from sources.bilibili import is_bilibili_input, download_bilibili, get_bilibili_pages

        parts = args.strip().split()
        bvid_input = parts[0]
        option = parts[1].lower() if len(parts) > 1 else ""

        if not is_bilibili_input(bvid_input):
            await self.ts.send_channel_message(f"不是有效的Bilibili视频: {bvid_input}")
            return

        try:
            # Get page list
            pages = await get_bilibili_pages(bvid_input)

            if option == "all":
                # Play all parts
                await self.ts.send_channel_message(
                    f"正在加入全部 {len(pages)} 个分P..."
                )
                for i, p in enumerate(pages):
                    page_url = p['play_url']
                    track, local_path = await download_bilibili(page_url)
                    track['local_path'] = local_path
                    pos = await self.player.enqueue(track)
                    m, s = divmod(p['duration'], 60)
                    await self.ts.send_channel_message(
                        f"[{pos}] P{p['page']}: {p['part']} ({m}:{s:02d})"
                    )
                await self.ts.send_channel_message(f"已加入 {len(pages)} 个分P到队列。")
                return

            elif option.startswith("p") and option[1:].isdigit():
                # Play specific part
                page_num = int(option[1:])
                if page_num < 1 or page_num > len(pages):
                    raise ValueError(f"序号超出范围，可用 1-{len(pages)}")
                page_url = pages[page_num - 1]['play_url']
                await self.ts.send_channel_message(f"正在解析 P{page_num}...")
                track, local_path = await download_bilibili(page_url, self._make_progress_cb())
                track['local_path'] = local_path
                mins, secs = divmod(track['duration'], 60)
                pos = await self.player.enqueue(track)
                await self.ts.send_channel_message(
                    f"[{pos}] {track['title']} ({mins}:{secs:02d}) - Bilibili P{page_num} - {sender}"
                )
                return

            else:
                # Default: play first part
                if len(pages) > 1:
                    page_list = ", ".join([f"P{p['page']}" for p in pages[:5]])
                    if len(pages) > 5:
                        page_list += f" ... (共{len(pages)}P)"
                    await self.ts.send_channel_message(
                        f"多P视频 ({len(pages)}P): {page_list}\n"
                        f"正在播放 P1，用 !bili {bvid_input} all 全部播放"
                    )
                track, local_path = await download_bilibili(bvid_input, self._make_progress_cb())
                track['local_path'] = local_path
                mins, secs = divmod(track['duration'], 60)
                pos = await self.player.enqueue(track)
                await self.ts.send_channel_message(
                    f"[{pos}] {track['title']} ({mins}:{secs:02d}) - Bilibili - {sender}"
                )
        except Exception as e:
            await self.ts.send_channel_message(f"Bilibili 播放失败: {e}")

    # ── 本地文件查找 ──────────────────────────────────────────────

    def _try_find_local(self, args: str, sender: str):
        from sources.local import scan_music_dir, search_local, get_track_by_index
        global _local_tracks

        try:
            idx = int(args)
            cached = _local_search_results.get(sender) or _local_tracks
            if cached:
                return get_track_by_index(cached, idx)
        except ValueError:
            pass

        if _local_tracks is None:
            _local_tracks = scan_music_dir()
        if not _local_tracks:
            return None

        args_lower = args.lower().strip()
        for t in _local_tracks:
            if t.filename.lower() == args_lower or t.filename.lower().startswith(args_lower):
                return t

        results = search_local(_local_tracks, args)
        if len(results) == 1:
            return results[0]
        elif len(results) > 1:
            _local_search_results[sender] = results
            _selection_context[sender] = ('local', results)
            return None
        return None

    # ── 本地音乐 ──────────────────────────────────────────────────

    async def _cmd_local(self, sender: str, args: str) -> None:
        from sources.local import scan_music_dir, search_local, ensure_music_dir
        global _local_tracks

        music_dir = ensure_music_dir()
        if _local_tracks is None:
            _local_tracks = scan_music_dir()

        if not _local_tracks:
            await self.ts.send_channel_message(
                f"本地音乐目录为空: {os.path.abspath(music_dir)}\n"
                f"请将音频文件放入该目录。"
            )
            return

        if args:
            results = search_local(_local_tracks, args)
            if not results:
                await self.ts.send_channel_message(f"未找到匹配 \"{args}\" 的本地音乐。")
                return
            _local_search_results[sender] = results
            lines = []
            for i, t in enumerate(results[:20]):
                mins, secs = divmod(int(t.duration), 60)
                artist_str = f" - {t.artist}" if t.artist else ""
                lines.append(f"{i+1}. {t.title}{artist_str} ({mins}:{secs:02d})")
            await self.ts.send_channel_message(
                f"[本地] 搜索 \"{args}\":\n" + "\n".join(lines) +
                f"\n\n发送 !play <序号> 播放"
            )
        else:
            _local_search_results[sender] = _local_tracks
            _selection_context[sender] = ('local', _local_tracks)
            lines = []
            for i, t in enumerate(_local_tracks[:30]):
                mins, secs = divmod(int(t.duration), 60)
                artist_str = f" - {t.artist}" if t.artist else ""
                lines.append(f"{i+1}. {t.title}{artist_str} ({mins}:{secs:02d})")
            total = len(_local_tracks)
            showing = min(30, total)
            header = f"[本地] 共 {total} 首，显示前 {showing} 首:"
            if total > 30:
                header += f"\n使用 !local <关键词> 搜索更多"
            await self.ts.send_channel_message(
                header + "\n" + "\n".join(lines) +
                f"\n\n发送 !play <序号> 播放"
            )

    # ── VIP 状态 ──────────────────────────────────────────────────

    async def _cmd_vip(self, sender: str, args: str) -> None:
        lines = []
        try:
            from sources.bilibili import check_vip_status, _get_sessdata
            import aiohttp
            if _get_sessdata():
                async with aiohttp.ClientSession() as s:
                    is_vip = await check_vip_status(s)
                lines.append(f"Bilibili: {'大会员' if is_vip else 'SESSDATA无效/非大会员'}")
            else:
                lines.append("Bilibili: 未配置 (访客)")
        except Exception:
            lines.append("Bilibili: 检查失败")

        try:
            from sources.netease import get_netease_login_status
            status = await get_netease_login_status()
            labels = {
                "vip": "VIP（单曲音质以平台返回为准）",
                "standard": "已登录，非 VIP",
                "unknown_vip": "已登录，会员状态未确认",
                "logged_out": "登录已失效，请更新 Cookie",
                "unconfigured": "未配置（访客）",
            }
            lines.append(f"网易云: {labels[status]}")
        except Exception:
            lines.append("网易云: 暂时无法核验登录状态")

        await self.ts.send_channel_message("VIP 状态:\n" + "\n".join(lines))

    async def _set_netease_like(self, args: str, like: bool) -> None:
        from sources.netease import (
            get_netease_track,
            like_netease,
            resolve_netease_input,
        )

        track_id = ''
        title = ''
        raw = args.strip()
        if raw:
            if raw.isdigit():
                track_id = raw
            else:
                ref = await resolve_netease_input(raw)
                if ref and ref[0] == 'song' and ref[1]:
                    track_id = ref[1]
                else:
                    raise ValueError("请提供网易云单曲链接或歌曲 ID")
        else:
            current = self.player.current_track()
            if not current or current.get('source') != 'netease':
                raise ValueError("当前没有正在播放的网易云歌曲")
            track_id = str(current.get('track_id') or '')
            title = str(current.get('title') or '')

        if not title:
            track = await get_netease_track(track_id)
            title = track.name
        ok = await like_netease(track_id, like=like)
        if not ok:
            raise ValueError("网易云接口未确认操作成功")
        verb = "已收藏到「我喜欢的音乐」" if like else "已取消收藏"
        await self.ts.send_channel_message(
            f":heart: **{escape_markdown(title)}** · {verb}"
        )

    async def _cmd_like(self, sender: str, args: str) -> None:
        try:
            await self._set_netease_like(args, True)
        except Exception as exc:
            await self.ts.send_channel_message(f"收藏失败：{exc}")

    async def _cmd_unlike(self, sender: str, args: str) -> None:
        try:
            await self._set_netease_like(args, False)
        except Exception as exc:
            await self.ts.send_channel_message(f"取消收藏失败：{exc}")

    # ── 搜索 ──────────────────────────────────────────────────────

    async def _cmd_search(self, sender: str, args: str) -> None:
        global _last_search_session
        if not args:
            await self.ts.send_channel_message(
                f"用法: `!search <关键词> [netease/tencent/bili] [页码]`\n"
                "翻页：`!page next`、`!page prev`、`!page 3`"
            )
            return

        nav = args.strip().lower()
        if nav in {'next', 'prev', '上一页', '下一页'}:
            await self._change_search_page(sender, nav)
            return

        tokens = args.strip().split()
        page = 1
        if len(tokens) >= 2 and tokens[-1].isdigit():
            page = max(1, int(tokens.pop()))
        source = self.default_source.lower()
        source_aliases = {
            'netease': 'netease', '163': 'netease',
            'tencent': 'tencent', 'qq': 'tencent',
            'bili': 'bili', 'bilibili': 'bili', 'b站': 'bili',
        }
        if len(tokens) >= 2 and tokens[-1].lower() in source_aliases:
            source = source_aliases[tokens.pop().lower()]
        query = ' '.join(tokens).strip()
        if not query:
            await self.ts.send_channel_message("搜索关键词不能为空。")
            return

        page_size = 10
        state = {
            'query': query, 'source': source, 'page': page, 'page_size': page_size,
        }
        _search_sessions[sender.casefold()] = state
        _last_search_session = state
        await self._show_search_page(sender)

    async def _show_search_page(self, sender: str) -> None:
        state = _search_sessions.get(sender.casefold())
        if not state:
            await self.ts.send_channel_message("没有可翻页的搜索，请先使用 `!search`。")
            return
        query = state['query']
        source = state['source']
        page = int(state['page'])
        page_size = int(state['page_size'])
        await self.ts.send_channel_message(
            f":hourglass_flowing_sand: 正在搜索 **{escape_markdown(query)}** · 第 {page} 页…"
        )
        try:
            if source == 'bili':
                from sources.bilibili import search_bilibili
                tracks = await search_bilibili(query, page=page, count=page_size)
            else:
                from sources.netease import search_music
                tracks = await search_music(query, source, page=page, count=page_size)
            if not tracks:
                if page > 1:
                    state['page'] = page - 1
                await self.ts.send_channel_message("这一页没有结果，已保留上一页。")
                return
            _search_results[sender] = tracks
            kind = 'bili_search' if source == 'bili' else 'search'
            _selection_context[sender] = (kind, tracks)

            if source == 'bili':
                lines = []
                for i, item in enumerate(tracks, 1):
                    mins, secs = divmod(item.duration, 60)
                    play = (
                        f"{item.play / 10000:.1f}万" if item.play >= 10000
                        else str(item.play)
                    )
                    desc = escape_markdown(item.description[:72])
                    lines.extend([
                        f"**{i}. [{escape_markdown(item.title)}]({item.webpage_url})**",
                        f"UP：{escape_markdown(item.author)} · :arrow_forward: {play} · "
                        f"{mins}:{secs:02d} · {item.published_date}",
                        f"*{desc}*" if desc else "",
                        "---",
                    ])
                body = "\n".join(line for line in lines[:-1] if line)
                cards = render_markdown_cards(
                    body + f"\n\n`!pick <序号>` 播放 · `!page next` 下一页",
                    title=f":tv: Bilibili 搜索 · 第 {page} 页",
                )
                for card in cards:
                    await self.ts.send_channel_message(card)
            else:
                lines = []
                for i, track in enumerate(tracks, 1):
                    mins, secs = divmod(track.duration, 60)
                    badge = " · ==VIP==" if getattr(track, 'requires_vip', False) else ""
                    lines.append(
                        f"{i}. **{escape_markdown(track.name)}** — "
                        f"{escape_markdown(track.artist)} · {mins}:{secs:02d}{badge}"
                    )
                source_name = "网易云" if source == "netease" else "QQ音乐"
                body = "\n".join(lines) + (
                    "\n\n`!pick <序号>` 播放 · `!page prev/next` 翻页"
                )
                for card in render_markdown_cards(
                    body, title=f":mag: {source_name} · 第 {page} 页"
                ):
                    await self.ts.send_channel_message(card)
        except Exception as e:
            await self.ts.send_channel_message(f"搜索失败: {e}")

    async def _change_search_page(self, sender: str, value: str) -> None:
        global _last_search_session
        key = sender.casefold()
        state = _search_sessions.get(key)
        if state is None and _last_search_session is not None:
            # ServerQuery reconnects can occasionally alter the presented
            # sender spelling. This is a single-channel bot, so falling back to
            # the most recent search is safer than discarding pagination.
            state = dict(_last_search_session)
            _search_sessions[key] = state
        if not state:
            await self.ts.send_channel_message("没有可翻页的搜索，请先使用 `!search`。")
            return
        value = value.strip().lower()
        if value in {'prev', '上一页'}:
            state['page'] = max(1, int(state['page']) - 1)
        elif value in {'next', '下一页', ''}:
            state['page'] = int(state['page']) + 1
        elif value.isdigit() and int(value) >= 1:
            state['page'] = int(value)
        else:
            await self.ts.send_channel_message("用法：`!page next` / `!page prev` / `!page 3`")
            return
        await self._show_search_page(sender)

    async def _cmd_page(self, sender: str, args: str) -> None:
        await self._change_search_page(sender, args or 'next')

    async def _cmd_prev(self, sender: str, args: str) -> None:
        await self._change_search_page(sender, 'prev')

    # ── 选择结果 ──────────────────────────────────────────────────

    async def _cmd_pick(self, sender: str, args: str) -> None:
        if not args:
            await self.ts.send_channel_message("用法: !pick <序号> 或 !pick all (歌单)")
            return

        # pick all from playlist
        if args.strip().lower() == 'all':
            await self._pick_all_playlist(sender)
            return

        selection = _selection_context.get(sender)
        if not selection:
            await self.ts.send_channel_message("没有搜索结果。请先 !search 或 !local。")
            return

        try:
            kind, tracks = selection
            idx = int(args) - 1
            if idx < 0 or idx >= len(tracks):
                await self.ts.send_channel_message(f"序号无效。请输入 1-{len(tracks)}")
                return
            track = tracks[idx]
            if kind == 'local':
                track_dict = track.to_track_dict()
                mins, secs = divmod(int(track.duration), 60)
                pos = await self.player.enqueue(track_dict)
                await self.ts.send_channel_message(
                    f"[{pos}] {track.title} ({mins}:{secs:02d}) - 本地 - {sender}"
                )
            elif kind == 'bili_search':
                from sources.bilibili import download_bilibili
                await self.ts.send_channel_message(
                    f":hourglass_flowing_sand: 正在获取 **{escape_markdown(track.title)}**…"
                )
                track_dict, local_path = await download_bilibili(
                    track.webpage_url, self._make_progress_cb()
                )
                track_dict['local_path'] = local_path
                pos = await self.player.enqueue(track_dict)
                mins, secs = divmod(int(track_dict['duration']), 60)
                await self.ts.send_channel_message(
                    f":white_check_mark: **[{pos}] {escape_markdown(track_dict['title'])}** "
                    f"· {mins}:{secs:02d} · Bilibili · {escape_markdown(sender)}"
                )
            else:
                await self._enqueue_music_track(track, sender)
        except ValueError:
            await self.ts.send_channel_message("请输入数字序号。")
        except Exception as e:
            await self.ts.send_channel_message(f"播放失败: {e}")

    async def _pick_all_playlist(self, sender: str) -> None:
        """Enqueue all tracks from cached playlist."""
        playlist = _playlist_cache.get(sender)
        selection = _selection_context.get(sender)
        if not playlist or not selection or selection[0] != 'playlist':
            await self.ts.send_channel_message("没有歌单。请先用 !play 发送歌单链接。")
            return

        name, tracks = playlist
        await self.ts.send_channel_message(f"正在加入歌单 \"{name}\" ({len(tracks)}首)...")

        queue_tracks = [self._music_track_dict(t) for t in tracks if t.playable]
        count = await self.player.enqueue_many(queue_tracks)
        unavailable = len(tracks) - len(queue_tracks)
        suffix = f"，跳过 {unavailable} 首无版权曲目" if unavailable else ""
        await self.ts.send_channel_message(f"已加入 {count}/{len(tracks)} 首到队列{suffix}。")

    @staticmethod
    def _music_track_dict(track, url: str = "") -> dict:
        source_id = track.url_id or track.id
        if track.source == 'netease':
            webpage_url = f"https://music.163.com/#/song?id={track.id}"
        else:
            webpage_url = f"https://y.qq.com/n/ryqq/songDetail/{source_id}"
        result = {
            'url': url,
            'title': track.name,
            'duration': track.duration,
            'webpage_url': webpage_url,
            'uploader': track.artist,
            'source': track.source,
            'source_id': str(source_id),
            'track_id': str(track.id),
            'album_id': str(getattr(track, 'album_id', '') or ''),
            'requires_vip': bool(getattr(track, 'requires_vip', False)),
        }
        if url:
            import time
            result['_url_resolved_at'] = time.time()
        return result

    async def _enqueue_music_track(self, track, sender: str) -> None:
        """Validate a NetEase/QQ track, then enqueue it for lazy refresh."""
        await self.ts.send_channel_message(f"正在获取: {track.display()}...")
        from audio.resolver import find_cached_track

        track_dict = self._music_track_dict(track)
        cached = find_cached_track(track_dict)
        if cached:
            track_dict['local_path'] = cached
            source_note = "本地缓存"
        else:
            from sources.netease import get_url
            url = await get_url(track)
            track_dict = self._music_track_dict(track, url)
            source_note = sender
        pos = await self.player.enqueue(track_dict)
        mins, secs = divmod(track.duration, 60)
        await self.ts.send_channel_message(
            f"[{pos}] {track.name} - {track.artist} ({mins}:{secs:02d}) - {source_note}"
        )

    # ── 歌词 ──────────────────────────────────────────────────────

    async def _cmd_lyric(self, sender: str, args: str) -> None:
        mode = args.strip().lower()
        if mode.startswith("auto"):
            await self._cmd_auto_lyric(sender, mode[4:].strip())
            return
        track = self.player.current_track()
        if not track or track.get('source') != 'netease' or not track.get('track_id'):
            await self.ts.send_channel_message("当前曲目没有可用的网易云歌词。")
            return
        try:
            from sources.netease import get_lyric_netease_bundle
            lyric_bundle = await get_lyric_netease_bundle(track['track_id'])
            lyric = lyric_bundle.get('lrc', '')
            if not lyric:
                raise ValueError("空歌词")

            # Lyrics are fetched asynchronously.  The player may have moved to
            # another source while the request was in flight; never publish the
            # previous NetEase song's lyrics over a Bilibili/local track.
            if self.player.current_track() is not track:
                await self.ts.send_channel_message("曲目已切换，已取消发送上一首歌词。")
                return

            timed = _merge_romanized_lyrics(
                lyric, lyric_bundle.get('romanization', '')
            )
            lyric_text = (
                "\n".join(text for _, text in timed)
                if timed else _clean_lyric_text(lyric)
            )
            if not lyric_text:
                raise ValueError("空歌词")

            # Render a complete, byte-safe lyric card. The paginator accounts
            # for Markdown prefixes and metadata, not just raw lyric bytes.
            message_limit = max(
                256, min(900, int(os.getenv("TS_LYRIC_MESSAGE_BYTES", "900")))
            )
            title = escape_markdown(track.get("title") or "未知曲目")
            artist = escape_markdown(track.get("uploader") or "未知歌手")
            cards = render_markdown_cards(
                lyric_text,
                title=":notes: 歌词",
                meta_lines=[f"**{title}**", f"*{artist}*"],
                max_bytes=message_limit,
            )
            for card in cards:
                if self.player.current_track() is not track:
                    await self.ts.send_channel_message("曲目已切换，已停止发送上一首歌词。")
                    return
                await self.ts.send_channel_message(card)
        except Exception as e:
            await self.ts.send_channel_message(f"歌词获取失败: {e}")

    async def _cmd_auto_lyric(self, sender: str, args: str) -> None:
        mode = args.strip().lower()
        if mode in {'', 'status', '状态'}:
            state = "开启" if self.auto_lyric_enabled else "关闭"
            await self.ts.send_channel_message(
                f":musical_score: **自动歌词：{state}**\n"
                "开启：`!lyric auto on` · 关闭：`!lyric auto off`"
            )
            return
        if mode in {'on', '1', 'true', '开启', '开'}:
            self.auto_lyric_enabled = True
            self._save_settings()
            track = self.player.current_track()
            if track:
                await self._on_track_start(track)
            await self.ts.send_channel_message(
                ":musical_score: **自动歌词已开启**\n"
                "每首网易云歌曲先显示第 1 页，播放到下一页时自动翻页。"
            )
            return
        if mode in {'off', '0', 'false', '关闭', '关'}:
            self.auto_lyric_enabled = False
            self._save_settings()
            if self._auto_lyric_task and not self._auto_lyric_task.done():
                self._auto_lyric_task.cancel()
            self._auto_lyric_task = None
            await self.ts.send_channel_message(":stop_button: **自动歌词已关闭**")
            return
        await self.ts.send_channel_message(
            "用法: !lyric auto <on|off|status>"
        )

    async def _on_track_start(self, track: dict) -> None:
        previous = self._auto_lyric_task
        if previous and not previous.done():
            previous.cancel()
        self._auto_lyric_task = None
        if (
            self.auto_lyric_enabled
            and track.get('source') == 'netease'
            and track.get('track_id')
        ):
            self._auto_lyric_task = asyncio.create_task(
                self._run_auto_lyric(track), name="musicbot-auto-lyric"
            )

    async def _on_track_error(self, track: dict, error: Exception) -> None:
        """Tell the channel a failed track was skipped without exposing URLs."""
        title = escape_markdown(track.get("title") or "未知曲目")
        artist = escape_markdown(track.get("uploader") or "未知歌手")
        await self.ts.send_channel_message(
            f":warning: **曲目已跳过**\n{title} - {artist}\n"
            "音源无法获取或播放，继续播放队列。"
        )

    def _timed_lyric_pages(
        self, track: dict, timed_lines: list[tuple[float, str]]
    ) -> list[tuple[float, str]]:
        """Paginate lyrics and calculate the pre-emptive page-turn timeline."""
        message_limit = max(
            256, min(900, int(os.getenv("TS_LYRIC_MESSAGE_BYTES", "900")))
        )
        title = escape_markdown(track.get("title") or "未知曲目")
        artist = escape_markdown(track.get("uploader") or "未知歌手")
        card_title = ":musical_score: 自动歌词"
        meta = [f"**{title}**", f"*{artist}*"]
        blocks = [text.splitlines() or [""] for _, text in timed_lines]
        rendered_pages = render_markdown_block_cards(
            blocks,
            title=card_title,
            meta_lines=meta,
            max_bytes=message_limit,
        )
        pages: list[tuple[float, str]] = []
        previous_indices: list[int] | None = None
        for index, (indices, card) in enumerate(rendered_pages):
            if index == 0:
                display_at = 0.0
            else:
                previous_last_line = timed_lines[previous_indices[-1]][0]
                next_page_first_line = timed_lines[indices[0]][0]
                lead = max(
                    0.2, float(os.getenv("AUTO_LYRIC_PAGE_LEAD_SECONDS", "1.5"))
                )
                estimated_last_line = max(
                    0.5, float(os.getenv("AUTO_LYRIC_LAST_LINE_SECONDS", "3.0"))
                )
                # LRC timestamps mark line starts, not ends.  Estimate the end
                # of the final line on the current page, while guaranteeing the
                # next score is posted before its first lyric starts.
                display_at = max(
                    previous_last_line,
                    min(
                        previous_last_line + estimated_last_line,
                        next_page_first_line - lead,
                    ),
                )
            pages.append((display_at, card))
            previous_indices = indices
        return pages

    async def _run_auto_lyric(self, track: dict) -> None:
        try:
            from sources.netease import get_lyric_netease_bundle

            lyric_bundle = await get_lyric_netease_bundle(str(track['track_id']))
            if self.player.current_track() is not track or not self.auto_lyric_enabled:
                return
            timed = _merge_romanized_lyrics(
                lyric_bundle.get('lrc', ''),
                lyric_bundle.get('romanization', ''),
            )
            if not timed:
                log.info("No timed lyrics for auto display: %s", track.get('title', '?'))
                return
            pages = self._timed_lyric_pages(track, timed)
            if not pages:
                return

            # Page one is the score currently on the stand; later pages turn at
            # their first lyric timestamp.  Pauses naturally freeze position.
            await self.ts.send_channel_message(pages[0][1])
            next_index = 1
            last_position = self.player.current_position()
            while next_index < len(pages):
                if self.player.current_track() is not track or not self.auto_lyric_enabled:
                    return
                position = self.player.current_position()

                # Seeking backwards puts the matching page back on the stand.
                if position + 2 < last_position:
                    page_index = max(
                        (i for i, (start, _) in enumerate(pages) if start <= position),
                        default=0,
                    )
                    await self.ts.send_channel_message(pages[page_index][1])
                    next_index = page_index + 1
                else:
                    due = [
                        i for i in range(next_index, len(pages))
                        if pages[i][0] <= position
                    ]
                    if due:
                        # A large forward seek shows only the destination page,
                        # not every page skipped along the way.
                        page_index = due[-1]
                        await self.ts.send_channel_message(pages[page_index][1])
                        next_index = page_index + 1
                last_position = position
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            return
        except Exception as exc:
            log.warning("Automatic lyric failed for %s: %s", track.get('title', '?'), exc)

    # ── 播放控制 ──────────────────────────────────────────────────

    async def _cmd_skip(self, sender: str, _: str) -> None:
        skipped = await self.player.skip()
        if skipped:
            await self.ts.send_channel_message(f"{sender} 跳过了当前曲目。")
        else:
            await self.ts.send_channel_message("当前没有可跳过的曲目。")

    async def _cmd_stop(self, sender: str, _: str) -> None:
        if self.infinite_daily_enabled:
            self.infinite_daily_enabled = False
            self._save_settings()
        await self.player.stop()
        await self.ts.send_channel_message(f"{sender} 停止了播放。")

    async def _cmd_pause(self, sender: str, _: str) -> None:
        if await self.player.pause():
            await self.ts.send_channel_message(
                f"{sender} 暂停了播放（{self._fmt_time(self.player.current_position())}）。"
            )
        elif self.player.playback_state() == 'paused':
            await self.ts.send_channel_message("当前已经是暂停状态。")
        else:
            await self.ts.send_channel_message("当前没有可暂停的曲目。")

    async def _cmd_resume(self, sender: str, _: str) -> None:
        if await self.player.resume():
            await self.ts.send_channel_message(
                f"{sender} 恢复了播放（从 {self._fmt_time(self.player.current_position())} 继续）。"
            )
        elif self.player.playback_state() == 'stopped':
            await self.ts.send_channel_message("当前已停止且队列为空。")
        else:
            await self.ts.send_channel_message("当前没有暂停。")

    async def _cmd_np(self, sender: str, _: str) -> None:
        await self._cmd_status(sender, "")

    async def _cmd_status(self, sender: str, _: str) -> None:
        state = self.player.playback_state()
        track = self.player.current_track()
        if track:
            duration = int(track.get("duration") or 0)
            position = int(self.player.current_position())
            pm, ps = divmod(position, 60)
            mins, secs = divmod(duration, 60)
            state_name = {
                'playing': '播放中', 'paused': '已暂停', 'loading': '加载中'
            }.get(state, state)
            await self.ts.send_channel_message(
                f"状态: {state_name}\n"
                f"曲目: {track['title']} ({pm}:{ps:02d} / {mins}:{secs:02d})\n"
                f"待播队列: {len(self.player.queue)} 首"
            )
        else:
            if self.player.queue:
                await self.ts.send_channel_message(
                    f"状态: 加载中；待播队列 {len(self.player.queue)} 首。"
                )
            else:
                await self.ts.send_channel_message("状态: 已停止；队列为空。")

    async def _cmd_vol(self, sender: str, args: str) -> None:
        try:
            vol = int(args)
            await self.player.set_volume(vol)
            await self.ts.send_channel_message(f"音量: {self.player.volume}%")
        except ValueError:
            await self.ts.send_channel_message("用法: !vol <0-100>")

    @staticmethod
    def _parse_time(value: str) -> float:
        value = value.strip()
        sign = -1 if value.startswith('-') else 1
        if value.startswith(('+', '-')):
            value = value[1:]
        if ':' not in value:
            return sign * float(value)
        parts = value.split(':')
        if len(parts) not in (2, 3):
            raise ValueError
        total = 0.0
        for part in parts:
            total = total * 60 + float(part)
        return sign * total

    @staticmethod
    def _fmt_time(seconds: float) -> str:
        seconds = max(0, int(seconds))
        mins, secs = divmod(seconds, 60)
        hours, mins = divmod(mins, 60)
        return f"{hours}:{mins:02d}:{secs:02d}" if hours else f"{mins}:{secs:02d}"

    async def _cmd_seek(self, sender: str, args: str) -> None:
        if not args:
            await self.ts.send_channel_message("用法: !seek <秒|mm:ss|+秒|-秒>")
            return
        try:
            relative = args.strip().startswith(('+', '-'))
            target = await self.player.seek(self._parse_time(args), relative=relative)
            await self.ts.send_channel_message(f"已跳转到 {self._fmt_time(target)}。")
        except (ValueError, TypeError) as e:
            await self.ts.send_channel_message(str(e) if str(e) else "用法: !seek <秒|mm:ss|+秒|-秒>")

    async def _cmd_forward(self, sender: str, args: str) -> None:
        try:
            seconds = abs(self._parse_time(args or "30"))
            target = await self.player.seek(seconds, relative=True)
            await self.ts.send_channel_message(f"快进 {self._fmt_time(seconds)}，当前 {self._fmt_time(target)}。")
        except (ValueError, TypeError) as e:
            await self.ts.send_channel_message(str(e) if str(e) else "用法: !forward [秒]")

    async def _cmd_back(self, sender: str, args: str) -> None:
        try:
            seconds = abs(self._parse_time(args or "30"))
            target = await self.player.seek(-seconds, relative=True)
            await self.ts.send_channel_message(f"后退 {self._fmt_time(seconds)}，当前 {self._fmt_time(target)}。")
        except (ValueError, TypeError) as e:
            await self.ts.send_channel_message(str(e) if str(e) else "用法: !back [秒]")

    @staticmethod
    def _fmt_bytes(size: int) -> str:
        value = float(size)
        for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
            if value < 1024 or unit == 'TB':
                return f"{value:.1f}{unit}"
            value /= 1024
        return f"{value:.1f}TB"

    async def _cmd_cache(self, sender: str, args: str) -> None:
        import asyncio
        from audio.resolver import cache_stats, clear_cache

        parts = args.strip().lower().split()
        if parts and parts[0] == 'clear':
            category = parts[1] if len(parts) > 1 else 'all'
            current = self.player.current_track() or {}
            try:
                result = await asyncio.to_thread(
                    clear_cache, category, [current.get('local_path')]
                )
                suffix = f"，{result['failed']} 个删除失败/被占用" if result['failed'] else ""
                await self.ts.send_channel_message(
                    f"已删除缓存 {result['files']} 个，释放 "
                    f"{self._fmt_bytes(result['bytes'])}{suffix}。"
                )
            except ValueError as e:
                await self.ts.send_channel_message(str(e))
            return

        stats = await asyncio.to_thread(cache_stats)
        await self.ts.send_channel_message(
            "远程歌曲缓存（不含本地 music 目录）:\n"
            f"B站: {stats['bili']['files']} 个 / {self._fmt_bytes(stats['bili']['bytes'])}\n"
            f"其他: {stats['other']['files']} 个 / {self._fmt_bytes(stats['other']['bytes'])}\n"
            f"合计: {stats['total']['files']} 个 / {self._fmt_bytes(stats['total']['bytes'])}\n"
            "清理: !cache clear bili|other|all"
        )

    async def _cmd_clearcache(self, sender: str, args: str) -> None:
        await self._cmd_cache(sender, f"clear {args or 'all'}")

    # ── 队列管理 ──────────────────────────────────────────────────

    async def _cmd_queue(self, sender: str, args: str) -> None:
        if not args:
            await self._show_queue()
            return

        parts = args.strip().split()
        subcmd = parts[0].lower()

        if subcmd == "remove" and len(parts) >= 2:
            await self._queue_remove(parts[1])
        elif subcmd == "clear":
            await self._queue_clear(sender)
        elif subcmd == "move" and len(parts) >= 3:
            await self._queue_move(parts[1], parts[2])
        elif subcmd in ("shuffle", "random"):
            await self._cmd_shuffle(sender, "once")
        else:
            await self._show_queue()

    async def _show_queue(self) -> None:
        q = self.player.queue
        current = self.player.current_track()
        if not q and not current:
            await self.ts.send_channel_message("播放队列为空。")
            return
        lines = []
        for i, t in enumerate(q[:15]):
            dur = t.get('duration', 0)
            mins, secs = divmod(dur, 60)
            lines.append(f"{i+1}. {t['title']} ({mins}:{secs:02d})")
        if len(q) > 15:
            lines.append(f"... 共 {len(q)} 首")
        header = ""
        if current:
            cm, cs = divmod(current['duration'], 60)
            header = f"正在播放: {current['title']} ({cm}:{cs:02d})\n\n"
        if not q:
            await self.ts.send_channel_message(header + "后续队列为空。")
            return
        shuffle_state = "开" if self.player.shuffle_enabled else "关"
        await self.ts.send_channel_message(
            header + f"播放队列（随机模式: {shuffle_state}）:\n" + "\n".join(lines) +
            "\n\n!queue remove <N> | !queue clear | !queue move <N> <M> | !queue shuffle"
        )

    async def _cmd_shuffle(self, sender: str, args: str) -> None:
        option = args.strip().lower()
        if option in ("", "on", "enable", "开启", "开"):
            count = await self.player.set_shuffle(True)
            if count > 1:
                await self.ts.send_channel_message(
                    f"{sender} 开启了随机播放，已打乱后续 {count} 首。"
                )
            else:
                await self.ts.send_channel_message(
                    f"{sender} 开启了随机播放；后续新加入的歌曲将随机排列。"
                )
            return
        if option in ("off", "disable", "关闭", "关"):
            await self.player.set_shuffle(False)
            await self.ts.send_channel_message(
                f"{sender} 关闭了随机播放；当前队列顺序保持不变。"
            )
            return
        if option in ("once", "now", "reshuffle", "洗牌", "重排"):
            count = await self.player.shuffle_queue()
            if count > 1:
                await self.ts.send_channel_message(f"已随机打乱后续 {count} 首。")
            else:
                await self.ts.send_channel_message("后续队列不足 2 首，无需打乱。")
            return
        if option in ("status", "state", "状态"):
            state = "开启" if self.player.shuffle_enabled else "关闭"
            await self.ts.send_channel_message(
                f"随机播放已{state}，后续队列 {len(self.player.queue)} 首。"
            )
            return
        await self.ts.send_channel_message(
            "用法: !shuffle [on|off|once|status]"
        )

    async def _queue_remove(self, index_str: str) -> None:
        try:
            idx = int(index_str) - 1
            if 0 <= idx < len(self.player.queue):
                removed = await self.player.remove_queued(idx)
                await self.ts.send_channel_message(
                    f"已移除: {removed['title']}"
                )
            else:
                await self.ts.send_channel_message(f"序号无效。")
        except ValueError:
            await self.ts.send_channel_message("用法: !queue remove <序号>")

    async def _queue_clear(self, sender: str) -> None:
        count = await self.player.clear_queue()
        await self.ts.send_channel_message(f"{sender} 清空了播放队列（{count} 首）。")

    async def _queue_move(self, from_str: str, to_str: str) -> None:
        try:
            fr = int(from_str) - 1
            to = int(to_str) - 1
            q = self.player.queue
            if 0 <= fr < len(q) and 0 <= to < len(q):
                item = await self.player.move_queued(fr, to)
                await self.ts.send_channel_message(
                    f"已移动: {item['title']} -> 位置 {to + 1}"
                )
            else:
                await self.ts.send_channel_message("序号无效。")
        except ValueError:
            await self.ts.send_channel_message("用法: !queue move <序号> <目标位置>")

    # ── 移动 ──────────────────────────────────────────────────────

    async def _cmd_move(self, sender: str, args: str) -> None:
        if not args:
            await self.ts.send_channel_message("用法: !move <频道名>")
            return
        if not self.listener:
            await self.ts.send_channel_message("移动功能不可用。")
            return
        await self.player.stop()
        ok = await self.listener.move_to_channel(args)
        if ok:
            await self.ts.send_channel_message(f"{sender} 移动到 {args}。")
        else:
            await self.ts.send_channel_message(f"频道未找到: {args}")

    # ── 网络统计 ──────────────────────────────────────────────────

    async def _cmd_netstats(self, sender: str, _: str) -> None:
        try:
            server_result = await self.ts.get("serverinfo")
            server = server_result.get("body", [{}])[0]

            cid = getattr(self.ts, "_channel_id", None)
            if cid is None:
                cid = await self.ts.find_channel_id(os.getenv("TS_CHANNEL", ""))
            channel = {}
            if cid is not None:
                channel_result = await self.ts.get("channelinfo", {"cid": cid})
                channel = channel_result.get("body", [{}])[0]

            ping = float(server.get("virtualserver_total_ping") or 0)
            loss = float(server.get("virtualserver_total_packetloss_total") or 0)
            speech_loss = float(server.get("virtualserver_total_packetloss_speech") or 0)
            sent = int(server.get("connection_bandwidth_sent_last_second_total") or 0)
            codec = {4: "Opus Voice", 5: "Opus Music"}.get(
                int(channel.get("channel_codec") or -1),
                f"codec {channel.get('channel_codec', '?')}",
            )
            quality = channel.get("channel_codec_quality", "?")
            await self.ts.send_channel_message(
                f"服务端视角: ping {ping:.1f}ms | 总丢包 {loss:.3f}% | "
                f"语音丢包 {speech_loss:.3f}% | 发出 {sent / 1024:.1f} KiB/s | "
                f"频道 {codec} q{quality} | 本机音频欠载 {self.player.output_underflows} 次。"
                "若只有某位听众碎音，请让其在 TS 连接信息里查看入站 Speech 丢包。"
            )
        except Exception as e:
            await self.ts.send_channel_message(f"获取统计失败: {e}")

    # ── 帮助 ──────────────────────────────────────────────────────

    async def _cmd_help(self, sender: str, args: str) -> None:
        category = args.strip().lower()
        aliases = {
            "播放": "play", "搜索": "play", "play": "play", "search": "play",
            "控制": "control", "播放控制": "control", "control": "control",
            "队列": "queue", "queue": "queue",
            "工具": "tools", "状态": "tools", "tools": "tools", "system": "tools",
        }

        if not category:
            body = (
                "| 分类 | 常用指令 |\n"
                "| --- | --- |\n"
                "| 播放搜索 | `!play` `!search` `!pick` |\n"
                "| 播放控制 | `!pause` `!skip` `!seek` |\n"
                "| 队列管理 | `!queue` `!shuffle` |\n"
                "| 状态工具 | `!lyric` `!cache` `!vip` |\n"
                "\n---\n"
                "查看详情：`!help 播放` · `!help 控制` · `!help 队列` · `!help 工具`\n"
                "*命令前缀支持 `!`、`！` 和 `/`。*"
            )
            cards = render_markdown_cards(body, title=":information_source: MusicBot 帮助")
        elif aliases.get(category) == "play":
            body = (
                "| 指令 | 功能 |\n"
                "| --- | --- |\n"
                "| `!play <词/URL/BV/AV/SS/EP/MD/歌单>` | 智能识别播放 |\n"
                "| `!bili <BV/AV/SS/EP/MD> [all/p2]` | B站视频、剧集与多P |\n"
                "| `!search <词> [netease/tencent/bili] [页]` | 搜索音乐/B站 |\n"
                "| `!page <next/prev/N>` | 搜索结果翻页 |\n"
                "| `!pick <序号/all>` | 选择结果或整单加入 |\n"
                "| `!playlist <链接/ID>` | 网易云歌单 |\n"
                "| `!daily [all/loop/off/status]` | 网易云日推 / 无限续播 |\n"
                "| `!local [关键词]` | 本地音乐 |"
            )
            cards = render_markdown_cards(body, title=":headphones: 播放与搜索")
        elif aliases.get(category) == "control":
            body = (
                "| 指令 | 功能 |\n"
                "| --- | --- |\n"
                "| `!pause` / `!resume` | 暂停 / 继续 |\n"
                "| `!skip` / `!stop` | 跳过 / 停止 |\n"
                "| `!status` / `!np` | 当前播放状态 |\n"
                "| `!seek <秒/mm:ss>` | 跳转进度 |\n"
                "| `!forward [秒]` / `!back [秒]` | 快进 / 后退 |\n"
                "| `!vol <0-100>` | 调整音量 |"
            )
            cards = render_markdown_cards(body, title=":arrow_forward: 播放控制")
        elif aliases.get(category) == "queue":
            body = (
                "| 指令 | 功能 |\n"
                "| --- | --- |\n"
                "| `!queue` | 查看当前与待播队列 |\n"
                "| `!queue remove <N>` | 移除第 N 首 |\n"
                "| `!queue move <N> <M>` | 调整歌曲位置 |\n"
                "| `!queue clear` | 清空待播队列 |\n"
                "| `!queue shuffle` | 立即打乱队列 |\n"
                "| `!shuffle [on/off/once/status]` | 随机模式 |"
            )
            cards = render_markdown_cards(body, title=":repeat: 队列管理")
        elif aliases.get(category) == "tools":
            body = (
                "| 指令 | 功能 |\n"
                "| --- | --- |\n"
                "| `!lyric` | 手动显示完整分页歌词 |\n"
                "| `!lyric auto <on/off/status>` | 随播放进度自动翻页 |\n"
                "| `!cache` | 缓存统计 |\n"
                "| `!cache clear bili/other/all` | 清理缓存 |\n"
                "| `!vip` | 音源会员状态 |\n"
                "| `!like` / `!unlike` | 收藏/取消收藏当前网易云歌曲 |\n"
                "| `!netstats` | 丢包与频道音频模式 |\n"
                "| `!move <频道>` | 移动机器人 |"
            )
            cards = render_markdown_cards(body, title=":wrench: 状态与工具")
        else:
            cards = render_markdown_cards(
                "可用分类：`播放`、`控制`、`队列`、`工具`",
                title=":warning: 未知帮助分类",
            )

        for card in cards:
            await self.ts.send_channel_message(card)

    # ── Helper ────────────────────────────────────────────────────

    def _make_progress_cb(self):
        last_sent = [0]

        async def on_progress(pct: int) -> None:
            if pct - last_sent[0] >= 25 or pct == 100:
                last_sent[0] = pct
                await self.ts.send_channel_message(f"下载进度: {pct}%")

        return on_progress
