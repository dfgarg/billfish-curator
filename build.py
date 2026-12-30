# -*- coding: utf-8 -*-
"""构建并发布 Billfish Curator（Windows 单文件 EXE）。

用法（otherdev 环境）：
    D:\\Miniconda3\\envs\\otherdev\\python.exe build.py
    D:\\Miniconda3\\envs\\otherdev\\python.exe build.py --skip-tests
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_NAME = "BillfishCurator"
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
EXE_NAME = "bfcurator.exe"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run_tests() -> None:
    cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
    print("[build] running tests:", " ".join(cmd))
    subprocess.run(cmd, cwd=ROOT, check=True)


def build_exe(skip_tests: bool) -> Path:
    if not skip_tests:
        run_tests()

    build_dir = ROOT / "build"
    dist_dir = ROOT / "dist"
    if build_dir.exists():
        shutil.rmtree(build_dir)
    if dist_dir.exists():
        shutil.rmtree(dist_dir)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--distpath", str(dist_dir),
        "--workpath", str(build_dir / "pyinstaller"),
        str(ROOT / "billfish_curator.spec"),
    ]
    print("[build] running PyInstaller ...")
    subprocess.run(cmd, cwd=ROOT, check=True)

    exe = dist_dir / EXE_NAME
    if not exe.is_file():
        raise FileNotFoundError(f"EXE not produced: {exe}")
    print(f"[build] exe: {exe} ({exe.stat().st_size / 1024 / 1024:.2f} MB)")
    return exe


def make_release(exe: Path) -> None:
    release_root = ROOT / "release"
    release_dir = release_root / f"{APP_NAME}_v{VERSION}"
    zip_path = release_root / f"{APP_NAME}_v{VERSION}.zip"
    if release_dir.exists():
        shutil.rmtree(release_dir)
    release_root.mkdir(parents=True, exist_ok=True)
    release_dir.mkdir(parents=True, exist_ok=True)

    shutil.copy2(exe, release_dir / EXE_NAME)
    shutil.copy2(ROOT / "docs" / "使用说明.txt", release_dir / "使用说明.txt")
    if (ROOT / "skill").is_dir():
        shutil.copytree(ROOT / "skill", release_dir / "skill")
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in release_dir.rglob("*"):
            if p.is_file():
                zf.write(p, p.relative_to(release_dir))

    digest = sha256_file(zip_path)
    manifest = {
        "app": APP_NAME,
        "version": VERSION,
        "publishedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
        "asset": {"name": zip_path.name, "size": zip_path.stat().st_size, "sha256": digest},
    }
    (release_root / "latest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[build] release dir: {release_dir}")
    print(f"[build] zip: {zip_path} ({zip_path.stat().st_size / 1024 / 1024:.2f} MB)")
    print(f"[build] sha256: {digest}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-tests", action="store_true")
    args = parser.parse_args()
    exe = build_exe(args.skip_tests)
    make_release(exe)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
