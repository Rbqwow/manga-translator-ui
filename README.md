# Manga Translator UI

由于 GPT 写的这一坨东西带着我的 Gemini 一起喷屎，于是只能全部重写一遍，结果它给我唯一一段人类内容也给重写了，那就这样吧，懒得改了。

基于 [hgmzhn/manga-translator-ui](https://github.com/hgmzhn/manga-translator-ui)（底层引擎为 [zyddnys/manga-image-translator](https://github.com/zyddnys/manga-image-translator)）维护的漫画自动翻译工具，覆盖文本检测、OCR、翻译、背景修复（消字）与排版嵌字全流程，提供 Qt 桌面端（含可视化富文本编辑器）、本地 MCP 服务、命令行批量模式与 Web 服务。

## 本分支主要改动

- **本地 MCP 服务与 Agent Skill**：桌面端内置 Streamable HTTP MCP 服务（默认 `http://127.0.0.1:8765/mcp`），可接入 Claude Code、Codex CLI、Cursor、Google Antigravity 等 Agent 直接驱动本地检测、OCR、消字、嵌字与翻译闭环，无需外部 LLM API Key 或反代。
- **真·多线程并发翻译**：检测、翻译、修复、渲染四阶段异步流水线，默认 `batch_size=3`、`translation_concurrency=3`、`context_size=3`（`batch_concurrent=true`），兼顾上下文连贯与吞吐速度；Web 服务端按请求隔离并发与工作流配置。
- **真无损图片保存**：支持 WebP（默认无损输出，且在 `compression_effort=100` 时自动避开 libwebp `method=6` 极慢搜索）、AVIF（`pylibheif` RGB 无损）、HEIF/HEIC 与 PNG 无损保存。
- **失败重试跳过与无文本页跳过**：单页在瞬时错误重试耗尽后按策略跳过（默认最多跳过 5 页，永久 API 错误直接中断），无文字页默认自动跳过。
- **内置提示词管理**：支持独立开关与编辑内置系统提示词，自定义提示词优先级高于内置基础提示词。
- **启动与稳定性优化**：延迟导入 PyTorch 与推理依赖、后台扫描系统字体、分格检测在独立子进程执行，并提供精简源码启动脚本（`start.bat` / `start.command`）。

> 本分支可能会整理提交历史并 force push，源码用户拉取更新建议执行 `git fetch origin && git reset --hard origin/main`，随后重新同步依赖。

## 快速开始

源码运行需要 **Python 3.12** 与 [uv](https://docs.astral.sh/uv/)：

```bash
git clone https://github.com/Rbqwow/manga-translator-ui.git
cd manga-translator-ui

# Windows / Linux (NVIDIA CUDA 13.0，默认)
uv sync

# macOS Apple Silicon (Metal / MPS)
uv sync --no-default-groups --group metal
```

启动桌面端：

- **Windows（CUDA 13.0）**：双击 `start.bat`（或执行通用启动命令）。
- **macOS（Apple Silicon）**：执行 `./start.command`。
- **通用命令（所有平台与后端适用）**：

```bash
uv run --no-sync python -m desktop_qt_ui.main
```

Windows NVIDIA 10 系显卡（CUDA 12.6）、Linux AMD ROCm、纯 CPU、一键维护脚本与 Docker 部署详见 [安装、启动与更新](docs/install.md) 和 [命令行、Web 与 Docker](docs/cli-and-web.md)。

## 文档目录

| 文档 | 内容 |
|---|---|
| [安装、启动与更新](docs/install.md) | 运行环境、uv 依赖组、源码启动、一键脚本、模型目录与卸载 |
| [桌面端与编辑器](docs/desktop-ui.md) | 界面功能页、9 种工作流、支持格式、可视化编辑器与全部快捷键 |
| [MCP 服务与 Agent 接入](docs/mcp.md) | 零 API Key 本地 MCP 服务配置、客户端接入、Skill 安装与工具说明 |
| [配置、API 与提示词](docs/config.md) | 配置文件、多 Key 轮换、提示词优先级、并发/无损/排版等核心参数 |
| [命令行、Web 与 Docker](docs/cli-and-web.md) | CLI 模式与参数、Web 服务与管理后台、HTTP API 速查、Docker 部署 |
| [调试与问题排查](docs/troubleshooting.md) | 详细日志路径、调试产物对照、常见报错排查与日志清理 |
| [开发与架构说明](docs/development.md) | 目录结构、核心模块入口、`richtext.v1` 渲染契约、新增配置项清单 |

## 致谢与许可

- 上游与参考项目：[hgmzhn/manga-translator-ui](https://github.com/hgmzhn/manga-translator-ui)、[zyddnys/manga-image-translator](https://github.com/zyddnys/manga-image-translator)、[BallonsTranslator](https://github.com/dmMaze/BallonsTranslator)、[mtu-json-gui](https://github.com/charlespfan/mtu-json-gui)。
- 模型与识别项目：[Real-CUGAN](https://github.com/bilibili/ailab)、[MangaJaNai](https://github.com/the-database/MangaJaNai)、[YSG](https://github.com/lhj5426/YSG)、[MangaLens](https://huggingface.co/huyvux3005/manga109-segmentation-bubble)、[Koharu Layout HighRes](https://huggingface.co/mayocream/koharu-layout-highres)、[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)、[PaddleOCR-VL-1.5](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.5)、[MangaOCR](https://github.com/kha-white/manga-ocr)、[HanLP](https://github.com/hankcs/HanLP)、[FLUX.2 Klein](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B)。
- 代码基于 **GPL-3.0** 协议开源（见 [LICENSE.txt](LICENSE.txt)）。MangaJaNai / IllustrationJaNai 模型权重采用 **CC BY-NC 4.0**（仅供非商业用途），其余第三方模型与服务遵守各自原始协议。本项目仅用于技术研究与个人学习交流，使用者须自行确保输入内容与生成结果具备合法授权并符合当地法规。
