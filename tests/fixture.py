# -*- coding: utf-8 -*-
"""测试用：在临时目录里搭一个最小 Billfish 资源库（结构与真实库 3.1.5.12 / 库版本 41 对齐）。"""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE bf_file (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, pid INTEGER NOT NULL, is_hide INTEGER, is_link INTEGER, file_size INTEGER, ctime INTEGER, mtime INTEGER, md5 TEXT, tid INTEGER, born INTEGER, ttid INTEGER);
CREATE TABLE bf_folder (id INTEGER PRIMARY KEY AUTOINCREMENT, born INTEGER, pid INTEGER NOT NULL, name TEXT, desc TEXT, cover_tid INTEGER, hide INTEGER, seq REAL, color INTEGER, is_recycle INTEGER);
CREATE TABLE bf_tag_v2(id integer primary key autoincrement,name text,pid integer,seq real,icon integer,color integer,born integer);
CREATE TABLE bf_tag_join_file(id integer primary key autoincrement, file_id integer, tag_id integer, born integer,unique(file_id, tag_id) on conflict ignore);
CREATE TABLE bf_tag_group(id integer primary key autoincrement, name TEXT, color INTEGER, born INTEGER, pid INTEGER);
CREATE TABLE bf_material_v2 (file_id INTEGER PRIMARY KEY,status INTEGER,thumb_tid INTEGER,image_tid INTEGER,w INTEGER,h INTEGER,is_recycle INTEGER,colors TEXT);
CREATE TABLE bf_material_video (id INTEGER PRIMARY KEY AUTOINCREMENT, file_id INTEGER NOT NULL, duration INTEGER, rotation INTEGER, bf_extend TEXT, unique(file_id) on conflict replace);
CREATE TABLE bf_material_audio (id INTEGER PRIMARY KEY AUTOINCREMENT, file_id INTEGER NOT NULL, duration INTEGER, bit_rate INTEGER, bpm INTEGER, bf_extend TEXT, unique(file_id) on conflict replace);
CREATE TABLE bf_material_image (id INTEGER PRIMARY KEY AUTOINCREMENT, file_id INTEGER NOT NULL, rotation INTEGER, hflip INTEGER, vflip INTEGER, bf_extend TEXT, unique(file_id) on conflict replace);
CREATE TABLE bf_material_userdata (id INTEGER PRIMARY KEY AUTOINCREMENT, file_id INTEGER NOT NULL, comments_summary TEXT, comments_count INTEGER, comments_detail TEXT, note TEXT, origin TEXT, score INTEGER, rotation INTEGER, hflip INTEGER, vflip INTEGER, cover_tid TEXT, unique(file_id) on conflict replace);
CREATE TABLE bf_recycle(id integer primary key autoincrement, file_id INTEGER, folder_id INTEGER, born INTEGER, original_name TEXT, recycle_name TEXT);
CREATE TABLE library (id INTEGER PRIMARY KEY AUTOINCREMENT, version INTEGER, platform TEXT);
"""


def make_library(root: Path, with_video: bool = True) -> Path:
    root = Path(root)
    bf = root / ".bf"
    img = root / "sucaiku" / "image"
    vid = root / "sucaiku" / "video"
    aud = root / "sucaiku" / "audio"
    for d in (bf, img, vid, aud):
        d.mkdir(parents=True, exist_ok=True)

    (img / "poster.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 128)
    (vid / "demo.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 128)
    (aud / "music.mp3").write_bytes(b"ID3" + b"0" * 128)
    (root / "sucaiku" / "motion.aep").write_bytes(b"RIFX" + b"0" * 64)

    now = int(time.time())
    con = sqlite3.connect(root / ".bf" / "billfish.db")
    con.executescript(SCHEMA)
    cur = con.cursor()
    cur.execute("insert into library (version, platform) values (41, 'win')")
    cur.execute("insert into bf_tag_group (id, name, color, born, pid) values (1, '常用标签', 0, ?, 0)", (now,))
    for fid, name, pid, seq in ((4, "sucaiku", 0, 0.9), (5, "image", 4, 0.5), (6, "video", 4, 0.9), (7, "audio", 4, 0.95)):
        cur.execute("insert into bf_folder (id, born, pid, name, desc, cover_tid, hide, seq, color, is_recycle) values (?,?,?,?, '', 0, 0, ?, 0, 0)", (fid, now, pid, name, seq))

    files = [
        (1, "poster.jpg", 5, 1000, 20),
        (2, "demo.mp4", 6, 5000, 220),
        (3, "music.mp3", 7, 2000, 210),
        (4, "motion.aep", 4, 3000, 999),
    ]
    for fid, name, pid, size, tid in files:
        cur.execute(
            "insert into bf_file (id, name, pid, is_hide, is_link, file_size, ctime, mtime, md5, tid, born, ttid) values (?,?,?,0,0,?,?,?,'',?,?,0)",
            (fid, name, pid, size, now, now, tid, now),
        )
    cur.execute("insert into bf_material_v2 values (1,1,0,0,1200,675,0,'69.08,328965|30.0,16777215')")
    cur.execute("insert into bf_material_v2 values (2,1,60,60,2560,1440,0,'80.0,2500143')")
    cur.execute("insert into bf_material_v2 values (3,1,60,60,480,280,0,'')")
    cur.execute("insert into bf_material_v2 values (4,1,0,0,1920,1080,0,'')")
    cur.execute("insert into bf_material_video (file_id, duration, rotation, bf_extend) values (2, 61500, 0, '')")
    cur.execute("insert into bf_material_audio (file_id, duration, bit_rate, bpm, bf_extend) values (3, 62040, 128000, 0, '')")
    cur.execute("insert into bf_material_image (file_id, rotation, hflip, vflip, bf_extend) values (1, 0, 0, 0, '')")
    con.commit()
    con.close()
    return root


def snapshot_db(root: Path) -> dict:
    """读取标签/备注状态，用于断言 dry-run 不改库。"""
    con = sqlite3.connect(Path(root) / ".bf" / "billfish.db")
    try:
        tags = con.execute("select count(*) from bf_tag_v2").fetchone()[0]
        joins = con.execute("select count(*) from bf_tag_join_file").fetchone()[0]
        ud = con.execute("select count(*) from bf_material_userdata").fetchone()[0]
        return {"tags": tags, "joins": joins, "userdata": ud}
    finally:
        con.close()
