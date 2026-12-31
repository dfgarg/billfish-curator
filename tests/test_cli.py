# -*- coding: utf-8 -*-
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import fixture  # noqa: E402


def run_cli(lib: Path, appdata: Path, args: list[str], stdin_text: str | None = None, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    env["BFCURATOR_APPDATA"] = str(appdata)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-m", "bfcurator", "--lib", str(lib)] + args,
        input=(stdin_text or "").encode("utf-8") if stdin_text is not None else None,
        capture_output=True, timeout=90, cwd=str(ROOT), env=env,
    )


class TestCli(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.lib = fixture.make_library(self.tmp / "lib")
        self.appdata = self.tmp / "appdata"

    def tearDown(self):
        self._td.cleanup()

    def _json(self, proc: subprocess.CompletedProcess):
        return json.loads(proc.stdout.decode("utf-8"))

    def test_doctor_stats_list_search_show(self):
        proc = run_cli(self.lib, self.appdata, ["doctor", "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
        info = self._json(proc)
        self.assertTrue(info["schema"]["ok"])
        self.assertEqual(info["summary"]["total"], 4)
        self.assertEqual(info["taxonomy"]["problems"], [])

        proc = run_cli(self.lib, self.appdata, ["stats", "--json"])
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(self._json(proc)["summary"]["total"], 4)

        proc = run_cli(self.lib, self.appdata, ["search", "demo", "--json"])
        data = self._json(proc)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["file_id"], 2)

        proc = run_cli(self.lib, self.appdata, ["list", "--type", "image", "--json"])
        self.assertEqual([i["file_id"] for i in self._json(proc)["items"]], [1])

        proc = run_cli(self.lib, self.appdata, ["show", "3", "--json"])
        asset = self._json(proc)["asset"]
        self.assertEqual(asset["type"], "audio")
        self.assertEqual(asset["duration_sec"], 62.04)

        proc = run_cli(self.lib, self.appdata, ["untagged", "--json"])
        self.assertEqual(self._json(proc)["total"], 4)

    def test_apply_cli_dryrun_then_apply(self):
        payload = json.dumps({"annotations": [{"file_id": 1, "add_tags": ["图片", "科技感"], "note": "深色海报"}]}, ensure_ascii=False)
        before = fixture.snapshot_db(self.lib)
        # 模拟 Windows 非控制台管道默认 cp1252 的 stdio 编码，确保中文 stdin 仍按 UTF-8 解析
        proc = run_cli(self.lib, self.appdata, ["apply", "-", "--json"], stdin_text=payload,
                       extra_env={"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"})
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
        res = self._json(proc)
        self.assertTrue(res["ok"] and res["dry_run"])
        self.assertEqual(fixture.snapshot_db(self.lib), before)

        proc = run_cli(self.lib, self.appdata, ["apply", "-", "--apply", "--json"], stdin_text=payload)
        self.assertEqual(proc.returncode, 0)
        res = self._json(proc)
        self.assertFalse(res["dry_run"])
        self.assertTrue(Path(res["backup"]).is_file())
        self.assertEqual(fixture.snapshot_db(self.lib)["joins"], 2)

        proc = run_cli(self.lib, self.appdata, ["show", "1", "--json"])
        self.assertEqual(self._json(proc)["asset"]["tags"], ["图片", "科技感"])

        # 非词表标签 → 返回码 1
        bad = json.dumps([{"file_id": 1, "add_tags": ["瞎写的标签"]}], ensure_ascii=False)
        proc = run_cli(self.lib, self.appdata, ["apply", "-", "--json"], stdin_text=bad)
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(self._json(proc)["ok"])

    def test_tags_mcp_config_and_backup(self):
        proc = run_cli(self.lib, self.appdata, ["tags", "--json"])
        self.assertEqual(proc.returncode, 0)
        data = self._json(proc)
        self.assertTrue(any(g["key"] == "style" for g in data["taxonomy"]["groups"]))

        proc = run_cli(self.lib, self.appdata, ["mcp-config", "--json"])
        self.assertEqual(proc.returncode, 0)
        cfg = self._json(proc)
        self.assertEqual(cfg["name"], "billfish-curator")
        self.assertEqual(cfg["ccswitch"]["type"], "stdio")
        self.assertIn("mcp", cfg["ccswitch"]["args"])

        proc = run_cli(self.lib, self.appdata, ["backup", "--json"])
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(Path(self._json(proc)["backup"]).is_file())


if __name__ == "__main__":
    unittest.main()
