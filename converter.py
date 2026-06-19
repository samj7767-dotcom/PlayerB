import subprocess
import shutil
import threading
from pathlib import Path

FFMPEG_PATH = shutil.which('ffmpeg') or r'C:\ffmpeg\bin\ffmpeg.exe'


def ffmpeg_available() -> bool:
    return shutil.which('ffmpeg') is not None or Path(r'C:\ffmpeg\bin\ffmpeg.exe').exists()


def convert_to_mp3(input_path: str, output_dir: str = None, bitrate: str = '320k',
                   progress_cb=None, done_cb=None):
    src = Path(input_path)
    dest_dir = Path(output_dir) if output_dir else src.parent
    dest = dest_dir / (src.stem + '.mp3')

    if dest.exists():
        dest = dest_dir / (src.stem + '_converted.mp3')

    cmd = [
        FFMPEG_PATH,
        '-i', str(src),
        '-codec:a', 'libmp3lame',
        '-b:a', bitrate,
        '-q:a', '0',
        '-y',
        str(dest)
    ]

    def run():
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, encoding='utf-8', errors='replace'
            )
            success = result.returncode == 0
            if done_cb:
                done_cb(success, str(dest) if success else result.stderr)
        except FileNotFoundError:
            if done_cb:
                done_cb(False, 'FFmpeg not found. Install from https://ffmpeg.org/download.html')
        except Exception as e:
            if done_cb:
                done_cb(False, str(e))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def batch_convert(file_list: list[str], output_dir: str = None, bitrate: str = '320k',
                  progress_cb=None, done_cb=None):
    total = len(file_list)

    def run():
        for i, filepath in enumerate(file_list):
            if progress_cb:
                progress_cb(i, total, Path(filepath).name)
            event = threading.Event()

            def on_done(success, msg, idx=i):
                event.set()

            convert_to_mp3(filepath, output_dir, bitrate, done_cb=on_done)
            event.wait(timeout=300)

        if done_cb:
            done_cb(True, f'Converted {total} files')

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread
