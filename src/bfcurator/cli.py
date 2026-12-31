# -*- coding: utf-8 -*-
"""bfcurator 命令行入口。"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import config, db, media, mcp_server, taxonomy
from .version import __version__


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _setup_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    # Windows 非控制台管道下 sys.stdin 默认用本地编码（如 cp1252），需固定为 UTF-8
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass


def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _fail(msg: str, code: int = 2) -> int:
    print(f"错误: {msg}", file=sys.stderr)
    return code


def _resolve_lib(args) -> tuple[Path, str]:
    return config.resolve_lib(getattr(args, "lib", None))


def _taxonomy_path(args) -> str | None:
    return getattr(args, "taxonomy_path", None)


def _load(args):
    lib, source = _resolve_lib(args)
    dbf = db.db_path(lib)
    if not dbf.is_file():
        raise db.LibraryError(f"找不到 Billfish 数据库: {dbf}")
    conn = db.connect_ro(dbf)
    try:
        schema = db.check_schema(conn)
        if not schema["ok"]:
            raise db.LibraryError(f"Billfish 数据库结构与预期不符（可能 Billfish 升级了）: {json.dumps(schema, ensure_ascii=False)}")
        assets = db.load_assets(conn, lib)
        tags = db.list_tags(conn)
        summary = db.summarize(assets)
    finally:
        conn.close()
    return lib, source, assets, tags, summary, schema


def _fmt_meta(a: db.Asset) -> str:
    meta = [a.type]
    if a.width and a.height:
        meta.append(f"{a.width}×{a.height}")
    if a.duration_sec:
        meta.append(f"{a.duration_sec:g}s")
    return " · ".join(meta)


def _fmt_asset(a: db.Asset, note_limit: int = 240) -> str:
    lines = [f"#{a.file_id}  [{_fmt_meta(a)}]  {a.name}"]
    lines.append("    标签: " + (" / ".join(a.tags) if a.tags else "（无）"))
    note = (a.note or "").strip()
    if note:
        if note_limit and len(note) > note_limit:
            note = note[:note_limit].rstrip() + "…"
        lines.append("    备注: " + note.replace("\n", "\n          "))
    lines.append("    路径: " + (a.path or "(未知)") + ("" if a.exists else "   [文件不存在]"))
    return "\n".join(lines)


def _print_assets(items: list[db.Asset], total: int | None = None, note_limit: int = 240) -> None:
    if total is not None:
        print(f"命中 {total} 条，显示 {len(items)} 条\n")
    for i, a in enumerate(items, 1):
        print(_fmt_asset(a, note_limit))
        print()
    if not items:
        print("（没有符合条件的素材）")


def _billfish_running() -> bool:
    try:
        if sys.platform == "win32":
            r = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq Billfish.exe", "/NH"],
                capture_output=True, text=True, timeout=10, encoding="gbk", errors="ignore",
            )
            return "Billfish.exe" in (r.stdout or "")
    except Exception:
        pass
    return False


# ---------------------------------------------------------------------------
# 命令实现
# ---------------------------------------------------------------------------
def cmd_doctor(args) -> int:
    info: dict = {"version": __version__, "python": sys.executable, "config_dir": str(config.app_dir())}
    try:
        lib, source = _resolve_lib(args)
        info["lib"] = str(lib)
        info["lib_source"] = source
        dbf = db.db_path(lib)
        info["db_path"] = str(dbf)
        info["db_exists"] = dbf.is_file()
        if dbf.is_file():
            conn = db.connect_ro(dbf)
            try:
                info["schema"] = db.check_schema(conn)
                if info["schema"]["ok"]:
                    assets = db.load_assets(conn, lib)
                    info["summary"] = db.summarize(assets)
                    info["tag_count"] = sum(1 for t in db.list_tags(conn) if t["count"] > 0)
            finally:
                conn.close()
    except Exception as e:  # noqa: BLE001
        info["lib_error"] = str(e)

    try:
        tax = taxonomy.load_taxonomy(_taxonomy_path(args))
        info["taxonomy"] = {
            "path": tax.path, "name": tax.name, "groups": len(tax.groups),
            "terms": len(tax.terms), "problems": tax.validate(),
        }
    except Exception as e:  # noqa: BLE001
        info["taxonomy"] = {"error": str(e)}

    info["billfish_running"] = _billfish_running()
    info["ffmpeg"] = media.find_ffmpeg()
    info["mcp"] = {"command": sys.executable, "args": ["-m", "bfcurator", "mcp"]}
    if info.get("lib"):
        info["mcp"]["args"] += ["--lib", info["lib"]]

    if args.json:
        _print_json(info)
        return 0 if info.get("schema", {}).get("ok") else 1

    ok = "✓"
    bad = "✗"
    print(f"bfcurator v{__version__}  (python: {sys.executable})")
    print(f"配置目录: {info['config_dir']}")
    if info.get("lib"):
        print(f"素材库:   {info['lib']}   ({info['lib_source']})")
    else:
        print(f"{bad} 素材库: 未定位 —— {info.get('lib_error')}")
    schema = info.get("schema")
    if info.get("db_exists") and schema:
        if schema.get("ok"):
            print(f"{ok} 数据库: 结构正常，库版本 {schema.get('library_version')}  ({info['db_path']})")
        else:
            print(f"{bad} 数据库: 结构不符 {json.dumps(schema, ensure_ascii=False)}")
    elif info.get("db_exists") is False:
        print(f"{bad} 数据库不存在: {info.get('db_path')}")
    s = info.get("summary")
    if s:
        by = s.get("by_type", {})
        detail = " / ".join(f"{k} {v}" for k, v in by.items())
        print(f"{ok} 素材: {s['total']} 条（{detail}）")
        print(f"   已打标签 {s['tagged']} · 有备注 {s['with_note']} · 未打标签 {s['untagged']} · 库内标签 {info.get('tag_count')} 个")
    tax = info.get("taxonomy", {})
    if "error" in tax:
        print(f"{bad} 词表: {tax['error']}")
    else:
        print(f"{ok} 词表: {tax['path']}（{tax['groups']} 组 / {tax['terms']} 词）")
        for p in tax.get("problems", []):
            print(f"   ! {p}")
    print(f"Billfish 进程: {'运行中（写入没问题，界面切走再切回可看到新值）' if info.get('billfish_running') else '未运行'}")
    print(f"ffmpeg: {info.get('ffmpeg') or '未找到（安装 imageio-ffmpeg 即可）'}")
    return 0 if info.get("schema", {}).get("ok") else 1


def cmd_stats(args) -> int:
    try:
        lib, source, assets, tags, summary, schema = _load(args)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))
    folders: dict[str, int] = {}
    for a in assets:
        folders[a.folder_path or "(根)"] = folders.get(a.folder_path or "(根)", 0) + 1
    data = {
        "library": str(lib),
        "library_version": schema.get("library_version"),
        "summary": summary,
        "folders": folders,
        "top_tags": [t for t in tags if t["count"] > 0][:30],
    }
    if args.json:
        _print_json(data)
        return 0
    s = summary
    print(f"素材库: {lib}")
    print(f"素材 {s['total']} 条（" + " / ".join(f"{k} {v}" for k, v in s["by_type"].items()) + "）")
    print(f"已打标签 {s['tagged']} · 有备注 {s['with_note']} · 未打标签 {s['untagged']} · 缺备注 {s['missing_note']}")
    print("文件夹: " + "；".join(f"{k or '(根)'} {v}" for k, v in sorted(folders.items())))
    print("标签: " + (", ".join(f"{t['name']}×{t['count']}" for t in data["top_tags"]) if data["top_tags"] else "（暂无）"))
    return 0


def _search_and_print(args, query: str, untagged: bool = False) -> int:
    try:
        lib, source, assets, tags, summary, schema = _load(args)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))
    if untagged:
        pool = assets
        tf = db.normalize_type(getattr(args, "type", None))
        if tf:
            pool = [a for a in pool if a.type == tf]
        pending = db.filter_untagged(pool, missing=getattr(args, "missing", "any") or "any")
        pending.sort(key=lambda a: a.file_id)
        limit = max(1, min(int(getattr(args, "limit", 50) or 50), 200))
        total = len(pending)
        items = pending[:limit]
    else:
        items, total = db.search_assets(
            assets,
            query=query,
            tags=getattr(args, "tag", None) or [],
            type_=getattr(args, "type", None) or None,
            folder=getattr(args, "folder", None) or None,
            min_duration_sec=getattr(args, "min_duration_sec", None),
            max_duration_sec=getattr(args, "max_duration_sec", None),
            orientation=getattr(args, "orientation", None) or None,
            limit=int(getattr(args, "limit", 20) or 20),
        )
    if args.json:
        _print_json({"ok": True, "total": total, "count": len(items), "items": [a.brief() for a in items]})
    else:
        _print_assets(items, total)
    return 0


def cmd_list(args) -> int:
    return _search_and_print(args, "")


def cmd_search(args) -> int:
    return _search_and_print(args, " ".join(args.query or []))


def cmd_untagged(args) -> int:
    return _search_and_print(args, "", untagged=True)


def cmd_show(args) -> int:
    try:
        lib, source = _resolve_lib(args)
        conn = db.connect_ro(db.db_path(lib))
        try:
            asset = db.get_asset(conn, lib, args.file_id)
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))
    if asset is None:
        return _fail(f"找不到 file_id={args.file_id}")
    if args.json:
        _print_json({"ok": True, "asset": asset.detail()})
        return 0
    d = asset.detail()
    print(f"#{d['file_id']}  {d['name']}")
    print(f"类型: {d['type']} ({d['ext']})   尺寸: {d['width']}×{d['height']}   方向: {d.get('orientation')}")
    if d["duration_sec"]:
        print(f"时长: {d['duration_sec']} 秒")
    print(f"文件夹: {d['folder']}")
    print(f"路径: {d['path']}  {'[存在]' if d['exists'] else '[文件不存在]'}")
    print(f"文件大小: {d['file_size']:,} 字节   链接导入: {'是' if d['is_link'] else '否'}")
    print("标签: " + (" / ".join(d["tags"]) if d["tags"] else "（无）"))
    print(f"评分: {d['score']}")
    if d.get("origin"):
        print(f"来源: {d['origin']}")
    if d.get("colors"):
        print("主色: " + " ".join(d["colors"]))
    if d.get("media"):
        print("媒体信息: " + json.dumps(d["media"], ensure_ascii=False))
    print("备注:")
    print(d["note"] or "（无）")
    return 0


def cmd_tags(args) -> int:
    try:
        lib, source, assets, tags, summary, schema = _load(args)
        tax = taxonomy.load_taxonomy(_taxonomy_path(args))
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))
    if args.json:
        _print_json({"ok": True, "taxonomy": tax.to_dict(), "existing_tags": tags, "problems": tax.validate()})
        return 0
    print(f"词表: {tax.name} v{tax.version}  ({tax.path})")
    for g in tax.groups:
        print(f"  [{g.name}] {g.description}")
        print("     " + " / ".join(g.terms))
    print()
    used = [t for t in tags if t["count"] > 0]
    print("库内已有标签: " + (", ".join(f"{t['name']}×{t['count']}" for t in used) if used else "（暂无）"))
    for p in tax.validate():
        print("  ! " + p)
    return 0


def cmd_taxonomy(args) -> int:
    try:
        tax = taxonomy.load_taxonomy(_taxonomy_path(args))
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))
    if args.json:
        _print_json({"ok": True, "taxonomy": tax.to_dict(), "problems": tax.validate()})
        return 0
    print(f"{tax.name}  v{tax.version}")
    print(f"{tax.description}\n路径: {tax.path}\n")
    for g in tax.groups:
        print(f"[{g.name}]  ({g.key})  {g.description}")
        print("  " + " / ".join(g.terms) + "\n")
    problems = tax.validate()
    print("校验: " + ("通过" if not problems else "; ".join(problems)))
    return 0 if not problems else 1


def cmd_apply(args) -> int:
    try:
        lib, source = _resolve_lib(args)
        if args.input == "-":
            buf = getattr(sys.stdin, "buffer", None)
            raw = buf.read().decode("utf-8-sig") if buf is not None else sys.stdin.read()
        else:
            raw = Path(args.input).read_text(encoding="utf-8-sig")
        data = json.loads(raw)
        annotations = data.get("annotations") if isinstance(data, dict) else data
        if not isinstance(annotations, list):
            return _fail("输入 JSON 应是标注数组，或 {\"annotations\": [...]}")
    except Exception as e:  # noqa: BLE001
        return _fail(f"读取/解析输入失败: {e}")

    try:
        tax = taxonomy.load_taxonomy(_taxonomy_path(args))
    except Exception as e:  # noqa: BLE001
        return _fail(f"加载词表失败: {e}")

    dry_run = not args.apply
    try:
        result = db.apply_annotations(
            lib, annotations, dry_run=dry_run, strict=not args.allow_new_tags, taxonomy_terms=tax.terms
        )
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))

    if args.json:
        _print_json(result)
        return 0 if result.get("ok") else 1

    if not result.get("ok"):
        print("校验未通过，未写库：")
        for e in result.get("errors", []):
            print("  ✗ " + e)
        return 1

    mode = "预览（dry-run，未写库）" if result["dry_run"] else "已写入"
    print(f"{mode}：共 {result['count']} 条")
    for c in result["changes"]:
        print(f"\n#{c['file_id']}  {c['name']}")
        if c["tags_before"] != c["tags_after"]:
            print(f"    标签: {c['tags_before']}  →  {c['tags_after']}")
        if c["note_before"] != c["note_after"]:
            print("    备注:")
            print("      - " + (c["note_before"] or "（空）").replace("\n", "\n      - "))
            print("      + " + c["note_after"].replace("\n", "\n      + "))
        if c["score_before"] != c["score_after"]:
            print(f"    评分: {c['score_before']} → {c['score_after']}")
        if c["origin_before"] != c["origin_after"]:
            print(f"    来源: {c['origin_before']!r} → {c['origin_after']!r}")
    if result["dry_run"]:
        print("\n确认无误后加 --apply 才会真正写入（写前自动备份 billfish.db）。")
    else:
        print(f"\n已提交。备份: {result['backup']}")
        print("提示：Billfish 界面若开着，切到别的素材再切回（或重启）即可看到新标签/备注。")
    return 0


def cmd_frames(args) -> int:
    try:
        lib, source = _resolve_lib(args)
        conn = db.connect_ro(db.db_path(lib))
        try:
            asset = db.get_asset(conn, lib, args.file_id)
        finally:
            conn.close()
        if asset is None:
            return _fail(f"找不到 file_id={args.file_id}")
        if not asset.path or not Path(asset.path).is_file():
            return _fail(f"素材文件不存在: {asset.path}")
        if asset.type == "image":
            payload = {"ok": True, "file_id": asset.file_id, "type": "image", "path": asset.path,
                       "message": "图片素材无需抽帧，直接打开 path 即可。"}
        elif asset.type == "video":
            payload = {"ok": True, "file_id": asset.file_id, "type": "video", "name": asset.name}
            payload.update(media.extract_video_frames(asset.path, asset.duration_ms, count=args.count, file_id=asset.file_id))
        else:
            payload = {"ok": True, "file_id": asset.file_id, "type": asset.type, "path": asset.path,
                       "message": f"{asset.type} 类型素材不支持抽帧。"}
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))

    if args.json:
        _print_json(payload)
        return 0
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_backup(args) -> int:
    try:
        lib, source = _resolve_lib(args)
        path = db.backup_library(lib)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))
    if args.json:
        _print_json({"ok": True, "backup": str(path)})
    else:
        print(f"已备份: {path}")
    return 0


def cmd_mcp(args) -> int:
    return mcp_server.serve(lib=getattr(args, "lib", None), taxonomy_path=_taxonomy_path(args))


def _mcp_config_payload(lib: Path | None) -> dict:
    python = sys.executable
    scripts = Path(python).parent / "Scripts" / "bfcurator.exe"
    exe = scripts if scripts.is_file() else None
    if exe:
        command, args = str(exe), ["mcp"]
    else:
        command, args = python, ["-m", "bfcurator", "mcp"]
    if lib:
        args = args + ["--lib", str(lib)]
    return {
        "name": "billfish-curator",
        "ccswitch": {"name": "billfish-curator", "type": "stdio", "command": command, "args": args},
        "claude_mcp_add": f'claude mcp add billfish-curator -- "{command}" ' + " ".join(f'"{a}"' for a in args),
        "codex_toml": f'[mcp_servers.billfish-curator]\ncommand = {json.dumps(command)}\nargs = {json.dumps(args, ensure_ascii=False)}',
        "claude_desktop_json": {"mcpServers": {"billfish-curator": {"command": command, "args": args}}},
    }


def cmd_mcp_config(args) -> int:
    lib = None
    try:
        lib, _ = _resolve_lib(args)
    except Exception:
        pass
    payload = _mcp_config_payload(lib)
    if args.json:
        _print_json(payload)
        return 0
    print("推荐方式：在 CC Switch 的 MCP 面板新增一个 stdio 服务器（它负责同步到 Claude / Codex / WorkBuddy 等）\n")
    print("名称: billfish-curator")
    print("类型: stdio")
    print(f"命令: {payload['ccswitch']['command']}")
    print("参数: " + " ".join(payload["ccswitch"]["args"]))
    print("\n—— 或者在对应 Agent 里手动添加 ——")
    print("\nClaude Code:\n  " + payload["claude_mcp_add"])
    print("\nCodex (~/.codex/config.toml):\n" + "\n".join("  " + l for l in payload["codex_toml"].splitlines()))
    print("\nClaude Desktop 风格 JSON:\n" + json.dumps(payload["claude_desktop_json"], ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------
def _common(parent: argparse.ArgumentParser) -> None:
    parent.add_argument("--lib", default=argparse.SUPPRESS, help="Billfish 资源库根目录（默认自动探测）")
    parent.add_argument("--taxonomy-path", dest="taxonomy_path", default=argparse.SUPPRESS, help="自定义词表 yaml 路径")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    _common(common)

    p = argparse.ArgumentParser(prog="bfcurator", description="Billfish 素材库 AI 整理与检索工具（CLI + MCP）")
    p.add_argument("--version", action="version", version=f"bfcurator {__version__}")
    p.add_argument("--lib", default=None, help="Billfish 资源库根目录（默认自动探测）")
    p.add_argument("--taxonomy-path", dest="taxonomy_path", default=None, help="自定义词表 yaml 路径")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name: str, func, help_text: str):
        sp = sub.add_parser(name, parents=[common], help=help_text)
        sp.set_defaults(func=func)
        return sp

    sp = add("doctor", cmd_doctor, "环境自检：资源库、数据库结构、词表、ffmpeg、MCP 配置")
    sp.add_argument("--json", action="store_true")

    sp = add("stats", cmd_stats, "素材库概览统计")
    sp.add_argument("--json", action="store_true")

    sp = add("list", cmd_list, "列出素材（可叠加过滤条件）")
    sp.add_argument("--type", help="image/video/audio/project/other（或中文 图片/视频/音频/动效）")
    sp.add_argument("--tag", action="append", help="必须包含的标签，可重复传")
    sp.add_argument("--folder", help="文件夹路径包含的文字")
    sp.add_argument("--min-duration-sec", dest="min_duration_sec", type=float)
    sp.add_argument("--max-duration-sec", dest="max_duration_sec", type=float)
    sp.add_argument("--orientation", choices=["landscape", "portrait", "square"])
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--json", action="store_true")

    sp = add("search", cmd_search, "搜索素材：关键词 + 标签 + 类型 + 时长 + 方向")
    sp.add_argument("query", nargs="*", help="空格分隔关键词")
    sp.add_argument("--tag", action="append", help="必须包含的标签，可重复传")
    sp.add_argument("--type", help="image/video/audio/project/other（或中文 图片/视频/音频/动效）")
    sp.add_argument("--folder", help="文件夹路径包含的文字")
    sp.add_argument("--min-duration-sec", dest="min_duration_sec", type=float)
    sp.add_argument("--max-duration-sec", dest="max_duration_sec", type=float)
    sp.add_argument("--orientation", choices=["landscape", "portrait", "square"])
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--json", action="store_true")

    sp = add("untagged", cmd_untagged, "列出未整理素材（缺标签或缺备注）")
    sp.add_argument("--type", help="按类型过滤")
    sp.add_argument("--missing", choices=["any", "tags", "note"], default="any")
    sp.add_argument("--limit", type=int, default=50)
    sp.add_argument("--json", action="store_true")

    sp = add("show", cmd_show, "查看单条素材完整详情")
    sp.add_argument("file_id", type=int)
    sp.add_argument("--json", action="store_true")

    sp = add("tags", cmd_tags, "查看词表与库内已有标签")
    sp.add_argument("--json", action="store_true")

    sp = add("taxonomy", cmd_taxonomy, "查看 / 校验标签词表")
    sp.add_argument("--json", action="store_true")

    sp = add("apply", cmd_apply, "批量写入标签/备注/评分（默认预览，--apply 才真正写入）")
    sp.add_argument("input", help="标注 JSON 文件路径，或 - 从 stdin 读取")
    sp.add_argument("--apply", action="store_true", help="真正写入（默认只预览）")
    sp.add_argument("--allow-new-tags", action="store_true", help="允许 add_tags 使用词表外的新标签")
    sp.add_argument("--json", action="store_true")

    sp = add("frames", cmd_frames, "为视频抽帧并生成关键帧联系表")
    sp.add_argument("file_id", type=int)
    sp.add_argument("--count", type=int, default=6)
    sp.add_argument("--json", action="store_true")

    sp = add("backup", cmd_backup, "手动备份 billfish.db")
    sp.add_argument("--json", action="store_true")

    add("mcp", cmd_mcp, "启动内置 MCP Server（stdio）")

    sp = add("mcp-config", cmd_mcp_config, "打印各客户端的 MCP 配置片段")
    sp.add_argument("--json", action="store_true")

    return p


def main(argv: list[str] | None = None) -> int:
    _setup_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return 2
    return int(func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
