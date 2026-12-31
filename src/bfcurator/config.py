# -*- coding: utf-8 -*-
"""配置、路径发现与 Billfish 资源库定位。

所有可变文件都放在 %APPDATA%\\BillfishCurator\\ 下，不在程序目录旁生成任何文件：
    config.json    可选覆盖：lib / taxonomy / frames_dir
    taxonomy.yaml  用户可编辑的标签词表（首次运行从内置词表复制）
    frames/        视频抽帧与联系表缓存
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

APP_DIR_NAME = "BillfishCurator"
DEFAULT_CONFIG = {"lib": "", "taxonomy": "", "frames_dir": ""}


def _roaming_appdata() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base)


def app_dir() -> Path:
    # BFCURATOR_APPDATA 仅用于测试隔离；正式运行走 %APPDATA%\BillfishCurator
    override = os.environ.get("BFCURATOR_APPDATA")
    if override:
        return Path(override)
    return _roaming_appdata() / APP_DIR_NAME


def config_file() -> Path:
    return app_dir() / "config.json"


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    p = config_file()
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key in cfg:
                    if data.get(key) not in (None, ""):
                        cfg[key] = str(data[key])
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> Path:
    p = config_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = {k: str(cfg.get(k) or "") for k in DEFAULT_CONFIG}
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    return p


def billfish_recent_lib() -> Path | None:
    """从 Billfish 自己的配置里读最近打开的本地资源库。"""
    ini = _roaming_appdata() / "Billfish" / "config" / "recent_lib.ini"
    if not ini.is_file():
        return None
    try:
        text = ini.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("LastLoadLibPath="):
            val = s.split("=", 1)[1].strip().replace("\\\\", "\\").rstrip("\\/")
            if val:
                return Path(val)
    for line in text.splitlines():
        s = line.strip()
        if "\\Path=" in s or s.startswith("Path="):
            val = s.split("=", 1)[1].strip().replace("\\\\", "\\").rstrip("\\/")
            if val:
                return Path(val)
    return None


def resolve_lib(explicit: str | None = None) -> tuple[Path, str]:
    """返回 (资源库根目录, 来源说明)。优先级：--lib > 环境变量 > config.json > Billfish 配置。"""
    if explicit:
        return Path(explicit).expanduser(), "--lib"
    env = os.environ.get("BFCURATOR_LIB")
    if env:
        return Path(env).expanduser(), "环境变量 BFCURATOR_LIB"
    cfg = load_config()
    if cfg.get("lib"):
        return Path(cfg["lib"]).expanduser(), "config.json"
    recent = billfish_recent_lib()
    if recent:
        return recent, "Billfish recent_lib.ini"
    raise FileNotFoundError(
        "未能定位 Billfish 资源库：请用 --lib 指定资源库根目录，或在 %APPDATA%\\BillfishCurator\\config.json 里设置 lib。"
    )


def bundled_taxonomy() -> Path:
    return Path(__file__).resolve().parent / "resources" / "taxonomy.yaml"


def user_taxonomy_path() -> Path:
    override = os.environ.get("BFCURATOR_TAXONOMY")
    if override:
        return Path(override).expanduser()
    cfg = load_config()
    if cfg.get("taxonomy"):
        return Path(cfg["taxonomy"]).expanduser()
    return app_dir() / "taxonomy.yaml"


def ensure_taxonomy_file() -> Path:
    p = user_taxonomy_path()
    if not p.is_file():
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(bundled_taxonomy(), p)
    return p


def frames_dir() -> Path:
    override = os.environ.get("BFCURATOR_FRAMES_DIR")
    if override:
        p = Path(override)
    else:
        cfg = load_config()
        p = Path(cfg["frames_dir"]).expanduser() if cfg.get("frames_dir") else app_dir() / "frames"
    p.mkdir(parents=True, exist_ok=True)
    return p
