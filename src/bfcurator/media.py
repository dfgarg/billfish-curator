# -*- coding: utf-8 -*-
"""视频抽帧与关键帧联系表（给多模态 AI 看视频画面用）。"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from . import config

_FFMPEG: Optional[str] = None
_FFMPEG_RESOLVED = False


def find_ffmpeg() -> Optional[str]:
    global _FFMPEG, _FFMPEG_RESOLVED
    if _FFMPEG_RESOLVED:
        return _FFMPEG
    _FFMPEG_RESOLVED = True
    cands: list[str] = []
    override = os.environ.get("BFCURATOR_FFMPEG")
    if override:
        cands.append(override)
    try:
        import imageio_ffmpeg  # type: ignore

        cands.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    w = shutil.which("ffmpeg")
    if w:
        cands.append(w)
    # Billfish 安装目录自带的 ffmpegLite64.exe（按系统 Program Files 目录推导，不写死盘符）
    for env_key in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env_key)
        if base:
            cands.append(str(Path(base) / "Billfish" / "ffmpegLite64.exe"))
    for c in cands:
        try:
            if c and Path(c).is_file():
                _FFMPEG = c
                break
        except OSError:
            continue
    return _FFMPEG


def _make_contact_sheet(frames: list[tuple[float, Path]], out_path: Path, cols: int = 3, tile_w: int = 480) -> Path:
    from PIL import Image, ImageDraw

    tiles: list[tuple[float, Image.Image]] = []
    for t, p in frames:
        try:
            im = Image.open(p).convert("RGB")
        except Exception:
            continue
        w, h = im.size
        if w > tile_w:
            im = im.resize((tile_w, max(1, int(h * tile_w / w))))
        tiles.append((t, im))
    if not tiles:
        raise RuntimeError("没有可用帧生成联系表")

    cols = max(1, min(cols, len(tiles)))
    rows = (len(tiles) + cols - 1) // cols
    cell_w = max(im.width for _, im in tiles)
    cell_h = max(im.height for _, im in tiles) + 22
    sheet = Image.new("RGB", (cols * cell_w, rows * cell_h), (18, 18, 18))
    draw = ImageDraw.Draw(sheet)
    for i, (t, im) in enumerate(tiles):
        r, c = divmod(i, cols)
        x, y = c * cell_w, r * cell_h
        sheet.paste(im, (x, y))
        draw.text((x + 6, y + im.height + 4), f"{i + 1}/{len(tiles)}  {t:.1f}s", fill=(235, 235, 235))
    sheet.save(out_path, "JPEG", quality=85)
    return out_path


def extract_video_frames(
    video_path: Path | str,
    duration_ms: Optional[int],
    count: int = 6,
    out_dir: Optional[Path | str] = None,
    file_id: Optional[int] = None,
) -> dict:
    """在视频时长内均匀抽 count 帧并拼一张联系表。"""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg：请安装 imageio-ffmpeg（pip install imageio-ffmpeg）或系统 ffmpeg")
    video_path = Path(video_path)
    if not video_path.is_file():
        raise FileNotFoundError(f"视频文件不存在: {video_path}")

    dur = max(int(duration_ms or 0), 1000) / 1000.0
    count = max(1, min(int(count or 6), 12))
    times = []
    for i in range(count):
        t = dur * (0.06 + 0.88 * (i + 0.5) / count)
        times.append(round(min(max(t, 0.0), max(dur - 0.05, 0.0)), 2))

    target_dir = Path(out_dir) if out_dir else config.frames_dir() / f"file_{file_id or video_path.stem}"
    target_dir.mkdir(parents=True, exist_ok=True)
    # 清理旧帧，避免帧数变化时残留
    for old in target_dir.glob("frame_*.jpg"):
        try:
            old.unlink()
        except OSError:
            pass

    frames: list[tuple[float, Path]] = []
    last_err = ""
    for idx, t in enumerate(times, 1):
        fp = target_dir / f"frame_{idx:02d}.jpg"
        cmd = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{t:.2f}", "-i", str(video_path),
            "-frames:v", "1", "-vf", "scale='min(960,iw)':-2", "-q:v", "3", str(fp),
        ]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=90, encoding="utf-8", errors="replace")
            last_err = (r.stderr or "").strip()[-300:]
        except subprocess.TimeoutExpired:
            last_err = "ffmpeg 抽帧超时"
            continue
        if fp.is_file() and fp.stat().st_size > 0:
            frames.append((t, fp))
    if not frames:
        raise RuntimeError(f"抽帧失败: {last_err}")

    sheet = _make_contact_sheet(frames, target_dir / "contact_sheet.jpg")
    return {
        "frames": [str(p) for _, p in frames],
        "timestamps_sec": [t for t, _ in frames],
        "contact_sheet": str(sheet),
        "dir": str(target_dir),
        "count": len(frames),
    }
