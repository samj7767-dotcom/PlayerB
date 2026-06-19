import plistlib
import urllib.parse
from pathlib import Path
from typing import Optional


ITUNES_LIBRARY_PATHS = [
    Path.home() / 'Music' / 'iTunes' / 'iTunes Music Library.xml',
    Path.home() / 'Music' / 'iTunes' / 'iTunes Library.xml',
    Path('C:/Users/Public/Music/iTunes/iTunes Music Library.xml'),
]


def find_itunes_library() -> Optional[Path]:
    for p in ITUNES_LIBRARY_PATHS:
        if p.exists():
            return p
    return None


def parse_itunes_library(xml_path: Path) -> dict:
    """Returns dict keyed by (title_lower, artist_lower) -> track dict with Location."""
    index = {}
    try:
        with open(xml_path, 'rb') as f:
            data = plistlib.load(f)

        tracks = data.get('Tracks', {})
        for track_id, track in tracks.items():
            if track.get('Track Type') == 'URL':
                continue
            title = (track.get('Name') or '').lower().strip()
            artist = (track.get('Artist') or '').lower().strip()
            album = (track.get('Album') or '').lower().strip()
            location = track.get('Location', '')
            if location.startswith('file://'):
                location = urllib.parse.unquote(location[7:]).replace('/', '\\').lstrip('\\')

            entry = {
                'title': track.get('Name', ''),
                'artist': track.get('Artist', ''),
                'album': track.get('Album', ''),
                'artwork': track.get('Artwork Count', 0) > 0,
                'location': location,
                'year': track.get('Year', ''),
                'genre': track.get('Genre', ''),
                'bitrate': track.get('Bit Rate', 0),
                'duration_ms': track.get('Total Time', 0),
                'track_num': track.get('Track Number', 0),
            }

            if title:
                index[(title, artist)] = entry
                index[(title, '')] = entry
            if album and artist:
                index[('__album__', album, artist)] = entry

    except Exception as e:
        print(f'iTunes scan error: {e}')

    return index


def lookup_track(index: dict, title: str, artist: str) -> Optional[dict]:
    key1 = (title.lower().strip(), artist.lower().strip())
    key2 = (title.lower().strip(), '')
    return index.get(key1) or index.get(key2)


def get_artwork_from_itunes_file(location: str) -> Optional[bytes]:
    """Try to extract embedded art from the iTunes-located file."""
    if not location or not Path(location).exists():
        return None
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(location)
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
        from mutagen.mp4 import MP4
        if isinstance(audio, MP4):
            covr = audio.tags.get('covr', [])
            if covr:
                return bytes(covr[0])
    except Exception:
        pass
    return None


_itunes_index: dict = {}
_itunes_loaded = False


def ensure_loaded():
    global _itunes_index, _itunes_loaded
    if _itunes_loaded:
        return
    _itunes_loaded = True
    lib = find_itunes_library()
    if lib:
        _itunes_index = parse_itunes_library(lib)
        print(f'iTunes library loaded: {len(_itunes_index)} entries from {lib}')
    else:
        print('No iTunes library found')


def get_art_for_track(title: str, artist: str) -> Optional[bytes]:
    ensure_loaded()
    if not _itunes_index:
        return None
    entry = lookup_track(_itunes_index, title, artist)
    if entry and entry.get('location'):
        return get_artwork_from_itunes_file(entry['location'])
    return None


def enrich_tracks(tracks: list[dict]) -> list[dict]:
    """Add iTunes metadata to tracks missing info."""
    ensure_loaded()
    if not _itunes_index:
        return tracks
    for track in tracks:
        entry = lookup_track(_itunes_index, track.get('title', ''), track.get('artist', ''))
        if entry:
            if not track.get('year') and entry.get('year'):
                track['year'] = str(entry['year'])
            if not track.get('genre') and entry.get('genre'):
                track['genre'] = entry['genre']
            if not track.get('bitrate') and entry.get('bitrate'):
                track['bitrate'] = entry['bitrate']
    return tracks
