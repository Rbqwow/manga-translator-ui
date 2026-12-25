# 配置、API 与提示词

## 配置文件结构

- **`config/config.json`**：主配置文件，首次运行根据 `config/config-example.json` 生成，已加入 `.gitignore`。
- **`.env`**：保存 API Key、Base URL 与模型名称（桌面端「API 管理」页直接读写）；切换预设时自动保存到 `presets/<名称>.json`（内置预设 `Default` 不可删除）。
- **`config/custom_api_params.json`**：开启 `use_custom_api_params=true` 后，将文件中定义的额外字段并入 API 请求体（可在「API 管理」页可视化编辑）。
- **`dict/`**：提示词模板与替换词典目录。

## 翻译器、API 与多 Key 轮换

### 可用翻译器 (`translator.translator`)

| 值 | 说明 |
|---|---|
| `openai` / `openai_hq` | OpenAI 兼容文本翻译 / 带编号整页图的多模态高质量翻译 |
| `gemini` / `gemini_hq` | Google Gemini 文本翻译 / 多模态高质量翻译 |
| `sakura` | 本地 SakuraLLM 兼容接口，仅支持目标语言 `CHS` / `JPN` |
| `none` | 跳过翻译（仅做检测、消字或保留供后续编辑） |
| `original` | 直接输出识别到的原文 |

目标语言（`translator.target_lang`）支持 `CHS`（简中，默认）、`CHT`（繁中）、`ENG`、`JPN`、`KOR` 等 27 种语言代码；`translator.keep_lang` 按源语言所属文字体系保留不译（同文字体系不互相区分，纯汉字在中日文间共用）。

### 核心环境变量

- **OpenAI / OpenAI HQ**：`OPENAI_API_KEY`、`OPENAI_API_BASE`（默认 `https://api.openai.com/v1`，指向本地兼容服务时允许为空）、`OPENAI_MODEL`（默认 `gpt-4o`）。
- **Gemini / Gemini HQ**：`GEMINI_API_KEY`、`GEMINI_API_BASE`（默认 `https://generativelanguage.googleapis.com`）、`GEMINI_MODEL`（默认 `gemini-1.5-flash`）。
- **Sakura**：`SAKURA_API_BASE`（默认 `http://127.0.0.1:8080/v1`）、`SAKURA_DICT_PATH`（默认 `./dict/sakura_dict.txt`，自动兼容 Galtransl 制表符格式与 Sakura `->` 格式）。

### 多 Key 轮换与限流机制

- **槽位命名**：第 1 槽使用基础变量名，第 2 至第 N 槽添加 `_2`、`_3` 后缀（如 `OPENAI_API_KEY_2`、`OPENAI_API_BASE_2`、`OPENAI_MODEL_2`）。UI 界面最多展示 10 槽，底层支持最多 30 槽，按 `(api_key, base_url, model)` 自动去重。
- **轮换策略**：通过 `<PREFIX>_API_ROTATION_STRATEGY`（如 `OPENAI_API_ROTATION_STRATEGY`）配置，`failover`（默认）按顺序故障切换，`round_robin` 跨请求轮询起始槽位。若在设置中指定了单点覆盖（`user_api_base` / `user_api_model` 等），会跳过多槽位轮换。
- **冷却与熔断**：遇 HTTP `429` 或限流提示时该槽位进入冷却（优先读取 `Retry-After`，否则默认 60 秒，上限 600 秒）；遇 HTTP `402`/`404`、无效 Key、无效模型或配额耗尽则标记为不可用并立即切到下一槽位。
- **全局速率限制**：`translator.max_requests_per_minute`（默认 `0` 不限）在并发翻译线程间共享请求发起间隔。
- **流式传输与自动降级**：`translator.enable_streaming=true` 默认开启 SSE 流式接收，自动剔除 `<think>...</think>` 思考过程并在流式异常时回退普通请求；HQ 模式遇安全拦截、空回复或 `502`/`429` 时自动降级为纯文本重试。

## 提示词与术语表

### 4 份内置系统提示词

全部存放在 `dict/`，可在桌面端「提示词管理」页直接预览与修改：

| 文件 | 控制参数 | 默认 | 说明 |
|---|---|---|---|
| `dict/system_prompt_hq.yaml` | `translator.use_builtin_system_prompt` | `true` | 基础漫画翻译指导与风格约束 |
| `dict/system_prompt_line_break.yaml` | `render.disable_auto_wrap` | `true` | 开启 AI `[BR]` 断句时附带的换行规则 |
| `dict/glossary_extraction_prompt.yaml` | `translator.extract_glossary` | `false` | 专有名词提取规则（仅当同时加载了自定义提示词文件时才生效） |
| `dict/system_prompt_hq_format.yaml` | 不可关闭 | 始终附加 | JSON 输入输出格式协议 |

### 系统提示词拼装顺序

1. 重试提示（仅重试轮次附加）
2. 用户自定义提示词（`translator.high_quality_prompt_path`，默认 `dict/prompt_example.yaml`，**最高优先级**）
3. 内置基础提示词（若关闭了 `use_builtin_system_prompt`，但自定义文件里未包含非术语表指令，系统会自动回退附带内置提示词防止缺少基础规则）
4. AI 断句提示词（按开关）
5. 术语提取规则（按开关）
6. JSON 输出协议

开启 `translator.extract_glossary=true` 后，AI 提取的新术语（`Person`、`Location`、`Org`、`Item`、`Skill`、`Creature` 六类）会自动合并写回当前自定义提示词文件；新增条目默认 `overwrite: false`，仅当现有条目显式设置 `overwrite: true` 时才会追加新别名。

## 核心配置参数速查

以下为高频调优参数及 `config/config-example.json` 中的默认值：

### 并发、上下文与显存

| 参数 | 默认值 | 说明 |
|---|---|---|
| `cli.batch_size` | `3` | 单次送给翻译器的页数 |
| `cli.batch_concurrent` | `true` | 启用检测、翻译、修复、渲染四阶段多线程并发流水线；仅支持常规翻译模式，其他特殊工作流会自动退回串行 |
| `cli.translation_concurrency` | `3` | 同时执行的翻译工作线程数（`1`–`32`） |
| `cli.context_size` | `3` | 携带最近 N 页非空译文作为多轮纯文本上下文；并发模式下优先选取最邻近的已完成前页 |
| `app.unload_models_after_translation` | `true` | 任务完成后自动卸载本地模型释放显存 |

### 输出格式与真无损保存

| 参数 | 默认值 | 说明 |
|---|---|---|
| `cli.format` | `webp` | 输出格式，支持 `png`、`jpg`、`jpeg`、`jfif`、`webp`、`avif`、`bmp`、`tiff`、`tif`、`heic`、`heif` 及 `none`（沿用原格式） |
| `cli.save_lossless` | `true` | 为 WebP、AVIF、HEIF/HEIC 启用像素级无损保存（PNG 始终无损）。WebP 在 `compression_effort=100` 时自动将 libwebp `method` 上限设为 `5`，避免耗时极长的穷举压缩；AVIF 通过 `pylibheif` 走 RGB 4:4:4 无损编码 |
| `cli.save_quality` | `100` | 关闭无损时用于 JPEG/WebP/AVIF/HEIF 的质量参数 |
| `cli.compression_effort` | `100` | `0`–`100`，压缩力度，越高文件越小、编码越慢 |

### 重试与跳过策略

| 参数 | 默认值 | 说明 |
|---|---|---|
| `cli.attempts` | `5` | 单次请求重试次数（总尝试次数 = `attempts + 1`；`-1` 为无限重试，`0` 为不重试） |
| `cli.skip_failed_after_retries` | `true` | 瞬时网络/限流等错误重试耗尽后跳过当前页，继续翻译其余页面。HTTP `400/401/402/403/404/405/422`、无效 Key 与配额耗尽属于永久错误，**不会跳过**，直接中断任务 |
| `cli.max_failure_skips` | `5` | 单次任务最多允许跳过的失败页数（`0` 为不限制）；达到上限立即中止并保留已完成结果 |
| `cli.skip_no_text` | `true` | 检测与 OCR 后确认为无文字页面时跳过翻译和渲染，并写入空工程 JSON 方便编辑器查看（注：当前并发流水线路径下无文字页直接直通渲染输出，不打跳过标记） |

### 文本检测与 OCR

| 参数 | 默认值 | 说明 |
|---|---|---|
| `detector.detector` | `koharu_layout_highres` | 文本检测器：`koharu_layout_highres`（默认，原生输出整块对白/拟声词/气泡掩码/分镜，内置双类分票捞回、气泡外破坏性拟声词过滤与对白绘制居上）、`default`、`dbconvnext`、`ctd`、`craft`、`none` |
| `detector.detection_size` | `2048` | 检测输入缩放尺度；字小或高分辨率长漫可提高到 `2560`–`3072` |
| `detector.text_threshold` / `box_threshold` | `0.3` / `0.5` | 文本像素阈值与成框阈值（`koharu_layout_highres` 推荐 `0.25`–`0.35`；传统检测器可调回 `0.5`） |
| `detector.unclip_ratio` | `2.5` | 文本框外扩比例 |
| `detector.use_yolo_obb` | `false` | 启用 YOLO OBB 混合检测（使用 `koharu_layout_highres` 时因自带版面与拟声词检测会自动跳过；切回 `default`/`ctd` 且需要旋转框或拟声词辅助时可开启） |
| `detector.use_sfx_filter` | `false` | 过滤拟声词框（可配合 `sfx_filter_include_bubble_text` 微调） |
| `force_simple_sort` | `false` | 顶层开关；设为 `true` 时跳过分镜排序（非 `koharu_layout_highres` 时同时省去独立子进程分格检测），改按简单阅读坐标排序 |
| `ocr.ocr` | `hayai_ocr` | 主识别模型：`hayai_ocr`（默认，中日韩英块级多行 OCR）、`48px`、`mocr`、`48px_ctc`、`32px`、`paddleocr`、`paddleocr_korean`、`paddleocr_latin`、`paddleocr_thai`、`paddleocr_vl`、`openai_ocr`、`gemini_ocr` |
| `ocr.use_hybrid_ocr` / `secondary_ocr` | `false` / `mocr` | 混合 OCR，主模型与辅助模型协同（搭配 `48px` 等单行模型时建议开启） |
| `ocr.use_model_bubble_filter` | `false` | 使用气泡分割过滤非气泡区域（`koharu_layout_highres` 原生复用，其他检测器回退 MangaLens） |
| `ocr.limit_mask_dilation_to_bubble_mask` | `true` | 将消字蒙版外扩限制在气泡内部，避免误伤框线 |

### 修复、超分与上色

| 参数 | 默认值 | 说明 |
|---|---|---|
| `inpainter.inpainter` | `lama_large` | 背景修复模型：`lama_large`（默认）、`lama_mpe`、`default`（AOT）、`flux2-klein`、`blur`（毛玻璃模糊）、`sd`、`none`、`original` |
| `inpainter.blur_radius` | `0` | 毛玻璃模糊半径（`0`–`200` 像素）；`0` 表示按图片分辨率自动计算 |
| `inpainter.inpainting_size` / `inpainting_precision` | `2048` / `auto` | 修复推理分辨率与精度（`auto`/`bf16`/`fp32`/`fp16`；`auto` 在支持原生 BF16 的 CUDA 显卡上自动使用 `bf16`，否则用 `fp32`；LaMa 不支持 `fp16`，选 `fp16`/`bf16` 时同样按显卡是否支持原生 BF16 自动走 `bf16` 或回退 `fp32`） |
| `mask_dilation_offset` | `20` | 顶层参数；蒙版扩张像素偏移量（默认 `20` 适配 `koharu_layout_highres`；切换 `default`/`ctd` 且有残留字迹时可调至 `30`–`50`） |
| `inpainter.solid_fill_pure_bubbles` | `true` | 纯色背景气泡直接填色跳过深度修复，加快速度且避免纯色气泡灰边 |
| `inpainter.per_block_inpainting` | `true` | 按分镜边界裁剪局部窗口逐块修复并自动合并同分镜邻近块，单边受感受野与 `inpainting_size` 约束，高分图细节更清晰、显存更低 |
| `upscale.upscaler` / `revert_upscaling` | `mangajanai` / `false` | 超分模型可选 `mangajanai`、`realcugan`、`esrgan`、`4xultrasharp`、`waifu2x`；`revert_upscaling` 开启时仅把超分用于辅助检测修复，输出前还原原图分辨率 |
| `colorizer.colorizer` | `none` | 上色器：`none`、`mc2`、`openai_colorizer`、`gemini_colorizer` |

### 排版、断句与译后处理

| 参数 | 默认值 | 说明 |
|---|---|---|
| `render.renderer` | `default` | 渲染器：`default`（Qt 离屏富文本渲染器）、`openai_renderer`、`gemini_renderer`、`none` |
| `render.layout_mode` | `balloon_fill` | `balloon_fill`（按气泡形状填满；未完全落入气泡的区域自动退回 `strict`）、`smart_scaling`（智能缩放框与字号）、`strict`（严格约束在 OCR 框内） |
| `render.force_strict_layout` | `false` | 全局强制所有区域走 `strict` 排版，覆盖 `layout_mode` |
| `render.center_text_in_bubble` | `false` | 在气泡内居中排版 |
| `render.balloon_fill_mask_layout` | `true` | 基于气泡最大内接矩形断句排版，保留显式断行并自动避让邻框碰撞 |
| `render.font_family` / `disable_system_fonts` | `Noto Sans CJK SC::Medium` / `true` | 默认使用随仓库内置的 `fonts/NotoSansCJK-VF.otf.ttc`（SIL OFL 1.1，覆盖简/繁/港/日/韩全部 7 字重）并默认仅展示 `fonts/` 目录内字体；关闭 `disable_system_fonts` 可合并显示系统字体库 |
| `render.auto_font_matching` | `true` | 基于 YuzuMarker.FontDetection 按原图区域自动匹配字体风格与字重；优先级为 `fonts/auto_font_map.json` 显式映射 > `fonts/` 下自定义字体（按名称自动归类）> 按需下载到 `models/rendering/auto_font/` 的 9 风格 SIL OFL 字体包（Noto Serif CJK、朱雀仿宋、资源圆体 CN 三字重、站酷快乐体、霞鹜漫黑、站酷庆科黄油体、霞鹜文楷 Lite 双字重、志莽行书、马善政毛笔楷书；标准黑体沿用内置 Noto Sans CJK），选字前自动校验字形覆盖并在缺字时按同风格降级 |
| `render.disable_auto_wrap` / `optimize_line_breaks` | `true` / `true` | 默认启用 AI `[BR]` 断句（短词与短拟声词保持单行不强行拆分），并在 AI 给出的断点子集内自动择优排版，兼顾语义自然与字号均匀 |
| `render.remove_linebreak_punctuation` | `true` | 默认在显式换行符边缘去除逗号与句号（保留顿号、问号、感叹号与省略号） |
| `render.semantic_linebreak` | `false` | 可选开启本地 HanLP 中文语义断句（自动下载模型到 `models/rendering/hanlp/`，非中文译文自动跳过，模型不可用时自动回退） |
| `translator.remove_trailing_period` | `true` | 原文无末尾标点时自动去除译文末尾多余句号、逗号（保留顿号） |
| `translator.convert_to_simplified` / `convert_to_traditional` | `false` / `false` | 译后简繁转换 |
| `translator.enable_post_translation_check` | `false` | 检查目标语言占比（`post_check_target_lang_threshold=0.5`）与重复幻觉（`post_check_repetition_threshold=20`），不通过自动重试 |
