# 调试与问题排查

## 日志与中间调试文件

- **运行日志位置**：桌面端与 CLI 本地模式均将完整运行日志写入项目根目录下的 `logs/log_<YYYYMMDDHHMMSS>.txt`（桌面端始终记录 DEBUG 日志及崩溃堆栈）。
- **开启详细调试**：在桌面端「设置 → 通用」勾选 `cli.verbose`（详细日志），或在 CLI 传入 `-v` / `--verbose`（Web 服务使用 `MT_VERBOSE=true`）。
- 开启后每张处理过的图片都会在 `logs/debug/<时间戳>-<md5前8位>-<检测尺寸>-<目标语言>-<翻译器>/` 下生成中间产物：

| 阶段 | 文件名 | 用途 |
|---|---|---|
| 检测 | `bboxes_unfiltered.png`、`hybrid_detection_boxes.png`、`bboxes_with_scores.png` | 核对原始检测框、YOLO OBB 混合框与置信度分数 |
| OCR | `bboxes.png` | 核对经过 OCR 过滤及分格排序后的最终文本框与编号 |
| 蒙版与修复 | `mask_raw.png`、`mask_binary.png`、`mask_bubble_clip_debug.png`、`mask_final.png`、`inpaint_input.png`、`inpainted.png` | 排查蒙版覆盖是否过小、气泡裁剪边界与去字残留 |
| 排版与结果 | `balloon_fill_boxes.png`、`chinese_linebreak_debug.json`、`final.png` | 排查气泡内接排版框、HanLP 断句打分过程与最终成图 |

## 常见问题排查

### 1. Windows 启动失败或报 DLL 加载错误

- 确认已安装 [Microsoft Visual C++ 运行库](https://aka.ms/vs/17/release/vc_redist.x64.exe)，且 Python 版本为 **3.12**。
- 核对显卡与依赖组匹配：NVIDIA 10 系卡必须使用 `cuda12.6` 组（不可用默认 `cuda13.0`）；RTX 50 系需更新支持 CUDA 13 的 NVIDIA 驱动。

### 2. ONNX Runtime GPU 报错或异常闪退

部分驱动版本下 `onnxruntime-gpu` 推理会失败。在「设置 → 通用」开启 `cli.disable_onnx_gpu`（或 CLI 传入 `--disable-onnx-gpu`），仅让 ONNX 模型回退 CPU 运行，PyTorch 模型仍继续使用 GPU。

### 3. API 报错、429 限流或批量任务中止

- **限流 / 网络超时**：程序会按 `cli.attempts` 重试并在多个 Key 槽位间冷却轮换，单个槽位失败不代表整批失败；重试全部耗尽后，若开启了 `cli.skip_failed_after_retries`（默认开启），会跳过当前页并继续翻译其余页面。
- **直接中断不跳过**：当遇到 HTTP `400/401/402/403/404/405/422`、无效 Key、不存在的模型名或余额不足时，系统判定为永久错误并立即停止任务，请到「API 管理」核对对应槽位的 Key、Base URL 与模型名。
- **代理连接失败**：到「关于」页确认 `app.use_system_proxy` 开关状态是否符合当前网络环境。

### 4. 漏检文字或误把拟声词/背景字框进去

- **漏检**：适当降低 `detector.text_threshold`（`koharu_layout_highres` 默认 `0.3`，可尝试 `0.25`，已内置双类分票捞回以减少装饰/竖排正文漏检）；若使用 `default`/`ctd` 等传统检测器，可调大 `detector.detection_size`（如 `2560`）、降低 `box_threshold` 或开启 `detector.use_yolo_obb`。
- **误检拟声词**：开启 `detector.use_sfx_filter` 或 `ocr.use_model_bubble_filter`（`koharu_layout_highres` 原生支持拟声词与气泡过滤，其他检测器借助 YOLO / MangaLens）。

### 5. 文字擦除不干净或破坏气泡边框

- **残留字迹**：增大 `mask_dilation_offset`（默认 `20` 适配 `koharu_layout_highres`；有残留或使用传统检测器时可调至 `40`–`80`），修复器优先选 `lama_large`。
- **破坏气泡线**：确认开启 `ocr.limit_mask_dilation_to_bubble_mask=true`，将蒙版扩张限制在气泡内部。个别局部瑕疵直接在可视化编辑器中切到「蒙版 (`1`)」页用画笔或橡皮擦增量修复。

### 6. 译文溢出气泡或换行不自然

- 推荐使用 `render.layout_mode=balloon_fill`；若严格要求不越过原 OCR 框，开启 `render.force_strict_layout=true`。
- 默认已开启 `render.disable_auto_wrap=true`（AI `[BR]` 断句）、`render.optimize_line_breaks=true`（AI 断句优化）与 `render.remove_linebreak_punctuation=true`；若不希望依赖 AI 输出 `[BR]`，可关闭 `render.disable_auto_wrap`（必要时可开启本地 `render.semantic_linebreak=true`）。
- 默认已开启 `render.auto_font_matching=true`（按原图自动匹配字体与字重）；如希望整本固定使用单一字体，可在「设置 → 排版」关闭该开关，或将自备字体放入 `fonts/` 并通过 `fonts/auto_font_map.json` 覆盖指定风格桶。

### 7. MCP 无法启动或提示冲突

- 页面顶部出现黄色 0-API 冲突条时，说明当前设置里仍把 `ocr`、`render` 或 `colorizer` 设为 `openai_*` / `gemini_*`，请按提示切回本地模型。
- 若桌面端正在运行普通翻译任务，MCP 无法同时占用 GPU，需等待当前任务结束或停止后再由 Agent 建单。
- 确保客户端连接的是 `http://127.0.0.1:<port>/mcp`，且主机名未填写非回环地址。

### 8. 显存不足（OOM）或大批量内存持续上涨

- 开启 `app.unload_models_after_translation`，降低 `detection_size` / `inpainting_size`，低显存显卡避免使用约 2.8 GB 的 `flux2-klein`。
- 命令行大批量处理请加上 `--subprocess --memory-limit 8000 --batch-per-restart 50` 定期重启工作子进程。

## 清理日志与调试目录

排查完成后，可在项目根目录运行以下命令清理旧日志与时间戳调试文件夹（操作前关闭正在运行的程序）：

```powershell
# Windows PowerShell：清理所有运行日志与调试目录
Get-ChildItem .\logs -File -Filter "log_*.txt" -ErrorAction SilentlyContinue | Remove-Item -Force
Remove-Item .\logs\debug -Recurse -Force -ErrorAction SilentlyContinue
```

```bash
# Linux / macOS
rm -f logs/log_*.txt
rm -rf logs/debug
```
