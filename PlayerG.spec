# -*- mode: python ; coding: utf-8 -*-
import sys
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

block_cipher = None

hidden = (
    collect_submodules('mutagen') +
    collect_submodules('soundfile') +
    collect_submodules('sounddevice') +
    collect_submodules('PIL') +
    collect_submodules('pydub') +
    ['scipy.signal', 'numpy']
)

datas = collect_data_files('soundfile')

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=['pygame'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='PlayerG',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    name='PlayerG',
)

# macOS .app bundle
if sys.platform == 'darwin':
    app = BUNDLE(
        coll,
        name='Player G.app',
        bundle_identifier='com.playerg.app',
        info_plist={
            'NSHighResolutionCapable': True,
            'LSUIElement': False,
            'CFBundleShortVersionString': '1.0.0',
            'NSMicrophoneUsageDescription': 'Player G needs audio access for playback.',
        },
    )
