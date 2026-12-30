# billfish-curator · Billfish 素材库 AI 整理与检索工具

给 **Billfish（蓝鱼素材管家）** 配的 AI 接口层：让 AI 自动读素材内容、打受控标签、写结构化备注，并把同一个素材库开放给任意 AI Agent（CLI + 内置 MCP Server）检索。

- 不改 Billfish 本体，也不替代它：Billfish 负责看图/管理，本工具直接与它的本地 SQLite（`资源库\.bf\billfish.db`）协作
- 只更新/关联 Billfish 已入库的记录（`bf_tag_v2` / `bf_tag_join_file` / `bf_material_userdata`），**不伪造 `bf_file`**
- 写库默认 **dry-run 预览**，`--apply` 才真正写入，写前自动备份 `billfish.db.bak-时间戳`
- MCP Server 用纯标准库实现（stdio JSON-RPC），不依赖 `mcp` 包

## 安装（otherdev 环境，Python 3.11）

```powershell
cd E:\cursorPro\orca\ToolDev\billfish-curator
D:\Miniconda3\envs\otherdev\python.exe -m pip install -e . --no-build-isolation --no-deps
```

安装后在 otherdev 环境里得到命令：

```powershell
D:\Miniconda3\envs\otherdev\Scripts\bfcurator.exe --version
# 或
D:\Miniconda3\envs\otherdev\python.exe -m bfcurator --version
```

（otherdev 的 `Scripts` 不在系统 PATH 里，所以给完整路径，或自己 `python -m bfcurator`。）

资源库自动从 Billfish 的 `%APPDATA%\Billfish\config\recent_lib.ini` 读取；也可以 `--lib "E:\本地资源库"` 指定，或在 `%APPDATA%\BillfishCurator\config.json` 写 `{"lib": "E:\\本地资源库"}`。

可变文件全部在 `%APPDATA%\BillfishCurator\`：

| 文件 | 用途 |
|---|---|
| `config.json`（可选） | `lib` 资源库路径 / `taxonomy` 词表路径 / `frames_dir` 抽帧目录 |
| `taxonomy.yaml` | 可编辑的标签词表（首次运行从内置词表复制，7 组 84 词） |
| `frames/` | 视频抽帧与关键帧联系表缓存 |

## 快速开始

```powershell
$bf = "D:\Miniconda3\envs\otherdev\Scripts\bfcurator.exe"

& $bf doctor                    # 环境自检：资源库/库结构/词表/ffmpeg/MCP 配置
& $bf stats                     # 素材库概览
& $bf taxonomy                  # 查看词表（分组 + 词条）
& $bf list --limit 20           # 列出素材
& $bf untagged --missing any    # 还没整理（缺标签或缺备注）的素材
& $bf search 科技感 片头 --type video --tag 科技感   # 关键词 + 标签 + 类型
& $bf show 12 --json            # 单条详情（含完整备注、媒体参数、绝对路径）
& $bf frames 21 --count 6 --json   # 视频抽帧 + 关键帧联系表（给多模态 AI 看画面）
& $bf backup                    # 手动备份 billfish.db
```

所有命令都支持 `--json`，方便脚本/Agent 解析。

### 写入标签与备注（先预览，再落库）

`apply` 接受标注 JSON 文件（或 `-` 从 stdin 读）：

```json
{
  "annotations": [
    {
      "file_id": 12,
      "add_tags": ["音频", "BGM", "史诗感", "科技", "自产"],
      "free_tags": ["仙侠"],
      "note": "【内容】仙侠风科技感 BGM，62 秒\n【情绪】史诗、上扬，前段空灵后段起势\n【适用】开场/高潮段落背景音乐",
      "score": 4,
      "origin": ""
    }
  ]
}
```

字段说明：

| 字段 | 说明 |
|---|---|
| `file_id` | 必填，Billfish 里的素材 ID |
| `add_tags` | 受控标签，**必须在 `taxonomy.yaml` 词表里**（默认严格校验） |
| `free_tags` | 自由标签，不校验词表 |
| `remove_tags` | 移除标签 |
| `note` | 整段覆盖备注 |
| `note_append` | 追加到现有备注后面（换行拼接） |
| `score` | 0–5 评分 |
| `origin` | 来源链接/出处 |

```powershell
# 1) 预览（默认 dry-run，不写库）
& $bf apply preview.json
# 2) 确认无误后真正写入（先自动备份 billfish.db）
& $bf apply preview.json --apply
```

写入完成后：Billfish 界面若开着，切到别的素材再切回来（或重启）即可看到新标签和备注；界面不会自动刷新是 Billfish 客户端缓存所致，数据已在库里。

## MCP 接入（AI Agent 自动调用）

`bfcurator mcp` 启动内置 MCP Server（stdio），提供 9 个工具：

| 工具 | 作用 |
|---|---|
| `bf_stats` | 素材库总览 |
| `bf_search` | 关键词 + 标签 + 类型 + 文件夹 + 时长 + 横竖屏检索，返回 `file_id`、绝对路径、尺寸、时长、标签、备注摘要 |
| `bf_get` | 单条素材完整详情（路径、媒体参数、来源、备注、评分、主色） |
| `bf_list_untagged` | 列出缺标签/缺备注的素材（批量打标流水线入口） |
| `bf_list_tags` | 词表 + 现有标签及使用次数 |
| `bf_get_taxonomy` | 词表（受控词表） |
| `bf_extract_frames` | 视频抽帧 + 联系表；图片直接返回原图路径 |
| `bf_apply_annotations` | 批量写标签/备注/评分/来源（默认 `dry_run=true`，确认后 `false`） |
| `bf_backup` | 手动备份数据库 |

### 方式 A：通过 CC Switch 统一管理（推荐）

本机 CC Switch 的 MCP 面板已经在管理 `node_repl`、`tapnow`、`jianying-mcp`。在 CC Switch 里新增一个 stdio 服务器，勾选要同步的 Agent（Claude / Codex / WorkBuddy / CodeBuddy / DSH / Agy 等），它会负责写进各家的配置：

| 字段 | 填什么 |
|---|---|
| 名称 | `billfish-curator` |
| 类型 | `stdio` |
| 命令 | `D:\Miniconda3\envs\otherdev\Scripts\bfcurator.exe` |
| 参数 | `mcp --lib E:\本地资源库` |

（`bfcurator mcp-config` 会按当前机器打印这份配置和各家手动配置片段。）

### 方式 B：手动添加到某个 Agent

- Claude Code：`claude mcp add billfish-curator -- "D:\Miniconda3\envs\otherdev\Scripts\bfcurator.exe" "mcp" "--lib" "E:\本地资源库"`
- Codex（`~/.codex/config.toml`）：

```toml
[mcp_servers.billfish-curator]
command = "D:\\Miniconda3\\envs\\otherdev\\Scripts\\bfcurator.exe"
args = ["mcp", "--lib", "E:\\本地资源库"]
```

### 方式 C：斜杠命令 / Skill

`skill/billfish-curator/SKILL.md` 是给 Agent 用的技能说明（找素材、打标签的标准流程）。把它导入 CC Switch 的技能管理（或在支持 Skill 的 Agent 里挂载）后，在对话里输入 `/billfish-curator` 或直接说“从素材库找一条科技感的片头参考”即可触发。

说明：**MCP 工具不需要斜杠**——Agent 接上后自己会按需调用；斜杠命令只是 Skill 的手动触发入口。不装 Skill、只接 MCP 也能正常用。

## 目录结构

```
billfish-curator/
├── VERSION / CHANGELOG.md / README.md / pyproject.toml / requirements.txt / .gitignore
├── build.py                      # 测试 + PyInstaller 打包单文件 EXE + release 包
├── billfish_curator.spec
├── src/bfcurator/
│   ├── cli.py                    # 命令行入口
│   ├── mcp_server.py             # 内置 MCP Server（stdio JSON-RPC）
│   ├── db.py                     # SQLite 读取 / 检索 / 受控写入
│   ├── media.py                  # ffmpeg 抽帧 + Pillow 联系表
│   ├── taxonomy.py / config.py
│   └── resources/taxonomy.yaml   # 内置默认词表
├── skill/billfish-curator/SKILL.md   # Agent Skill
├── docs/使用说明.txt
└── tests/                        # unittest（临时库 fixture，不碰真实素材库）
```

## 开发 / 构建

```powershell
# 测试
D:\Miniconda3\envs\otherdev\python.exe -m unittest discover -s tests -v
# 打包（生成 dist\bfcurator.exe 与 release\ 发布包）
D:\Miniconda3\envs\otherdev\python.exe build.py
```

## 安全边界

- 只 `UPDATE`/关联 Billfish 已建好的行，不伪造 `bf_file`，不删除素材
- 写库前自动备份 `billfish.db.bak-YYYYMMDD-HHMMSS`（在 `.bf\` 下）
- 默认 dry-run；`add_tags` 严格校验词表；`score` 限制 0–5
- 每次读取都校验库结构（`library.version`、必需表/列），Billfish 升级改表后会明确报错而不是硬写
- 不写 Billfish 的全文索引 `summary_v2.db`（它的 `bf_tokenizer` 是自定分词器，外部乱写可能坏索引）；标签筛选走 join 表不受影响
