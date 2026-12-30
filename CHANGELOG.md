# Changelog

## 0.1.0

- 首个版本：Billfish 素材库 AI 整理与检索工具
- 只读：doctor / stats / list / search / show / untagged / tags / taxonomy
- 受控写入：apply（默认 dry-run 预览，`--apply` 才写库，写前自动备份 billfish.db）
- 视频抽帧联系表：frames（ffmpeg + Pillow）
- 内置 MCP Server（stdio，纯标准库实现，不依赖 mcp 包）：bf_stats / bf_search / bf_get / bf_list_untagged / bf_list_tags / bf_get_taxonomy / bf_extract_frames / bf_apply_annotations / bf_backup
- 内置默认词表：类型 / 主题 / 风格质感 / 色调 / 情绪节奏 / 用途 / 来源 七组受控词
- `mcp-config` 打印 CC Switch / Claude Code / Codex / Claude Desktop 接入配置
