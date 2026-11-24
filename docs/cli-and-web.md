# 命令行、Web 服务与 Docker

## 命令行模式（CLI）

统一调用入口为 `python -m manga_translator <mode> [参数]`，共支持 4 个子命令：`local`、`web`、`ws`、`shared`。直接传入 `-i` / `--input` 而省略子命令时，程序会自动按 `local` 模式解析。

### 本地翻译 (`local`)

```bash
# 翻译单张图片（省略 local 简写）
uv run --no-sync python -m manga_translator -i manga.jpg

# 批量翻译文件夹：指定配置文件、开启 GPU、3 线程并发、无损 WebP 输出
uv run --no-sync python -m manga_translator local -i ./chapters/ -o ./output/ \
  --config config/config.json --use-gpu --concurrent --translation-concurrency 3 \
  --batch-size 3 --format webp --lossless

# 超大批量任务：使用子进程隔离与内存阈值自动重启
uv run --no-sync python -m manga_translator local -i ./chapters/ -o ./output/ \
  --use-gpu --subprocess --memory-limit 8000 --batch-per-restart 50
```

`local` 模式可用参数（未指定覆盖参数时沿用 `--config` 文件设置）：

| 参数 | 说明 |
|---|---|
| `-i`, `--input` | 必填，一个或多个图片或文件夹路径 |
| `-o`, `--output` | 输出目录（默认同级 `<名称>-translated` 或上次输出路径） |
| `--config` | 配置文件路径（默认 `config/config.json`） |
| `-v`, `--verbose` | 开启详细日志与 `result/` 中间调试图 |
| `--overwrite` | 覆盖已存在的输出文件 |
| `--use-gpu` / `--disable-onnx-gpu` | 开启 GPU 加速 / 仅禁用 ONNX Runtime GPU 加速 |
| `--format` / `--lossless` | 覆盖输出格式（11 种格式）/ 启用支持格式的无损保存 |
| `--batch-size` / `--concurrent` / `--translation-concurrency` | 批量大小 / 开启并发流水线 / 翻译并发数（`1`–`32`） |
| `--attempts` / `--skip-failed-after-retries` / `--no-skip-failed-after-retries` / `--max-failure-skips` | 重试次数（`-1` 无限）/ 失败跳过开关 / 跳过上限（`0` 不限） |
| `--force-simple-sort` / `--no-force-simple-sort` | 禁用或启用独立子进程分格检测 |
| `--subprocess` / `--memory-limit` / `--memory-percent` / `--batch-per-restart` | 启用子进程运行，按绝对内存（MB）、系统内存占比（%）或每 N 张图定期重启释放内存 |

### WebSocket 与共享模式 (`ws` / `shared`)

- **`ws`**：WebSocket 客户端模式，默认监听 `--host 127.0.0.1 --port 5003`，连接 `--ws-url ws://localhost:5000`，支持 `--nonce`、`--use-gpu`、`--disable-onnx-gpu`、`--models-ttl`、`--retry-attempts`、`-v`。
- **`shared`**：内部共享计算实例模式，默认监听 `--host 127.0.0.1 --port 5003`，通过 `--nonce` 校验请求头 `X-Nonce`。

## Web 服务与管理后台

### 启动与环境变量

```bash
uv run --no-sync python -m manga_translator web --host 0.0.0.0 --port 8000 --use-gpu --models-ttl 300
```

所有 CLI 开关均可通过环境变量传入：

| CLI 参数 | 环境变量 | 默认值 | 说明 |
|---|---|---|---|
| `--host` | `MT_WEB_HOST` | `0.0.0.0` | 监听地址 |
| `--port` | `MT_WEB_PORT` | `8000` | 监听端口 |
| `--use-gpu` | `MT_USE_GPU` | `false` | 启用 GPU |
| `--disable-onnx-gpu` | `MT_DISABLE_ONNX_GPU` | `false` | ONNX 强制走 CPU |
| `--models-ttl` | `MT_MODELS_TTL` | `0` | 空闲后模型保留秒数（`0` 为常驻） |
| `--retry-attempts` | `MT_RETRY_ATTEMPTS` | `None` | 重试次数（`-1` 无限） |
| `-v` | `MT_VERBOSE` | `false` | 详细日志 |
| 无 | `MANGA_TRANSLATOR_ADMIN_PASSWORD` | 无 | 管理员密码初始化变量（至少 6 位） |

### 访问入口与权限体系

- **用户工作台**：`http://<host>:8000/`
- **管理后台**：`http://<host>:8000/admin`
- **登录与初始化**：`http://<host>:8000/static/login.html`

首次启动且尚无账户时，系统不会预置默认账户，请打开 `/static/login.html` 创建首个管理员账号（密码至少 6 位）；开放自助注册默认关闭。除基础登录外，接口使用 `X-Session-Token` 认证（60 分钟滑动过期），支持用户组、参数黑白名单、每日配额、下载票据与审计日志；每次翻译请求会基于共享的模型缓存创建独立 `MangaTranslator` 实例，按请求隔离并发数、上下文与工作流参数。运行时数据全部持久化在 `manga_translator/server/data/`。

### HTTP API 路由分组

| 模块 | 关键路径前缀与端点 | 用途 |
|---|---|---|
| 翻译与流式 | `POST /translate/{json,bytes,image}[/stream]`、`POST /translate/with-form/{json,bytes,image}[/stream]`、`POST /translate/batch/{json,images}` | 单图/批量翻译与 SSE 流式进度推送 |
| 导出导入与单阶段 | `POST /translate/export/{original,translated}[/stream]`、`POST /translate/import/{json,txt}[/stream]`、`POST /translate/{upscale,colorize,inpaint}[/stream]` | 文本导入导出、独立超分/上色/消字 |
| 认证与会话 | `/auth/{login,logout,check,status,setup,register,change-password}`、`/sessions/*` | 登录鉴权、首次初始化与会话管理 |
| 配置、资源与历史 | `/config/{defaults,options}`、`/env`、`/api/resources/{fonts,prompts}`、`/api/history/*` | 配置项查询、用户字体/提示词上传、历史记录下载 |
| 管理后台与审计 | `/admin/{settings,tasks,logs,storage/info,cleanup/*,translator/reset}`、`/api/admin/{users,groups,quota}/*`、`/audit/*` | 用户与权限管理、配额控制、任务取消、模型重置与审计导出 |

## Docker 部署

仓库内置 `packaging/Dockerfile` 与 `packaging/docker-compose.yml`（默认设置 `MT_MODELS_TTL=300`、`MANGA_TRANSLATOR_ADMIN_PASSWORD=admin123456`）：

```bash
# CPU 版本（宿主机端口 8000）
docker compose -f packaging/docker-compose.yml up -d manga-translator-cpu

# NVIDIA GPU 版本（宿主机端口 8001，需安装 nvidia-container-toolkit）
docker compose -f packaging/docker-compose.yml up -d manga-translator-gpu
```

直接使用 `docker run` 部署 CPU 版：

```bash
docker run -d --name manga-translator -p 8000:8000 --restart unless-stopped \
  -e MANGA_TRANSLATOR_ADMIN_PASSWORD=your_password \
  -v manga-translator-models:/app/models \
  -v manga-translator-fonts:/app/fonts \
  -v manga-translator-dict:/app/dict \
  -v manga-translator-config:/app/config \
  -v manga-translator-server:/app/manga_translator/server/data \
  -v manga-translator-logs:/app/logs \
  -v manga-translator-result:/app/result \
  hgmzhn/manga-translator:latest-cpu
```

如需在重建容器后保留通过 Web 管理界面保存的 API Key，请先在宿主机创建一个空文件 `./data/app.env`，再取消 `packaging/docker-compose.yml` 中 `- ./data/app.env:/app/.env` 挂载行的注释（或为 `docker run` 增加 `-v ./data/app.env:/app/.env`）。
