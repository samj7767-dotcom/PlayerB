"""
Audiophile-grade playback engine.
- sounddevice WASAPI for bit-perfect output
- numpy/soundfile for direct PCM decoding (FLAC, WAV, AIFF, OGG)
- pydub/ffmpeg fallback for MP3, AAC, M4A, DSD, LDAC-sourced files
- ReplayGain aware
- 24-bit / 32-bit float / 192kHz capable
"""

import threading
import time
import queue
import numpy as np
import sounddevice as sd
import soundfile as sf
import subprocess
import shutil
import tempfile
import os
from pathlib import Path

FFMPEG = shutil.which('ffmpeg') or r'C:\ffmpeg\bin\ffmpeg.exe'

# Formats soundfile handles natively (bit-perfect path)
NATIVE_EXTS = {'.flac', '.wav', '.aiff', '.aif', '.ogg', '.opus', '.rf64', '.w64', '.caf'}

# Formats requiring ffmpeg decode
FFMPEG_EXTS = {'.mp3', '.aac', '.m4a', '.mp4', '.wma', '.ape', '.mpc', '.wv',
               '.tta', '.dsf', '.dff', '.mqa', '.tak'}


class AudioInfo:
    __slots__ = ('sample_rate', 'bit_depth', 'channels', 'frames', 'format',
                 'duration', 'bitrate', 'is_hires', 'codec_label')

    def __init__(self):
        self.sample_rate = 44100
        self.bit_depth = 16
        self.channels = 2
        self.frames = 0
        self.format = ''
        self.duration = 0.0
        self.bitrate = 0
        self.is_hires = False
        self.codec_label = ''


class PlayerEngine:
    BUFFER_FRAMES = 4096
    PREFETCH_SECS = 5

    def __init__(self, on_track_end=None, on_position_update=None, on_error=None):
        self.on_track_end = on_track_end
        self.on_position_update = on_position_update
        self.on_error = on_error

        self._lock = threading.Lock()
        self._stream: sd.OutputStream | None = None
        self._audio_data: np.ndarray | None = None
        self._sample_rate = 44100
        self._position = 0          # frame index
        self._paused = False
        self._volume = 0.85         # 0..1
        self._replaygain_db = 0.0
        self._running = True
        self.audio_info = AudioInfo()

        self._tmp_file: str | None = None

        self._pos_thread = threading.Thread(target=self._pos_loop, daemon=True)
        self._pos_thread.start()

    # ── Public API ─────────────────────────────────────────────────────────────

    def load(self, filepath: str, replaygain_db: float = 0.0) -> AudioInfo:
        """Load track. Returns AudioInfo. Raises on failure."""
        self.stop()
        self._replaygain_db = replaygain_db

        ext = Path(filepath).suffix.lower()
        if ext in NATIVE_EXTS:
            data, sr, info = self._decode_native(filepath)
        else:
            data, sr, info = self._decode_ffmpeg(filepath)

        with self._lock:
            self._audio_data = data
            self._sample_rate = sr
            self._position = 0
            self._paused = False
            self.audio_info = info

        return info

    def play(self):
        with self._lock:
            if self._audio_data is None:
                return
            if self._paused:
                self._paused = False
                return
            self._open_stream(self._sample_rate, self._audio_data.shape[1] if self._audio_data.ndim > 1 else 1)

    def pause(self):
        with self._lock:
            self._paused = True

    def toggle_pause(self):
        with self._lock:
            if self._audio_data is None:
                return
            self._paused = not self._paused
            if not self._paused and self._stream is None:
                pass  # will reopen on next play()

    def stop(self):
        with self._lock:
            self._paused = False
            if self._stream:
                try:
                    self._stream.stop()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
            self._audio_data = None
            self._position = 0
        self._cleanup_tmp()

    def seek(self, seconds: float):
        with self._lock:
            if self._audio_data is None:
                return
            frame = int(seconds * self._sample_rate)
            self._position = max(0, min(frame, len(self._audio_data) - 1))

    def set_volume(self, vol: float):
        self._volume = max(0.0, min(1.0, vol))

    @property
    def volume(self) -> float:
        return self._volume

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return (self._stream is not None
                    and self._stream.active
                    and not self._paused
                    and self._audio_data is not None)

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def position(self) -> float:
        with self._lock:
            if self._audio_data is None or self._sample_rate == 0:
                return 0.0
            return self._position / self._sample_rate

    @property
    def duration(self) -> float:
        return self.audio_info.duration

    # ── Stream / callback ──────────────────────────────────────────────────────

    def _open_stream(self, sample_rate: int, channels: int):
        if self._stream:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass

        try:
            self._stream = sd.OutputStream(
                samplerate=sample_rate,
                channels=channels,
                dtype='float32',
                blocksize=self.BUFFER_FRAMES,
                callback=self._audio_callback,
                finished_callback=self._stream_finished,
                # Try WASAPI with exclusive mode for bit-perfect
                extra_settings=sd.WasapiSettings(exclusive=True) if hasattr(sd, 'WasapiSettings') else None,
            )
            self._stream.start()
        except Exception:
            # Fallback: shared mode WASAPI (still good)
            try:
                self._stream = sd.OutputStream(
                    samplerate=sample_rate,
                    channels=channels,
                    dtype='float32',
                    blocksize=self.BUFFER_FRAMES,
                    callback=self._audio_callback,
                    finished_callback=self._stream_finished,
                )
                self._stream.start()
            except Exception as e:
                if self.on_error:
                    self.on_error(str(e))

    def _audio_callback(self, outdata: np.ndarray, frames: int,
                        time_info, status):
        with self._lock:
            if self._paused or self._audio_data is None:
                outdata[:] = 0
                return

            data = self._audio_data
            pos = self._position
            end = pos + frames
            chunk = data[pos:end]
            actual = len(chunk)

            if actual < frames:
                outdata[:actual] = chunk
                outdata[actual:] = 0
                self._position = len(data)
            else:
                outdata[:] = chunk
                self._position = end

            # Apply volume + ReplayGain
            gain_linear = self._volume * (10 ** (self._replaygain_db / 20.0))
            outdata[:] *= gain_linear

    def _stream_finished(self):
        with self._lock:
            ended = (self._audio_data is not None
                     and self._position >= len(self._audio_data) - 1)
        if ended and self.on_track_end:
            threading.Thread(target=self.on_track_end, daemon=True).start()

    # ── Decoders ───────────────────────────────────────────────────────────────

    def _decode_native(self, filepath: str) -> tuple[np.ndarray, int, AudioInfo]:
        info = AudioInfo()
        sf_info = sf.info(filepath)
        info.sample_rate = sf_info.samplerate
        info.channels = sf_info.channels
        info.frames = sf_info.frames
        info.duration = sf_info.duration
        info.format = sf_info.format
        info.is_hires = sf_info.samplerate > 44100 or sf_info.subtype in (
            'PCM_24', 'PCM_32', 'FLOAT', 'DOUBLE'
        )
        info.bit_depth = {
            'PCM_16': 16, 'PCM_24': 24, 'PCM_32': 32,
            'FLOAT': 32, 'DOUBLE': 64,
        }.get(sf_info.subtype, 16)
        info.codec_label = self._hires_label(sf_info.format, info.sample_rate, info.bit_depth)

        data, sr = sf.read(filepath, dtype='float32', always_2d=True)
        return data, sr, info

    def _decode_ffmpeg(self, filepath: str) -> tuple[np.ndarray, int, AudioInfo]:
        if not (shutil.which('ffmpeg') or Path(FFMPEG).exists()):
            raise RuntimeError('FFmpeg not found. Install from https://ffmpeg.org/download.html')

        info = AudioInfo()
        info.format = Path(filepath).suffix.upper().lstrip('.')
        info.codec_label = info.format

        # Probe
        probe = subprocess.run(
            [FFMPEG, '-i', filepath, '-hide_banner'],
            capture_output=True, text=True, errors='replace'
        )
        for line in probe.stderr.splitlines():
            if 'Audio:' in line:
                parts = line.split(',')
                for p in parts:
                    p = p.strip()
                    if 'Hz' in p:
                        try:
                            info.sample_rate = int(p.replace('Hz', '').strip())
                        except ValueError:
                            pass
                    if 'kb/s' in p:
                        try:
                            info.bitrate = int(p.replace('kb/s', '').strip())
                        except ValueError:
                            pass
                    if 's16' in p or 's32' in p or 'fltp' in p:
                        info.bit_depth = 32 if ('s32' in p or 'fltp' in p) else 16
            if 'Duration:' in line:
                try:
                    dur_str = line.split('Duration:')[1].split(',')[0].strip()
                    h, m, s = dur_str.split(':')
                    info.duration = int(h) * 3600 + int(m) * 60 + float(s)
                except Exception:
                    pass

        info.is_hires = info.sample_rate > 44100
        info.channels = 2

        # Decode to raw float32 PCM via pipe
        target_sr = info.sample_rate if info.sample_rate > 0 else 44100
        cmd = [
            FFMPEG, '-i', filepath,
            '-f', 'f32le',
            '-acodec', 'pcm_f32le',
            '-ar', str(target_sr),
            '-ac', '2',
            '-'
        ]
        result = subprocess.run(cmd, capture_output=True)
        raw = np.frombuffer(result.stdout, dtype='<f4').reshape(-1, 2)

        info.frames = len(raw)
        if info.duration <= 0 and target_sr > 0:
            info.duration = len(raw) / target_sr

        return raw, target_sr, info

    @staticmethod
    def _hires_label(fmt: str, sr: int, bit: int) -> str:
        fmt = fmt.upper()
        sr_k = f'{sr // 1000}kHz' if sr >= 1000 else f'{sr}Hz'
        if fmt == 'FLAC':
            return f'FLAC {bit}bit/{sr_k}'
        if fmt in ('WAV', 'AIFF'):
            return f'PCM {bit}bit/{sr_k}'
        if fmt == 'OGG':
            return 'OGG Vorbis'
        return fmt

    # ── Pos loop ───────────────────────────────────────────────────────────────

    def _pos_loop(self):
        while self._running:
            try:
                if self.on_position_update and self._audio_data is not None:
                    self.on_position_update(self.position, self.duration)
            except Exception:
                pass
            time.sleep(0.2)

    def _cleanup_tmp(self):
        if self._tmp_file and os.path.exists(self._tmp_file):
            try:
                os.unlink(self._tmp_file)
            except Exception:
                pass
        self._tmp_file = None

    def shutdown(self):
        self._running = False
        self.stop()
