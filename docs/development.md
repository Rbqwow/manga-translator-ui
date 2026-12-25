# 开发与架构说明

## 仓库目录结构

```text
manga-translator-ui/
├─ desktop_qt_ui/        # Qt6 桌面应用（主界面、设置页、可视化编辑器、服务层；ui/fonts/ 内置界面等宽 Maple Mono NF CN）
├─ manga_translator/     # 核心流水线、模型适配、MCP 服务端与 FastAPI Web 后端
│  ├─ detection/         # 文本检测与 YOLO OBB / MangaLens 气泡过滤
│  ├─ ocr/               # OCR 引擎适配与混合识别
│  ├─ translators/       # 翻译器、多 Key 轮换、流式传输、Prompt 加载
│  ├─ inpainting/        # 图像修复（LaMa / AOT / FLUX.2 Klein / SD）
│  ├─ rendering/         # richtext.v1 富文本协议、Qt 排版渲染、YuzuMarker 自动字体匹配与 AI/HanLP 断句
│  ├─ upscaling/         # 超分辨率模型适配
│  ├─ colorization/      # 上色模型适配
│  ├─ mcp/               # Streamable HTTP MCP 服务端、调度与 Skill 模板
│  ├─ server/            # FastAPI 服务端、路由、账号权限与静态页面
│  └─ utils/             # 并发流水线、无损保存、失败跳过策略、分格检测子进程
├─ packaging/            # 启动维护脚本（launch.py）、PyInstaller spec 与 Docker 配置
├─ config/               # 默认配置模板 config-example.json 与 translators.json
├─ dict/                 # 内置系统提示词、自定义提示词示例与词典
├─ fonts/                # 默认随仓嵌字字体（NotoSansCJK-VF.otf.ttc）与可选自动字体映射 auto_font_map.json
└─ docs/                 # 中文文档与界面/图标资源
```

## 核心入口与架构分层

- **桌面端（`desktop_qt_ui/main.py`）**：初始化日志与 `faulthandler` 后，通过 `torch_bootstrap.py` 延迟加载 PyTorch；随后调用 `services.init_services()` 启动配置、编辑、预设、`ModelManagerService` 与 `McpService`，构建 `MainWindow` 与 `MainView`，并在空闲期分片注册项目字体、由 `font_catalog_worker.py` 子进程构建字体目录、异步自启 MCP 与按可见性延迟刷新模型管理页。界面源码/日志等宽控件统一使用内置 `Maple Mono NF CN`，Windows 端通过 `utils/font_fallback.py`（DirectWrite `MapCharacters` + `NoFontMerging`）为编辑器、标签与表格提供安全缺字回退，避免触发全量系统字体扫描卡顿。
- **核心引擎（`manga_translator/__main__.py`）**：统一路由 `local`、`web`、`ws`、`shared` 四种子命令。常规批量翻译在 `utils/concurrent_pipeline.py` 中拆分为检测、翻译、修复、渲染四个线程阶段并行执行（通过 `BoundedSemaphore` 控制在途页数背压）；分格阅读顺序检测通过 `utils/panel/worker.py` 在独立子进程运行以隔离内存。
- **MCP 服务（`manga_translator/mcp/`）**：由 `server_app.py`、`job_manager.py`（双队列 GPU/渲染调度）、`batch_adapter.py` 与 `protocol_models.py` 组成，不直接依赖 PyQt，通过 `desktop_qt_ui/services/mcp_service.py` 在桌面端内托管并与 GUI 共享同一把 GPU 互斥锁。
- **Web 服务（`manga_translator/server/`）**：由 `main.py` 启动 FastAPI 应用，按 `routes/`（路由）、`core/`（认证、配额、任务、清理）、`repositories/`（JSON 持久化）、`static/`（前端页面）分层组织。

## 富文本协议与渲染契约 (`richtext.v1`)

`manga_translator/rendering/` 以结构化 `richtext.v1` 文档作为唯一渲染源，不再解析标记语言或保留旧字段别名：

- **结构规范（`rich_text.py`）**：
  - 顶层仅允许 `format: "richtext.v1"` 与 `blocks`；`paragraph` 仅允许 `type` 与 `inlines`（不支持旧 `spans` 命名）。
  - 行内节点支持 `text`（`type`、`text`、`style`）、`ruby`（`type`、`base`、`text`）与 `tcy`（`type`、`content`）。
  - `style` 与 `transform` 严格使用 camelCase 协议名（如 `fontSize`、`fontFamily`、`stroke`、`outerStroke`、`glow`、`italic`、`verticalAdvance`、`preKerning`、`lineKerning`、`nextKerning`、`offsetX`/`offsetY`、`rotation`、`mirrorX`/`mirrorY`、`scaleX`/`scaleY`）；禁止混入 `source`、`document` 或 snake_case 别名，旧 `<H>...</H>` 标记仅作普通文本，局部横排统一用 `tcy` 节点。
- **`TextBlock` 三字段边界**：
  - `translation`：当前译文字符串（替换、繁简转换、自动断句与后处理均在此完成）。
  - `translation_raw`：替换前译文字符串。
  - `translation_rich`：结构化 `richtext.v1` 文档（渲染时优先读取）。传统 `[BR]`、`【BR】`、`<br>` 与真实换行在 `sync_translation_raw_from_layout()` 边界统一收口为多段落；保存 JSON 时若完全无样式且段落纯文本与 `translation` 无损等价，则省略重复的 `translation_rich`。
- **`text_render/` 分层与「测量 == 绘制」契约**：
  - 子模块分为 `_fonts`（Qt 字体管理）、`_glyphs`（矢量轮廓与字形光栅）、`_compose`（RGBA 合成与描边/发光特效）、`_layout`（横竖排真实墨迹包络计算）、`_render`（`put_text_*` / `measure_*` / `calc_*` 入口）与 `__init__.py`（唯一对外 facade）。
  - `ruby`、着重号、`italic` 切变、`transform` 偏移与特效外扩均计入渲染框包络，因此带装饰时**渲染框中心 ≠ 正文中心**。`calc_box_from_font` 同时返回包围框与正文中心坐标，使批量排版锚定及编辑器增删装饰时的白框缩放能够钉住主文字墨迹不产生视觉漂移。

## 常见开发检查清单

### 新增或修改配置项

若需新增一个在桌面端与核心引擎共用的配置项，按以下链路同步检查：

1. `desktop_qt_ui/core/config_models.py`（定义字段、类型与默认值）
2. `manga_translator/config.py`（同步核心引擎模型与枚举，确保 CLI / Web / 流水线能读取）
3. `config/config-example.json`（同步默认配置模板）
4. `desktop_qt_ui/ui/main_page/settings_tab_layout.json` 与 `dynamic_settings.py`（配置页分组排布与特殊控件）
5. `desktop_qt_ui/app_logic.py` 与 `desktop_qt_ui/services/config_service.py`（下拉选项映射、即时联动、导入导出及区域参数回传）
6. `desktop_qt_ui/locales/*.json`（7 套界面语言文件需同步补充字段名与描述 key）
7. 实际消费该参数的 `manga_translator/` 或 `desktop_qt_ui/` 模块
8. Web 端配置接口与权限表单：`manga_translator/server/routes/config.py` 及 `manga_translator/server/static/js/admin/components/permission-editor.js`

### 代码检查与打包注意

- **静态检查**：仓库已移除所有测试套件，当前使用 `desktop_qt_ui/ruff.toml`（规则集 `E`、`F`、`I`，忽略 `E501`、`E701`、`E402`）做代码检查：

```bash
ruff check desktop_qt_ui manga_translator --config desktop_qt_ui/ruff.toml
```

- **打包入口**：PyInstaller 构建入口为 `packaging/build_packages.py`（配合 `packaging/manga-translator-{cpu,gpu}.spec`）；`.github/workflows/build-and-release.yml` 会在发布 Release 时查找 `docs/CHANGELOG_v<版本号>.md`（未找到时使用默认兜底文案）。
- **运行时保留资源**：`desktop_qt_ui/main.py` 依赖 `docs/images/icon.png` 与 `docs/images/icon.icns`，`about_page.py` 依赖 `docs/images/` 中的赞赏二维码图片，`theme.py` 依赖 `desktop_qt_ui/ui/fonts/MapleMono-NF-CN-Regular.ttf`，`text_render` 依赖 `fonts/NotoSansCJK-VF.otf.ttc`，`mcp_service.py` 依赖 `manga_translator/mcp/skill_template.md`，重构或打包时不可删除这些文件。
