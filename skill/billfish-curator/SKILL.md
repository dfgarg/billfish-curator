---
name: billfish-curator
description: Billfish 素材库（蓝鱼素材管家）的 AI 整理与检索。当用户要在素材库里找素材（视频/音频/图片/代码动效/风格参考）、给素材自动打标签/写备注/评分、盘点未整理素材、或查看视频关键帧时使用。通过 bfcurator CLI 或 MCP 工具（bf_search / bf_get / bf_extract_frames / bf_apply_annotations 等）直接读写同一个本地素材库。
---

# Billfish Curator：素材库整理与检索

Billfish 的素材数据在本地 SQLite：`<资源库>\.bf\billfish.db`。本工具（`bfcurator`）是官方之外的 AI 接口层：读完全只读，写只做受控更新（默认 dry-run + 自动备份）。

## 入口

- **MCP 工具**（Agent 已接入时优先用）：`bf_stats`、`bf_search`、`bf_get`、`bf_list_untagged`、`bf_list_tags`、`bf_get_taxonomy`、`bf_extract_frames`、`bf_apply_annotations`、`bf_backup`
- **CLI**：`D:\Miniconda3\envs\otherdev\Scripts\bfcurator.exe`（或 `D:\Miniconda3\envs\otherdev\python.exe -m bfcurator`）

CLI 常用命令（都支持 `--json`）：

```
bfcurator doctor
bfcurator stats
bfcurator taxonomy
bfcurator search "科技感 片头" --type video --tag 科技感 --limit 10 --json
bfcurator list --type 图片 --limit 20 --json
bfcurator untagged --missing any --limit 50 --json
bfcurator show <file_id> --json
bfcurator frames <file_id> --count 6 --json
bfcurator apply annotations.json            # 预览（dry-run）
bfcurator apply annotations.json --apply    # 真正写入（自动备份）
```

## 场景 A：帮用户找素材

1. `bf_search(query, tags, type, min_duration_sec, max_duration_sec, orientation, limit)` —— query 是空格分隔关键词（全部命中；同时匹配文件名/标签/备注/来源），`tags` 是 AND。
2. 结果里的 `path` 是磁盘绝对路径，可直接用于剪辑/合成/引用；`note` 只有摘要，需要完整信息用 `bf_get(file_id)`。
3. 需要看视频画面：`bf_extract_frames(file_id, count=6)` 返回 `contact_sheet` 联系表与逐帧图片路径，用图像查看工具打开这些路径。
4. 找不到时放宽条件：去掉 `type` 或 `tags`，或只用 1 个关键词；也可以 `bf_list_untagged` / `bf_stats` 看库里有什么。

## 场景 B：给素材自动打标签（批量整理）

1. `bf_list_untagged(type=..., missing="any", limit=50)` 拿待整理清单。
2. 逐条理解内容：
   - 图片：`bf_extract_frames(file_id)` 返回原图路径 → 用图像查看工具看图。
   - 视频：`bf_extract_frames(file_id, count=6)` 打开 `contact_sheet`（必要时加看单帧）。
   - 音频：读 `bf_get` 的 `media`（时长/码率/声道）；能转写就转写，纯音乐就根据文件名+元数据+试听转写判断，拿不准的标签不要硬编。
   - 代码动效/工程：`bf_get` 看路径与名称；可读工程文件（Remotion/HTML/Canvas）再总结技术栈与参数。
3. 打标签**只能用词表里的词**（`bf_get_taxonomy` 或 `taxonomy.yaml`）；词表没有但确实需要的词放 `free_tags`，并提醒用户可以改词表。
4. 备注（`note`）写成结构化三段，便于以后检索：
   ```
   【画面/内容】一句话说清是什么
   【可借鉴】构图、配色、节奏、动效、文案等可复用点
   【适用】适合放在成片哪个位置（片头/转场/背景/BGM…）
   ```
5. 先 `bf_apply_annotations(annotations, dry_run=true)` 出预览 → 把预览摘要给用户确认 → 得到同意后再 `dry_run=false` 落库（或 CLI `apply --apply`）。
6. 落库后提示：Billfish 界面切走再切回（或重启）即可看到新标签/备注。

### 标注 JSON 结构

```json
{
  "annotations": [
    {
      "file_id": 12,
      "add_tags": ["音频", "BGM", "史诗感", "科技"],
      "free_tags": ["仙侠"],
      "remove_tags": [],
      "note": "【内容】...\n【可借鉴】...\n【适用】...",
      "score": 4,
      "origin": ""
    }
  ]
}
```

- `add_tags` 受控（词表内）；`free_tags` 自由；`note` 覆盖整段，`note_append` 追加；`score` 0–5；`origin` 来源链接。
- 不确定的标签宁可不打；不要写空泛标签（如“素材”“好看”）。

## 规则与红线

- 不伪造、不删除 Billfish 记录；只用工具写入。
- 没经过用户确认（或用户未明确要求直接写）时，不执行 `dry_run=false` / `--apply`。
- 每次写入都会自动备份 `billfish.db.bak-时间戳`；Billfish 升级后若报“数据库结构与预期不符”，停下来告诉用户，不要绕过校验。
- 结果里 `exists=false` 说明库里有记录但磁盘上没找到文件，检索时应提醒用户。
