# MCP 服务与 AI Agent 接入

MCP 模式将所有本地计算机视觉步骤（超分、上色、检测、OCR、背景修复）与 Qt 排版渲染保留在 Manga Translator UI 本机运行，只把翻译、看图纠错 OCR、`[BR]` 断句与术语提取交由外部 AI Agent（如 Claude Code、Codex CLI、Cursor、Google Antigravity 等）通过本地 MCP 工具完成，全程不需要外部 LLM API Key，也无需配置反代。

## 运行边界与安全限制

- **托管方式**：目前由 Qt 桌面端内嵌的 `McpHttpServer`（FastMCP Streamable HTTP + uvicorn）托管，暂不提供独立 CLI 子命令。可在「MCP 服务」页开启「自动启动」（`mcp.auto_start`），随桌面端一并拉起。
- **回环绑定与防护**：`mcp.host` 校验器强制仅允许 `127.0.0.1`、`localhost` 或 `::1`（填其他地址会回退为 `127.0.0.1`），并启用 DNS Rebinding 防护，不向局域网或公网暴露端口。
- **0-API 冲突拦截**：创建 MCP 任务时系统会强制将 `translator.translator` 设为 `none`。如果当前设置中的 `ocr.ocr`、`ocr.secondary_ocr`（开启混合 OCR 时）、`render.renderer` 或 `colorizer.colorizer` 使用了 `openai_*` 或 `gemini_*`，MCP 页会弹出黄色冲突提示条并阻止建单，需先在「设置」中切回本地模型。
- **GPU 双向互斥**：MCP 任务与桌面端手动翻译任务互斥占用本地 GPU，任一方运行期间另一方无法启动；有活跃 MCP 任务时关闭桌面端窗口会触发确认弹窗。

## 快速接入

1. 启动桌面端，切换至左侧「MCP 服务」页，确认端口（默认 `8765`，端点地址 `http://127.0.0.1:8765/mcp`），点击启动服务。
2. 在「目标客户端」下拉框选择使用的客户端，点击「写入客户端配置」（无固定全局路径的客户端可点击「复制配置」手动粘贴），再点击「安装 Skill」写入 `manga-translate` 工作流技能。
3. 在桌面端「翻译」页添加要处理的图片、文件夹或压缩包（当 `mcp.use_gui_files_by_default=true` 时，Agent 会直接读取当前列表；也可直接在对话中向 Agent 指定路径），让 Agent 开始翻译。

## 支持的客户端与默认路径

所有客户端配置文件中的服务名均注册为 `manga-translator`：

| 客户端 | 配置格式与根键 | 默认配置文件路径 | 默认 Skill 路径 |
|---|---|---|---|
| Claude Code | JSON (`mcpServers`) | `~/.claude.json` | `~/.claude/skills/manga-translate/SKILL.md` |
| Codex CLI | TOML (`mcp_servers`) | `~/.codex/config.toml` | `~/.agents/skills/manga-translate/SKILL.md` |
| Cursor | JSON (`mcpServers`) | `~/.cursor/mcp.json` | `~/.cursor/skills/manga-translate/SKILL.md` |
| OpenCode | JSON (`mcp`) | `~/.config/opencode/opencode.json` | `~/.config/opencode/skills/manga-translate/SKILL.md` |
| Google Antigravity | JSON (`mcpServers`) | `~/.gemini/config/mcp_config.json` | `~/.gemini/config/skills/manga-translate/SKILL.md` |
| Windsurf | JSON (`mcpServers`) | `~/.codeium/windsurf/mcp_config.json` | `~/.codeium/windsurf/skills/manga-translate/SKILL.md` |
| VS Code / Copilot | JSON (`servers`) | 弹窗保存（默认 `<项目>/.vscode/mcp.json`） | `~/.agents/skills/manga-translate/SKILL.md` |
| 通用 Streamable HTTP | JSON (`mcpServers`) | 仅复制配置 | `~/.agents/skills/manga-translate/SKILL.md` |
| Stdio 桥接 (`mcp-remote`) | JSON (`mcpServers`) | 仅复制配置（`npx -y mcp-remote <url>`） | `~/.agents/skills/manga-translate/SKILL.md` |

写入 JSON 时如原文件包含 JSON5 注释/尾逗号，会先创建带时间戳的 `.bak` 备份再写回标准 JSON；写入 Codex TOML 时保留其他配置段并自动清理冲突字段。

## 翻译模式与策略参数 (`mcp.*`)

当前模式由 `mcp.translation_mode`（`text` 默认 / `hq`）与 `mcp.allow_on_demand_image`（默认 `true`）组合决定，因此默认模式为 `text_on_demand`（界面显示为「纯文本（按需看图）」，与普通翻译默认纯文本翻译器 `openai` 保持一致，需要看图时仍可按需拉取）：

| 当前模式（协议值 / 界面显示） | 行为说明 | 适用场景 |
|---|---|---|
| `hq` / 高质量视觉 | 每批均附带带编号文本框的整页预览图，Agent 可结合画面纠正 OCR 错误并判断说话人语气 | 对话复杂、错字多或质量优先，图像 Token 消耗最高 |
| `text_on_demand` / 纯文本（按需看图） | 默认只发 OCR 文本与置信度；遇到低置信度框、拟声词或主语不明时，由 Agent 按需拉取局部裁剪或高清图 | 兼顾译文质量与 Token 开销 |
| `text_only` / 纯文本 | 纯文本翻译，禁用预览图请求 | 长篇纯文本低消耗处理 |

其余关键策略项（可在 MCP 页直接调整，配置详见 [配置、API 与提示词](config.md)）：

- `image_delivery`：图像传递方式，可选 `auto`（默认）、`mcp_image`（内联图像内容）与 `file_path`（只传本地路径，由宿主 Agent 的看图工具读取）。
- `inline_image_budget_mb`：单批内联图片体积预算，默认 `2.0` MB，超预算时自动降级为 `file_path`。
- `preview_max_size` / `preview_format` / `preview_quality`：预览图最长边默认 `1024`（`256`–`4096`）、格式 `jpeg`（可选 `webp`/`png`）、质量 `82`（`png` 时禁用质量选项）。
- `max_parallel_batches`：允许同时租出的批次数（`1`–`32`，默认 `3`），供多子 Agent 并行翻译。
- `lease_timeout_seconds`：单批租约超时时间，默认 `180` 秒（`30`–`3600`）。
- `use_gui_files_by_default`：默认 `true`，建单时直接使用桌面端当前文件列表。

任务运行期间，MCP 页面会实时展示任务状态、当前模式、已耗时与预计剩余时长，以及互斥分阶段计数（`总页数` / `待识别` / `待翻译` / `待渲染` / `已完成` / `已跳过` / `失败`），进度条按 `(已跳过 + 已完成 + 失败) / 总页数` 计算。

**任务结束后的模型卸载策略**：MCP 任务与桌面端普通翻译共用「设置 → 通用 → 翻译完成后卸载模型」（`app.unload_models_after_translation`）开关——开启时任务完成后自动卸载模型并回收显存，关闭时保留模型缓存不卸载。若在关闭该开关的情况下需临时释放显存，可点击 MCP 页「手动卸载本地模型」按钮。

## 暴露的 MCP 工具

服务端共暴露 9 个工具（位于 `manga_translator/mcp/server_app.py`）：

| 工具名 | 作用 |
|---|---|
| `get_workspace_info` | 只读查询当前工作区配置、生效模式、文件数量、输出目录、GPU 占用状态与 0-API 冲突 |
| `create_translation_job` | 创建本地翻译任务，返回 `job_id`、待处理页数、一次性 `guidelines` 与初始术语表 |
| `next_translation_batch` | 租用下一批已完成检测/OCR 的页面数据、前文上下文与术语增量（`hq` 模式附带整页编号图） |
| `get_page_preview` | 在 `hq` 或 `text_on_demand` 模式下按页号/区域 ID 获取预览图（支持 `high_res=True`）并续租 |
| `submit_translation_batch` | 提交译文数组与新提取术语；校验不通过返回 `retry_needed` 供局部重试；`return_next=True` 时直接返回下一批 |
| `release_batch` | 提前退出或放弃时主动将已租用的批次放回待处理队列 |
| `get_job_status` | 查询任务进度、队列深度、当前租约、失败记录与输出文件路径 |
| `cancel_job` | 取消当前或指定任务，并清理临时预览图 |
| `unload_models` | 手动卸载本地 GPU 模型并回收显存（仅在用户明确要求时调用；任务结束卸载按应用设置自动执行，Agent 不会主动调用或询问） |

## 长漫画与多子 Agent 协作约定

内置 Skill（`manga_translator/mcp/skill_template.md`）要求翻译全程静默执行（不输出中途进度播报，仅在全部完成后汇报结果），长篇章节按以下规则处理：

- **单会话直跑（`pending_pages <= 12`）**：直接在主会话循环调用 `next_translation_batch` 与 `submit_translation_batch(..., return_next=True)` 直至 `done == true`。
- **顺序接力（`pending_pages > 12` 且 `max_parallel_batches == 1`）**：由主会话建单后，分派子 Agent 每轮处理 3–4 批（最后一个批次使用 `return_next=False` 提交，避免遗留未消费的租约占用下一轮）后退出，借此丢弃累积的图像历史 Token，同时服务端仍保留全局前文上下文 `prev_context` 与术语表。
- **多子 Agent 并行（`max_parallel_batches >= 2`）**：按上限并发启动多个子 Agent，每个子 Agent 必须传入各自独立的 `worker_id`（如 `worker-1`），未提交或释放当前批次前不要重复拉取下一批；若中途退出须调用 `release_batch` 归还租约。
