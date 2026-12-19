"""
Local music file playback support.

Scans a designated folder for audio files and provides playback.
Supported formats: mp3, flac, ape, wav, ogg, m4a, wma, aac, opus.

Usage:
  !local              - List all available local files
  !local <keyword>    - Search local files by name
  !play <filename>    - Play a local file by name or number from !local list
"""

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

# Supported audio formats
AUDIO_EXTENSIONS = {
    '.mp3', '.flac', '.ape', '.wav', '.ogg', '.m4a',
    '.wma', '.aac', '.opus', '.wv', '.tta', '.tak',
}

# Default music directory (configurable via env)
MUSIC_DIR = os.getenv('LOCAL_MUSIC_DIR', './music')


@dataclass
class LocalTrack:
    """Represents a local audio file."""
    path: str
    filename: str
    title: str
    artist: str
    album: str
    duration: float  # seconds
    format: str

    def display(self) -> str:
        mins, secs = divmod(int(self.duration), 60)
        if self.artist:
            return f"{self.title} - {self.artist} ({mins}:{secs:02d})"
        return f"{self.title} ({mins}:{secs:02d})"

    def to_track_dict(self) -> dict:
        """Convert to the standard track dict format used by AudioPlayer."""
        return {
            'url': self.path,
            'title': self.title,
            'duration': int(self.duration),
            'webpage_url': '',
            'uploader': self.artist,
            'source': 'local',
            'local_path': self.path,
            '_is_local': True,
        }


def _read_metadata(filepath: str) -> dict:
    """Read audio metadata using mutagen. Falls back to filename."""
    ext = os.path.splitext(filepath)[1].lower()
    filename = os.path.basename(filepath)
    name_no_ext = os.path.splitext(filename)[0]

    meta = {
        'title': name_no_ext,
        'artist': '',
        'album': '',
        'duration': 0.0,
        'format': ext.lstrip('.'),
    }

    try:
        import mutagen
        audio = mutagen.File(filepath)
        if audio is not None:
            meta['duration'] = audio.info.length if audio.info else 0

            # Try common tag formats
            tags = audio.tags
            if tags:
                # ID3 (mp3)
                if hasattr(tags, 'get'):
                    for key, tag_keys in [
                        ('title', ['TIT2', '\xa9nam', 'TITLE', 'title']),
                        ('artist', ['TPE1', '\xa9ART', 'ARTIST', 'artist', 'PERFORMER']),
                        ('album', ['TALB', '\xa9alb', 'ALBUM', 'album']),
                    ]:
                        for tk in tag_keys:
                            val = tags.get(tk)
                            if val:
                                if hasattr(val, 'text'):
                                    val = str(val.text[0]) if val.text else ''
                                elif isinstance(val, list):
                                    val = str(val[0]) if val else ''
                                else:
                                    val = str(val)
                                if val and val.strip():
                                    meta[key] = val.strip()
                                    break
    except Exception as e:
        log.debug("Could not read metadata for %s: %s", filepath, e)

    # Clean up title — remove track numbers like "01. Title"
    if meta['title'] == name_no_ext:
        cleaned = re.sub(r'^\d+[\.\-\s]+', '', name_no_ext).strip()
        if cleaned:
            meta['title'] = cleaned

    return meta


def scan_music_dir(music_dir: str | None = None) -> list[LocalTrack]:
    """Scan the music directory for audio files.

    Returns a sorted list of LocalTrack objects.
    """
    music_dir = music_dir or MUSIC_DIR
    if not os.path.isdir(music_dir):
        log.warning("Music directory not found: %s", music_dir)
        return []

    tracks = []
    for root, dirs, files in os.walk(music_dir):
        for f in sorted(files):
            ext = os.path.splitext(f)[1].lower()
            if ext not in AUDIO_EXTENSIONS:
                continue
            filepath = os.path.join(root, f)
            meta = _read_metadata(filepath)
            tracks.append(LocalTrack(
                path=filepath,
                filename=f,
                title=meta['title'],
                artist=meta['artist'],
                album=meta['album'],
                duration=meta['duration'],
                format=meta['format'],
            ))

    log.info("Scanned %s: found %d audio files", music_dir, len(tracks))
    return tracks


def search_local(tracks: list[LocalTrack], query: str) -> list[LocalTrack]:
    """Search local tracks by keyword (matches title, artist, filename)."""
    query = query.lower()
    results = []
    for t in tracks:
        if (query in t.title.lower() or
                query in t.artist.lower() or
                query in t.filename.lower()):
            results.append(t)
    return results


def get_track_by_index(tracks: list[LocalTrack], index: int) -> LocalTrack | None:
    """Get a track by 1-based index."""
    if 1 <= index <= len(tracks):
        return tracks[index - 1]
    return None


def ensure_music_dir() -> str:
    """Ensure the music directory exists and return its path."""
    os.makedirs(MUSIC_DIR, exist_ok=True)
    return MUSIC_DIR
