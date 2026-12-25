# 安装、启动与更新

## 环境要求

- **Python 版本**：严格要求 **Python 3.12**（`>=3.12,<3.13`）。
- **包管理器**：[uv](https://docs.astral.sh/uv/)。依赖锁定在 `uv.lock`，不要手工修改该文件。
- **Windows 运行库**：需预先安装 [Microsoft Visual C++ 运行库](https://aka.ms/vs/17/release/vc_redist.x64.exe)。

硬件后端对应的依赖组（五组互斥，一次只安装一组）：

| 硬件环境 | `uv` 依赖组 | 说明 |
|---|---|---|
| NVIDIA Turing（20 系）及以上 / RTX 50 系 | `cuda13.0` | 默认组；RTX 50 系需更新支持 CUDA 13 的显卡驱动 |
| NVIDIA GeForce 10 系（Pascal 等旧架构） | `cuda12.6` | 绑定 `onnxruntime-gpu==1.26.0`（CUDA 12.x 最终版） |
| macOS Apple Silicon | `metal` | PyTorch 走 MPS 加速，ONNX 使用 CPU 版 |
| Linux AMD GPU | `rocm7.2.1` | 使用 PyTorch 官方 ROCm 7.2 索引 |
| 无独立显卡 | `cpu` | 纯 CPU 推理 |

> Windows AMD GPU 请通过维护工具 `Win-Install-or-Update.bat` 安装，脚本会按 Radeon ROCm 7.2.1 SDK 与对应 PyTorch 的顺序安装（需 AMD 驱动 26.2.2）。

## 源码安装与启动（推荐）

克隆仓库并按硬件选择一条 `uv sync` 命令：

```bash
git clone https://github.com/Rbqwow/manga-translator-ui.git
cd manga-translator-ui

# 五选一
uv sync                                       # NVIDIA CUDA 13.0（默认，含打包工具）
uv sync --no-default-groups --group cuda12.6  # NVIDIA CUDA 12.6
uv sync --no-default-groups --group cpu       # 纯 CPU
uv sync --no-default-groups --group rocm7.2.1 # Linux AMD ROCm 7.2.1
uv sync --no-default-groups --group metal     # macOS Apple Silicon (MPS)
```

`uv sync` 会自动在项目根目录创建 `.venv` 并安装全部锁定依赖。

启动桌面端：

- **Windows（仅限 CUDA 13.0）**：双击 `start.bat`。该脚本固定同步 `--group cuda13.0` 后启动程序；CUDA 12.6、AMD 与 CPU 环境请使用下方通用命令或 `Win-Start.bat`。
- **macOS（Apple Silicon）**：执行 `./start.command`（同步 `--group metal` 并启动）。
- **通用启动命令（所有平台与后端适用）**：

```bash
uv run --no-sync python -m desktop_qt_ui.main
```

## 源码更新

由于本分支会不定期整理提交历史并 force push，建议用重置方式拉取更新，再重新同步依赖：

```bash
git fetch origin
git reset --hard origin/main
uv sync   # 非默认硬件组请附带 --no-default-groups --group <组名>
```

## 一键脚本与维护菜单

仓库根目录提供面向普通用户的维护与启动脚本，底层统一调用 `packaging/launch.py`：

| 系统 | 维护/更新脚本 | 日常启动脚本 |
|---|---|---|
| Windows | `Win-Install-or-Update.bat` | `Win-Start.bat` |
| Linux / macOS | `Unix-Install-or-Update.sh` | `Unix-Start.sh` |

- `Win-Install-or-Update.bat` / `Unix-Install-or-Update.sh` 会进入交互式维护菜单，支持安装、更新、切换 `main`/`beta` 分支、切换 Tag 版本与切换 Git 镜像源（GitHub / Gitee / GitCode）。
- `Win-Start.bat` 与 `Unix-Start.sh` 会自动按便携 Python（`packaging/python/`）、`.venv`、旧版 Conda 环境的顺序查找 Python 并启动桌面端。
- 注意：`Unix-Install-or-Update.sh` 在空目录单独执行时默认克隆上游 `hgmzhn/manga-translator-ui`。如使用本分支，请先手动 `git clone` 本仓库后再执行 `uv sync` 或启动脚本。

## AI 模型下载与目录

- 所有本地视觉与断句模型均在首次使用时自动下载到项目根目录的 `models/` 下，无需提前手动搬运；也可在桌面端「模型管理」页查看占用、预下载当前配置所需模型或清理未使用的本地模型。
- 常规检测、OCR、修复、超分、自动字体匹配（含 9 风格开源字体包，存放在 `models/rendering/auto_font/`）与可选 HanLP 中文断句模型总计占用数 GB 磁盘空间。
- 若选用 `flux2-klein` 修复器，单套模型约 **2.8 GB**，存放在 `models/inpainting/flux2-klein/`（含 7 个模型与配置文件）。

## 卸载与清理

源码安装与便携包均为目录内自包含，不写系统注册表或系统服务：

1. 直接删除整个 `manga-translator-ui` 文件夹即可完成卸载。
2. 如需顺带清理模型框架缓存，可手动删除用户目录下的 `.cache/huggingface` 和 `.cache/torch`。
3. 若此前曾用过旧版 Conda 方案，执行 `conda env remove -n manga-env -y` 或运行对应目录内的 `Miniconda3/Uninstall-Miniconda3.exe`。
