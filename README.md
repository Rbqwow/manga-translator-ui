# Manga Translator UI

由于 GPT 写的这一坨东西带着我的 Gemini 一起喷屎，于是只能全部重写一遍，结果它给我唯一一段人类内容也给重写了，那就这样吧，懒得改了。

好吧我还是感觉 Gemini 写的味太大了，我自己写吧。

MCP 服务器、多线程翻译、无损图片保存、模型下载管理、内置提示词管理、自用默认配置、启动速度优化、远离专有字体、铲屎

基于 [hgmzhn/manga-translator-ui](https://github.com/hgmzhn/manga-translator-ui) 和 [zyddnys/manga-image-translator](https://github.com/zyddnys/manga-image-translator) 维护的漫画自动翻译工具，覆盖文本检测、OCR、翻译、背景修复与排版嵌字全流程，提供 Qt 桌面端（含可视化富文本编辑器）、本地 MCP 服务、命令行批量模式与 Web 服务。

## 本分支主要改动

- 本地 MCP 服务与 Agent Skill：桌面端内置本地 MCP 服务，可直接用 Claude Code、Codex、Cursor、Antigravity 等 Agent 驱动，无需外部 LLM API Key 或反代。
- 本地模型管理：桌面端新增「模型管理」页，支持查看磁盘占用、下载所需模型，以及按当前配置清理未使用模型。
- 开箱即用的默认配置与字体：默认采用 Koharu 检测 + Hayai OCR + LaMa Large 修复 + 气泡排版 + AI 断句 + YuzuMarker 自动字体匹配，内置开源 Noto Sans CJK 与界面等宽 Maple Mono NF CN 字体，按需提供 9 风格开源字体包，并支持按页或全部恢复默认设置。
- 真·多线程并发翻译：检测、翻译、修复、渲染四阶段异步流水线，默认 3 并发与 3 页上下文，兼顾速度与连贯性。
- 真无损图片保存：默认无损 WebP，同时支持 AVIF、HEIF/HEIC 与 PNG 真无损输出。
- 容错与提示词管理：支持瞬时失败跳过、无文本页自动跳过，以及内置系统提示词独立开关与编辑。
- 目录与启动优化：运行日志与调试文件统一收敛至 `logs/`，延迟加载依赖、后台分片预热字体、异步自启 MCP 并提供精简启动脚本（`start.bat` / `start.command`）。

本分支经常会整理提交历史并 force push，拉取更新建议执行 `git fetch origin && git reset --hard origin/main` 后重新同步依赖。

## 快速开始

源码运行需要 [uv](https://docs.astral.sh/uv/)：

```bash
git clone https://github.com/Rbqwow/manga-translator-ui.git
cd manga-translator-ui

# Windows / Linux (NVIDIA CUDA 13.0，默认)
uv sync

# macOS Apple Silicon (Metal / MPS)
uv sync --no-default-groups --group metal
```

启动桌面端：

- Windows（CUDA 13.0）：双击 `start.bat`（或执行通用启动命令）。
- macOS（Apple Silicon）：执行 `./start.command`。
- 通用命令（所有平台与后端适用）：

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
- 模型与字体项目：[Real-CUGAN](https://github.com/bilibili/ailab)、[MangaJaNai](https://github.com/the-database/MangaJaNai)、[YSG](https://github.com/lhj5426/YSG)、[MangaLens](https://huggingface.co/huyvux3005/manga109-segmentation-bubble)、[Koharu Layout HighRes](https://huggingface.co/mayocream/koharu-layout-highres)、[YuzuMarker.FontDetection](https://huggingface.co/mayocream/yuzumarker-fontdetection)、[Hayai OCR](https://huggingface.co/JustANormalTinkerer/hayai-ocr-v2.7-supernova)、[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)、[PaddleOCR-VL-1.6](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.6)、[MangaOCR](https://github.com/kha-white/manga-ocr)、[HanLP](https://github.com/hankcs/HanLP)、[FLUX.2 Klein](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B)、[Noto CJK](https://github.com/notofonts/noto-cjk)（SIL OFL 1.1）、[Maple Mono](https://github.com/subframe7536/maple-font)（SIL OFL 1.1）。
- 代码基于 GPL-3.0 协议开源（见 [LICENSE.txt](LICENSE.txt)）。MangaJaNai / IllustrationJaNai 模型权重采用 CC BY-NC 4.0（仅供非商业用途），其余第三方模型与服务遵守各自原始协议。本项目仅用于技术研究与个人学习交流，使用者须自行确保输入内容与生成结果具备合法授权并符合当地法规。
