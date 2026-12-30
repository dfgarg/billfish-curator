# -*- coding: utf-8 -*-
"""内置 MCP Server（stdio，JSON-RPC 2.0，纯标准库实现，不依赖 mcp 包）。

启动：
    bfcurator mcp
    bfcurator mcp --lib "E:\\本地资源库"
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any, Callable, Optional

from . import config, db, media, taxonomy
from .version import __version__

SERVER_NAME = "billfish-curator"
LATEST_PROTOCOL = "2025-06-18"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")

INSTRUCTIONS = (
    "这是 Billfish 素材库（本地素材管理软件）的 AI 接口。"
    "找素材用 bf_search（关键词 + 标签 + 类型 + 时长 + 横竖屏）；看某条素材详情用 bf_get；"
    "看视频画面用 bf_extract_frames（返回关键帧和联系表图片路径，再用图像查看工具打开）；"
    "写入标签/备注前必须先用 bf_apply_annotations(dry_run=true) 预览，确认后再传 dry_run=false。"
    "add_tags 只能用 bf_get_taxonomy / bf_list_tags 返回的词表词条，词表外的词放 free_tags。"
    "返回的 path 是素材在磁盘上的绝对路径，可直接交给剪辑/合成工具使用。"
)

TOOLS: list[dict] = [
    {
        "name": "bf_stats",
        "description": "素材库总览：路径、素材数量、各类型数量、已打标签/有备注/未打标签数量、标签数。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "bf_search",
        "description": (
            "在 Billfish 素材库里检索素材。query 是空格分隔关键词（全部命中才算匹配，同时匹配文件名/标签/备注/来源），"
            "tags 是需要同时具备的标签（AND），可再叠加 type / folder / 时长 / 横竖屏过滤。"
            "返回 file_id、name、type、path（绝对路径）、尺寸、时长、tags、note 摘要、score。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "空格分隔关键词，全部命中才算匹配；例如 \"科技感 片头\" 或 \"芯片\""},
                "tags": {"type": "array", "items": {"type": "string"}, "description": "必须同时具备的标签，例如 [\"科技感\",\"片头\"]"},
                "type": {"type": "string", "enum": ["image", "video", "audio", "project", "other"], "description": "素材形态：image 图片 / video 视频 / audio 音频 / project 工程·代码动效 / other 其他"},
                "folder": {"type": "string", "description": "文件夹路径包含的文字，例如 sucaiku/image"},
                "min_duration_sec": {"type": "number", "description": "最短时长（秒），只对音视频生效"},
                "max_duration_sec": {"type": "number", "description": "最长时长（秒）"},
                "orientation": {"type": "string", "enum": ["landscape", "portrait", "square"], "description": "画面方向：横屏/竖屏/方形"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
            },
        },
    },
    {
        "name": "bf_get",
        "description": "读取单条素材的完整详情：绝对路径、文件夹、尺寸、时长、媒体参数、来源、标签、完整备注、评分、主色。",
        "inputSchema": {
            "type": "object",
            "properties": {"file_id": {"type": "integer"}},
            "required": ["file_id"],
        },
    },
    {
        "name": "bf_list_untagged",
        "description": "列出还没整理好的素材（缺标签或缺备注），用于批量打标流水线。missing=any 表示缺任一，tags 表示缺标签，note 表示缺备注。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": ["image", "video", "audio", "project", "other"]},
                "missing": {"type": "string", "enum": ["any", "tags", "note"], "default": "any"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
        },
    },
    {
        "name": "bf_list_tags",
        "description": "列出标签词表（分组 + 词条）以及素材库里现有标签及使用次数。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "bf_get_taxonomy",
        "description": "获取标签词表（受控词表）。AI 打标签只能从词表 terms 里选；需要新词请让用户改词表或把词放 free_tags。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "bf_extract_frames",
        "description": (
            "为视频素材按时间均匀抽帧并生成一张联系表（contact sheet）JPEG，返回帧图片和联系表的绝对路径，"
            "多模态 AI 可用图像查看工具打开这些路径来\"看\"视频画面。图片素材直接返回原图路径。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_id": {"type": "integer"},
                "count": {"type": "integer", "minimum": 1, "maximum": 12, "default": 6, "description": "抽帧数量"},
            },
            "required": ["file_id"],
        },
    },
    {
        "name": "bf_apply_annotations",
        "description": (
            "批量写入标签/备注/评分/来源。默认 dry_run=true 只返回预览（前后对比）不写库；"
            "用户确认后传 dry_run=false 才真正写入（写前自动备份 billfish.db）。"
            "add_tags 必须来自词表；词表外标签放 free_tags。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "annotations": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "file_id": {"type": "integer"},
                            "add_tags": {"type": "array", "items": {"type": "string"}, "description": "受控标签，必须在词表内"},
                            "free_tags": {"type": "array", "items": {"type": "string"}, "description": "自由标签，不校验词表"},
                            "remove_tags": {"type": "array", "items": {"type": "string"}},
                            "note": {"type": "string", "description": "整段覆盖备注，建议结构化：画面/可借鉴/适用"},
                            "note_append": {"type": "string", "description": "追加到现有备注之后"},
                            "score": {"type": "integer", "minimum": 0, "maximum": 5},
                            "origin": {"type": "string", "description": "来源链接或出处"},
                        },
                        "required": ["file_id"],
                    },
                },
                "dry_run": {"type": "boolean", "default": True, "description": "true 只预览不写库；确认后传 false"},
                "allow_new_tags": {"type": "boolean", "default": False, "description": "默认 false：add_tags 必须用词表内词；true 时允许新词"},
            },
            "required": ["annotations"],
        },
    },
    {
        "name": "bf_backup",
        "description": "手动备份 Billfish 数据库（billfish.db.bak-时间戳）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class ToolError(RuntimeError):
    pass


def _lib_from_ctx(ctx: dict) -> Path:
    if ctx.get("lib"):
        return Path(ctx["lib"])
    raise ToolError(ctx.get("lib_error") or "未定位到 Billfish 资源库")


def _load(ctx: dict) -> tuple[Path, list[db.Asset], list[dict]]:
    lib = _lib_from_ctx(ctx)
    dbf = db.db_path(lib)
    if not dbf.is_file():
        raise ToolError(f"找不到 Billfish 数据库: {dbf}")
    conn = db.connect_ro(dbf)
    try:
        schema = db.check_schema(conn)
        if not schema["ok"]:
            raise ToolError(f"Billfish 数据库结构与预期不符（可能 Billfish 升级了）: {json.dumps(schema, ensure_ascii=False)}")
        assets = db.load_assets(conn, lib)
        tags = db.list_tags(conn)
    finally:
        conn.close()
    return lib, assets, tags


def _taxonomy(ctx: dict) -> taxonomy.Taxonomy:
    return taxonomy.load_taxonomy(ctx.get("taxonomy_path"))


def _find_asset(assets: list[db.Asset], file_id: Any) -> db.Asset:
    try:
        fid = int(file_id)
    except (TypeError, ValueError):
        raise ToolError(f"file_id 非法: {file_id!r}")
    for a in assets:
        if a.file_id == fid:
            return a
    raise ToolError(f"找不到 file_id={fid} 的素材（或已被隐藏/回收）")


# ---------------------------------------------------------------------------
# 工具实现
# ---------------------------------------------------------------------------
def _tool_bf_stats(args: dict, ctx: dict) -> dict:
    lib, assets, tags = _load(ctx)
    dbf = db.db_path(lib)
    conn = db.connect_ro(dbf)
    try:
        schema = db.check_schema(conn)
    finally:
        conn.close()
    return {
        "ok": True,
        "library": str(lib),
        "db": str(dbf),
        "library_version": schema.get("library_version"),
        "summary": db.summarize(assets),
        "tag_count": len([t for t in tags if t["count"] > 0]),
        "taxonomy": {"name": _taxonomy(ctx).name, "groups": len(_taxonomy(ctx).groups), "terms": len(_taxonomy(ctx).terms)},
    }


def _tool_bf_search(args: dict, ctx: dict) -> dict:
    _, assets, _ = _load(ctx)
    items, total = db.search_assets(
        assets,
        query=str(args.get("query") or ""),
        tags=list(args.get("tags") or []),
        type_=args.get("type") or None,
        folder=args.get("folder") or None,
        min_duration_sec=args.get("min_duration_sec"),
        max_duration_sec=args.get("max_duration_sec"),
        orientation=args.get("orientation") or None,
        limit=int(args.get("limit") or 20),
    )
    return {"ok": True, "total_matched": total, "count": len(items), "items": [a.brief() for a in items]}


def _tool_bf_get(args: dict, ctx: dict) -> dict:
    _, assets, _ = _load(ctx)
    asset = _find_asset(assets, args.get("file_id"))
    return {"ok": True, "asset": asset.detail()}


def _tool_bf_list_untagged(args: dict, ctx: dict) -> dict:
    _, assets, _ = _load(ctx)
    type_filter = db.normalize_type(args.get("type"))
    if type_filter:
        assets = [a for a in assets if a.type == type_filter]
    pending = db.filter_untagged(assets, missing=str(args.get("missing") or "any"))
    limit = max(1, min(int(args.get("limit") or 50), 200))
    pending.sort(key=lambda a: a.file_id)
    return {
        "ok": True,
        "total": len(pending),
        "count": min(len(pending), limit),
        "items": [a.brief() for a in pending[:limit]],
    }


def _tool_bf_list_tags(args: dict, ctx: dict) -> dict:
    _, _, tags = _load(ctx)
    return {"ok": True, "taxonomy": _taxonomy(ctx).to_dict(), "existing_tags": tags}


def _tool_bf_get_taxonomy(args: dict, ctx: dict) -> dict:
    return {"ok": True, "taxonomy": _taxonomy(ctx).to_dict()}


def _tool_bf_extract_frames(args: dict, ctx: dict) -> dict:
    _, assets, _ = _load(ctx)
    asset = _find_asset(assets, args.get("file_id"))
    if not asset.path or not Path(asset.path).is_file():
        raise ToolError(f"素材文件不存在: {asset.path}")
    if asset.type == "image":
        return {
            "ok": True,
            "file_id": asset.file_id,
            "type": "image",
            "path": asset.path,
            "message": "图片素材无需抽帧，直接用图像查看工具打开 path。",
        }
    if asset.type == "video":
        result = media.extract_video_frames(
            asset.path, asset.duration_ms, count=int(args.get("count") or 6), file_id=asset.file_id
        )
        return {"ok": True, "file_id": asset.file_id, "type": "video", "name": asset.name, **result}
    return {
        "ok": True,
        "file_id": asset.file_id,
        "type": asset.type,
        "path": asset.path,
        "message": f"{asset.type} 类型素材不支持抽帧；可读取 note / media 元数据，或用外部音频转写工具处理 path。",
    }


def _tool_bf_apply_annotations(args: dict, ctx: dict) -> dict:
    lib, _, _ = _load(ctx)
    annotations = args.get("annotations")
    if not isinstance(annotations, list):
        raise ToolError("annotations 必须是数组")
    dry_run = bool(args.get("dry_run", True))
    allow_new = bool(args.get("allow_new_tags", False))
    tax = _taxonomy(ctx)
    result = db.apply_annotations(
        lib, annotations, dry_run=dry_run, strict=not allow_new, taxonomy_terms=tax.terms
    )
    if result.get("ok") and dry_run:
        result["hint"] = "这是预览，尚未写库。确认无误后用 dry_run=false 再调用一次才会真正写入（写前会自动备份）。"
    return result


def _tool_bf_backup(args: dict, ctx: dict) -> dict:
    lib = _lib_from_ctx(ctx)
    return {"ok": True, "backup": str(db.backup_library(lib))}


ToolHandler = Callable[[dict, dict], dict]
HANDLERS: dict[str, ToolHandler] = {
    "bf_stats": _tool_bf_stats,
    "bf_search": _tool_bf_search,
    "bf_get": _tool_bf_get,
    "bf_list_untagged": _tool_bf_list_untagged,
    "bf_list_tags": _tool_bf_list_tags,
    "bf_get_taxonomy": _tool_bf_get_taxonomy,
    "bf_extract_frames": _tool_bf_extract_frames,
    "bf_apply_annotations": _tool_bf_apply_annotations,
    "bf_backup": _tool_bf_backup,
}


def _tool_result(payload: dict, is_error: bool = False) -> dict:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": is_error,
    }


def call_tool(name: str, args: dict, ctx: dict) -> dict:
    handler = HANDLERS.get(name)
    if not handler:
        return _tool_result({"ok": False, "error": f"未知工具: {name}"}, is_error=True)
    try:
        return _tool_result(handler(args or {}, ctx), is_error=False)
    except ToolError as e:
        return _tool_result({"ok": False, "error": str(e)}, is_error=True)
    except Exception as e:  # noqa: BLE001
        print(f"[bfcurator-mcp] tool {name} failed: {e}\n{traceback.format_exc()}", file=sys.stderr)
        return _tool_result({"ok": False, "error": f"{type(e).__name__}: {e}"}, is_error=True)


# ---------------------------------------------------------------------------
# JSON-RPC 分发
# ---------------------------------------------------------------------------
def handle_message(msg: dict, ctx: dict) -> Optional[dict]:
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if mid is None:
        # 通知（notifications/initialized、notifications/cancelled 等）不回包
        return None
    try:
        if method == "initialize":
            requested = str(params.get("protocolVersion") or LATEST_PROTOCOL)
            version = requested if requested in SUPPORTED_PROTOCOLS else LATEST_PROTOCOL
            result: dict[str, Any] = {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": __version__},
                "instructions": INSTRUCTIONS,
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            result = call_tool(str(params.get("name") or ""), params.get("arguments") or {}, ctx)
        elif method == "resources/list":
            result = {"resources": []}
        elif method == "resources/templates/list":
            result = {"resourceTemplates": []}
        elif method == "prompts/list":
            result = {"prompts": []}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    except Exception as e:  # noqa: BLE001
        print(f"[bfcurator-mcp] {method} failed: {e}\n{traceback.format_exc()}", file=sys.stderr)
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}}


def _send(stdout: Any, obj: dict) -> None:
    stdout.write(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n")
    stdout.flush()


def make_context(lib: Optional[str] = None, taxonomy_path: Optional[str] = None) -> dict:
    ctx: dict = {"lib": None, "lib_source": "", "lib_error": "", "taxonomy_path": taxonomy_path}
    try:
        path, source = config.resolve_lib(lib)
        ctx["lib"] = str(path)
        ctx["lib_source"] = source
    except FileNotFoundError as e:
        ctx["lib_error"] = str(e)
    return ctx


def serve(lib: Optional[str] = None, taxonomy_path: Optional[str] = None) -> int:
    ctx = make_context(lib, taxonomy_path)
    print(f"[bfcurator-mcp] v{__version__} lib={ctx.get('lib') or '(未找到: ' + ctx.get('lib_error', '') + ')'}", file=sys.stderr)
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        line = stdin.readline()
        if not line:
            break
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            # 兼容 LSP 风格分帧
            try:
                length = int(stripped.split(b":", 1)[1].strip())
            except ValueError:
                continue
            while True:
                h = stdin.readline()
                if not h or h in (b"\r\n", b"\n"):
                    break
            body = stdin.read(length)
        else:
            body = stripped
        try:
            msg = json.loads(body.decode("utf-8"))
        except Exception:
            _send(stdout, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        if isinstance(msg, list):
            responses = [r for r in (handle_message(m, ctx) for m in msg) if r is not None]
            if responses:
                stdout.write(json.dumps(responses, ensure_ascii=False).encode("utf-8") + b"\n")
                stdout.flush()
            continue
        resp = handle_message(msg, ctx)
        if resp is not None:
            _send(stdout, resp)
    return 0
