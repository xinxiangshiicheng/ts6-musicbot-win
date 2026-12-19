"""
Bilibili audio extraction via direct API calls.

yt-dlp is unreliable with Bilibili (HTTP 412), so we use the Bilibili API directly.
Flow: parse BV/AV → view API (get cid) → playurl API (DASH audio) → download → ffmpeg convert.

Supports BV/AV, bangumi SS/EP, full bilibili.com URLs, short links, and
multi-part videos (分P).

VIP support:
  Set BILI_SESSDATA env var to unlock Hi-Res/FLAC/Dolby audio (requires 大会员).
  Without it, guest mode still works with AAC 131kbps.
"""

import asyncio
import hashlib
import html
import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import aiohttp

from audio.resolver import CACHE_ROOT

log = logging.getLogger(__name__)

# ── URL patterns ────────────────────────────────────────────────────
_BV_RE = re.compile(r'BV[a-zA-Z0-9]{10}', re.IGNORECASE)
_AV_RE = re.compile(r'av\d+', re.IGNORECASE)
_SS_RE = re.compile(r'(?<![a-zA-Z])ss(\d+)', re.IGNORECASE)
_EP_RE = re.compile(r'(?<![a-zA-Z])ep(\d+)', re.IGNORECASE)
_MD_RE = re.compile(r'(?<![a-zA-Z])md(\d+)', re.IGNORECASE)

_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                  '(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
    'Referer': 'https://www.bilibili.com/',
}

# API endpoints
_API_VIEW = 'https://api.bilibili.com/x/web-interface/view'
_API_PLAYURL = 'https://api.bilibili.com/x/player/playurl'
_API_PLAYURL_WBI = 'https://api.bilibili.com/x/player/wbi/playurl'
_API_PGC_SEASON = 'https://api.bilibili.com/pgc/view/web/season'
_API_PGC_PLAYURL = 'https://api.bilibili.com/pgc/player/web/playurl'
_API_PGC_MEDIA = 'https://api.bilibili.com/pgc/review/user'
_API_SEARCH = 'https://api.bilibili.com/x/web-interface/wbi/search/type'

_WBI_MIXIN_TABLE = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
)
_wbi_key: str | None = None
_wbi_key_time = 0.0

# VIP cookie — loaded lazily
_sessdata: str | None = None
_sessdata_checked: bool = False
_vip_active: bool = False

# Audio quality ID descriptions for logging
_AUDIO_QUALITY = {
    30216: 'AAC 64kbps',
    30232: 'AAC 128kbps',
    30280: 'AAC 192kbps',
    30251: 'FLAC 无损',
    30250: 'Dolby Audio',
    30252: 'Dolby Atmos',
}


@dataclass
class BilibiliSearchResult:
    bvid: str
    aid: int
    title: str
    author: str
    duration: int
    play: int
    pubdate: int
    description: str = ''
    pic: str = ''

    @property
    def webpage_url(self) -> str:
        return f"https://www.bilibili.com/video/{self.bvid}"

    @property
    def published_date(self) -> str:
        if not self.pubdate:
            return '未知日期'
        return datetime.fromtimestamp(self.pubdate).strftime('%Y-%m-%d')


def _parse_bilibili_duration(value) -> int:
    if isinstance(value, (int, float)):
        return max(0, int(value))
    parts = str(value or '0').split(':')
    try:
        total = 0
        for part in parts:
            total = total * 60 + int(part)
        return max(0, total)
    except ValueError:
        return 0


def _plain_bilibili_text(value) -> str:
    return html.unescape(re.sub(r'<[^>]+>', '', str(value or ''))).strip()


def _get_sessdata() -> str | None:
    """Get SESSDATA from environment, cached."""
    global _sessdata
    if _sessdata is None:
        val = os.getenv('BILI_SESSDATA', '').strip()
        if val:
            _sessdata = val
    return _sessdata


def _build_session() -> aiohttp.ClientSession:
    """Build aiohttp session with or without SESSDATA cookie."""
    sessdata = _get_sessdata()
    if sessdata:
        jar = aiohttp.CookieJar()
        cookies = {'SESSDATA': sessdata}
        return aiohttp.ClientSession(cookie_jar=jar, cookies=cookies)
    return aiohttp.ClientSession()


def _get_headers_with_cookie() -> dict:
    """Get headers, optionally with SESSDATA cookie."""
    headers = dict(_HEADERS)
    sessdata = _get_sessdata()
    if sessdata:
        headers['Cookie'] = f'SESSDATA={sessdata}'
    return headers


async def check_vip_status(session: aiohttp.ClientSession) -> bool:
    """Check if SESSDATA is valid and user has VIP.

    Returns True if VIP features are available.
    """
    global _vip_active, _sessdata_checked
    if _sessdata_checked:
        return _vip_active

    sessdata = _get_sessdata()
    if not sessdata:
        _sessdata_checked = True
        log.info("Bilibili: 访客模式（未配置 BILI_SESSDATA）")
        _vip_active = False
        return False

    try:
        # Verify cookie by calling nav API
        async with session.get(
            'https://api.bilibili.com/x/web-interface/nav',
            headers=_get_headers_with_cookie(),
        ) as resp:
            data = await resp.json()

        if data.get('code') == 0:
            _sessdata_checked = True
            info = data.get('data', {})
            uname = info.get('uname', '?')
            vip_type = info.get('vipType', 0)
            is_vip = vip_type >= 2  # 2 = 大会员
            _vip_active = is_vip
            if is_vip:
                log.info("Bilibili: 大会员登录成功 (%s)，Hi-Res/FLAC 已解锁", uname)
            else:
                log.info("Bilibili: 已登录 (%s)，非大会员，使用普通音质", uname)
            return is_vip
        else:
            _sessdata_checked = True
            log.warning("Bilibili: SESSDATA 无效 (code=%s)，使用访客模式",
                        data.get('code'))
            _vip_active = False
            return False
    except Exception as e:
        # A DNS/network outage says nothing about cookie validity.  Leave the
        # result retryable so the next Bilibili command can recover VIP quality
        # without requiring another bot restart.
        _sessdata_checked = False
        log.warning("Bilibili: 验证 SESSDATA 暂时失败: %s，稍后自动重试", e)
        _vip_active = False
        return False


async def report_bilibili_play(track: dict, played_seconds: int) -> bool:
    """Report actual playback progress to the logged-in Bilibili account."""
    sessdata = _get_sessdata()
    aid = int(track.get('_aid') or 0)
    cid = int(track.get('_cid') or 0)
    if not sessdata or not aid or not cid or played_seconds <= 0:
        return False

    duration = max(played_seconds, int(track.get('duration') or 0))
    ep_id = int(track.get('_ep_id') or 0)
    season_id = int(track.get('_season_id') or 0)
    csrf = os.getenv('BILI_BILI_JCT', os.getenv('BILI_JCT', '')).strip()
    data = {
        'aid': aid,
        'bvid': track.get('_bvid') or '',
        'cid': cid,
        'played_time': played_seconds,
        'realtime': played_seconds,
        'real_played_time': played_seconds,
        'video_duration': duration,
        'last_play_progress_time': played_seconds,
        'max_play_progress_time': played_seconds,
        'start_ts': max(0, int(__import__('time').time()) - played_seconds),
        'type': 4 if ep_id else 3,
        'dt': 2,
        'play_type': 4,
        'csrf': csrf,
    }
    if ep_id:
        data['epid'] = ep_id
    if season_id:
        data['sid'] = season_id
    headers = _get_headers_with_cookie()
    headers['Referer'] = str(track.get('webpage_url') or _HEADERS['Referer'])
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                'https://api.bilibili.com/x/click-interface/web/heartbeat',
                data=data,
                headers=headers,
            ) as resp:
                result = await resp.json(content_type=None)
        ok = result.get('code') == 0
        if not ok:
            log.warning("Bilibili history report rejected: %s", result)
        return ok
    except Exception as exc:
        log.warning("Bilibili history report failed: %s", exc)
        return False


async def get_bilibili_history(limit: int = 30) -> list[dict]:
    """Return the logged-in account's latest server-side viewing records."""
    if not _get_sessdata():
        raise ValueError("未配置 BILI_SESSDATA")
    async with _build_session() as session:
        data = await _api_get(
            session,
            'https://api.bilibili.com/x/web-interface/history/cursor',
            {'ps': max(1, min(30, int(limit))), 'type': 'all'},
        )
    return data.get('list') or []


def is_bilibili_input(text: str) -> bool:
    """Check if text is a supported Bilibili media ID or URL."""
    text = text.strip()
    if any(pattern.search(text) for pattern in (_BV_RE, _AV_RE, _SS_RE, _EP_RE, _MD_RE)):
        return True
    if 'bilibili.com' in text and ('/video/' in text or '/bangumi/play/' in text):
        return True
    if 'b23.tv' in text:
        return True
    return False


async def _api_get(session: aiohttp.ClientSession, url: str,
                   params: dict, *, use_cookie: bool = True) -> dict:
    """Make a GET request to Bilibili API with proper headers and optional cookie."""
    headers = _get_headers_with_cookie() if use_cookie else dict(_HEADERS)
    log.debug("Bilibili API: %s params=%s", url.split('/')[-1], {k: v for k, v in params.items() if k != 'bvid'})
    async with session.get(url, params=params, headers=headers) as resp:
        try:
            data = await resp.json(content_type=None)
        except Exception as exc:
            body = await resp.text(errors='ignore')
            raise ValueError(
                f"Bilibili API HTTP {resp.status}: {body[:100] or 'empty response'}"
            ) from exc
    code = data.get('code')
    if code != 0:
        msg = data.get('message', 'unknown')
        log.error("Bilibili API error: code=%s msg=%s url=%s", code, msg, url)
        raise ValueError(f"Bilibili API error: {msg} (code={code})")
    return data.get('data') or data.get('result') or {}


async def _sign_wbi(session: aiohttp.ClientSession, params: dict) -> dict:
    """Sign WBI parameters using the current rotating public image keys."""
    global _wbi_key, _wbi_key_time
    if not _wbi_key or time.time() - _wbi_key_time > 3600:
        nav = await _api_get(
            session, 'https://api.bilibili.com/x/web-interface/nav', {}
        )
        wbi_img = nav.get('wbi_img') or {}
        img_key = Path(urlsplit(wbi_img.get('img_url') or '').path).stem
        sub_key = Path(urlsplit(wbi_img.get('sub_url') or '').path).stem
        lookup = img_key + sub_key
        if len(lookup) < 64:
            raise ValueError("Bilibili WBI 密钥缺失")
        _wbi_key = ''.join(lookup[i] for i in _WBI_MIXIN_TABLE)[:32]
        _wbi_key_time = time.time()

    signed = {**params, 'wts': int(time.time())}
    signed = {
        key: ''.join(ch for ch in str(value) if ch not in "!'()*")
        for key, value in sorted(signed.items())
    }
    query = urlencode(signed)
    signed['w_rid'] = hashlib.md5(f'{query}{_wbi_key}'.encode()).hexdigest()
    return signed


async def search_bilibili(query: str, page: int = 1,
                           count: int = 5) -> list[BilibiliSearchResult]:
    """Search Bilibili videos with the same WBI endpoint used by the web UI."""
    query = query.strip()
    if not query:
        return []
    page = max(1, int(page))
    count = max(1, min(20, int(count)))
    params = {
        'search_type': 'video',
        'keyword': query,
        'page': page,
        'page_size': count,
        'order': 'totalrank',
    }
    async with _build_session() as session:
        signed = await _sign_wbi(session, params)
        data = await _api_get(session, _API_SEARCH, signed)

    results = []
    for item in data.get('result') or []:
        bvid = str(item.get('bvid') or '')
        if not bvid:
            continue
        raw_play = item.get('play') or 0
        try:
            play = int(raw_play)
        except (TypeError, ValueError):
            play = 0
        results.append(BilibiliSearchResult(
            bvid=bvid,
            aid=int(item.get('aid') or 0),
            title=_plain_bilibili_text(item.get('title')),
            author=_plain_bilibili_text(item.get('author')) or '未知UP主',
            duration=_parse_bilibili_duration(item.get('duration')),
            play=play,
            pubdate=int(item.get('pubdate') or 0),
            description=_plain_bilibili_text(item.get('description')),
            pic=str(item.get('pic') or ''),
        ))
    return results


async def _expand_short_url(session: aiohttp.ClientSession, text: str) -> str:
    """Expand a b23.tv share URL before parsing its media identifier."""
    if 'b23.tv' not in text.lower():
        return text
    match = re.search(r'https?://b23\.tv/[^\s]+', text, re.IGNORECASE)
    if not match:
        return text
    async with session.get(
        match.group(0), headers=_HEADERS, allow_redirects=True
    ) as resp:
        return str(resp.url)


async def _get_video_info(session: aiohttp.ClientSession,
                          text: str) -> dict:
    """Get video metadata from the view API.

    Returns dict with: bvid, aid, title, duration, cid, pages, owner.
    """
    text = (await _expand_short_url(session, text.strip())).strip()

    ss_match = _SS_RE.search(text)
    ep_match = _EP_RE.search(text)
    md_match = _MD_RE.search(text)
    if ss_match or ep_match or md_match:
        if md_match:
            media_result = await _api_get(
                session, _API_PGC_MEDIA, {'media_id': md_match.group(1)}
            )
            media = media_result.get('media') or {}
            lookup_key = 'season_id'
            lookup_id = str(media.get('season_id') or '')
            if not lookup_id:
                raise ValueError(f"Bilibili 无法从 md{md_match.group(1)} 解析剧集")
        else:
            lookup_key = 'ep_id' if ep_match else 'season_id'
            lookup_id = (ep_match or ss_match).group(1)
        season = await _api_get(
            session, _API_PGC_SEASON, {lookup_key: lookup_id}
        )
        episodes = season.get('episodes') or []
        if not episodes:
            raise ValueError(f"Bilibili 剧集为空: {lookup_key}={lookup_id}")

        if ep_match:
            selected = next(
                (ep for ep in episodes if str(ep.get('id') or ep.get('ep_id')) == lookup_id),
                None,
            )
            if selected is None:
                raise ValueError(f"Bilibili 未找到剧集 ep{lookup_id}")
        else:
            selected = episodes[0]

        season_title = season.get('title') or '番剧'

        def episode_title(ep: dict) -> str:
            short = str(ep.get('title') or '').strip()
            long = str(ep.get('long_title') or '').strip()
            detail = ' - '.join(part for part in (short, long) if part)
            return f"{season_title} | {detail}" if detail else season_title

        pages = []
        for index, ep in enumerate(episodes, 1):
            ep_id = int(ep.get('id') or ep.get('ep_id') or 0)
            pages.append({
                'page': index,
                'part': episode_title(ep),
                'cid': int(ep['cid']),
                'duration': int(ep.get('duration') or 0) // 1000,
                'bvid': ep.get('bvid') or '',
                'aid': int(ep.get('aid') or 0),
                'ep_id': ep_id,
                'season_id': int(
                    season.get('season_id')
                    or (lookup_id if lookup_key == 'season_id' else 0)
                ),
                'play_url': ep.get('share_url') or ep.get('link') or f"https://www.bilibili.com/bangumi/play/ep{ep_id}",
            })

        selected_ep_id = int(selected.get('id') or selected.get('ep_id') or 0)
        return {
            'bvid': selected.get('bvid') or '',
            'aid': int(selected.get('aid') or 0),
            'title': episode_title(selected),
            'duration': int(selected.get('duration') or 0) // 1000,
            'cid': int(selected['cid']),
            'pages': pages,
            'owner': season_title,
            'pic': selected.get('cover') or season.get('cover') or '',
            'is_pgc': True,
            'ep_id': selected_ep_id,
            'season_id': int(season.get('season_id') or 0),
            'webpage_url': selected.get('share_url') or selected.get('link') or f"https://www.bilibili.com/bangumi/play/ep{selected_ep_id}",
        }
    params = {}

    bv_match = _BV_RE.search(text)
    av_match = _AV_RE.search(text)

    if bv_match:
        params['bvid'] = bv_match.group(0)
    elif av_match:
        params['aid'] = av_match.group(0).replace('av', '')
    else:
        raise ValueError(f"无法识别 Bilibili 视频 ID: {text}")

    data = await _api_get(session, _API_VIEW, params)

    return {
        'bvid': data['bvid'],
        'aid': data['aid'],
        'title': data['title'],
        'duration': data['duration'],
        'cid': data['cid'],
        'pages': data.get('pages', []),
        'owner': data.get('owner', {}).get('name', ''),
        'pic': data.get('pic', ''),
        'is_pgc': False,
        'ep_id': 0,
        'season_id': 0,
        'webpage_url': f"https://www.bilibili.com/video/{data['bvid']}",
    }


async def _get_audio_url(session: aiohttp.ClientSession,
                          info: dict, cid: int) -> str:
    """Get the best audio stream URL via the playurl API.

    With SESSDATA (大会员): tries Hi-Res/FLAC/Dolby first.
    Without SESSDATA: best available AAC (up to 128kbps).
    """
    is_vip = await check_vip_status(session)
    sessdata = _get_sessdata()

    # Try with Hi-Res fnval first (requires SESSDATA + VIP), fall back to basic
    fnval_to_try = [16]  # basic DASH always works
    if is_vip and sessdata:
        fnval_to_try = [4048, 16]  # current DASH + Hi-Res/Dolby, then basic

    data = None
    for fnval in fnval_to_try:
        params = {
            'cid': cid,
            'fnval': fnval,
            'fnver': 0,
            'fourk': 1,
            'qn': 127,
        }
        if info.get('is_pgc'):
            params['avid'] = info['aid']
            params['ep_id'] = info.get('ep_id')
            endpoint = _API_PGC_PLAYURL
        else:
            params['bvid'] = info['bvid']
            # The legacy endpoint currently returns HTTP 412 for valid logged-in
            # accounts. WBI is accepted for the same stream even without a WBI
            # signature, so it is the primary endpoint now.
            endpoint = _API_PLAYURL_WBI
            params = await _sign_wbi(session, params)
        try:
            data = await _api_get(session, endpoint, params)
            break
        except ValueError as logged_error:
            log.warning("Bilibili logged playurl failed, retrying as guest: %s", logged_error)
            try:
                data = await _api_get(session, endpoint, params, use_cookie=False)
                break
            except ValueError:
                if not info.get('is_pgc'):
                    try:
                        data = await _api_get(
                            session, _API_PLAYURL, params, use_cookie=False
                        )
                        break
                    except ValueError:
                        pass
                if fnval != fnval_to_try[-1]:
                    continue
                raise logged_error

    if data is None:
        raise ValueError("无法获取音频流（所有格式尝试均失败）")

    dash = data.get('dash')
    if not dash:
        raise ValueError("未获取到 DASH 音频流（可能需要登录或地区限制）")

    # Collect all available audio streams
    audio_streams = dash.get('audio', [])
    if not audio_streams:
        raise ValueError("该视频没有可用的音频流")

    # Check for Hi-Res FLAC
    flac = dash.get('flac')
    if flac and flac.get('audio'):
        log.info("Bilibili: 使用 Hi-Res FLAC 无损音质")
        return flac['audio']['baseUrl']

    # Check for Dolby Audio
    dolby = dash.get('dolby', {})
    dolby_audio = dolby.get('audio')
    if dolby_audio and dolby.get('type', 0) > 0:
        best_dolby = dolby_audio[0]
        log.info("Bilibili: 使用 Dolby Audio (%s)", best_dolby.get('codecs', '?'))
        return best_dolby['baseUrl']

    # Pick highest bandwidth AAC stream
    best = max(audio_streams, key=lambda s: s.get('bandwidth', 0))
    quality_name = _AUDIO_QUALITY.get(best.get('id'), f"AAC {best.get('bandwidth', 0) // 1024}kbps")
    log.info("Bilibili: 使用 %s (id=%s)", quality_name, best.get('id'))
    return best['baseUrl']


async def _download_audio(session: aiohttp.ClientSession,
                          audio_url: str, output_path: str) -> str:
    """Download audio stream and convert to mp3 via ffmpeg.

    Uses FFmpeg to stream-convert directly from the URL (no intermediate file).
    Returns the final mp3 file path.
    """
    mp3_path = output_path + '.mp3'

    # Build cookie header for download if SESSDATA is available
    cookie_header = ''
    sessdata = _get_sessdata()
    if sessdata:
        cookie_header = f'Cookie: SESSDATA={sessdata}\r\n'

    result = await asyncio.to_thread(
        subprocess.run,
        ['ffmpeg', '-y', '-nostdin',
         '-headers', f'Referer: https://www.bilibili.com/\r\nUser-Agent: Mozilla/5.0\r\n{cookie_header}',
         '-i', audio_url,
         '-acodec', 'libmp3lame', '-q:a', '2',
         '-loglevel', 'warning',
         mp3_path],
        capture_output=True, text=True,
    )

    if result.returncode != 0:
        log.warning("FFmpeg stream failed, falling back to download+convert")
        return await _download_audio_fallback(session, audio_url, output_path)

    if not os.path.exists(mp3_path) or os.path.getsize(mp3_path) < 1024:
        return await _download_audio_fallback(session, audio_url, output_path)

    log.info("Converted to mp3: %s (%d bytes)", mp3_path, os.path.getsize(mp3_path))
    return mp3_path


async def _download_audio_fallback(session: aiohttp.ClientSession,
                                   audio_url: str, output_path: str) -> str:
    """Fallback: download m4s then convert to mp3."""
    m4s_path = output_path + '.m4s'

    async with session.get(audio_url, headers=_get_headers_with_cookie()) as resp:
        if resp.status != 200:
            raise ValueError(f"下载音频失败: HTTP {resp.status}")
        with open(m4s_path, 'wb') as f:
            async for chunk in resp.content.iter_chunked(65536):
                f.write(chunk)

    size = os.path.getsize(m4s_path)
    if size < 1024:
        os.remove(m4s_path)
        raise ValueError(f"下载的音频文件太小 ({size} bytes)，可能已过期")

    log.info("Downloaded %d bytes, converting to mp3...", size)

    mp3_path = output_path + '.mp3'
    result = await asyncio.to_thread(
        subprocess.run,
        ['ffmpeg', '-y', '-nostdin', '-i', m4s_path,
         '-acodec', 'libmp3lame', '-q:a', '2',
         '-loglevel', 'warning',
         mp3_path],
        capture_output=True, text=True,
    )

    try:
        os.remove(m4s_path)
    except OSError:
        pass

    if result.returncode != 0:
        raise ValueError(f"ffmpeg 转换失败: {result.stderr[:200]}")

    if not os.path.exists(mp3_path):
        raise ValueError("ffmpeg 转换后未生成文件")

    return mp3_path


async def resolve_bilibili(text: str) -> dict:
    """Resolve a Bilibili input to track metadata.

    Returns dict with: url, title, duration, webpage_url, uploader, source.
    """
    async with _build_session() as session:
        info = await _get_video_info(session, text)

        text_stripped = text.strip()
        page_match = re.search(r'[?&]p=(\d+)', text_stripped)
        page_num = int(page_match.group(1)) if page_match else 1

        cid = info['cid']
        title = info['title']

        if page_num > 1 and info['pages']:
            for p in info['pages']:
                if p.get('page') == page_num:
                    cid = p['cid']
                    title = p.get('part', title)
                    break

        audio_url = await _get_audio_url(session, info, cid)

    return {
        'url': audio_url,
        'title': title,
        'duration': info['duration'],
        'webpage_url': info['webpage_url'],
        'uploader': info['owner'],
        'source': 'bilibili',
        '_bvid': info['bvid'],
        '_aid': info['aid'],
        '_cid': cid,
        '_ep_id': info.get('ep_id', 0),
        '_season_id': info.get('season_id', 0),
    }


async def get_bilibili_pages(text: str) -> list[dict]:
    """Get all pages (parts) of a Bilibili video.

    Returns list of dicts with: page, part, cid, duration, bvid.
    """
    async with _build_session() as session:
        info = await _get_video_info(session, text)

    pages = info.get('pages', [])
    result = []
    for p in pages:
        item = {
            'page': p.get('page', 1),
            'part': p.get('part', f"P{p.get('page', 1)}"),
            'cid': p['cid'],
            'duration': p.get('duration', 0),
            'bvid': p.get('bvid') or info['bvid'],
            'aid': p.get('aid') or info['aid'],
            'title': info['title'],
            'uploader': info['owner'],
            'ep_id': p.get('ep_id', 0),
            'season_id': p.get('season_id', 0),
            'play_url': p.get('play_url') or f"https://www.bilibili.com/video/{info['bvid']}?p={p.get('page', 1)}",
        }
        result.append(item)
    return result


async def download_bilibili(text: str, progress_cb=None) -> tuple[dict, str]:
    """Download Bilibili audio to local cache.

    Returns (track_info, local_path).
    """
    cache_dir = os.path.join(str(CACHE_ROOT), 'bilibili')
    os.makedirs(cache_dir, exist_ok=True)

    async with _build_session() as session:
        info = await _get_video_info(session, text)

        text_stripped = text.strip()
        page_match = re.search(r'[?&]p=(\d+)', text_stripped)
        page_num = int(page_match.group(1)) if page_match else 1

        cid = info['cid']
        title = info['title']
        duration = info['duration']

        if page_num > 1 and info['pages']:
            for p in info['pages']:
                if p.get('page') == page_num:
                    cid = p['cid']
                    title = p.get('part', title)
                    duration = p.get('duration', duration)
                    break

        # Canonical key makes BV/AV/full URL inputs for the same part converge.
        uid = hashlib.md5(f"{info['bvid']}:{cid}".encode()).hexdigest()[:12]
        legacy_uid = hashlib.md5(text.strip().encode()).hexdigest()[:12]
        output_base = os.path.join(cache_dir, uid)
        candidates = [Path(output_base + '.mp3')]
        candidates.extend(Path(cache_dir).glob(legacy_uid + '*.mp3'))
        cached = next((p for p in candidates if p.is_file() and p.stat().st_size >= 1024), None)

        if cached:
            local_path = str(cached)
            audio_url = ''
            log.info("Bilibili cache hit: %s", local_path)
        else:
            if progress_cb:
                await progress_cb(10)
            audio_url = await _get_audio_url(session, info, cid)
            if progress_cb:
                await progress_cb(25)
            local_path = await _download_audio(session, audio_url, output_base)

        if progress_cb:
            await progress_cb(100)

    track = {
        'url': audio_url,
        'title': title,
        'duration': duration,
        'webpage_url': info['webpage_url'],
        'uploader': info['owner'],
        'source': 'bilibili',
        'local_path': local_path,
        '_bvid': info['bvid'],
        '_aid': info['aid'],
        '_cid': cid,
        '_ep_id': info.get('ep_id', 0),
        '_season_id': info.get('season_id', 0),
    }
    return track, local_path
