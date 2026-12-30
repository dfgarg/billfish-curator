# -*- coding: utf-8 -*-
"""Billfish 本地素材库访问层（SQLite 只读查询 + 受控写入）。

读：完全只读（mode=ro URI），不打扰正在运行的 Billfish。
写：只更新/关联 Billfish 已经入库的记录（bf_material_userdata / bf_tag_v2 /
    bf_tag_join_file），不伪造 bf_file；写入前自动备份 billfish.db。
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import time
import urllib.parse
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

# ---------------------------------------------------------------------------
# 类型识别
# ---------------------------------------------------------------------------
IMAGE_EXTS = {
    "jpg", "jpeg", "png", "gif", "webp", "bmp", "svg", "tif", "tiff", "heic",
    "avif", "psd", "ai", "eps", "ico", "raw", "cr2", "nef", "arw", "dng",
}
VIDEO_EXTS = {
    "mp4", "mov", "mkv", "avi", "webm", "m4v", "flv", "wmv", "mpg", "mpeg",
    "ts", "mxf", "3gp", "rmvb",
}
AUDIO_EXTS = {
    "mp3", "wav", "flac", "aac", "ogg", "m4a", "wma", "opus", "aiff", "ape", "mid", "midi",
}
PROJECT_EXTS = {
    "aep", "aepx", "prproj", "veg", "blend", "c4d", "drp", "mogrt", "motn",
    "html", "htm", "js", "jsx", "ts", "tsx", "css", "json", "md", "py",
}

TYPE_ALIASES = {
    "图片": "image", "image": "image", "img": "image", "图像": "image", "照片": "image",
    "视频": "video", "video": "video", "影片": "video",
    "音频": "audio", "audio": "audio", "音乐": "audio", "music": "audio", "声音": "audio",
    "动效": "project", "工程": "project", "代码": "project", "project": "project", "code": "project",
    "其他": "other", "other": "other",
}

REQUIRED_TABLES = ("bf_file", "bf_folder", "bf_tag_v2", "bf_tag_join_file", "bf_material_userdata", "bf_material_v2")
REQUIRED_COLUMNS = {
    "bf_file": ("id", "name", "pid", "is_hide", "is_link", "file_size", "tid"),
    "bf_folder": ("id", "name", "pid"),
    "bf_tag_v2": ("id", "name", "pid", "seq", "icon", "color", "born"),
    "bf_tag_join_file": ("id", "file_id", "tag_id", "born"),
    "bf_material_userdata": ("file_id", "note", "origin", "score"),
    "bf_material_v2": ("file_id", "w", "h", "colors"),
}


class LibraryError(RuntimeError):
    """素材库/数据库不可用或结构不符合预期。"""


# ---------------------------------------------------------------------------
# 连接与结构校验
# ---------------------------------------------------------------------------
def db_path(lib_root: Path | str) -> Path:
    return Path(lib_root) / ".bf" / "billfish.db"


def connect_ro(db_file: Path) -> sqlite3.Connection:
    uri = "file:" + urllib.parse.quote(db_file.resolve().as_posix(), safe="/:") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def connect_rw(db_file: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_file), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def check_schema(conn: sqlite3.Connection) -> dict:
    tables = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
    missing_tables = [t for t in REQUIRED_TABLES if t not in tables]
    missing_columns: dict[str, list[str]] = {}
    for table, cols in REQUIRED_COLUMNS.items():
        if table not in tables:
            continue
        have = {r[1] for r in conn.execute(f'pragma table_info("{table}")')}
        miss = [c for c in cols if c not in have]
        if miss:
            missing_columns[table] = miss
    version = None
    if "library" in tables:
        try:
            row = conn.execute("select version from library limit 1").fetchone()
            version = int(row[0]) if row else None
        except Exception:
            version = None
    return {
        "ok": not missing_tables and not missing_columns,
        "missing_tables": missing_tables,
        "missing_columns": missing_columns,
        "library_version": version,
    }


def table_count(conn: sqlite3.Connection, table: str) -> int:
    try:
        return int(conn.execute(f'select count(*) from "{table}"').fetchone()[0])
    except sqlite3.Error:
        return -1


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------
@dataclass
class Asset:
    file_id: int
    name: str
    folder_id: int
    folder_path: str
    path: Optional[str]
    exists: bool
    is_link: bool
    file_size: int
    ext: str
    type: str
    width: Optional[int] = None
    height: Optional[int] = None
    duration_ms: Optional[int] = None
    tags: list[str] = field(default_factory=list)
    note: str = ""
    origin: str = ""
    score: int = 0
    colors: list[str] = field(default_factory=list)
    media: dict[str, Any] = field(default_factory=dict)

    @property
    def duration_sec(self) -> Optional[float]:
        return round(self.duration_ms / 1000.0, 2) if self.duration_ms else None

    @property
    def orientation(self) -> Optional[str]:
        if not self.width or not self.height:
            return None
        if self.width > self.height * 1.05:
            return "landscape"
        if self.height > self.width * 1.05:
            return "portrait"
        return "square"

    def brief(self, note_limit: int = 300) -> dict:
        note = self.note or ""
        if note_limit and len(note) > note_limit:
            note = note[:note_limit].rstrip() + "…"
        return {
            "file_id": self.file_id,
            "name": self.name,
            "type": self.type,
            "ext": self.ext,
            "path": self.path,
            "exists": self.exists,
            "width": self.width,
            "height": self.height,
            "duration_sec": self.duration_sec,
            "folder": self.folder_path,
            "tags": list(self.tags),
            "note": note,
            "score": self.score,
        }

    def detail(self) -> dict:
        d = self.brief(note_limit=0)
        d.update(
            {
                "origin": self.origin,
                "file_size": self.file_size,
                "is_link": self.is_link,
                "orientation": self.orientation,
                "colors": list(self.colors),
                "media": dict(self.media),
            }
        )
        return d


def detect_type(ext: str) -> str:
    e = (ext or "").lower().lstrip(".")
    if e in IMAGE_EXTS:
        return "image"
    if e in VIDEO_EXTS:
        return "video"
    if e in AUDIO_EXTS:
        return "audio"
    if e in PROJECT_EXTS:
        return "project"
    return "other"


def normalize_type(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    key = str(value).strip().lower()
    if not key:
        return None
    return TYPE_ALIASES.get(key, key)


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------
def _folder_chain(folders: dict[int, tuple[str, int]], pid: int) -> list[str]:
    names: list[str] = []
    seen: set[int] = set()
    while pid and pid in folders and pid not in seen:
        seen.add(pid)
        name, parent = folders[pid]
        if name:
            names.append(name)
        pid = parent
    return list(reversed(names))


def parse_colors(raw: Optional[str]) -> list[str]:
    out: list[str] = []
    for part in (raw or "").split("|"):
        part = part.strip()
        if not part or "," not in part:
            continue
        try:
            _, color_s = part.split(",", 1)
            color = int(color_s)
        except ValueError:
            continue
        if color <= 0:
            continue
        out.append(f"#{color & 0xFFFFFF:06X}")
    return out[:8]


def _parse_media_info(extend: Optional[str]) -> list[dict]:
    if not extend:
        return []
    try:
        ext_obj = json.loads(extend)
        mi = json.loads(ext_obj.get("media_info_json_str") or "{}")
        return list((mi.get("media") or {}).get("track") or [])
    except Exception:
        return []


def _video_media(extend: Optional[str]) -> dict:
    out: dict[str, Any] = {}
    for tr in _parse_media_info(extend):
        kind = tr.get("@type")
        if kind == "Video" and "video" not in out:
            out["video"] = {k: tr.get(k) for k in ("Format", "CodecID", "Width", "Height", "FrameRate", "BitRate", "BitDepth") if tr.get(k) is not None}
        elif kind == "Audio" and "audio" not in out:
            out["audio"] = {k: tr.get(k) for k in ("Format", "CodecID", "BitRate", "Channels", "SamplingRate") if tr.get(k) is not None}
    return {k: v for k, v in out.items() if v}


def _audio_media(extend: Optional[str], bit_rate: Any, bpm: Any) -> dict:
    out: dict[str, Any] = {}
    if bit_rate:
        try:
            out["bit_rate"] = int(bit_rate)
        except (TypeError, ValueError):
            pass
    if bpm:
        try:
            out["bpm"] = int(bpm)
        except (TypeError, ValueError):
            pass
    for tr in _parse_media_info(extend):
        if tr.get("@type") == "Audio":
            for key, label in (("Format", "format"), ("Channels", "channels"), ("SamplingRate", "sampling_rate"), ("BitRate", "bit_rate")):
                if tr.get(key) is not None and label not in out:
                    out[label] = tr.get(key)
            break
    return out


def load_assets(conn: sqlite3.Connection, lib_root: Path | str, include_hidden: bool = False) -> list[Asset]:
    lib_root = Path(lib_root)
    folders = {
        int(r["id"]): (r["name"] or "", int(r["pid"] or 0))
        for r in conn.execute("select id, name, pid from bf_folder")
    }
    tag_rows = conn.execute(
        "select j.file_id as file_id, t.name as name "
        "from bf_tag_join_file j join bf_tag_v2 t on t.id = j.tag_id order by t.id"
    ).fetchall()
    tags_by_file: dict[int, list[str]] = defaultdict(list)
    for r in tag_rows:
        tags_by_file[int(r["file_id"])].append(r["name"])

    rows = conn.execute(
        """
        select f.id, f.name, f.pid, f.is_hide, f.is_link, f.file_size, f.tid,
               m.w, m.h, m.colors, m.is_recycle,
               v.duration as v_duration, v.bf_extend as v_extend,
               a.duration as a_duration, a.bit_rate as a_bit_rate, a.bpm as a_bpm, a.bf_extend as a_extend,
               u.note as note, u.origin as origin, u.score as score
        from bf_file f
        left join bf_material_v2 m on m.file_id = f.id
        left join bf_material_video v on v.file_id = f.id
        left join bf_material_audio a on a.file_id = f.id
        left join bf_material_userdata u on u.file_id = f.id
        order by f.id
        """
    ).fetchall()

    assets: list[Asset] = []
    for r in rows:
        if not include_hidden:
            if r["is_hide"]:
                continue
            if r["is_recycle"]:
                continue
        name = r["name"] or ""
        ext = Path(name).suffix.lower().lstrip(".")
        ftype = detect_type(ext)
        chain = _folder_chain(folders, int(r["pid"] or 0))
        p = lib_root.joinpath(*chain, name) if chain else lib_root / name
        exists = p.is_file()
        duration_ms = None
        media: dict[str, Any] = {}
        if r["v_duration"] is not None:
            duration_ms = int(r["v_duration"])
            media = _video_media(r["v_extend"])
        elif r["a_duration"] is not None:
            duration_ms = int(r["a_duration"])
            media = _audio_media(r["a_extend"], r["a_bit_rate"], r["a_bpm"])
        assets.append(
            Asset(
                file_id=int(r["id"]),
                name=name,
                folder_id=int(r["pid"] or 0),
                folder_path="/".join(chain),
                path=str(p),
                exists=exists,
                is_link=bool(r["is_link"]),
                file_size=int(r["file_size"] or 0),
                ext=ext,
                type=ftype,
                width=int(r["w"]) if r["w"] else None,
                height=int(r["h"]) if r["h"] else None,
                duration_ms=duration_ms,
                tags=list(tags_by_file.get(int(r["id"]), [])),
                note=r["note"] or "",
                origin=r["origin"] or "",
                score=int(r["score"] or 0),
                colors=parse_colors(r["colors"]),
                media=media,
            )
        )
    return assets


def get_asset(conn: sqlite3.Connection, lib_root: Path | str, file_id: int) -> Optional[Asset]:
    for a in load_assets(conn, lib_root, include_hidden=True):
        if a.file_id == int(file_id):
            return a
    return None


def list_tags(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        select t.id as id, t.name as name, count(j.file_id) as count
        from bf_tag_v2 t left join bf_tag_join_file j on j.tag_id = t.id
        group by t.id order by count desc, t.name
        """
    ).fetchall()
    return [{"id": int(r["id"]), "name": r["name"], "count": int(r["count"])} for r in rows]


def summarize(assets: Iterable[Asset]) -> dict:
    assets = list(assets)
    by_type: dict[str, int] = defaultdict(int)
    tagged = with_note = annotated = missing_tags = missing_note = 0
    for a in assets:
        by_type[a.type] += 1
        has_t = bool(a.tags)
        has_n = bool((a.note or "").strip())
        tagged += int(has_t)
        with_note += int(has_n)
        annotated += int(has_t or has_n)
        missing_tags += int(not has_t)
        missing_note += int(not has_n)
    return {
        "total": len(assets),
        "by_type": dict(by_type),
        "tagged": tagged,
        "with_note": with_note,
        "annotated": annotated,
        "missing_tags": missing_tags,
        "missing_note": missing_note,
        "untagged": len(assets) - tagged,
    }


# ---------------------------------------------------------------------------
# 检索
# ---------------------------------------------------------------------------
def search_assets(
    assets: Iterable[Asset],
    *,
    query: str = "",
    tags: Optional[list[str]] = None,
    type_: Optional[str] = None,
    folder: Optional[str] = None,
    min_duration_sec: Optional[float] = None,
    max_duration_sec: Optional[float] = None,
    orientation: Optional[str] = None,
    limit: int = 20,
) -> tuple[list[Asset], int]:
    """按关键词/标签/类型/时长/方向过滤，返回 (前 limit 条, 命中总数)。"""
    tokens = [t.lower() for t in (query or "").split() if t.strip()]
    want_tags = [str(t).strip().lower() for t in (tags or []) if str(t).strip()]
    type_filter = normalize_type(type_)
    orientation = (orientation or "").strip().lower() or None
    limit = max(1, min(int(limit or 20), 200))

    matched: list[tuple[int, Asset]] = []
    for a in assets:
        if type_filter and a.type != type_filter:
            continue
        if folder and folder.lower() not in (a.folder_path or "").lower():
            continue
        if want_tags:
            have = {t.lower() for t in a.tags}
            if not all(t in have for t in want_tags):
                continue
        if min_duration_sec is not None or max_duration_sec is not None:
            # 指定时长过滤时只看有时长的素材（音视频），图片/工程不参与
            if a.duration_ms is None:
                continue
            dur = a.duration_sec or 0.0
            if min_duration_sec is not None and dur < float(min_duration_sec):
                continue
            if max_duration_sec is not None and dur > float(max_duration_sec):
                continue
        if orientation and a.orientation != orientation:
            continue

        score = 0
        if tokens:
            hay_tags = " ".join(a.tags).lower()
            hay_name = (a.name or "").lower()
            hay_note = ((a.note or "") + " " + (a.origin or "")).lower()
            hay_folder = (a.folder_path or "").lower()
            hit = True
            for tok in tokens:
                s = 0
                if tok in hay_tags:
                    s += 5
                if tok in hay_name:
                    s += 3
                if tok in hay_note:
                    s += 2
                if tok in hay_folder:
                    s += 1
                if s == 0:
                    hit = False
                    break
                score += s
            if not hit:
                continue
        matched.append((score, a))

    matched.sort(key=lambda x: (-x[0], -x[1].file_id))
    total = len(matched)
    return [a for _, a in matched[:limit]], total


def filter_untagged(assets: Iterable[Asset], missing: str = "any") -> list[Asset]:
    missing = (missing or "any").lower()
    out: list[Asset] = []
    for a in assets:
        has_t = bool(a.tags)
        has_n = bool((a.note or "").strip())
        if missing == "tags":
            ok = not has_t
        elif missing == "note":
            ok = not has_n
        else:
            ok = (not has_t) or (not has_n)
        if ok:
            out.append(a)
    return out


# ---------------------------------------------------------------------------
# 写入（受控）
# ---------------------------------------------------------------------------
def _clean_tags(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = re.split(r"[,，;；\n]", values)
    out: list[str] = []
    seen: set[str] = set()
    for v in values or []:
        t = str(v).strip()
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return out


def backup_library(lib_root: Path | str) -> Path:
    dbf = db_path(lib_root)
    if not dbf.is_file():
        raise LibraryError(f"找不到 Billfish 数据库: {dbf}")
    ts = time.strftime("%Y%m%d-%H%M%S")
    dest = dbf.with_name(f"{dbf.name}.bak-{ts}")
    n = 1
    while dest.exists():
        dest = dbf.with_name(f"{dbf.name}.bak-{ts}-{n}")
        n += 1
    shutil.copy2(dbf, dest)
    return dest


def apply_annotations(
    lib_root: Path | str,
    annotations: list[dict],
    *,
    dry_run: bool = True,
    strict: bool = True,
    taxonomy_terms: Optional[set[str]] = None,
) -> dict:
    """批量写入标签/备注/评分/来源。

    annotations 每项字段：
        file_id (必填)
        add_tags      受控标签（strict 时必须在词表内）
        free_tags     自由标签（不校验词表）
        remove_tags   要移除的标签
        note          整段覆盖备注
        note_append   追加备注（换行拼接）
        score         0-5
        origin        来源链接/出处
    默认 dry_run=True 只返回预览；dry_run=False 时先备份 billfish.db 再提交。
    """
    lib_root = Path(lib_root)
    dbf = db_path(lib_root)
    if not dbf.is_file():
        raise LibraryError(f"找不到 Billfish 数据库: {dbf}")

    if annotations is None:
        annotations = []
    if isinstance(annotations, dict):
        annotations = annotations.get("annotations") or []

    # 1) 读取当前状态并校验（只读）
    conn = connect_ro(dbf)
    try:
        files = {int(r["id"]): r["name"] for r in conn.execute("select id, name from bf_file where is_hide = 0")}
        current_tags: dict[int, list[str]] = defaultdict(list)
        for r in conn.execute(
            "select j.file_id as fid, t.name as name "
            "from bf_tag_join_file j join bf_tag_v2 t on t.id = j.tag_id order by t.id"
        ):
            current_tags[int(r["fid"])].append(r["name"])
        userdata = {
            int(r["file_id"]): {"note": r["note"] or "", "origin": r["origin"] or "", "score": int(r["score"] or 0)}
            for r in conn.execute("select file_id, note, origin, score from bf_material_userdata")
        }
    finally:
        conn.close()

    errors: list[str] = []
    ops: list[dict] = []
    for i, raw in enumerate(annotations):
        if not isinstance(raw, dict):
            errors.append(f"[{i}] 标注项必须是对象")
            continue
        try:
            fid = int(raw.get("file_id"))
        except (TypeError, ValueError):
            errors.append(f"[{i}] 缺少或非法的 file_id: {raw.get('file_id')!r}")
            continue
        if fid not in files:
            errors.append(f"[{i}] file_id={fid} 不存在（或已隐藏）")
            continue

        add_tags = _clean_tags(raw.get("add_tags", raw.get("tags")))
        free_tags = _clean_tags(raw.get("free_tags"))
        remove_tags = _clean_tags(raw.get("remove_tags"))
        if strict and taxonomy_terms is not None:
            unknown = [t for t in add_tags if t not in taxonomy_terms]
            if unknown:
                errors.append(f"[{i}] file_id={fid} 标签不在词表: {', '.join(unknown)}（自由标签请放 free_tags）")
                continue

        note_set = raw.get("note") if isinstance(raw.get("note"), str) else None
        note_append = raw.get("note_append") if isinstance(raw.get("note_append"), str) else None
        origin = raw.get("origin") if isinstance(raw.get("origin"), str) else None
        score: Optional[int] = None
        if raw.get("score") is not None:
            try:
                score = int(raw.get("score"))
            except (TypeError, ValueError):
                errors.append(f"[{i}] score 应为 0-5 的整数: {raw.get('score')!r}")
                continue
            if not 0 <= score <= 5:
                errors.append(f"[{i}] score 超出 0-5: {score}")
                continue
        if not (add_tags or free_tags or remove_tags or note_set is not None or note_append is not None or score is not None or origin is not None):
            errors.append(f"[{i}] file_id={fid} 没有任何改动字段（add_tags / remove_tags / note / note_append / score / origin）")
            continue

        cur_tags = list(current_tags.get(fid, []))
        ud = userdata.get(fid, {"note": "", "origin": "", "score": 0})
        cur_note, cur_origin, cur_score = ud["note"], ud["origin"], ud["score"]

        new_tags = [t for t in cur_tags if t not in remove_tags]
        for t in add_tags + free_tags:
            if t not in new_tags:
                new_tags.append(t)
        new_note = cur_note
        if note_set is not None:
            new_note = note_set
        if note_append is not None:
            new_note = (new_note.rstrip("\n") + "\n" + note_append) if new_note.strip() else note_append
        new_origin = cur_origin if origin is None else origin
        new_score = cur_score if score is None else score

        ops.append(
            {
                "file_id": fid,
                "name": files[fid],
                "add_tags": add_tags + free_tags,
                "remove_tags": remove_tags,
                "note": new_note,
                "origin": new_origin,
                "score": new_score,
                "changed_note": new_note != cur_note,
                "changed_origin": new_origin != cur_origin,
                "changed_score": new_score != cur_score,
                "tags_before": cur_tags,
                "tags_after": new_tags,
                "note_before": cur_note,
                "note_after": new_note,
                "origin_before": cur_origin,
                "origin_after": new_origin,
                "score_before": cur_score,
                "score_after": new_score,
            }
        )

    if errors:
        return {"ok": False, "dry_run": dry_run, "backup": None, "count": 0, "changes": [], "errors": errors}

    changes = [
        {k: op[k] for k in (
            "file_id", "name", "tags_before", "tags_after", "note_before", "note_after",
            "origin_before", "origin_after", "score_before", "score_after",
        )}
        for op in ops
    ]
    if dry_run:
        return {"ok": True, "dry_run": True, "backup": None, "count": len(ops), "changes": changes, "errors": []}

    # 2) 备份后写入单个事务
    backup = backup_library(lib_root)
    wconn = connect_rw(dbf)
    try:
        wconn.execute("BEGIN IMMEDIATE")
        cur = wconn.cursor()
        now = int(time.time())
        for op in ops:
            fid = op["file_id"]
            for t in op["remove_tags"]:
                cur.execute(
                    "delete from bf_tag_join_file where file_id=? and tag_id in (select id from bf_tag_v2 where name=?)",
                    (fid, t),
                )
            for t in op["add_tags"]:
                row = cur.execute("select id from bf_tag_v2 where name=? order by id limit 1", (t,)).fetchone()
                if row:
                    tid = int(row[0])
                else:
                    cur.execute(
                        "insert into bf_tag_v2 (name, pid, seq, icon, color, born) values (?, 0, 0.9, 0, 0, ?)",
                        (t, now),
                    )
                    tid = int(cur.lastrowid)
                cur.execute(
                    "insert or ignore into bf_tag_join_file (file_id, tag_id, born) values (?, ?, ?)",
                    (fid, tid, now),
                )
            row = cur.execute(
                "select note, origin, score from bf_material_userdata where file_id=?", (fid,)
            ).fetchone()
            if row is None:
                if op["changed_note"] or op["changed_origin"] or op["changed_score"]:
                    cur.execute(
                        "insert into bf_material_userdata "
                        "(file_id, comments_summary, comments_count, comments_detail, note, origin, score, rotation, hflip, vflip, cover_tid) "
                        "values (?, '', 0, '', ?, ?, ?, 0, 0, 0, '0')",
                        (fid, op["note"], op["origin"], op["score"]),
                    )
            else:
                sets: list[str] = []
                params: list[Any] = []
                if op["changed_note"]:
                    sets.append("note=?")
                    params.append(op["note"])
                if op["changed_origin"]:
                    sets.append("origin=?")
                    params.append(op["origin"])
                if op["changed_score"]:
                    sets.append("score=?")
                    params.append(op["score"])
                if sets:
                    cur.execute(
                        f"update bf_material_userdata set {', '.join(sets)} where file_id=?",
                        (*params, fid),
                    )
        wconn.commit()
    except Exception:
        wconn.rollback()
        raise
    finally:
        wconn.close()

    return {"ok": True, "dry_run": False, "backup": str(backup), "count": len(ops), "changes": changes, "errors": []}
