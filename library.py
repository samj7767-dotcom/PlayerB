import os
import json
from pathlib import Path
import soundfile as sf
from mutagen import File as MutagenFile
from mutagen.mp4 import MP4

SUPPORTED_EXTENSIONS = {
    '.mp3', '.flac', '.wav', '.ogg', '.aac', '.m4a', '.aiff', '.aif',
    '.wma', '.opus', '.ape', '.dsf', '.dff', '.wv', '.tta', '.mpc',
    '.rf64', '.w64', '.caf', '.tak'
}

NATIVE_EXTS = {'.flac', '.wav', '.aiff', '.aif', '.ogg', '.opus', '.rf64', '.w64', '.caf'}


def get_track_info(filepath: str) -> dict:
    path = Path(filepath)
    info = {
        'path': str(path),
        'filename': path.name,
        'title': path.stem,
        'artist': 'Unknown Artist',
        'album': 'Unknown Album',
        'genre': '',
        'year': '',
        'track_num': 0,
        'duration': 0.0,
        'format': path.suffix.upper().lstrip('.'),
        'bitrate': 0,
        'sample_rate': 44100,
        'bit_depth': 16,
        'channels': 2,
        'is_hires': False,
        'replaygain_track_db': 0.0,
        'replaygain_album_db': 0.0,
        'codec_label': path.suffix.upper().lstrip('.'),
    }

    # Soundfile for native format technical info
    if path.suffix.lower() in NATIVE_EXTS:
        try:
            sf_info = sf.info(str(path))
            info['sample_rate'] = sf_info.samplerate
            info['channels'] = sf_info.channels
            info['duration'] = sf_info.duration
            bit_map = {'PCM_16': 16, 'PCM_24': 24, 'PCM_32': 32, 'FLOAT': 32, 'DOUBLE': 64}
            info['bit_depth'] = bit_map.get(sf_info.subtype, 16)
            info['is_hires'] = sf_info.samplerate > 44100 or info['bit_depth'] >= 24
            sr_k = f"{sf_info.samplerate // 1000}kHz" if sf_info.samplerate >= 1000 else f"{sf_info.samplerate}Hz"
            fmt = sf_info.format.upper()
            info['codec_label'] = f"{fmt} {info['bit_depth']}bit/{sr_k}"
        except Exception:
            pass

    # Mutagen for tags
    try:
        audio = MutagenFile(str(path), easy=True)
        if audio is not None:
            tags = audio.tags or {}

            def tag(key, default=''):
                v = tags.get(key)
                return str(v[0]) if v else default

            info['title'] = tag('title', path.stem)
            info['artist'] = tag('artist', 'Unknown Artist')
            info['album'] = tag('album', 'Unknown Album')
            info['genre'] = tag('genre')
            info['year'] = tag('date')

            try:
                tn = tag('tracknumber', '0')
                info['track_num'] = int(tn.split('/')[0])
            except (ValueError, AttributeError):
                pass

            if hasattr(audio, 'info') and audio.info:
                if not info['duration']:
                    info['duration'] = getattr(audio.info, 'length', 0)
                if not info['bitrate']:
                    info['bitrate'] = getattr(audio.info, 'bitrate', 0)
                if not info.get('sample_rate'):
                    info['sample_rate'] = getattr(audio.info, 'sample_rate', 44100)

            # ReplayGain (easy tag names)
            def rg_db(key):
                v = tags.get(key)
                if not v:
                    return 0.0
                try:
                    return float(str(v[0]).replace(' dB', '').replace('dB', '').strip())
                except ValueError:
                    return 0.0

            info['replaygain_track_db'] = rg_db('replaygain_track_gain')
            info['replaygain_album_db'] = rg_db('replaygain_album_gain')

    except Exception:
        pass

    # DSD check
    ext = path.suffix.lower()
    if ext in ('.dsf', '.dff'):
        info['is_hires'] = True
        info['codec_label'] = 'DSD'
        info['bit_depth'] = 1
        info['sample_rate'] = 2822400

    # LDAC note: LDAC is a Bluetooth codec — source files are standard formats
    # We flag high-bitrate files as LDAC-compatible
    if info['bitrate'] >= 900 or info['sample_rate'] >= 96000:
        info['ldac_compatible'] = True
    else:
        info['ldac_compatible'] = False

    return info


def get_album_art(filepath: str) -> bytes | None:
    try:
        audio = MutagenFile(str(filepath))
        if audio is None:
            return None
        # ID3 (MP3)
        if hasattr(audio, 'tags') and audio.tags:
            for key in audio.tags.keys():
                if key.startswith('APIC'):
                    return audio.tags[key].data
        # FLAC
        if hasattr(audio, 'pictures') and audio.pictures:
            return audio.pictures[0].data
        # MP4
        if isinstance(audio, MP4):
            covr = (audio.tags or {}).get('covr', [])
            if covr:
                return bytes(covr[0])
    except Exception:
        pass
    return None


def scan_folder(folder: str, callback=None) -> list[dict]:
    tracks = []
    folder_path = Path(folder)
    seen = set()

    for ext in SUPPORTED_EXTENSIONS:
        for f in list(folder_path.rglob(f'*{ext}')) + list(folder_path.rglob(f'*{ext.upper()}')):
            key = str(f).lower()
            if key not in seen:
                seen.add(key)
                tracks.append(f)

    result = []
    for i, filepath in enumerate(tracks):
        track = get_track_info(str(filepath))
        result.append(track)
        if callback:
            callback(i + 1, len(tracks), track['title'])

    result.sort(key=lambda t: (t['artist'].lower(), t['album'].lower(), t['track_num'], t['title'].lower()))
    return result


def format_duration(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m}:{s:02d}'


def save_library(tracks: list[dict], cache_path: str):
    with open(cache_path, 'w', encoding='utf-8') as f:
        json.dump(tracks, f, ensure_ascii=False, indent=2)


def load_library(cache_path: str) -> list[dict]:
    try:
        with open(cache_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []
