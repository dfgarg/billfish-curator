# -*- coding: utf-8 -*-
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import fixture  # noqa: E402
from bfcurator import config, db, media, taxonomy  # noqa: E402


class BaseCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.lib = fixture.make_library(self.tmp / "lib")
        self._old_appdata = os.environ.get("BFCURATOR_APPDATA")
        os.environ["BFCURATOR_APPDATA"] = str(self.tmp / "appdata")

    def tearDown(self):
        if self._old_appdata is None:
            os.environ.pop("BFCURATOR_APPDATA", None)
        else:
            os.environ["BFCURATOR_APPDATA"] = self._old_appdata
        self._td.cleanup()

    def conn(self):
        return db.connect_ro(db.db_path(self.lib))


class TestRead(BaseCase):
    def test_load_assets(self):
        conn = self.conn()
        try:
            schema = db.check_schema(conn)
            self.assertTrue(schema["ok"], schema)
            self.assertEqual(schema["library_version"], 41)
            assets = db.load_assets(conn, self.lib)
        finally:
            conn.close()
        self.assertEqual(len(assets), 4)
        by_id = {a.file_id: a for a in assets}
        self.assertEqual(by_id[1].type, "image")
        self.assertEqual((by_id[1].width, by_id[1].height), (1200, 675))
        self.assertTrue(by_id[1].exists)
        self.assertEqual(by_id[1].colors[0], "#050505")
        self.assertEqual(by_id[2].type, "video")
        self.assertEqual(by_id[2].duration_sec, 61.5)
        self.assertEqual(by_id[2].orientation, "landscape")
        self.assertEqual(by_id[3].type, "audio")
        self.assertEqual(by_id[3].duration_sec, 62.04)
        self.assertEqual(by_id[3].media.get("bit_rate"), 128000)
        self.assertEqual(by_id[4].type, "project")
        self.assertEqual(by_id[4].folder_path, "sucaiku")

    def test_summary(self):
        conn = self.conn()
        try:
            s = db.summarize(db.load_assets(conn, self.lib))
        finally:
            conn.close()
        self.assertEqual(s["total"], 4)
        self.assertEqual(s["untagged"], 4)
        self.assertEqual(s["by_type"], {"image": 1, "video": 1, "audio": 1, "project": 1})


class TestSearch(BaseCase):
    def test_query_and_filters(self):
        conn = self.conn()
        try:
            assets = db.load_assets(conn, self.lib)
        finally:
            conn.close()
        items, total = db.search_assets(assets, query="demo")
        self.assertEqual(total, 1)
        self.assertEqual(items[0].file_id, 2)

        items, total = db.search_assets(assets, type_="视频")
        self.assertEqual(total, 1)
        self.assertEqual(items[0].file_id, 2)

        items, total = db.search_assets(assets, type_="image", folder="sucaiku/image")
        self.assertEqual([a.file_id for a in items], [1])

        items, total = db.search_assets(assets, min_duration_sec=60)
        self.assertEqual(sorted(a.file_id for a in items), [2, 3])

        items, total = db.search_assets(assets, max_duration_sec=10)
        self.assertEqual(total, 0)

        items, total = db.search_assets(assets, orientation="portrait")
        self.assertEqual(total, 0)


class TestApply(BaseCase):
    ANNOT = [
        {
            "file_id": 1,
            "add_tags": ["图片", "科技感", "参考-配色"],
            "note": "【画面】深色海报\n【可借鉴】高对比排版\n【适用】片头参考",
            "score": 4,
        }
    ]

    def test_dry_run_does_not_write(self):
        before = fixture.snapshot_db(self.lib)
        res = db.apply_annotations(self.lib, self.ANNOT, dry_run=True, strict=True, taxonomy_terms=taxonomy.load_taxonomy().terms)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["changes"][0]["tags_after"], ["图片", "科技感", "参考-配色"])
        self.assertEqual(fixture.snapshot_db(self.lib), before)
        # 没生成备份
        self.assertEqual(list((self.lib / ".bf").glob("billfish.db.bak-*")), [])

    def test_apply_writes_and_backs_up(self):
        res = db.apply_annotations(self.lib, self.ANNOT, dry_run=False, strict=True, taxonomy_terms=taxonomy.load_taxonomy().terms)
        self.assertTrue(res["ok"], res)
        self.assertTrue(Path(res["backup"]).is_file())
        conn = self.conn()
        try:
            a = db.get_asset(conn, self.lib, 1)
            tags = db.list_tags(conn)
        finally:
            conn.close()
        self.assertEqual(a.tags, ["图片", "科技感", "参考-配色"])
        self.assertEqual(a.score, 4)
        self.assertIn("高对比排版", a.note)
        used = {t["name"]: t["count"] for t in tags}
        self.assertEqual(used["科技感"], 1)
        # 检索能按标签/备注命中
        conn = self.conn()
        try:
            assets = db.load_assets(conn, self.lib)
        finally:
            conn.close()
        items, _ = db.search_assets(assets, tags=["科技感"])
        self.assertEqual([x.file_id for x in items], [1])
        items, _ = db.search_assets(assets, query="高对比")
        self.assertEqual([x.file_id for x in items], [1])

    def test_strict_rejects_unknown_tag_and_free_tags_bypass(self):
        terms = taxonomy.load_taxonomy().terms
        res = db.apply_annotations(self.lib, [{"file_id": 2, "add_tags": ["不存在的词"]}], dry_run=True, strict=True, taxonomy_terms=terms)
        self.assertFalse(res["ok"])
        self.assertIn("不在词表", res["errors"][0])
        res = db.apply_annotations(
            self.lib, [{"file_id": 2, "add_tags": ["视频"], "free_tags": ["自定义词"]}], dry_run=False, strict=True, taxonomy_terms=terms
        )
        self.assertTrue(res["ok"], res)
        conn = self.conn()
        try:
            self.assertEqual(db.get_asset(conn, self.lib, 2).tags, ["视频", "自定义词"])
        finally:
            conn.close()

    def test_remove_append_and_idempotent(self):
        terms = taxonomy.load_taxonomy().terms
        db.apply_annotations(self.lib, self.ANNOT, dry_run=False, strict=True, taxonomy_terms=terms)
        # 再次写入相同标签：不产生重复关联
        db.apply_annotations(self.lib, self.ANNOT, dry_run=False, strict=True, taxonomy_terms=terms)
        res = db.apply_annotations(
            self.lib,
            [{"file_id": 1, "remove_tags": ["科技感"], "note_append": "补充：适合做开场", "score": 5}],
            dry_run=False,
            strict=True,
            taxonomy_terms=terms,
        )
        self.assertTrue(res["ok"], res)
        conn = self.conn()
        try:
            a = db.get_asset(conn, self.lib, 1)
            joins = conn.execute("select count(*) from bf_tag_join_file where file_id=1").fetchone()[0]
        finally:
            conn.close()
        self.assertNotIn("科技感", a.tags)
        self.assertEqual(joins, 2)
        self.assertIn("补充：适合做开场", a.note)
        self.assertEqual(a.score, 5)

    def test_errors_for_bad_file_id_or_score(self):
        res = db.apply_annotations(self.lib, [{"file_id": 999, "add_tags": ["图片"]}], dry_run=True)
        self.assertFalse(res["ok"])
        self.assertIn("不存在", res["errors"][0])
        res = db.apply_annotations(self.lib, [{"file_id": 1, "score": 9}], dry_run=True)
        self.assertFalse(res["ok"])
        res = db.apply_annotations(self.lib, [{"file_id": 1}], dry_run=True)
        self.assertFalse(res["ok"])

    def test_untagged_filter(self):
        conn = self.conn()
        try:
            assets = db.load_assets(conn, self.lib)
        finally:
            conn.close()
        db.apply_annotations(self.lib, self.ANNOT, dry_run=False, strict=True, taxonomy_terms=taxonomy.load_taxonomy().terms)
        conn = self.conn()
        try:
            assets = db.load_assets(conn, self.lib)
        finally:
            conn.close()
        self.assertEqual([a.file_id for a in db.filter_untagged(assets, "any")], [2, 3, 4])
        self.assertEqual([a.file_id for a in db.filter_untagged(assets, "tags")], [2, 3, 4])


class TestTaxonomy(unittest.TestCase):
    def test_bundled_taxonomy_valid_and_unique(self):
        tax = taxonomy.load_taxonomy(ROOT / "src" / "bfcurator" / "resources" / "taxonomy.yaml")
        self.assertEqual(tax.validate(), [])
        self.assertGreaterEqual(len(tax.groups), 5)
        self.assertIn("科技感", tax.terms)
        self.assertEqual(tax.group_of("科技感"), "风格质感")

    def test_duplicate_detection(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "t.yaml"
            p.write_text("version: 1\nname: t\ngroups:\n  - key: a\n    name: A\n    terms: [x, y]\n  - key: b\n    name: B\n    terms: [y]\n", encoding="utf-8")
            problems = taxonomy.load_taxonomy(p).validate()
            self.assertTrue(any("重复" in s for s in problems))


class TestConfig(BaseCase):
    def test_billfish_recent_lib(self):
        old = os.environ.get("APPDATA")
        os.environ["APPDATA"] = str(self.tmp / "roaming")
        try:
            ini = self.tmp / "roaming" / "Billfish" / "config" / "recent_lib.ini"
            ini.parent.mkdir(parents=True, exist_ok=True)
            ini.write_text("[LoadDefaultLibType]\nType=0\nLastLoadLibPath=D:\\\\BillfishLib\\\\\n\n[ResourceLibsVector]\n1\\Path=D:/BillfishLib\n", encoding="utf-8")
            self.assertEqual(config.billfish_recent_lib(), Path("D:\\BillfishLib"))
        finally:
            if old is None:
                os.environ.pop("APPDATA", None)
            else:
                os.environ["APPDATA"] = old

    def test_resolve_lib_priority(self):
        os.environ["BFCURATOR_LIB"] = str(self.lib)
        try:
            lib, source = config.resolve_lib()
            self.assertEqual(Path(lib), self.lib)
            self.assertIn("BFCURATOR_LIB", source)
            lib2, source2 = config.resolve_lib(str(self.lib))
            self.assertEqual(source2, "--lib")
        finally:
            os.environ.pop("BFCURATOR_LIB", None)


class TestFrames(BaseCase):
    def test_extract_frames_from_generated_video(self):
        ffmpeg = media.find_ffmpeg()
        if not ffmpeg:
            self.skipTest("没有 ffmpeg")
        video = self.lib / "sucaiku" / "video" / "gen.mp4"
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10", "-t", "1.2", "-pix_fmt", "yuv420p", str(video)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if not video.is_file() or video.stat().st_size == 0:
            self.skipTest(f"生成测试视频失败: {r.stderr[-200:]}")
        os.environ["BFCURATOR_FRAMES_DIR"] = str(self.tmp / "frames")
        try:
            out = media.extract_video_frames(video, 1200, count=3, file_id=99)
        finally:
            os.environ.pop("BFCURATOR_FRAMES_DIR", None)
        self.assertEqual(out["count"], 3)
        for f in out["frames"]:
            self.assertTrue(Path(f).is_file())
        self.assertTrue(Path(out["contact_sheet"]).is_file())
        self.assertGreater(Path(out["contact_sheet"]).stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
