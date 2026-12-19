"""Markdown presentation helpers for TeamSpeak chat messages."""

from __future__ import annotations

import os
import re


DEFAULT_MESSAGE_BYTES = 900
_PREFORMATTED_CARD_RE = re.compile(r"^\s*>\s*#{1,6}\s+")


def message_byte_limit() -> int:
    """Return a conservative TS message size, bounded to safe values."""
    try:
        configured = int(os.getenv("TS_MESSAGE_MAX_BYTES", str(DEFAULT_MESSAGE_BYTES)))
    except ValueError:
        configured = DEFAULT_MESSAGE_BYTES
    return max(256, min(900, configured))


def escape_markdown(value: object) -> str:
    """Escape inline Markdown metacharacters originating in track metadata."""
    text = str(value or "")
    return re.sub(r"([\\`*_[\]~+^])", r"\\\1", text)


def truncate_utf8(text: str, max_bytes: int) -> str:
    """Truncate text without cutting a UTF-8 character."""
    if len(text.encode("utf-8")) <= max_bytes:
        return text
    suffix = "…"
    budget = max(0, max_bytes - len(suffix.encode("utf-8")))
    chars: list[str] = []
    used = 0
    for char in text:
        size = len(char.encode("utf-8"))
        if used + size > budget:
            break
        chars.append(char)
        used += size
    return "".join(chars) + suffix


def _render_card(
    title: str,
    body_lines: list[str],
    meta_lines: list[str],
    page_label: str = "",
) -> str:
    heading = f"> ### {title}"
    if page_label:
        heading += f"  `{page_label}`"
    output = [heading]
    output.extend(f"> {line}" if line else ">" for line in meta_lines)
    output.append("> ---")
    output.extend(f"> {line}" if line else ">" for line in body_lines)
    return "\n".join(output)


def render_markdown_cards(
    body: str,
    *,
    title: str = ":notes: MusicBot",
    meta_lines: list[str] | None = None,
    max_bytes: int | None = None,
) -> list[str]:
    """Render one or more byte-safe blockquote cards.

    Pagination is calculated from the final Markdown representation, including
    blockquote prefixes, headings and metadata.  This prevents multibyte lyrics
    and long result lists from being truncated by TeamSpeak.
    """
    limit = max_bytes or message_byte_limit()
    title = truncate_utf8(title.strip() or ":notes: MusicBot", 120)
    metadata = [truncate_utf8(line, 220) for line in (meta_lines or [])]
    source_lines = body.splitlines() or [""]
    pages: list[list[str]] = []
    current: list[str] = []

    def fits(lines: list[str]) -> bool:
        # 999/999 reserves more page-number room than this bot will need.
        rendered = _render_card(title, lines, metadata, "999/999")
        return len(rendered.encode("utf-8")) <= limit

    for source_line in source_lines:
        pending = source_line
        while True:
            if fits(current + [pending]):
                current.append(pending)
                break

            if current:
                pages.append(current)
                current = []
                continue

            # A single physical line is too long. Split it character-by-
            # character while keeping valid UTF-8 and the full card overhead.
            piece = ""
            consumed = 0
            for char in pending:
                if piece and not fits([piece + char]):
                    break
                piece += char
                consumed += 1
            if not piece:
                # Metadata/title consumed nearly the entire configured limit.
                # Still make progress rather than looping forever.
                piece = pending[0]
                consumed = 1
            pages.append([piece])
            pending = pending[consumed:]
            if not pending:
                break

    if current:
        pages.append(current)
    if not pages:
        pages = [[""]]

    total = len(pages)
    return [
        _render_card(
            title,
            lines,
            metadata,
            f"{index}/{total}" if total > 1 else "",
        )
        for index, lines in enumerate(pages, start=1)
    ]


def render_markdown_block_cards(
    blocks: list[list[str]],
    *,
    title: str = ":notes: MusicBot",
    meta_lines: list[str] | None = None,
    max_bytes: int | None = None,
) -> list[tuple[list[int], str]]:
    """Render globally-numbered cards while keeping logical blocks together.

    The returned indices identify the source blocks placed on each card.  This
    is useful for timed lyrics: an original line and its romanization remain a
    unit, and the caller can derive page-turn timestamps from the exact same
    pagination which produced the visible cards.
    """
    limit = max_bytes or message_byte_limit()
    title = truncate_utf8(title.strip() or ":notes: MusicBot", 120)
    metadata = [truncate_utf8(line, 220) for line in (meta_lines or [])]

    def flatten(indices: list[int]) -> list[str]:
        return [line for index in indices for line in (blocks[index] or [""])]

    def fits(indices: list[int]) -> bool:
        rendered = _render_card(title, flatten(indices), metadata, "999/999")
        return len(rendered.encode("utf-8")) <= limit

    pages: list[list[int]] = []
    current: list[int] = []
    for index in range(len(blocks)):
        if fits(current + [index]):
            current.append(index)
            continue
        if current:
            pages.append(current)
            current = []
        if fits([index]):
            current = [index]
            continue

        # A pathological single block is larger than a TS message.  Keep its
        # source identity while truncating instead of silently splitting a
        # lyric/romanization pair into different timed pages.
        original = blocks[index] or [""]
        overhead = len(_render_card(title, [], metadata, "999/999").encode("utf-8"))
        budget = max(16, limit - overhead - 8)
        blocks[index] = [truncate_utf8(" / ".join(original), budget)]
        pages.append([index])

    if current:
        pages.append(current)
    if not pages:
        blocks[:] = [[""]]
        pages = [[0]]

    total = len(pages)
    return [
        (
            indices,
            _render_card(
                title,
                flatten(indices),
                metadata,
                f"{page}/{total}" if total > 1 else "",
            ),
        )
        for page, indices in enumerate(pages, 1)
    ]


def _card_title(message: str) -> str:
    stripped = message.strip()
    lowered = stripped.lower()
    if stripped.startswith("用法:") or stripped.startswith("用法："):
        return ":bulb: 使用方法"
    if stripped.startswith("MusicBot 已启动"):
        return ":rocket: MusicBot"
    if stripped.startswith(("[歌单]", "[本地]", "[网易云]", "[QQ音乐]", "搜索结果")):
        return ":mag: 音乐列表"
    if stripped.startswith(("正在播放:", "播放队列")):
        return ":notes: 播放队列"
    if stripped.startswith(("正在", "搜索 ", "下载进度")):
        return ":hourglass_flowing_sand: 处理中"
    if stripped.startswith(("状态:", "状态：", "服务端视角:")):
        return ":bar_chart: 当前状态"
    if stripped.startswith("VIP 状态"):
        return ":crown: VIP 状态"
    if stripped.startswith("远程歌曲缓存"):
        return ":floppy_disk: 缓存管理"
    if re.match(r"^\[\d+\]", stripped) or stripped.startswith("已加入"):
        return ":inbox_tray: 已加入队列"
    if stripped.startswith(("已", "随机播放")):
        return ":white_check_mark: 完成"
    warning_words = (
        "失败", "无法", "未找到", "没有", "为空", "无效", "不可用",
        "当前没有", "当前已停止", "暂不支持", "请输入", "请先",
    )
    if any(word in stripped for word in warning_words) or "error" in lowered:
        return ":warning: 提示"
    return ":notes: MusicBot"


def _enhance_body(message: str) -> str:
    """Apply lightweight Markdown semantics without changing message meaning."""
    lines = message.strip().splitlines()
    if not lines:
        return ""

    if lines[0].startswith(("用法:", "用法：")):
        command = re.split(r"[:：]", lines[0], maxsplit=1)[1].strip()
        lines[0] = f"`{command}`"

    labels = {
        "状态", "曲目", "待播队列", "音量", "Bilibili", "网易云",
        "B站", "其他", "合计", "清理", "正在播放", "随机播放",
    }
    enhanced: list[str] = []
    for line in lines:
        match = re.match(r"^([^:：]{1,12})[:：]\s*(.+)$", line)
        if match and match.group(1) in labels:
            enhanced.append(f"- **{match.group(1)}：** {match.group(2)}")
        else:
            enhanced.append(line)
    return "\n".join(enhanced)


def build_message_cards(message: str, max_bytes: int | None = None) -> list[str]:
    """Turn a normal bot reply into one or more styled TS Markdown cards."""
    text = str(message or "").strip()
    if _PREFORMATTED_CARD_RE.match(text):
        # Bespoke cards (currently lyrics) already account for their full size.
        if len(text.encode("utf-8")) <= (max_bytes or message_byte_limit()):
            return [text]
    return render_markdown_cards(
        _enhance_body(text),
        title=_card_title(text),
        max_bytes=max_bytes,
    )
