# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_submodules, collect_all

hiddenimports = collect_submodules("bfcurator")
iio_datas, iio_binaries, iio_hidden = collect_all("imageio_ffmpeg")

a = Analysis(
    ["src/main.py"],
    pathex=["src"],
    binaries=iio_binaries,
    datas=iio_datas + [("src/bfcurator/resources/taxonomy.yaml", "bfcurator/resources")],
    hiddenimports=hiddenimports + iio_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="bfcurator",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
