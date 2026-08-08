"""
NetEase Cloud Music and QQ Music support.

NetEase:
  - Search: direct HTTP to /api/search/get (pyncm cloudsearch is broken)
  - Track URL: pyncm GetTrackAudio (still works)
  - Lyrics: pyncm GetTrackLyrics (still works)
  - VIP: set NETEASE_MUSIC_U cookie to unlock 320kbps/FLAC

QQ Music:
  - Search: direct HTTP to c.y.qq.com/soso/fcgi-bin/client_search_cp
  - Track URL: u.y.qq.com/cgi-bin/musicu.fcg (vkey API)
"""

import asyncio
import hashlib
import logging
import os
import random
import re
from dataclasses import dataclass

import aiohttp

log = logging.getLogger(__name__)

_HTTP_TIMEOUT = aiohttp.ClientTimeout(total=20, connect=8, sock_read=15)

# ── Shared data class ──────────────────────────────────────────────


@dataclass
class TrackInfo:
    id: str
    name: str
    artist: str
    source: str  # 'netease' or 'tencent'
    url_id: str = ""  # ID used for URL fetching (may differ from id)
    album: str = ""
    duration: int = 0  # seconds
    pic_url: str = ""
    requires_vip: bool = False
    playable: bool = True

    def display(self) -> str:
        mins, secs = divmod(self.duration, 60)
        badge = " [VIP]" if self.requires_vip else ""
        return f"{self.name} - {self.artist} ({mins}:{secs:02d}){badge}"


# ── NetEase Cloud Music ────────────────────────────────────────────

_NETEASE_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    'Referer': 'https://music.163.com/',
}

_netease_vip_checked: bool = False
_netease_vip_active: bool = False


def _get_music_u() -> str | None:
    """Get MUSIC_U cookie from environment."""
    val = os.getenv('NETEASE_MUSIC_U', '').strip()
    return val if val else None


def _init_netease_session():
    """Inject MUSIC_U cookie into pyncm session if available.

    Must be called from a thread (pyncm is sync).
    """
    music_u = _get_music_u()
    if not music_u:
        return

    try:
        from pyncm import apis
        sess = apis.GetCurrentSession()
        # Set MUSIC_U cookie for music.163.com
        sess.cookies.set('MUSIC_U', music_u, domain='.music.163.com')
        log.debug("NetEase: MUSIC_U cookie injected into pyncm session")
    except Exception as e:
        log.warning("NetEase: failed to inject MUSIC_U: %s", e)


async def check_netease_vip() -> bool:
    """Check if MUSIC_U is valid and user has VIP.

    Validates by testing if the cookie unlocks higher bitrate audio.
    """
    global _netease_vip_checked, _netease_vip_active
    if _netease_vip_checked:
        return _netease_vip_active

    _netease_vip_checked = True
    music_u = _get_music_u()
    if not music_u:
        log.info("NetEase: guest mode (no NETEASE_MUSIC_U configured)")
        _netease_vip_active = False
        return False

    try:
        loop = asyncio.get_running_loop()

        def _check():
            _init_netease_session()
            from pyncm.apis.track import GetTrackAudio
            # Test with a known track — check if we get higher than free quality
            # Free: 128kbps, VIP: 192/320kbps, SVIP: lossless
            result = GetTrackAudio('1901371647')  # known VIP track
            data = result.get('data', [])
            if data:
                br = data[0].get('br', 0)
                url = data[0].get('url', '')
                if url and br > 128000:
                    return True, f"{br//1000}kbps"
                elif url:
                    return False, f"{br//1000}kbps (cookie valid, not VIP)"
            return False, "no data"

        is_vip, info = await loop.run_in_executor(None, _check)

        _netease_vip_active = is_vip
        if is_vip:
            log.info("NetEase: VIP confirmed (%s), FLAC/320kbps unlocked", info)
        else:
            log.info("NetEase: cookie valid but not VIP (%s), using standard quality", info)
        return is_vip
    except Exception as e:
        log.warning("NetEase: MUSIC_U validation failed: %s, using guest mode", e)
        _netease_vip_active = False
        return False


async def search_netease(query: str, page: int = 1, count: int = 10) -> list[TrackInfo]:
    """Search Netease Cloud Music via direct API. Returns list of TrackInfo."""
    offset = (page - 1) * count

    # Build headers with MUSIC_U cookie if available
    headers = dict(_NETEASE_HEADERS)
    music_u = _get_music_u()
    if music_u:
        headers['Cookie'] = f'MUSIC_U={music_u}'

    async with aiohttp.ClientSession(timeout=_HTTP_TIMEOUT) as session:
        data = {
            's': query,
            'type': '1',
            'limit': str(count),
            'offset': str(offset),
        }
        async with session.post(
            'https://music.163.com/api/search/get',
            data=data,
            headers=headers,
        ) as resp:
            resp.raise_for_status()
            result = await resp.json(content_type=None)

    if result.get('code') != 200:
        raise ValueError(f"网易云搜索失败 (code={result.get('code')})")

    songs = result.get('result', {}).get('songs', [])
    tracks = []
    for s in songs:
        artists = '/'.join([a.get('name', '') for a in s.get('artists', [])])
        album_name = s.get('album', {}).get('name', '')
        duration_ms = s.get('duration', 0)
        tracks.append(TrackInfo(
            id=str(s['id']),
            name=s.get('name', 'Unknown'),
            artist=artists or 'Unknown',
            source='netease',
            url_id=str(s['id']),
            album=album_name,
            duration=duration_ms // 1000,
            requires_vip=s.get('fee') in (1, 4),
            playable=not bool(s.get('noCopyrightRcmd')),
        ))
    return tracks


# ── Playlist support ───────────────────────────────────────────────

_PLAYLIST_RE = re.compile(
    r'music\.163\.com/(?:#/?|api/)?playlist[/?].*?id=(\d+)|'
    r'music\.163\.com/(?:#/?|m/)?playlist/(\d+)|'
    r'id=(\d+)',
    re.IGNORECASE,
)

_SHARE_RE = re.compile(r'id=(\d+)', re.IGNORECASE)


def is_netease_playlist(text: str) -> bool:
    """Check if text is a NetEase playlist URL or share link."""
    text = text.strip()
    if '163cn.tv' in text:
        return True
    if 'music.163.com' in text and ('playlist' in text or 'my/m' in text):
        return True
    if 'music.163.com' in text and 'id=' in text:
        return True
    # Share link format: https://music.163.com/playlist?id=xxxxx
    # Or: https://y.music.163.com/m/playlist?id=xxxxx
    return False


async def extract_playlist_id(text: str) -> str | None:
    """Extract a playlist ID, following current NetEase short share links."""
    text = text.strip()
    if text.isdigit():
        return text
    playlist_id = _extract_playlist_id(text)
    if playlist_id:
        return playlist_id

    url_match = re.search(r'https?://[^\s]+', text)
    if not url_match:
        return None
    url = url_match.group(0).rstrip('。，,）)]')
    if '163cn.tv' not in url:
        return None
    try:
        async with aiohttp.ClientSession(timeout=_HTTP_TIMEOUT) as session:
            async with session.get(url, headers=_NETEASE_HEADERS, allow_redirects=True) as resp:
                final_url = str(resp.url)
                body = await resp.text(errors='ignore')
        return _extract_playlist_id(final_url) or _extract_playlist_id(body)
    except Exception as exc:
        log.warning("NetEase short playlist link failed: %s", exc)
        return None


def _extract_playlist_id(text: str) -> str | None:
    """Extract playlist ID from URL."""
    m = _PLAYLIST_RE.search(text)
    if m:
        for g in m.groups():
            if g:
                return g
    # Fallback: find any number after id=
    m = _SHARE_RE.search(text)
    if m:
        return m.group(1)
    return None


async def get_playlist_tracks(playlist_id: str, limit: int = 100) -> tuple[str, list[TrackInfo]]:
    """Get tracks from a NetEase playlist.

    Returns (playlist_name, list[TrackInfo]).
    """
    headers = dict(_NETEASE_HEADERS)
    music_u = _get_music_u()
    if music_u:
        headers['Cookie'] = f'MUSIC_U={music_u}'

    async with aiohttp.ClientSession(timeout=_HTTP_TIMEOUT) as session:
        async with session.post(
            'https://music.163.com/api/v6/playlist/detail',
            data={'id': playlist_id, 'n': '100000'},
            headers=headers,
        ) as resp:
            resp.raise_for_status()
            result = await resp.json(content_type=None)

    if result.get('code') != 200:
        raise ValueError(f"获取歌单失败 (code={result.get('code')})")

    playlist = result.get('playlist', {})
    name = playlist.get('name', 'Unknown')
    raw_tracks = playlist.get('tracks', [])

    tracks = []
    for s in raw_tracks[:limit]:
        artists = '/'.join([a.get('name', '') for a in s.get('ar', [])])
        album_name = s.get('al', {}).get('name', '')
        duration_ms = s.get('dt', 0)
        tracks.append(TrackInfo(
            id=str(s['id']),
            name=s.get('name', 'Unknown'),
            artist=artists or 'Unknown',
            source='netease',
            url_id=str(s['id']),
            album=album_name,
            duration=duration_ms // 1000,
            requires_vip=s.get('fee') in (1, 4),
            playable=not bool(s.get('noCopyrightRcmd')),
        ))

    return name, tracks


async def get_url_netease(track_id: str) -> str:
    """Get a fresh NetEase playback URL with two independent fallbacks."""

    def _get_with_pyncm():
        _init_netease_session()
        from pyncm.apis.track import GetTrackAudio

        # Some accounts receive ``url: null`` for lossless even though the
        # standard stream is available, so explicitly walk down the ladder.
        for quality in ('lossless', 'higher', 'standard'):
            result = GetTrackAudio([track_id], quality=quality)
            if not isinstance(result, dict):
                continue
            data = result.get('data') or []
            if data and data[0].get('url'):
                br = int(data[0].get('br') or 0)
                return data[0]['url'], br
        return None, 0

    try:
        url, bitrate = await asyncio.wait_for(
            asyncio.to_thread(_get_with_pyncm), timeout=20
        )
        if url:
            log.info("NetEase audio via weapi: %dkbps", bitrate // 1000)
            return url
    except Exception as exc:
        log.warning("NetEase pyncm URL lookup failed, using legacy API: %s", exc)

    headers = dict(_NETEASE_HEADERS)
    music_u = _get_music_u()
    if music_u:
        headers['Cookie'] = f'MUSIC_U={music_u}'
    try:
        async with aiohttp.ClientSession(timeout=_HTTP_TIMEOUT) as session:
            async with session.post(
                'https://music.163.com/api/song/enhance/player/url',
                data={'ids': f'[{track_id}]', 'br': '320000'},
                headers=headers,
            ) as resp:
                resp.raise_for_status()
                result = await resp.json(content_type=None)
        data = result.get('data') or []
        if data and data[0].get('url'):
            bitrate = int(data[0].get('br') or 0)
            log.info("NetEase audio via legacy API: %dkbps", bitrate // 1000)
            return data[0]['url']
    except Exception as exc:
        log.warning("NetEase legacy URL lookup failed: %s", exc)

    raise ValueError(f"无法获取网易云播放链接 (id={track_id})，可能需要 VIP、Cookie 更新或存在地区限制")


async def get_lyric_netease(track_id: str) -> str:
    """Get lyrics for a Netease track. Returns LRC format text."""
    loop = asyncio.get_running_loop()

    def _get():
        _init_netease_session()
        from pyncm.apis.track import GetTrackLyrics
        result = GetTrackLyrics(track_id)
        lrc = result.get('lrc', {}).get('lyric', '')
        return lrc

    return await loop.run_in_executor(None, _get)


# ── QQ Music ────────────────────────────────────────────────────────

_QQ_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15',
    'Referer': 'https://y.qq.com/',
}


def _qq_auth() -> tuple[str, str]:
    """Return optional QQ Music cookie and numeric uin from the environment."""
    cookie = os.getenv('QQ_MUSIC_COOKIE', os.getenv('QQ_COOKIE', '')).strip()
    uin = os.getenv('QQ_MUSIC_UIN', '').strip()
    if not uin and cookie:
        match = re.search(r'(?:^|;\s*)(?:uin|wxuin)=o?(\d+)', cookie)
        if match:
            uin = match.group(1)
    return cookie, (uin or '0')


async def search_tencent(query: str, page: int = 1, count: int = 10) -> list[TrackInfo]:
    """Search QQ Music via direct API. Returns list of TrackInfo."""
    headers = dict(_QQ_HEADERS)
    qq_cookie, _ = _qq_auth()
    if qq_cookie:
        headers['Cookie'] = qq_cookie
    async with aiohttp.ClientSession(timeout=_HTTP_TIMEOUT) as session:
        params = {
            'w': query,
            'format': 'json',
            'p': page,
            'n': count,
            'cr': 1,
        }
        async with session.get(
            'https://c.y.qq.com/soso/fcgi-bin/client_search_cp',
            params=params,
            headers=headers,
        ) as resp:
            resp.raise_for_status()
            data = await resp.json(content_type=None)

    songs = data.get('data', {}).get('song', {}).get('list', [])
    tracks = []
    for s in songs:
        artist_names = '/'.join([a.get('name', '') for a in s.get('singer', [])])
        duration = s.get('interval', 0)
        mid = s.get('songmid', '')
        album_name = s.get('albumname', '')
        pay = s.get('pay') or {}
        tracks.append(TrackInfo(
            id=str(s.get('songid', '')),
            name=s.get('songname', 'Unknown'),
            artist=artist_names or 'Unknown',
            source='tencent',
            url_id=mid,
            album=album_name,
            duration=duration,
            requires_vip=bool(pay.get('payplay')),
            playable=bool(s.get('stream', 1)),
        ))
    return tracks


async def get_url_tencent(track_mid: str) -> str:
    """Get playback URL for a QQ Music track by its mid.

    Uses the vkey API. Some songs require VIP and will return empty purl.
    """
    cookie, uin = _qq_auth()
    headers = dict(_QQ_HEADERS)
    if cookie:
        headers['Cookie'] = cookie

    # Ask high-to-low quality.  QQ's endpoint requires one filename per
    # request; batching several variants can return result=104003 for all.
    candidates = [
        ('F000', 'flac'),
        ('M800', 'mp3'),
        ('M500', 'mp3'),
        ('C400', 'm4a'),
    ]
    async with aiohttp.ClientSession(timeout=_HTTP_TIMEOUT) as session:
        for prefix, extension in candidates:
            guid = hashlib.md5(str(random.random()).encode()).hexdigest()[:10]
            filename = f'{prefix}{track_mid}.{extension}'
            login = 1 if uin != '0' else 0
            payload = {
                'req_0': {
                    'module': 'vkey.GetVkeyServer',
                    'method': 'CgiGetVkey',
                    'param': {
                        'guid': guid,
                        'songmid': [track_mid],
                        'filename': [filename],
                        'songtype': [0],
                        'uin': uin,
                        'loginflag': login,
                        'platform': '20',
                    },
                },
                'loginUin': uin,
                'comm': {
                    'uin': uin,
                    'format': 'json',
                    'ct': 24,
                    'cv': 0,
                },
            }
            async with session.post(
                'https://u.y.qq.com/cgi-bin/musicu.fcg',
                json=payload,
                headers=headers,
            ) as resp:
                resp.raise_for_status()
                data = await resp.json(content_type=None)

            req_data = data.get('req_0', {}).get('data', {})
            sip = req_data.get('sip') or []
            midurlinfo = req_data.get('midurlinfo') or []
            if midurlinfo:
                purl = midurlinfo[0].get('purl', '')
                if purl and sip:
                    # A purl can still point to a removed CDN object.  Probe a
                    # tiny byte range so users get an immediate useful error
                    # instead of an FFmpeg failure after the track reaches the
                    # front of the queue.
                    for base_url in sip:
                        url = base_url + purl
                        try:
                            probe_headers = dict(headers)
                            probe_headers['Range'] = 'bytes=0-1'
                            async with session.get(
                                url,
                                headers=probe_headers,
                                allow_redirects=True,
                            ) as probe:
                                await probe.content.read(2)
                                if probe.status in (200, 206):
                                    log.info("QQ Music audio: %s", filename)
                                    return url
                        except (aiohttp.ClientError, asyncio.TimeoutError):
                            continue

    raise ValueError(
        f"无法获取QQ音乐播放链接 (mid={track_mid})，该歌曲可能需要 VIP、QQ Cookie 或受版权限制"
    )


# ── Unified interface ──────────────────────────────────────────────


async def search_music(query: str, source: str = 'netease', page: int = 1, count: int = 10) -> list[TrackInfo]:
    """Unified search interface. source: 'netease' or 'tencent'."""
    if source == 'netease':
        return await search_netease(query, page, count)
    elif source == 'tencent':
        return await search_tencent(query, page, count)
    else:
        raise ValueError(f"不支持的音乐源: {source}")


async def get_url(track: TrackInfo) -> str:
    """Get playback URL for a track."""
    if track.source == 'netease':
        return await get_url_netease(track.url_id or track.id)
    elif track.source == 'tencent':
        return await get_url_tencent(track.url_id or track.id)
    else:
        raise ValueError(f"不支持的音乐源: {track.source}")


async def get_url_by_source(source: str, source_id: str) -> str:
    """Resolve a fresh URL from the minimal metadata stored in the queue."""
    if source == 'netease':
        return await get_url_netease(source_id)
    if source == 'tencent':
        return await get_url_tencent(source_id)
    raise ValueError(f"不支持的音乐源: {source}")
