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
import html
import hashlib
import json
import logging
import os
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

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
    album_id: str = ""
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
        artists = '/'.join(
            str(a.get('name') or '') for a in (s.get('artists') or [])
            if isinstance(a, dict) and a.get('name')
        )
        album = s.get('album') or {}
        album_name = album.get('name') or ''
        duration_ms = s.get('duration', 0)
        tracks.append(TrackInfo(
            id=str(s['id']),
            name=s.get('name') or 'Unknown',
            artist=artists or 'Unknown',
            source='netease',
            url_id=str(s['id']),
            album=album_name,
            album_id=str(s.get('album', {}).get('id') or ''),
            duration=duration_ms // 1000,
            requires_vip=s.get('fee') in (1, 4),
            playable=not bool(s.get('noCopyrightRcmd')),
        ))
    return tracks


# ── NetEase URL classification / playlist support ─────────────────

_URL_RE = re.compile(r'https?://[^\s<>"\']+', re.IGNORECASE)
_NETEASE_KINDS = ('song', 'playlist', 'album', 'artist', 'djradio', 'program')


def _first_url(text: str) -> str | None:
    match = _URL_RE.search(text)
    if not match:
        return None
    return html.unescape(match.group(0)).rstrip('。，,；;！!？?）)]}')


def classify_netease_input(text: str) -> tuple[str, str | None] | None:
    """Classify a full NetEase URL without making a network request.

    Returns ``(kind, id)`` where kind is song/playlist/album/etc., or
    ``('short', None)`` for a 163cn.tv link which must be resolved first.
    Unrelated text and bare numeric IDs return ``None`` so ``!play 1`` can
    continue to mean a local/search selection instead of a NetEase song.
    """
    url = _first_url(text.strip())
    if not url:
        return None
    parsed = urlsplit(url)
    host = (parsed.hostname or '').lower().rstrip('.')
    if host == '163cn.tv' or host.endswith('.163cn.tv'):
        return ('short', None)
    if host != 'music.163.com' and not host.endswith('.music.163.com'):
        return None

    fragment_path, _, fragment_query = parsed.fragment.partition('?')
    route = f"{parsed.path}/{fragment_path}".lower()
    query = parse_qs(parsed.query, keep_blank_values=True)
    fragment_params = parse_qs(fragment_query, keep_blank_values=True)
    identifier = (query.get('id') or fragment_params.get('id') or [None])[0]

    for kind in _NETEASE_KINDS:
        if not re.search(rf'/(?:m/)?{kind}(?:/|$)', route):
            continue
        path_match = re.search(rf'/(?:m/)?{kind}/(\d+)(?:/|$)', route)
        if path_match:
            identifier = path_match.group(1)
        if identifier and str(identifier).isdigit():
            return kind, str(identifier)
        return kind, None
    return ('unknown', str(identifier) if identifier and str(identifier).isdigit() else None)


async def resolve_netease_input(text: str) -> tuple[str, str | None] | None:
    """Classify a NetEase URL, following 163cn.tv share redirects when needed."""
    result = classify_netease_input(text)
    if result != ('short', None):
        return result

    short_url = _first_url(text)
    if not short_url:
        return None
    try:
        async with aiohttp.ClientSession(timeout=_HTTP_TIMEOUT) as session:
            async with session.get(
                short_url,
                headers=_NETEASE_HEADERS,
                allow_redirects=True,
            ) as resp:
                final_url = str(resp.url)
                body = html.unescape(await resp.text(errors='ignore'))
        resolved = classify_netease_input(final_url)
        if resolved and resolved[0] not in ('short', 'unknown'):
            return resolved
        for candidate in _URL_RE.findall(body):
            resolved = classify_netease_input(candidate)
            if resolved and resolved[0] not in ('short', 'unknown'):
                return resolved
    except Exception as exc:
        log.warning("NetEase short share link failed: %s", exc)
    return ('short', None)


def is_netease_playlist(text: str) -> bool:
    """Return True only for an unambiguous full NetEase playlist URL."""
    result = classify_netease_input(text)
    return bool(result and result[0] == 'playlist' and result[1])


def is_netease_song(text: str) -> bool:
    """Return True only for an unambiguous full NetEase song URL."""
    result = classify_netease_input(text)
    return bool(result and result[0] == 'song' and result[1])


async def extract_playlist_id(text: str) -> str | None:
    """Extract a playlist ID, following current NetEase short share links."""
    text = text.strip()
    if text.isdigit():
        return text
    result = await resolve_netease_input(text)
    if result and result[0] == 'playlist':
        return result[1]
    return None


async def extract_song_id(text: str) -> str | None:
    """Extract a song ID from a full or short NetEase song link."""
    result = await resolve_netease_input(text)
    if result and result[0] == 'song':
        return result[1]
    return None


def _extract_playlist_id(text: str) -> str | None:
    """Extract a playlist ID from an unambiguous full URL (no redirects)."""
    result = classify_netease_input(text)
    return result[1] if result and result[0] == 'playlist' else None


def _extract_song_id(text: str) -> str | None:
    """Extract a song ID from an unambiguous full URL (no redirects)."""
    result = classify_netease_input(text)
    return result[1] if result and result[0] == 'song' else None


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

    playlist = result.get('playlist') or {}
    name = playlist.get('name') or 'Unknown'
    raw_tracks = playlist.get('tracks') or []
    track_ids = [
        str(item.get('id')) for item in (playlist.get('trackIds') or [])
        if item.get('id') is not None
    ][:max(1, limit)]

    # Large playlists often embed only the first 20 track objects even though
    # ``trackIds`` contains the complete list. Fetch missing metadata in
    # bounded batches and then restore the playlist's original ordering.
    embedded = {
        str(song.get('id')): song for song in raw_tracks
        if isinstance(song, dict) and song.get('id')
    }
    missing = [
        track_id for track_id in track_ids
        if track_id not in embedded or not embedded[track_id].get('name')
    ]
    if missing:
        def _fetch_missing() -> list[dict]:
            _init_netease_session()
            from pyncm.apis.track import GetTrackDetail

            fetched: list[dict] = []
            for offset in range(0, len(missing), 200):
                response = GetTrackDetail(missing[offset:offset + 200])
                if not isinstance(response, dict) or response.get('code') != 200:
                    code = response.get('code') if isinstance(response, dict) else '?'
                    raise ValueError(
                        f"补全歌单曲目失败 (code={code})"
                    )
                fetched.extend(response.get('songs') or [])
            return fetched

        for song in await asyncio.to_thread(_fetch_missing):
            if isinstance(song, dict) and song.get('id') is not None:
                embedded[str(song['id'])] = song

    if track_ids:
        raw_tracks = [embedded[track_id] for track_id in track_ids if track_id in embedded]
    else:
        raw_tracks = raw_tracks[:limit]

    tracks = []
    for s in raw_tracks[:limit]:
        artists = '/'.join(
            str(a.get('name') or '') for a in (s.get('ar') or [])
            if isinstance(a, dict) and a.get('name')
        )
        album = s.get('al') or {}
        album_name = album.get('name') or ''
        duration_ms = s.get('dt') or 0
        tracks.append(TrackInfo(
            id=str(s['id']),
            name=s.get('name') or 'Unknown',
            artist=artists or 'Unknown',
            source='netease',
            url_id=str(s['id']),
            album=album_name,
            album_id=str(s.get('al', {}).get('id') or ''),
            duration=duration_ms // 1000,
            requires_vip=s.get('fee') in (1, 4),
            playable=not bool(s.get('noCopyrightRcmd')),
        ))

    return name, tracks


async def get_daily_recommendations(limit: int = 30) -> tuple[str, list[TrackInfo]]:
    """Return the logged-in account's daily song recommendations."""
    music_u = _get_music_u()
    if not music_u:
        raise ValueError("未配置 NETEASE_MUSIC_U，无法获取个人日推")

    headers = dict(_NETEASE_HEADERS)
    headers['Cookie'] = f'MUSIC_U={music_u}'
    async with aiohttp.ClientSession(timeout=_HTTP_TIMEOUT) as session:
        async with session.get(
            'https://music.163.com/api/v3/discovery/recommend/songs',
            headers=headers,
        ) as resp:
            resp.raise_for_status()
            result = await resp.json(content_type=None)

    if result.get('code') != 200:
        raise ValueError(f"获取网易云日推失败 (code={result.get('code')})")
    songs = (result.get('data') or {}).get('dailySongs') or result.get('recommend') or []
    tracks = [_track_info_from_netease_song(song) for song in songs[:max(1, limit)]]
    return "每日推荐", tracks


async def _report_netease_ncbl(payload: dict) -> bool:
    """Upload desktop-client PLV/PLD records through the bundled Node helper."""
    helper = Path(__file__).resolve().parents[2] / 'scripts' / 'netease_scrobble.js'
    if not helper.is_file():
        return False
    process = await asyncio.create_subprocess_exec(
        'node', str(helper),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(
        process.communicate(json.dumps(payload, ensure_ascii=False).encode('utf-8')),
        timeout=20,
    )
    if process.returncode != 0:
        log.warning(
            "NetEase NCBL helper failed: %s",
            stderr.decode('utf-8', errors='replace')[:300],
        )
        return False
    try:
        result = json.loads(stdout.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        log.warning("NetEase NCBL helper returned invalid output")
        return False
    return result.get('code') == 200


async def _report_netease_legacy(track_id: str, played_seconds: int,
                                 source_id: str = "") -> bool:
    """Fallback for installations where the desktop log helper is unavailable."""
    if not _get_music_u() or played_seconds <= 0:
        return False

    def _report():
        _init_netease_session()
        from pyncm.apis import WeapiCryptoRequest

        @WeapiCryptoRequest
        def _weblog(log_entry):
            return '/api/feedback/weblog', {
                'logs': json.dumps([log_entry]),
            }

        common = {
            'id': int(track_id),
            'type': 'song',
            'mainsite': '1',
            'mainsiteWeb': '1',
            'content': f'id={source_id}',
        }
        start_result = _weblog({'action': 'startplay', 'json': common})
        play_result = _weblog({'action': 'play', 'json': {
            'download': 0,
            'end': 'playend',
            'id': int(track_id),
            'sourceId': source_id,
            'time': int(played_seconds),
            'type': 'song',
            'wifi': 0,
            'source': 'list',
            'mainsite': '1',
            'mainsiteWeb': '1',
            'content': f'id={source_id}',
        }})
        return {'startplay': start_result, 'play': play_result}

    try:
        result = await asyncio.wait_for(asyncio.to_thread(_report), timeout=15)
        ok = (
            isinstance(result, dict)
            and all(
                isinstance(item, dict) and item.get('code') == 200
                for item in result.values()
            )
        )
        if not ok:
            log.warning("NetEase history report rejected: %s", result)
        return ok
    except Exception as exc:
        log.warning("NetEase history report failed: %s", exc)
        return False


async def report_netease_play(track_id: str, played_seconds: int,
                              source_id: str = "", *, title: str = "",
                              artist: str = "", duration: int = 0) -> bool:
    """Report a real play with exact seconds, including cached playback.

    The primary path uses the current desktop client's PLV/PLD record shape. The
    older weblog endpoint remains a compatibility fallback.
    """
    music_u = _get_music_u()
    if not music_u or played_seconds <= 0:
        return False
    payload = {
        'id': str(track_id),
        'time': int(played_seconds),
        'total': max(int(duration or 0), int(played_seconds)),
        'sourceid': str(source_id or track_id),
        'source': 'list',
        'name': title,
        'artist': artist,
        'cookie': f'MUSIC_U={music_u}',
    }
    ncbl_ok = False
    try:
        ncbl_ok = await _report_netease_ncbl(payload)
    except Exception as exc:
        log.warning("NetEase NCBL history report failed: %s", exc)
    legacy_ok = await _report_netease_legacy(track_id, played_seconds, source_id)
    return ncbl_ok or legacy_ok


async def get_netease_recent(limit: int = 100) -> list[dict]:
    """Query the logged-in account's server-side recent song list."""
    if not _get_music_u():
        raise ValueError("未配置 NETEASE_MUSIC_U")

    def _get():
        _init_netease_session()
        from pyncm.apis import WeapiCryptoRequest

        @WeapiCryptoRequest
        def _recent():
            return '/api/play-record/song/list', {'limit': max(1, min(limit, 500))}

        return _recent()

    result = await asyncio.wait_for(asyncio.to_thread(_get), timeout=20)
    if not isinstance(result, dict) or result.get('code') != 200:
        raise ValueError(f"查询网易云最近播放失败: {result}")
    data = result.get('data') or {}
    return data.get('list') or []


async def like_netease(track_id: str, like: bool = True) -> bool:
    """Add/remove a song from the logged-in account's liked-song list."""
    if not _get_music_u():
        raise ValueError("未配置 NETEASE_MUSIC_U，无法收藏")
    track_id = str(track_id).strip()
    if not track_id.isdigit():
        raise ValueError("无效的网易云歌曲 ID")

    def _like():
        _init_netease_session()
        from pyncm import Crypto, apis
        from pyncm.apis import WeapiCryptoRequest

        session = apis.GetCurrentSession()
        account = session.get(
            'https://music.163.com/api/nuser/account/get', timeout=15
        ).json()
        uid = int((account.get('profile') or {}).get('userId') or 0)
        if not uid:
            raise ValueError("网易云登录状态无效")
        cookies = {
            'MUSIC_U': _get_music_u(),
            'os': 'pc',
            'appver': '3.1.35',
            'versioncode': '205293',
            'channel': 'netease',
            'requestId': f'{int(time.time() * 1000)}_0233',
        }
        plain = {
            'trackId': int(track_id),
            'userid': uid,
            'like': bool(like),
            'header': cookies,
        }
        encrypted = Crypto.EapiCrypto('/api/song/like', json.dumps(plain))
        response = session.post(
            'https://interface.music.163.com/eapi/song/like',
            headers={
                **session.headers,
                'User-Agent': 'Mozilla/5.0 NeteaseMusicDesktop/3.1.35',
            },
            cookies=cookies,
            data=encrypted,
            timeout=15,
        ).json()
        if response.get('code') != 200:
            return response, False

        @WeapiCryptoRequest
        def _liked_ids():
            return '/api/song/like/get', {'uid': uid}

        ids = {str(item) for item in (_liked_ids().get('ids') or [])}
        return response, (track_id in ids) == bool(like)

    result = await asyncio.wait_for(asyncio.to_thread(_like), timeout=20)
    response, verified = result
    if not verified:
        log.warning("NetEase like verification failed: %s", response)
    return bool(verified)


def _track_info_from_netease_song(song: dict) -> TrackInfo:
    """Normalize modern (ar/al/dt) and legacy (artists/album/duration) data."""
    track_id = str(song.get('id') or '')
    if not track_id:
        raise ValueError('网易云单曲详情缺少歌曲 ID')
    raw_artists = song.get('ar') or song.get('artists') or []
    artists = '/'.join(
        str(a.get('name') or '') for a in raw_artists
        if isinstance(a, dict) and a.get('name')
    )
    raw_album = song.get('al') or song.get('album') or {}
    duration_ms = int(song.get('dt') or song.get('duration') or 0)
    return TrackInfo(
        id=track_id,
        name=song.get('name') or 'Unknown',
        artist=artists or 'Unknown',
        source='netease',
        url_id=track_id,
        album=raw_album.get('name') or '',
        album_id=str(raw_album.get('id') or ''),
        duration=duration_ms // 1000,
        requires_vip=song.get('fee') in (1, 4),
        playable=not bool(song.get('noCopyrightRcmd')),
    )


async def get_netease_track(track_id: str) -> TrackInfo:
    """Fetch one NetEase song's metadata with pyncm and legacy HTTP fallback."""
    track_id = str(track_id).strip()
    if not track_id.isdigit():
        raise ValueError(f'无效的网易云单曲 ID: {track_id}')

    def _get_with_pyncm():
        _init_netease_session()
        from pyncm.apis.track import GetTrackDetail
        return GetTrackDetail([track_id])

    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(_get_with_pyncm), timeout=20
        )
        songs = result.get('songs') or [] if isinstance(result, dict) else []
        if songs:
            return _track_info_from_netease_song(songs[0])
    except Exception as exc:
        log.warning('NetEase pyncm detail failed, using legacy API: %s', exc)

    headers = dict(_NETEASE_HEADERS)
    music_u = _get_music_u()
    if music_u:
        headers['Cookie'] = f'MUSIC_U={music_u}'
    try:
        async with aiohttp.ClientSession(timeout=_HTTP_TIMEOUT) as session:
            async with session.get(
                'https://music.163.com/api/song/detail/',
                params={'ids': json.dumps([int(track_id)])},
                headers=headers,
            ) as resp:
                resp.raise_for_status()
                result = await resp.json(content_type=None)
        songs = result.get('songs') or []
        if songs:
            return _track_info_from_netease_song(songs[0])
    except Exception as exc:
        log.warning('NetEase legacy detail failed: %s', exc)

    raise ValueError(f'无法获取网易云单曲详情 (id={track_id})')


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


async def get_lyric_netease_bundle(track_id: str) -> dict[str, str]:
    """Get original, translated and romanized NetEase LRC tracks."""
    loop = asyncio.get_running_loop()

    def _get():
        _init_netease_session()
        from pyncm.apis import WeapiCryptoRequest

        @WeapiCryptoRequest
        def _lyrics():
            # rv=-1 is required for romalrc; older wrappers only requested
            # original and translated lyrics and therefore always hid it.
            return '/weapi/song/lyric', {
                'id': str(track_id), 'lv': -1, 'tv': -1, 'rv': -1,
            }

        result = _lyrics()
        return {
            'lrc': (result.get('lrc') or {}).get('lyric', ''),
            'translation': (result.get('tlyric') or {}).get('lyric', ''),
            'romanization': (result.get('romalrc') or {}).get('lyric', ''),
        }

    return await loop.run_in_executor(None, _get)


async def get_lyric_netease(track_id: str) -> str:
    """Backward-compatible original LRC-only helper."""
    return (await get_lyric_netease_bundle(track_id)).get('lrc', '')


# ── QQ Music ────────────────────────────────────────────────────────

_QQ_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15',
    'Referer': 'https://y.qq.com/',
}


def classify_tencent_input(text: str) -> tuple[str, str | None] | None:
    """Classify supported QQ Music URLs without accepting lookalike hosts."""
    url = _first_url(text.strip())
    if not url:
        return None
    parsed = urlsplit(url)
    host = (parsed.hostname or '').lower().rstrip('.')
    if host != 'y.qq.com' and not host.endswith('.y.qq.com'):
        return None

    params = parse_qs(parsed.query, keep_blank_values=True)
    mid = (params.get('songmid') or params.get('mid') or [None])[0]
    path_match = re.search(
        r'/songDetail/([A-Za-z0-9]+)(?:/|$)', parsed.path, re.IGNORECASE
    )
    if path_match:
        mid = path_match.group(1)
    if mid and re.fullmatch(r'[A-Za-z0-9]+', str(mid)):
        return ('song', str(mid))
    if 'songdetail' in parsed.path.lower() or 'playsong' in parsed.path.lower():
        return ('song', None)
    return ('unknown', None)


async def get_tencent_track(track_mid: str) -> TrackInfo:
    """Fetch QQ Music metadata for a songmid used by songDetail URLs."""
    track_mid = str(track_mid).strip()
    if not re.fullmatch(r'[A-Za-z0-9]+', track_mid):
        raise ValueError(f'无效的 QQ 音乐 songmid: {track_mid}')
    headers = dict(_QQ_HEADERS)
    qq_cookie, _ = _qq_auth()
    if qq_cookie:
        headers['Cookie'] = qq_cookie
    async with aiohttp.ClientSession(timeout=_HTTP_TIMEOUT) as session:
        async with session.get(
            'https://c.y.qq.com/v8/fcg-bin/fcg_play_single_song.fcg',
            params={'songmid': track_mid, 'format': 'json'},
            headers=headers,
        ) as resp:
            resp.raise_for_status()
            result = await resp.json(content_type=None)
    songs = result.get('data') or []
    if result.get('code') != 0 or not songs:
        raise ValueError(f'无法获取 QQ 音乐单曲详情 (mid={track_mid})')
    song = songs[0]
    artists = '/'.join(
        artist.get('name', '') for artist in (song.get('singer') or [])
        if artist.get('name')
    )
    album = song.get('album') or {}
    pay = song.get('pay') or {}
    return TrackInfo(
        id=str(song.get('id') or track_mid),
        name=song.get('name') or song.get('title') or 'Unknown',
        artist=artists or 'Unknown',
        source='tencent',
        url_id=str(song.get('mid') or track_mid),
        album=album.get('name', ''),
        duration=int(song.get('interval') or 0),
        requires_vip=bool(pay.get('pay_play') or pay.get('payplay')),
        playable=bool(song.get('file') or song.get('stream', 1)),
    )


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
