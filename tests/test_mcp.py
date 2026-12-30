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


def run_mcp(lib: Path, appdata: Path, requests: list[dict]) -> tuple[list[dict], subprocess.CompletedProcess]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    env["BFCURATOR_APPDATA"] = str(appdata)
    payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "bfcurator", "mcp", "--lib", str(lib)],
        input=payload.encode("utf-8"), capture_output=True, timeout=90, cwd=str(ROOT), env=env,
    )
    lines = [l for l in proc.stdout.decode("utf-8", errors="replace").splitlines() if l.strip()]
    return [json.loads(l) for l in lines], proc


class TestMcp(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.lib = fixture.make_library(self.tmp / "lib")
        self.appdata = self.tmp / "appdata"

    def tearDown(self):
        self._td.cleanup()

    def test_protocol_and_tools_roundtrip(self):
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "bf_stats", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "bf_search", "arguments": {"query": "demo"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "bf_get_taxonomy", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "bf_extract_frames", "arguments": {"file_id": 1}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "bf_nope", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 8, "method": "ping"},
        ]
        resps, proc = run_mcp(self.lib, self.appdata, reqs)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace")[-800:])
        by_id = {r["id"]: r for r in resps}
        self.assertEqual(len(resps), 8)  # 通知不回包
        self.assertEqual(by_id[1]["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "billfish-curator")
        tools = [t["name"] for t in by_id[2]["result"]["tools"]]
        self.assertEqual(tools, ["bf_stats", "bf_search", "bf_get", "bf_list_untagged", "bf_list_tags", "bf_get_taxonomy", "bf_extract_frames", "bf_apply_annotations", "bf_backup"])
        stats = by_id[3]["result"]["structuredContent"]
        self.assertTrue(stats["ok"])
        self.assertEqual(stats["summary"]["total"], 4)
        search = by_id[4]["result"]["structuredContent"]
        self.assertEqual(search["total_matched"], 1)
        self.assertEqual(search["items"][0]["file_id"], 2)
        tax = by_id[5]["result"]["structuredContent"]["taxonomy"]
        self.assertIn("科技感", [t for g in tax["groups"] for t in g["terms"]])
        frames = by_id[6]["result"]["structuredContent"]
        self.assertEqual(frames["type"], "image")
        self.assertTrue(Path(frames["path"]).is_file())
        self.assertTrue(by_id[7]["result"]["isError"])
        self.assertEqual(by_id[8]["result"], {})

    def test_apply_dryrun_then_apply(self):
        before = fixture.snapshot_db(self.lib)
        annot = [{"file_id": 1, "add_tags": ["图片", "科技感"], "note": "画面：深色海报"}]
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "bf_apply_annotations", "arguments": {"annotations": annot}}},
        ]
        resps, proc = run_mcp(self.lib, self.appdata, reqs)
        self.assertEqual(proc.returncode, 0)
        payload = resps[0]["result"]["structuredContent"]
        self.assertTrue(payload["ok"] and payload["dry_run"])
        self.assertIn("hint", payload)
        self.assertEqual(fixture.snapshot_db(self.lib), before)

        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "bf_apply_annotations", "arguments": {"annotations": annot, "dry_run": False}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "bf_search", "arguments": {"tags": ["科技感"]}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "bf_get", "arguments": {"file_id": 1}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "bf_list_untagged", "arguments": {}}},
        ]
        resps, proc = run_mcp(self.lib, self.appdata, reqs)
        by_id = {r["id"]: r for r in resps}
        applied = by_id[1]["result"]["structuredContent"]
        self.assertTrue(applied["ok"] and not applied["dry_run"])
        self.assertTrue(Path(applied["backup"]).is_file())
        found = by_id[2]["result"]["structuredContent"]
        self.assertEqual([i["file_id"] for i in found["items"]], [1])
        detail = by_id[3]["result"]["structuredContent"]["asset"]
        self.assertEqual(detail["tags"], ["图片", "科技感"])
        self.assertEqual(detail["note"], "画面：深色海报")
        pending = by_id[4]["result"]["structuredContent"]
        self.assertEqual(sorted(i["file_id"] for i in pending["items"]), [2, 3, 4])

    def test_missing_lib_reports_error_not_crash(self):
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "bf_stats", "arguments": {}}},
        ]
        resps, proc = run_mcp(self.tmp / "nope", self.appdata, reqs)
        self.assertEqual(proc.returncode, 0)
        by_id = {r["id"]: r for r in resps}
        self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-06-18")
        self.assertTrue(by_id[2]["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
