"""Reliable asynchronous audio queue and FFmpeg playback.

There is exactly one queue worker.  Track control (skip/seek) only interrupts
the current FFmpeg process, while stop shuts the whole worker down.  Keeping
those states separate is important: using one stop flag for all three actions
made ``!skip`` discard the rest of the queue in the original implementation.
"""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import queue as _queue
import random
import subprocess
import threading
import time
from collections.abc import Awaitable, Callable, Iterable

from audio.resolver import delete_track_file, re_resolve

log = logging.getLogger(__name__)

IS_WINDOWS = platform.system() == "Windows"
OUT_SAMPLE_RATE = 48000
OUT_CHANNELS = max(1, min(2, int(os.getenv("AUDIO_CHANNELS", "2" if IS_WINDOWS else "1"))))
CHUNK_FRAMES = max(240, int(os.getenv("AUDIO_BLOCK_FRAMES", "960")))  # 20 ms at 48 kHz
YT_DLP_TIMEOUT = 15
MAX_TRACK_SECONDS = int(os.getenv("MAX_TRACK_SECONDS", "21600"))  # 6 hours
FRESH_URL_SECONDS = 90
AUDIO_DEVICE_RETRY_ATTEMPTS = max(1, int(os.getenv("AUDIO_DEVICE_RETRY_ATTEMPTS", "15")))
AUDIO_DEVICE_RETRY_DELAY = max(0.2, float(os.getenv("AUDIO_DEVICE_RETRY_DELAY", "2")))
PLAYBACK_RETRY_ATTEMPTS = max(1, int(os.getenv("PLAYBACK_RETRY_ATTEMPTS", "3")))
PLAYBACK_RETRY_DELAY = max(0.2, float(os.getenv("PLAYBACK_RETRY_DELAY", "2")))


class AudioDeviceUnavailable(RuntimeError):
    """The Windows output endpoint disappeared or was invalidated."""


class MediaPlaybackError(RuntimeError):
    """FFmpeg could not read or decode the selected media source."""

if IS_WINDOWS:
    AUDIO_DEVICE = os.getenv("AUDIO_DEVICE", "CABLE Input (VB-Audio Virtual Cable)")
    _sd_output_device = None

    def _find_output_device(*, refresh: bool = False):
        global _sd_output_device
        if refresh:
            _sd_output_device = None
        if _sd_output_device is not None:
            return _sd_output_device
        try:
            import sounddevice as sd

            configured = AUDIO_DEVICE.strip().lower()
            devices = sd.query_devices()
            hostapis = sd.query_hostapis()
            candidates: list[tuple[int, int]] = []
            for i, device in enumerate(devices):
                name = str(device["name"]).lower()
                if device["max_output_channels"] <= 0:
                    continue
                exact = bool(configured and configured in name)
                cable_fallback = "cable" in name and "input" in name
                if not exact and not cable_fallback:
                    continue
                host_name = str(hostapis[device["hostapi"]]["name"])
                score = 100 if exact else 50
                if "wasapi" in host_name.lower():
                    score += 1000
                if int(float(device["default_samplerate"])) == OUT_SAMPLE_RATE:
                    score += 100
                if int(device["max_output_channels"]) == OUT_CHANNELS:
                    score += 20
                candidates.append((score, i))
            if candidates:
                _sd_output_device = max(candidates)[1]
            if _sd_output_device is None:
                _sd_output_device = sd.default.device[1]
            selected = devices[_sd_output_device]
            host_name = hostapis[selected["hostapi"]]["name"]
            log.info(
                "Audio output device #%s: %s [%s, %.0fHz, maxch=%s]",
                _sd_output_device,
                selected["name"],
                host_name,
                selected["default_samplerate"],
                selected["max_output_channels"],
            )
            return _sd_output_device
        except Exception as exc:
            log.error("Audio output device unavailable: %s", exc)
            return None

    def _reset_output_backend():
        """Discard PortAudio's stale WASAPI enumerator after stream cleanup."""
        global _sd_output_device
        import sounddevice as sd

        _sd_output_device = None
        sd._terminate()
        sd._initialize()
else:
    PULSE_SINK = os.getenv("PULSE_SINK", "musicbot_sink")


class AudioPlayer:
    def __init__(self):
        self.queue: list[dict] = []
        self.shuffle_enabled = False
        self.volume = max(0, min(100, int(os.getenv("AUDIO_VOLUME", "85"))))

        self._loop_task: asyncio.Task | None = None
        self._current_process: subprocess.Popen | None = None
        self._current_track: dict | None = None
        self._playing = False

        self._stop_requested = False
        self._skip_requested = False
        self._paused = False
        self._resume_event = asyncio.Event()
        self._resume_event.set()
        self._seek_target: float | None = None
        self._track_abort = threading.Event()

        self._position_base = 0.0
        self._position_started_at: float | None = None
        self._history_played_seconds = 0.0
        self.output_underflows = 0

        # Optional orchestration hooks.  Keeping these outside the audio code
        # lets features such as timed lyrics and infinite recommendation radio
        # react to track boundaries without creating a second queue worker.
        self.on_track_start: Callable[[dict], Awaitable[None]] | None = None
        self.on_track_error: (
            Callable[[dict, Exception], Awaitable[None]] | None
        ) = None
        self.queue_refill_callback: (
            Callable[[], Awaitable[Iterable[dict] | None]] | None
        ) = None

    # ── Queue lifecycle ──────────────────────────────────────────

    def _ensure_worker(self) -> None:
        # Assign the task immediately.  Testing only ``_playing`` here creates a
        # race because the new task does not set it until the next loop tick.
        if self._loop_task is None or self._loop_task.done():
            self._stop_requested = False
            self._playing = True
            self._loop_task = asyncio.create_task(self._play_loop())

    async def enqueue(self, track: dict) -> int:
        self.queue.append(track)
        position = len(self.queue)
        if self.shuffle_enabled and len(self.queue) > 1:
            # Insert a new request at a random pending position without
            # disturbing the track which is already playing.
            position = random.randrange(len(self.queue)) + 1
            self.queue.insert(position - 1, self.queue.pop())
        self._ensure_worker()
        return position

    async def enqueue_many(self, tracks: Iterable[dict]) -> int:
        items = list(tracks)
        if not items:
            return 0
        self.queue.extend(items)
        if self.shuffle_enabled and len(self.queue) > 1:
            random.shuffle(self.queue)
        self._ensure_worker()
        return len(items)

    async def shuffle_queue(self) -> int:
        """Randomize pending tracks without touching the current track."""
        if len(self.queue) > 1:
            random.shuffle(self.queue)
        return len(self.queue)

    async def set_shuffle(self, enabled: bool) -> int:
        """Enable/disable persistent shuffle mode and return pending count."""
        self.shuffle_enabled = enabled
        if enabled:
            return await self.shuffle_queue()
        return len(self.queue)

    async def remove_queued(self, index: int) -> dict | None:
        if not 0 <= index < len(self.queue):
            return None
        track = self.queue.pop(index)
        self._delete_download(track)
        return track

    async def clear_queue(self) -> int:
        old_queue = self.queue[:]
        self.queue.clear()
        for track in old_queue:
            self._delete_download(track)
        return len(old_queue)

    async def move_queued(self, source: int, target: int) -> dict | None:
        if not (0 <= source < len(self.queue) and 0 <= target < len(self.queue)):
            return None
        track = self.queue.pop(source)
        self.queue.insert(target, track)
        return track

    async def skip(self) -> bool:
        if self._current_track is None:
            # Covers the tiny interval after enqueue and before the worker pops
            # its first item.
            if self.queue:
                track = self.queue.pop(0)
                self._delete_download(track)
                return True
            return False
        self._seek_target = None
        self._skip_requested = True
        self._paused = False
        self._resume_event.set()
        self._interrupt_current()
        log.info("Skip requested: %s", self._current_track.get("title", "?"))
        return True

    async def stop(self) -> None:
        self._stop_requested = True
        self._skip_requested = True
        self._paused = False
        self._resume_event.set()
        self._seek_target = None
        await self.clear_queue()
        self._interrupt_current()

        task = self._loop_task
        if task and not task.done() and task is not asyncio.current_task():
            try:
                await asyncio.wait_for(task, timeout=3)
            except asyncio.TimeoutError:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            except asyncio.CancelledError:
                pass

        self._playing = False
        self._current_track = None
        self._position_started_at = None
        log.info("Playback stopped and queue cleared")

    # ── Playback controls ────────────────────────────────────────

    async def set_volume(self, vol: int) -> None:
        self.volume = max(0, min(100, vol))
        if not IS_WINDOWS:
            subprocess.run(
                ["pactl", "set-sink-volume", PULSE_SINK, f"{self.volume}%"],
                check=False,
            )

    def current_track(self) -> dict | None:
        return self._current_track

    def playback_state(self) -> str:
        if self._paused and self._current_track is not None:
            return "paused"
        if self._current_track is not None:
            return "playing" if self._position_started_at is not None else "loading"
        if self.queue or (self._loop_task and not self._loop_task.done()):
            return "loading"
        return "stopped"

    async def pause(self) -> bool:
        if self._current_track is None or self._paused:
            return False
        position = self.current_position()
        self._close_active_segment(position=position)
        self._seek_target = position
        self._paused = True
        self._resume_event.clear()
        self._interrupt_current()
        log.info("Paused at %.1fs: %s", position, self._current_track.get("title", "?"))
        return True

    async def resume(self) -> bool:
        if self._current_track is None or not self._paused:
            return False
        self._paused = False
        self._resume_event.set()
        log.info("Resume requested at %.1fs", self._position_base)
        return True

    def current_position(self) -> float:
        position = self._position_base
        if self._position_started_at is not None:
            position += max(0.0, time.monotonic() - self._position_started_at)
        duration = float((self._current_track or {}).get("duration") or 0)
        return min(position, duration) if duration > 0 else position

    async def seek(self, seconds: float, *, relative: bool = False) -> float:
        if self._current_track is None:
            raise ValueError("当前没有播放。")
        current = self.current_position()
        target = current + seconds if relative else seconds
        duration = float(self._current_track.get("duration") or 0)
        if duration > 0:
            target = min(target, max(0.0, duration - 0.1))
        target = max(0.0, target)

        self._close_active_segment(position=current)
        self._seek_target = target
        self._skip_requested = False
        self._position_base = target
        if self._paused:
            self._position_started_at = None
        else:
            self._interrupt_current()
        log.info("Seek requested: %.1fs", target)
        return target

    def _interrupt_current(self) -> None:
        self._track_abort.set()
        proc = self._current_process
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def _close_active_segment(self, *, position: float | None = None) -> None:
        """Account for one actually-playing segment, excluding pauses/seeks."""
        started_at = self._position_started_at
        if started_at is None:
            if position is not None:
                self._position_base = position
            return
        elapsed = max(0.0, time.monotonic() - started_at)
        self._history_played_seconds += elapsed
        if position is None:
            self._position_base += elapsed
        else:
            self._position_base = position
        duration = float((self._current_track or {}).get('duration') or 0)
        if duration > 0:
            self._position_base = min(self._position_base, duration)
        self._position_started_at = None

    async def _report_history(self, track: dict, played_seconds: int) -> None:
        """Best-effort account history reporting; never breaks the queue."""
        if played_seconds <= 0:
            return
        source = track.get('source')
        play_id = 0
        try:
            from history_store import record_play
            play_id = await asyncio.to_thread(record_play, track, played_seconds)
        except Exception as exc:
            log.warning("Could not journal playback history: %s", exc)
        try:
            if source == 'bilibili':
                from sources.bilibili import report_bilibili_play
                ok = await report_bilibili_play(track, played_seconds)
            elif source == 'netease' and track.get('track_id'):
                from sources.netease import report_netease_play
                ok = await report_netease_play(
                    str(track['track_id']), played_seconds,
                    str(
                        track.get('playlist_id')
                        or track.get('album_id')
                        or track.get('track_id')
                    ),
                    title=str(track.get('title') or ''),
                    artist=str(track.get('uploader') or ''),
                    duration=int(track.get('duration') or 0),
                )
            else:
                return
            if play_id:
                from history_store import finish_report
                await asyncio.to_thread(
                    finish_report, play_id, reported=bool(ok), verified=bool(ok)
                )
            log.info(
                "%s history report %s (%ss): %s",
                source,
                'ok' if ok else 'skipped/failed',
                played_seconds,
                track.get('title', '?'),
            )
        except Exception as exc:
            if play_id:
                try:
                    from history_store import finish_report
                    await asyncio.to_thread(
                        finish_report, play_id, reported=False, error=str(exc)
                    )
                except Exception:
                    pass
            log.warning("History report failed for %s: %s", track.get('title', '?'), exc)

    async def _notify_track_start(self, track: dict) -> None:
        callback = self.on_track_start
        if callback is None:
            return
        try:
            await callback(track)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Track-start callback failed for %s: %s", track.get('title', '?'), exc)

    async def _notify_track_error(self, track: dict, error: Exception) -> None:
        callback = self.on_track_error
        if callback is None:
            return
        try:
            await callback(track, error)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning(
                "Track-error callback failed for %s: %s",
                track.get('title', '?'), exc,
            )

    async def _refill_queue(self) -> bool:
        callback = self.queue_refill_callback
        if callback is None:
            return False
        try:
            items = list(await callback() or [])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Queue refill callback failed: %s", exc)
            return False
        if not items:
            return False
        self.queue.extend(items)
        if self.shuffle_enabled and len(self.queue) > 1:
            random.shuffle(self.queue)
        log.info("Queue refilled with %d tracks", len(items))
        return True

    # ── Single worker ────────────────────────────────────────────

    async def _play_loop(self) -> None:
        log.info("Play loop started, queue=%d", len(self.queue))
        try:
            while not self._stop_requested:
                if not self.queue:
                    if await self._refill_queue():
                        continue
                    break
                track = self.queue.pop(0)
                self._current_track = track
                self._skip_requested = False
                self._seek_target = None
                start_at = 0.0
                self._history_played_seconds = 0.0
                log.info("Playing: %s (queue=%d left)", track.get("title", "?"), len(self.queue))
                asyncio.create_task(self._notify_track_start(track))
                track_failed = False

                try:
                    while not self._stop_requested and not self._skip_requested:
                        self._track_abort.clear()
                        self._position_base = start_at
                        self._position_started_at = None
                        try:
                            timeout = min(
                                MAX_TRACK_SECONDS,
                                max(600, int(track.get("duration") or 0) + 120),
                            )
                            await asyncio.wait_for(
                                self._play_track(track, start_at=start_at),
                                timeout=timeout,
                            )
                        except asyncio.TimeoutError:
                            log.warning("Track timed out: %s", track.get("title", "?"))
                            track_failed = True
                            await self._notify_track_error(
                                track, TimeoutError("播放超时")
                            )
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            log.exception("Playback error for %s: %s", track.get("title", "?"), exc)
                            track_failed = True
                            await self._notify_track_error(track, exc)

                        if self._stop_requested or self._skip_requested or track_failed:
                            break
                        if self._paused:
                            if self._seek_target is not None:
                                self._position_base = self._seek_target
                            self._position_started_at = None
                            await self._resume_event.wait()
                            if self._stop_requested or self._skip_requested:
                                break
                            start_at = (
                                self._seek_target
                                if self._seek_target is not None
                                else self._position_base
                            )
                            self._seek_target = None
                            continue
                        if self._seek_target is not None:
                            start_at = self._seek_target
                            self._seek_target = None
                            continue
                        break
                finally:
                    self._interrupt_current()
                    self._close_active_segment()
                    played_seconds = int(round(self._history_played_seconds))
                    if played_seconds > 0:
                        asyncio.create_task(
                            self._report_history(dict(track), played_seconds)
                        )
                    self._delete_download(track)
                    self._current_track = None
                    self._skip_requested = False
                    self._paused = False
                    self._resume_event.set()
                    self._seek_target = None
        finally:
            self._current_track = None
            self._playing = False
            self._paused = False
            self._resume_event.set()
            self._position_started_at = None
            if asyncio.current_task() is self._loop_task:
                self._loop_task = None
            log.info("Play loop ended, queue=%d", len(self.queue))

    def _delete_download(self, track: dict) -> None:
        path = track.get("local_path")
        if path and track.get("_delete_after_play"):
            delete_track_file(path)

    async def _resolve_source(self, track: dict) -> str:
        local_path = track.get("local_path")
        if local_path and os.path.exists(local_path):
            return local_path

        source_name = track.get("source")
        source_id = track.get("source_id") or track.get("url_id")
        resolved_at = float(track.get("_url_resolved_at") or 0)
        if source_name in {"netease", "tencent"} and source_id:
            from audio.resolver import download_direct_track, find_cached_track

            cached = find_cached_track(track)
            if cached:
                track["local_path"] = cached
                log.info("Persistent cache hit: %s", cached)
                return cached
            if track.get("url") and time.time() - resolved_at < FRESH_URL_SECONDS:
                url = track["url"]
            else:
                from sources.netease import get_url_by_source
                url = await get_url_by_source(source_name, str(source_id))
            track["url"] = url
            track["_url_resolved_at"] = time.time()
            try:
                local_path = await download_direct_track(track)
                track["local_path"] = local_path
                return local_path
            except Exception as exc:
                log.warning("Persistent download failed, streaming instead: %s", exc)
                return url

        webpage_url = track.get("webpage_url")
        if webpage_url and not track.get("local_path"):
            try:
                return await asyncio.wait_for(re_resolve(webpage_url), timeout=YT_DLP_TIMEOUT)
            except Exception as exc:
                if not track.get("url"):
                    raise
                log.warning("URL refresh failed, using queued URL: %s", exc)

        url = track.get("url")
        if not url:
            raise ValueError("曲目没有可播放地址")
        return url

    async def _play_track(self, track: dict, start_at: float = 0.0) -> None:
        for attempt in range(1, PLAYBACK_RETRY_ATTEMPTS + 1):
            source = await self._resolve_source(track)
            log.info("Source ready: %s (start=%.1fs)", track.get("title", "?"), start_at)
            try:
                if IS_WINDOWS:
                    await self._play_windows(source, track, start_at)
                else:
                    await self._play_linux(source, track, start_at)
                return
            except MediaPlaybackError:
                is_remote = source.lower().startswith(("http://", "https://"))
                if (
                    not is_remote
                    or self._stop_requested
                    or self._skip_requested
                    or attempt >= PLAYBACK_RETRY_ATTEMPTS
                ):
                    raise
                # Signed CDN addresses and DNS targets can expire between queue
                # time and playback. Force the platform lookup to issue a fresh
                # URL instead of retrying the same dead address.
                track.pop("url", None)
                track.pop("_url_resolved_at", None)
                log.warning(
                    "Remote media failed (%d/%d), refreshing URL in %.1fs: %s",
                    attempt, PLAYBACK_RETRY_ATTEMPTS, PLAYBACK_RETRY_DELAY,
                    track.get("title", "?"),
                )
                await asyncio.sleep(PLAYBACK_RETRY_DELAY)

    def _ffmpeg_input_args(self, source: str, start_at: float) -> list[str]:
        args: list[str] = []
        if source.lower().startswith(("http://", "https://")):
            args += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
        if start_at > 0:
            args += ["-ss", f"{start_at:.3f}"]
        args += ["-i", source]
        return args

    async def _play_windows(self, source: str, track: dict, start_at: float = 0.0) -> None:
        """Play through VB-CABLE and survive Windows endpoint invalidation.

        RDP disconnect/reconnect invalidates WASAPI handles even though the
        VB-CABLE PnP device itself remains installed.  Re-enumerate the device
        and resume near the last position instead of dropping the whole track.
        """
        import sounddevice as sd

        resume_at = start_at
        for attempt in range(1, AUDIO_DEVICE_RETRY_ATTEMPTS + 1):
            self._track_abort.clear()
            self._position_base = resume_at
            self._position_started_at = None
            try:
                await self._play_windows_once(source, track, resume_at)
                return
            except (AudioDeviceUnavailable, sd.PortAudioError) as exc:
                if (
                    self._stop_requested
                    or self._skip_requested
                    or self._paused
                    or self._seek_target is not None
                ):
                    return

                resume_at = self.current_position()
                self._position_base = resume_at
                self._position_started_at = None
                await asyncio.to_thread(_reset_output_backend)
                if attempt >= AUDIO_DEVICE_RETRY_ATTEMPTS:
                    raise AudioDeviceUnavailable(
                        f"音频设备连续 {attempt} 次无法恢复"
                    ) from exc
                log.warning(
                    "Audio endpoint invalidated (%s/%s), retrying at %.1fs in %.1fs: %s",
                    attempt,
                    AUDIO_DEVICE_RETRY_ATTEMPTS,
                    resume_at,
                    AUDIO_DEVICE_RETRY_DELAY,
                    exc,
                )
                await asyncio.sleep(AUDIO_DEVICE_RETRY_DELAY)

    async def _play_windows_once(
        self, source: str, track: dict, start_at: float = 0.0
    ) -> None:
        import numpy as np
        import sounddevice as sd

        device_id = _find_output_device()
        if device_id is None:
            raise AudioDeviceUnavailable("找不到虚拟音频输出设备")

        cmd = ["ffmpeg", "-nostdin", "-loglevel", "warning"]
        cmd += self._ffmpeg_input_args(source, start_at)
        cmd += [
            "-acodec", "pcm_s16le", "-ar", str(OUT_SAMPLE_RATE),
            "-ac", str(OUT_CHANNELS), "-af", f"volume={self.volume / 100}",
            "-f", "s16le", "pipe:1",
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc: subprocess.Popen | None = None
        reader: threading.Thread | None = None
        try:
            proc = await asyncio.to_thread(
                subprocess.Popen,
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=os.environ.copy(),
                creationflags=creationflags,
            )
            self._current_process = proc
            self._position_base = start_at
            self._position_started_at = time.monotonic()

            chunk_bytes = CHUNK_FRAMES * OUT_CHANNELS * 2
            data_q: _queue.Queue[bytes] = _queue.Queue(maxsize=32)
            read_done = threading.Event()

            def _reader() -> None:
                try:
                    while not self._track_abort.is_set():
                        data = proc.stdout.read(chunk_bytes)
                        if not data:
                            break
                        while not self._track_abort.is_set():
                            try:
                                data_q.put(data, timeout=0.2)
                                break
                            except _queue.Full:
                                continue
                except (OSError, ValueError):
                    pass
                finally:
                    read_done.set()

            reader = threading.Thread(target=_reader, name="musicbot-ffmpeg-reader", daemon=True)
            reader.start()

            def _stream() -> None:
                device = sd.query_devices(device_id)
                hostapi = sd.query_hostapis()[device["hostapi"]]["name"]
                if "WDM-KS" in hostapi.upper():
                    # PortAudio's WDM-KS backend does not support blocking
                    # OutputStream.write(); use its callback interface instead.
                    def callback(outdata, frames, time_info, status) -> None:
                        if self._track_abort.is_set():
                            raise sd.CallbackStop
                        if status.output_underflow:
                            self.output_underflows += 1
                        try:
                            data = data_q.get_nowait()
                        except _queue.Empty:
                            outdata.fill(0)
                            if read_done.is_set():
                                raise sd.CallbackStop
                            return
                        audio = np.frombuffer(data, dtype=np.int16)
                        flat_output = outdata.reshape(-1)
                        copied = min(audio.size, flat_output.size)
                        flat_output[:copied] = audio[:copied]
                        if copied < flat_output.size:
                            flat_output[copied:] = 0

                    with sd.OutputStream(
                        device=device_id,
                        samplerate=OUT_SAMPLE_RATE,
                        channels=OUT_CHANNELS,
                        dtype="int16",
                        blocksize=CHUNK_FRAMES,
                        latency="high",
                        callback=callback,
                    ) as stream:
                        while stream.active and not self._track_abort.is_set():
                            time.sleep(0.02)
                else:
                    with sd.OutputStream(
                        device=device_id,
                        samplerate=OUT_SAMPLE_RATE,
                        channels=OUT_CHANNELS,
                        dtype="int16",
                        blocksize=CHUNK_FRAMES,
                        latency="high",
                    ) as stream:
                        while not self._track_abort.is_set():
                            try:
                                data = data_q.get(timeout=0.2)
                            except _queue.Empty:
                                if read_done.is_set():
                                    break
                                continue
                            audio = np.frombuffer(data, dtype=np.int16)
                            if audio.size:
                                underflowed = stream.write(audio.reshape(-1, OUT_CHANNELS))
                                if underflowed:
                                    self.output_underflows += 1
                                    log.warning(
                                        "Local audio output underflow #%d",
                                        self.output_underflows,
                                    )

            await asyncio.to_thread(_stream)
            return_code = await asyncio.to_thread(proc.wait)
            if (
                return_code != 0
                and not self._track_abort.is_set()
                and not self._stop_requested
                and not self._skip_requested
                and not self._paused
                and self._seek_target is None
            ):
                raise MediaPlaybackError(f"FFmpeg exited with code {return_code}")
        finally:
            self._close_active_segment()
            self._track_abort.set()
            await self._cleanup_process(proc)
            if reader:
                await asyncio.to_thread(reader.join, 1.0)
            if self._current_process is proc:
                self._current_process = None

    async def _play_linux(self, source: str, track: dict, start_at: float = 0.0) -> None:
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "warning"]
        cmd += self._ffmpeg_input_args(source, start_at)
        cmd += [
            "-acodec", "pcm_f32le", "-ar", str(OUT_SAMPLE_RATE),
            "-ac", str(OUT_CHANNELS), "-af", f"volume={self.volume / 100}",
            "-f", "pulse", "-buffer_duration", "5000", PULSE_SINK,
        ]
        env = os.environ.copy()
        env.setdefault("PULSE_SERVER", "unix:/tmp/pulse/native")
        proc: subprocess.Popen | None = None
        try:
            proc = await asyncio.to_thread(subprocess.Popen, cmd, env=env)
            self._current_process = proc
            self._position_base = start_at
            self._position_started_at = time.monotonic()
            return_code = await asyncio.to_thread(proc.wait)
            if (
                return_code != 0
                and not self._track_abort.is_set()
                and not self._stop_requested
                and not self._skip_requested
                and not self._paused
                and self._seek_target is None
            ):
                raise MediaPlaybackError(f"FFmpeg exited with code {return_code}")
        finally:
            self._close_active_segment()
            self._track_abort.set()
            await self._cleanup_process(proc)
            if self._current_process is proc:
                self._current_process = None

    async def _cleanup_process(self, proc: subprocess.Popen | None) -> None:
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.terminate()
                await asyncio.wait_for(asyncio.to_thread(proc.wait), timeout=2)
            except (asyncio.TimeoutError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass
                await asyncio.to_thread(proc.wait)
            except OSError:
                pass
        for stream in (proc.stdout, proc.stderr, proc.stdin):
            if stream:
                try:
                    stream.close()
                except OSError:
                    pass
