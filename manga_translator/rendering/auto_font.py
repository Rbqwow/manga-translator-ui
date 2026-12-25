"""自动字体匹配（YuzuMarker FontDetection + 9 风格 SIL OFL 字体包 + 本地自定义字体匹配）。

推理使用 Koharu 开源的 YuzuMarker.FontDetection ResNet-50 权重（MIT），
对原图中的每个文本区域预测 19 类 CJK 字体风格核与字重估计，再按优先级匹配：
  1) 可选显式映射表 ``fonts/auto_font_map.json``（按风格桶指定任意已注册字体）
  2) 用户放入 ``fonts/`` 目录的自定义字体（按中/日/英字体名称元数据自动归类与字重匹配）
  3) 内置 9 类免费开源 SIL OFL 字体包（按需自动下载）：
     - sans        : 沿用默认黑体（Noto Sans CJK SC，支持字重匹配）
     - serif       : Noto Serif CJK（多字重多地区变体宋体）
     - fangsong    : Zhuque Fangsong（朱雀仿宋）
     - rounded     : Resource Han Rounded CN（资源圆体，Regular / Medium / Bold 三字重）
     - pop         : ZCOOL KuaiLe（站酷快乐体）
     - comic       : LXGW Marker Gothic（霞鹜漫黑，高覆盖率漫画/POP 兜底）
     - design      : ZCOOL QingKe HuangYou（站酷庆科黄油体，圆角几何展示/标题/招牌体）
     - handwriting : LXGW WenKai Lite（霞鹜文楷 Lite Regular + Medium 双字重）
     - cursive     : Zhi Mang Xing（钟齐志莽行书，大号行草特效字）
     - brush       : Ma Shan Zheng（马善政毛笔楷书，厚重毛笔/隶篆/魏碑）

每次选定字体前均做 cmap 字符覆盖校验，缺字时按同风格链自动降级；
模型缺失或推理异常时静默回退到全局默认字体，不阻断渲染流程。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from ..utils.generic import BASE_PATH
from ..utils.inference import ModelWrapper
from ..utils.log import get_logger
from . import text_render
from .rich_text import plain_text_of

logger = get_logger("render")

# ---------------------------------------------------------------------------
# 模型与字体包资产清单（全部平铺于 models/rendering/auto_font/）
# ---------------------------------------------------------------------------

MODEL_SUB_DIR = os.path.join("rendering", "auto_font")
MODEL_DIR = os.path.join(BASE_PATH, "models", MODEL_SUB_DIR)
USER_FONTS_DIR = os.path.join(BASE_PATH, "fonts")
USER_FONT_MAP_FILENAME = "auto_font_map.json"

YUZUMARKER_REV = "c58f09e7151904f5b6d3f1e6c5678558a16d5ea9"
HF_MIRROR_BASE = f"https://hf-mirror.com/mayocream/yuzumarker-fontdetection/resolve/{YUZUMARKER_REV}"
HF_ORIGIN_BASE = f"https://huggingface.co/mayocream/yuzumarker-fontdetection/resolve/{YUZUMARKER_REV}"

MODEL_FILE = "model.safetensors"
KERNELS_FILE = "kernels.json"
FONTS_FILE = "fonts.json"

# 每个风格桶对应的免费开源 SIL OFL 字体文件（支持单桶多字重文件）
FONT_PACK_BUCKET_FILES: Dict[str, Tuple[str, ...]] = {
    "serif": ("NotoSerifCJK-VF.otf.ttc",),
    "fangsong": ("ZhuqueFangsong-Regular.ttf",),
    "rounded": (
        "ResourceHanRoundedCN-Regular.ttf",
        "ResourceHanRoundedCN-Medium.ttf",
        "ResourceHanRoundedCN-Bold.ttf",
    ),
    "pop": ("ZCOOLKuaiLe-Regular.ttf",),
    "comic": ("LXGWMarkerGothic-Regular.ttf",),
    "design": ("ZCOOLQingKeHuangYou-Regular.ttf",),
    "handwriting": ("LXGWWenKaiLite-Regular.ttf", "LXGWWenKaiLite-Medium.ttf"),
    "cursive": ("ZhiMangXing-Regular.ttf",),
    "brush": ("MaShanZheng-Regular.ttf",),
}

ALL_FONT_PACK_FILENAMES: Tuple[str, ...] = tuple(
    fn for files in FONT_PACK_BUCKET_FILES.values() for fn in files
)

REQUIRED_FILES: Tuple[str, ...] = (
    MODEL_FILE,
    KERNELS_FILE,
    FONTS_FILE,
    *ALL_FONT_PACK_FILENAMES,
)

# 仓库自带的默认黑体（跳过本地自定义字体覆盖扫描，保持作为 sans 默认底托）
_BUNDLED_DEFAULT_FONT_FILENAMES = frozenset({"notosanscjk-vf.otf.ttc"})

NUM_FONTS = 6150
NUM_CLASSES = 6162
INPUT_SIZE = 512
INFER_BATCH_SIZE = 8

# 19 类 YuzuMarker 风格核到 9 个视觉桶的映射：
# - 日漫标准对白「アンチック体 (antique)」在中文漫画中对应标准黑体，归入 sans；
# - gyosho/sosho（行书/草书）默认在小号手写假名拟声词上归入 handwriting 以保清晰，
#   仅在占页高比例足够大的标题/大字拟声词上升级为 cursive（志莽行书）。
KERNEL_TO_BUCKET: Dict[str, str] = {
    "gothic": "sans",
    "antique": "sans",
    "mincho": "serif",
    "fangsong": "fangsong",
    "rounded": "rounded",
    "pop": "pop",
    "design": "design",
    "decorative": "design",
    "handwriting": "handwriting",
    "kaisho": "handwriting",
    "textbook": "handwriting",
    "gyokai": "handwriting",
    "gyosho": "handwriting",
    "sosho": "handwriting",
    "brush": "brush",
    "reisho": "brush",
    "tensho": "brush",
    "kointai": "brush",
    "weibei": "brush",
}

_CURSIVE_KERNELS = frozenset({"gyosho", "sosho"})

ALL_BUCKETS: Tuple[str, ...] = (
    "sans",
    "serif",
    "fangsong",
    "rounded",
    "pop",
    "comic",
    "design",
    "handwriting",
    "cursive",
    "brush",
)

# 字形缺字或桶缺失时的同风格降级链
BUCKET_FALLBACK_ORDER: Dict[str, Tuple[str, ...]] = {
    "sans": ("sans",),
    "serif": ("serif", "sans"),
    "fangsong": ("fangsong", "serif", "sans"),
    "rounded": ("rounded", "comic", "sans"),
    "pop": ("pop", "comic", "rounded", "sans"),
    "comic": ("comic", "rounded", "sans"),
    "design": ("design", "comic", "sans"),
    "handwriting": ("handwriting", "serif", "sans"),
    "cursive": ("cursive", "brush", "handwriting", "sans"),
    "brush": ("brush", "cursive", "rounded", "sans"),
}

# 支持字重匹配的变体/多字重桶
_MULTI_WEIGHT_BUCKETS = frozenset({"sans", "serif", "rounded", "handwriting"})

# 权重名 <-> 数值映射（CSS 100..900）
STYLE_WEIGHT_ORDER: Tuple[Tuple[str, int], ...] = (
    ("Thin", 100),
    ("ExtraLight", 200),
    ("UltraLight", 200),
    ("Light", 300),
    ("SemiLight", 350),
    ("DemiLight", 350),
    ("Book", 380),
    ("Regular", 400),
    ("Normal", 400),
    ("Medium", 500),
    ("SemiBold", 600),
    ("DemiBold", 600),
    ("Bold", 700),
    ("ExtraBold", 800),
    ("UltraBold", 800),
    ("Heavy", 880),
    ("Black", 900),
)

_WEIGHT_TOKEN_PATTERNS: Tuple[Tuple[re.Pattern[str], float], ...] = (
    (re.compile(r"(?:^|[^a-z0-9])(black|heavy|ultra|ultraheavy|extrablack|superbold|w9|w10|900|極太|特太|超太|特黑|特粗|超粗|大黑)(?:$|[^a-z0-9])", re.IGNORECASE), 880.0),
    (re.compile(r"(?:^|[^a-z0-9])(extrabold|ultrabold|xbold|eb|w8|800|特大)(?:$|[^a-z0-9])", re.IGNORECASE), 800.0),
    (re.compile(r"(?:^|[^a-z0-9])(semibold|demibold|demi|sb|db|w6|600|中太|中粗|中黑)(?:$|[^a-z0-9])", re.IGNORECASE), 600.0),
    (re.compile(r"(?:^|[^a-z0-9])(bold|w7|700|太|粗)(?:$|[^a-z0-9])", re.IGNORECASE), 700.0),
    (re.compile(r"(?:^|[^a-z0-9])(medium|med|w5|500|中)(?:$|[^a-z0-9])", re.IGNORECASE), 500.0),
    (re.compile(r"(?:^|[^a-z0-9])(regular|normal|roman|book|w4|400|标准|常规)(?:$|[^a-z0-9])", re.IGNORECASE), 400.0),
    (re.compile(r"(?:^|[^a-z0-9])(demilight|dl)(?:$|[^a-z0-9])", re.IGNORECASE), 350.0),
    (re.compile(r"(?:^|[^a-z0-9])(extralight|ultralight|xlight|el|ul|w2|200|極細|极细|特细)(?:$|[^a-z0-9])", re.IGNORECASE), 200.0),
    (re.compile(r"(?:^|[^a-z0-9])(light|w3|300|細|细)(?:$|[^a-z0-9])", re.IGNORECASE), 300.0),
    (re.compile(r"(?:^|[^a-z0-9])(thin|hairline|w1|100|纤细)(?:$|[^a-z0-9])", re.IGNORECASE), 150.0),
    # 常见日文字体后缀单/双字母缩写（位于文件名末尾或分隔符间，如 -B / _H / -M / -R / -L）
    (re.compile(r"(?:^|[-_\s])(u|h)(?:[-_\s.]|$)", re.IGNORECASE), 850.0),
    (re.compile(r"(?:^|[-_\s])(b)(?:[-_\s.]|$)", re.IGNORECASE), 700.0),
    (re.compile(r"(?:^|[-_\s])(m)(?:[-_\s.]|$)", re.IGNORECASE), 500.0),
    (re.compile(r"(?:^|[-_\s])(r)(?:[-_\s.]|$)", re.IGNORECASE), 400.0),
    (re.compile(r"(?:^|[-_\s])(l)(?:[-_\s.]|$)", re.IGNORECASE), 300.0),
)

# 本地用户自定义字体（fonts/ 目录）的中/日/英风格分类规则（按特异性从高到低匹配）
_USER_FONT_BUCKET_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("brush", re.compile(r"(毛笔|手书|书体|魏碑|隶书|篆书|古印|榜书|狂草|颜体|柳体|欧体|行楷书|brush|calligra|maobi|weibei|reisho|lishu|zhuanshu|shoushu|mashanzheng)", re.IGNORECASE)),
    ("cursive", re.compile(r"(行书|行楷|行草|草书|钢笔行|毛草|龙藏|gyosho|sosho|xingshu|xingkai|caoshu|zhimangxing|longcang|maocao)", re.IGNORECASE)),
    ("fangsong", re.compile(r"(仿宋|仿古|朱雀|fangsong|zhuque)", re.IGNORECASE)),
    ("rounded", re.compile(r"(圆体|粗圆|准圆|细圆|幼圆|圆黑|猫啃圆|资源圆|丸ゴ|rounded|yuanti|maru|rhr)", re.IGNORECASE)),
    ("pop", re.compile(r"(快乐|泡泡|卡通|漫画|漫黑|萌|可爱|甜|俏皮|童趣|pop|comic|kuaile|marker|cartoon|cute)", re.IGNORECASE)),
    ("design", re.compile(r"(黄油|庆科|综艺|海报|标题|艺术|酷黑|广告|创意|美术|文艺|黑糖|huangyou|qingke|poster|display|title|design|decorative|zongyi|kuhei|biaoti)", re.IGNORECASE)),
    ("handwriting", re.compile(r"(手写|手绘|楷体|楷书|文楷|标楷|教科书|硬笔|铅笔|笔迹|日记|手札|handwrit|wenkai|kaiti|kaisho|textbook|shouxie)", re.IGNORECASE)),
    ("serif", re.compile(r"(宋体|明朝|明体|标宋|书宋|报宋|雅宋|思源宋|serif|mincho|songti|mingliu)", re.IGNORECASE)),
    ("sans", re.compile(r"(黑体|ゴシック|雅黑|思源黑|苹方|冬青|sans|gothic|heiti)", re.IGNORECASE)),
)

_CJK_LANG_CODES = frozenset({"CHS", "CHT", "JPN", "ZH", "ZH-CN", "ZH-TW", "JA"})

# TTC 多地区字体（如 Noto Serif CJK SC / Resource Han Rounded SC VF）按目标语言选区规则
_LANG_TO_REGION_TOKENS: Dict[str, Tuple[str, ...]] = {
    "CHS": ("SC", "CN"),
    "ZH": ("SC", "CN"),
    "ZH-CN": ("SC", "CN"),
    "CHT": ("TC", "TW", "HK", "HC", "SC"),
    "ZH-TW": ("TC", "TW", "HK", "HC", "SC"),
    "ZH-HK": ("HK", "HC", "TC", "SC"),
    "JPN": ("JP", "J", "SC"),
    "JA": ("JP", "J", "SC"),
    "KOR": ("KR", "K", "SC"),
    "KO": ("KR", "K", "SC"),
}


def get_auto_font_model_mapping() -> Dict[str, Dict[str, Any]]:
    """返回 YuzuMarker 权重与 9 风格 SIL OFL 字体包的完整下载映射。"""
    custom_base = os.environ.get("MT_AUTO_FONT_MODEL_BASE_URL", "").strip().rstrip("/")

    def _hf_urls(filename: str) -> List[str]:
        urls: List[str] = []
        if custom_base:
            urls.append(f"{custom_base}/{filename}")
        urls.append(f"{HF_MIRROR_BASE}/{filename}")
        urls.append(f"{HF_ORIGIN_BASE}/{filename}")
        return urls

    return {
        "yuzumarker_model": {
            "url": _hf_urls(MODEL_FILE),
            "file": MODEL_FILE,
        },
        "yuzumarker_kernels": {
            "url": _hf_urls(KERNELS_FILE),
            "file": KERNELS_FILE,
        },
        "yuzumarker_fonts": {
            "url": _hf_urls(FONTS_FILE),
            "file": FONTS_FILE,
        },
        "font_serif": {
            "url": [
                "https://raw.githubusercontent.com/notofonts/noto-cjk/main/Serif/Variable/OTC/NotoSerifCJK-VF.otf.ttc",
                "https://github.com/notofonts/noto-cjk/raw/main/Serif/Variable/OTC/NotoSerifCJK-VF.otf.ttc",
            ],
            "file": "NotoSerifCJK-VF.otf.ttc",
        },
        "font_fangsong": {
            "url": [
                "https://github.com/TrionesType/zhuque/releases/download/v0.212/ZhuqueFangsong-v0.212.zip",
            ],
            "archive": {
                "ZhuqueFangsong-Regular.ttf": "ZhuqueFangsong-Regular.ttf",
            },
        },
        "font_rounded": {
            "url": [
                "https://github.com/CyanoHao/Resource-Han-Rounded/releases/download/v0.990/RHR-CN-0.990.7z",
            ],
            "archive": {
                "ResourceHanRoundedCN-Regular.ttf": "ResourceHanRoundedCN-Regular.ttf",
                "ResourceHanRoundedCN-Medium.ttf": "ResourceHanRoundedCN-Medium.ttf",
                "ResourceHanRoundedCN-Bold.ttf": "ResourceHanRoundedCN-Bold.ttf",
            },
        },
        "font_pop": {
            "url": [
                "https://cdn.jsdelivr.net/gh/google/fonts@main/ofl/zcoolkuaile/ZCOOLKuaiLe-Regular.ttf",
                "https://github.com/google/fonts/raw/main/ofl/zcoolkuaile/ZCOOLKuaiLe-Regular.ttf",
            ],
            "file": "ZCOOLKuaiLe-Regular.ttf",
        },
        "font_comic": {
            "url": [
                "https://cdn.jsdelivr.net/gh/lxgw/LxgwMarkerGothic@main/fonts/ttf/LXGWMarkerGothic-Regular.ttf",
                "https://github.com/lxgw/LxgwMarkerGothic/raw/main/fonts/ttf/LXGWMarkerGothic-Regular.ttf",
                "https://github.com/google/fonts/raw/main/ofl/lxgwmarkergothic/LXGWMarkerGothic-Regular.ttf",
            ],
            "file": "LXGWMarkerGothic-Regular.ttf",
        },
        "font_design": {
            "url": [
                "https://cdn.jsdelivr.net/gh/google/fonts@main/ofl/zcoolqingkehuangyou/ZCOOLQingKeHuangYou-Regular.ttf",
                "https://github.com/google/fonts/raw/main/ofl/zcoolqingkehuangyou/ZCOOLQingKeHuangYou-Regular.ttf",
            ],
            "file": "ZCOOLQingKeHuangYou-Regular.ttf",
        },
        "font_handwriting_regular": {
            "url": [
                "https://github.com/lxgw/LxgwWenKai-Lite/releases/download/v1.530/LXGWWenKaiLite-Regular.ttf",
                "https://github.com/lxgw/LxgwWenKai-Lite/releases/latest/download/LXGWWenKaiLite-Regular.ttf",
            ],
            "file": "LXGWWenKaiLite-Regular.ttf",
        },
        "font_handwriting_medium": {
            "url": [
                "https://github.com/lxgw/LxgwWenKai-Lite/releases/download/v1.530/LXGWWenKaiLite-Medium.ttf",
                "https://github.com/lxgw/LxgwWenKai-Lite/releases/latest/download/LXGWWenKaiLite-Medium.ttf",
            ],
            "file": "LXGWWenKaiLite-Medium.ttf",
        },
        "font_cursive": {
            "url": [
                "https://cdn.jsdelivr.net/gh/google/fonts@main/ofl/zhimangxing/ZhiMangXing-Regular.ttf",
                "https://github.com/google/fonts/raw/main/ofl/zhimangxing/ZhiMangXing-Regular.ttf",
            ],
            "file": "ZhiMangXing-Regular.ttf",
        },
        "font_brush": {
            "url": [
                "https://cdn.jsdelivr.net/gh/google/fonts@main/ofl/mashanzheng/MaShanZheng-Regular.ttf",
                "https://github.com/google/fonts/raw/main/ofl/mashanzheng/MaShanZheng-Regular.ttf",
            ],
            "file": "MaShanZheng-Regular.ttf",
        },
    }


def auto_font_models_available(model_dir: Optional[str] = None) -> bool:
    """检查模型权重、元数据与 OFL 字体包是否全部就绪。"""
    base = model_dir or MODEL_DIR
    if not os.path.isdir(base):
        return False
    for filename in REQUIRED_FILES:
        path = os.path.join(base, filename)
        if not os.path.isfile(path) or os.path.getsize(path) <= 0:
            return False
    return True


@dataclass
class FontPrediction:
    kernel_probs: Dict[str, float]
    bucket_probs: Dict[str, float]
    top_kernel: str
    top_kernel_prob: float
    estimated_weight: float
    weight_confidence: float
    direction_probs: Tuple[float, float] = (0.5, 0.5)  # (ltr, ttb)


@dataclass
class _FontFaceEntry:
    bucket: str
    paths: Tuple[str, ...]
    family: str
    families: Tuple[str, ...] = ()
    styles_by_family: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    styles: Tuple[str, ...] = ()
    explicit_style: str = ""
    codepoints: Optional[FrozenSet[int]] = None
    signature: Tuple[Tuple[str, int, int], ...] = ()
    source: str = "ofl"  # "override" | "user" | "ofl"


def _family_matches_region(family_name: str, region_tag: str) -> bool:
    """匹配如 ``Noto Serif CJK SC`` 或 ``Resource Han Rounded SC VF`` 中的地区标识。"""
    pattern = rf"(?:^|[\s_-]){re.escape(region_tag)}(?:$|[\s_-])"
    return bool(re.search(pattern, family_name or "", flags=re.IGNORECASE))


def _select_family_for_lang(entry: _FontFaceEntry, target_lang: str) -> Tuple[str, Tuple[str, ...]]:
    """对 TTC 集合字体按目标语言优先挑选对应地区字形（默认 SC）。"""
    families = entry.families or (entry.family,)
    if len(families) <= 1:
        return entry.family, entry.styles

    lang_upper = str(target_lang or "CHS").strip().upper()
    preferred_regions = _LANG_TO_REGION_TOKENS.get(lang_upper, ("SC", "CN"))
    for region_tag in preferred_regions:
        for fam in families:
            if _family_matches_region(fam, region_tag):
                return fam, entry.styles_by_family.get(fam, entry.styles)
    return entry.family, entry.styles


def _parse_font_entry_weight(entry: Any) -> Optional[float]:
    """从 fonts.json 的单条字体元数据中解析字重（100..900）。"""
    if isinstance(entry, dict):
        text_parts = [
            str(entry.get("name") or ""),
            str(entry.get("style") or ""),
            str(entry.get("weight") or ""),
            os.path.basename(str(entry.get("path") or "")),
        ]
        probe = " ".join(part for part in text_parts if part)
    else:
        probe = os.path.basename(str(entry or ""))
    if not probe:
        return None
    stem = os.path.splitext(probe)[0]
    for pattern, weight in _WEIGHT_TOKEN_PATTERNS:
        if pattern.search(stem):
            return weight
    return None


class YuzuMarkerFontDetector(ModelWrapper):
    """YuzuMarker.FontDetection ResNet-50 推理封装（兼容 ModelManager 下载）。"""

    _KEY = "AutoFontMatcher"
    _MODEL_SUB_DIR = MODEL_SUB_DIR
    _MODEL_MAPPING = get_auto_font_model_mapping()

    def __init__(self):
        super().__init__()
        self._model = None
        self._device: str = "cpu"
        self._kernel_names: Tuple[str, ...] = ()
        self._kernel_matrix: Optional[np.ndarray] = None  # (6150, K)
        self._font_weights: Optional[np.ndarray] = None  # (6150,)
        self._font_weight_mask: Optional[np.ndarray] = None  # (6150,)

    async def _load(self, device: str, *args, **kwargs):
        import torch
        import torchvision.models as tv_models
        from safetensors.torch import load_file

        target_device = _resolve_torch_device(device)
        model_path = self._get_file_path(MODEL_FILE)
        kernels_path = self._get_file_path(KERNELS_FILE)
        fonts_path = self._get_file_path(FONTS_FILE)

        model = tv_models.resnet50(weights=None, num_classes=NUM_CLASSES)
        state_dict = load_file(model_path, device="cpu")
        model.load_state_dict(state_dict, strict=True)
        model.eval()
        model.to(target_device)

        with open(kernels_path, "r", encoding="utf-8") as f:
            kernels_raw = json.load(f)
        if not isinstance(kernels_raw, list) or len(kernels_raw) < NUM_FONTS:
            raise ValueError(f"Invalid kernels.json: expected >= {NUM_FONTS} items")
        kernels_list = [str(k or "").strip().lower() for k in kernels_raw[:NUM_FONTS]]
        unique_kernels = tuple(sorted(set(k for k in kernels_list if k)))
        kernel_to_idx = {name: idx for idx, name in enumerate(unique_kernels)}
        kernel_matrix = np.zeros((NUM_FONTS, len(unique_kernels)), dtype=np.float32)
        for font_idx, kernel_name in enumerate(kernels_list):
            k_idx = kernel_to_idx.get(kernel_name)
            if k_idx is not None:
                kernel_matrix[font_idx, k_idx] = 1.0

        font_weights = np.zeros(NUM_FONTS, dtype=np.float32)
        font_weight_mask = np.zeros(NUM_FONTS, dtype=np.float32)
        try:
            with open(fonts_path, "r", encoding="utf-8") as f:
                fonts_raw = json.load(f)
            if isinstance(fonts_raw, list):
                for idx, item in enumerate(fonts_raw[:NUM_FONTS]):
                    weight = _parse_font_entry_weight(item)
                    if weight is not None:
                        font_weights[idx] = weight
                        font_weight_mask[idx] = 1.0
        except Exception as exc:
            logger.warning(f"[Auto Font Matching] Failed to parse fonts.json weights: {exc}")

        self._model = model
        self._device = target_device
        self._kernel_names = unique_kernels
        self._kernel_matrix = kernel_matrix
        self._font_weights = font_weights
        self._font_weight_mask = font_weight_mask
        logger.info(
            f"[Auto Font Matching] Loaded YuzuMarker ResNet-50 on {target_device} "
            f"({len(unique_kernels)} kernels, {int(font_weight_mask.sum())}/{NUM_FONTS} weighted fonts)"
        )

    async def _unload(self):
        was_cuda = self._device.startswith("cuda")
        self._model = None
        self._kernel_names = ()
        self._kernel_matrix = None
        self._font_weights = None
        self._font_weight_mask = None
        self._device = "cpu"
        if was_cuda:
            try:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass

    async def _infer(self, crops: Sequence[np.ndarray]) -> List[FontPrediction]:
        if not crops:
            return []
        return self._infer_sync(crops)

    def _infer_sync(self, crops: Sequence[np.ndarray]) -> List[FontPrediction]:
        import torch

        if self._model is None or self._kernel_matrix is None:
            raise RuntimeError("YuzuMarkerFontDetector model is not loaded")

        results: List[FontPrediction] = []
        use_cuda_amp = self._device.startswith("cuda")

        with torch.inference_mode():
            for start in range(0, len(crops), INFER_BATCH_SIZE):
                batch_crops = crops[start : start + INFER_BATCH_SIZE]
                batch_arr = np.empty((len(batch_crops), 3, INPUT_SIZE, INPUT_SIZE), dtype=np.float32)
                for idx, crop in enumerate(batch_crops):
                    rgb = _ensure_rgb_u8(crop)
                    resized = cv2.resize(rgb, (INPUT_SIZE, INPUT_SIZE), interpolation=cv2.INTER_LINEAR)
                    # Koharu 原版预处理：RGB [0, 1]，不做 ImageNet 均值方差归一化
                    batch_arr[idx] = np.transpose(resized, (2, 0, 1)).astype(np.float32) * (1.0 / 255.0)

                tensor = torch.from_numpy(batch_arr).to(self._device, non_blocking=use_cuda_amp)
                if use_cuda_amp:
                    with torch.amp.autocast("cuda", dtype=torch.float16):
                        logits = self._model(tensor)
                else:
                    logits = self._model(tensor)

                logits_f = logits.float()
                font_probs = torch.softmax(logits_f[:, :NUM_FONTS], dim=-1).cpu().numpy()
                dir_probs = torch.softmax(logits_f[:, NUM_FONTS : NUM_FONTS + 2], dim=-1).cpu().numpy()

                kernel_prob_mat = font_probs @ self._kernel_matrix
                if self._font_weights is not None and self._font_weight_mask is not None:
                    weight_conf_vec = font_probs @ self._font_weight_mask
                    weight_num_vec = font_probs @ (self._font_weights * self._font_weight_mask)
                else:
                    weight_conf_vec = np.zeros(len(batch_crops), dtype=np.float32)
                    weight_num_vec = np.zeros(len(batch_crops), dtype=np.float32)

                for i in range(len(batch_crops)):
                    k_probs_row = kernel_prob_mat[i]
                    kernel_probs = {
                        name: float(k_probs_row[j])
                        for j, name in enumerate(self._kernel_names)
                    }
                    top_idx = int(np.argmax(k_probs_row)) if len(k_probs_row) > 0 else 0
                    top_kernel = self._kernel_names[top_idx] if self._kernel_names else "gothic"
                    top_kernel_prob = float(k_probs_row[top_idx]) if len(k_probs_row) > 0 else 0.0

                    bucket_probs: Dict[str, float] = {b: 0.0 for b in ALL_BUCKETS}
                    for k_name, prob in kernel_probs.items():
                        bucket = KERNEL_TO_BUCKET.get(k_name, "sans")
                        bucket_probs[bucket] += prob

                    w_conf = float(weight_conf_vec[i])
                    est_weight = float(weight_num_vec[i] / w_conf) if w_conf >= 0.15 else 500.0
                    results.append(
                        FontPrediction(
                            kernel_probs=kernel_probs,
                            bucket_probs=bucket_probs,
                            top_kernel=top_kernel,
                            top_kernel_prob=top_kernel_prob,
                            estimated_weight=est_weight,
                            weight_confidence=w_conf,
                            direction_probs=(float(dir_probs[i, 0]), float(dir_probs[i, 1])),
                        )
                    )
        return results


# ---------------------------------------------------------------------------
# 模块级缓存与生命周期管理
# ---------------------------------------------------------------------------

_detector_instance: Optional[YuzuMarkerFontDetector] = None
_detector_lock = threading.Lock()
_download_lock: Optional[asyncio.Lock] = None
_download_checked = False
_load_failed = False
_enabled_notice_logged = False
_font_pack_cache: Dict[str, _FontFaceEntry] = {}
_user_font_cache_sig: Optional[Tuple[Tuple[str, int, int], ...]] = None
_user_font_cache: Dict[str, List[_FontFaceEntry]] = {}
_user_map_cache_sig: Optional[Tuple[str, int, int]] = None
_user_map_cache: Dict[str, str] = {}
_font_pack_lock = threading.Lock()


def _get_download_lock() -> asyncio.Lock:
    global _download_lock
    if _download_lock is None:
        _download_lock = asyncio.Lock()
    return _download_lock


def _resolve_torch_device(preferred: Optional[str] = None) -> str:
    try:
        import torch
    except Exception:
        return "cpu"

    pref = str(preferred or "").strip().lower()
    if pref == "cpu":
        return "cpu"
    if pref.startswith("cuda") and torch.cuda.is_available():
        return pref
    if pref.startswith("mps") and hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    if not pref or pref == "auto":
        if torch.cuda.is_available():
            return "cuda"
        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return "mps"
    return "cpu"


def _device_from_config(config: Any) -> str:
    cli_cfg = getattr(config, "cli", None) if config is not None else None
    use_gpu = bool(getattr(cli_cfg, "use_gpu", True))
    return _resolve_torch_device("auto" if use_gpu else "cpu")


async def download_auto_font_models(force: bool = False) -> bool:
    """按需下载 YuzuMarker 权重与 9 风格 SIL OFL 字体包。"""
    detector = YuzuMarkerFontDetector()
    await detector.download(force=force)
    return auto_font_models_available(detector.model_dir)


async def _ensure_auto_font_models_downloaded(force: bool = False) -> bool:
    global _download_checked

    if _download_checked and not force:
        return auto_font_models_available()

    async with _get_download_lock():
        if _download_checked and not force:
            return auto_font_models_available()
        try:
            await download_auto_font_models(force=force)
            if not auto_font_models_available():
                logger.warning(
                    "[Auto Font Matching] Assets are incomplete; falling back to default font"
                )
        except Exception as exc:
            logger.warning(
                f"[Auto Font Matching] Asset download failed; falling back to default font: {exc}"
            )
        finally:
            _download_checked = True
        return auto_font_models_available()


async def _get_loaded_detector(device: str) -> Optional[YuzuMarkerFontDetector]:
    global _detector_instance, _load_failed
    if _load_failed:
        return None
    with _detector_lock:
        detector = _detector_instance
        if detector is None:
            detector = YuzuMarkerFontDetector()
            _detector_instance = detector
    try:
        await detector.load(device=device)
        return detector
    except Exception as exc:
        _load_failed = True
        logger.warning(f"[Auto Font Matching] Failed to load YuzuMarker model: {exc}")
        return None


def unload_auto_font_matcher() -> bool:
    """释放常驻的 YuzuMarker 模型显存/内存并重置状态标志。"""
    global _detector_instance, _load_failed, _download_checked
    with _detector_lock:
        detector = _detector_instance
        _detector_instance = None
        _load_failed = False
        _download_checked = False
    if detector is None:
        return False
    was_loaded = detector.is_loaded()
    try:
        was_cuda = getattr(detector, "_device", "cpu").startswith("cuda")
        detector._model = None
        detector._kernel_names = ()
        detector._kernel_matrix = None
        detector._font_weights = None
        detector._font_weight_mask = None
        detector._loaded = False
        detector._device = "cpu"
        if was_cuda:
            try:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass
    except Exception:
        logger.warning("[Auto Font Matching] Failed during unload", exc_info=True)
    return was_loaded


def unregister_auto_font_pack_fonts(model_dir: Optional[str] = None) -> int:
    """从 Qt 字体库注销已下载的自动字体包文件（删除模型文件前调用，避免 Windows 文件锁）。"""
    base = model_dir or MODEL_DIR
    removed = 0
    try:
        from .text_render import _fonts as qt_fonts
    except Exception:
        return 0
    with _font_pack_lock:
        _font_pack_cache.clear()
    for filename in ALL_FONT_PACK_FILENAMES:
        path = os.path.join(base, filename)
        try:
            if qt_fonts.unregister_font_file(path):
                removed += 1
        except Exception:
            pass
    return removed


# ---------------------------------------------------------------------------
# 字体包注册、本地自定义字体发现、显式映射表与缺字保护（cmap）
# ---------------------------------------------------------------------------

def _read_font_codepoints_and_names(path: str) -> Tuple[Optional[FrozenSet[int]], Tuple[str, ...]]:
    """读取字体文件的 Unicode 字符集与中/日/英名称元数据（兼容 .ttf/.otf/.ttc/.otc）。"""
    codepoints: Optional[FrozenSet[int]] = None
    names: List[str] = []
    try:
        from fontTools.ttLib import TTFont

        is_collection = path.lower().endswith((".ttc", ".otc"))
        open_kwargs = {"fontNumber": 0} if is_collection else {}
        with TTFont(path, lazy=True, **open_kwargs) as ttfont:
            cmap = ttfont.getBestCmap()
            if cmap:
                codepoints = frozenset(int(cp) for cp in cmap.keys())
            if "name" in ttfont:
                for rec in ttfont["name"].names:
                    if rec.nameID not in (1, 4, 16):
                        continue
                    try:
                        val = rec.toUnicode().strip()
                        if val:
                            names.append(val)
                    except Exception:
                        continue
    except Exception as exc:
        logger.debug(f"[Auto Font Matching] Failed to inspect font metadata for {os.path.basename(path)}: {exc}")
    return codepoints, tuple(dict.fromkeys(names))


def _classify_user_font_bucket(path: str, qt_families: Sequence[str], name_records: Sequence[str]) -> Optional[str]:
    """根据文件名与字体表中的中/日/英名称判断用户自定义字体的风格桶。"""
    stem = os.path.splitext(os.path.basename(path))[0]
    probe_text = " ".join([stem, *qt_families, *name_records])
    for bucket, pattern in _USER_FONT_BUCKET_PATTERNS:
        if pattern.search(probe_text):
            return bucket
    return None


def _load_user_font_map(user_fonts_dir: Optional[str] = None) -> Dict[str, str]:
    """读取可选显式映射表 ``fonts/auto_font_map.json``（按 mtime 热重载）。"""
    global _user_map_cache_sig, _user_map_cache
    base = user_fonts_dir or USER_FONTS_DIR
    map_path = os.path.join(base, USER_FONT_MAP_FILENAME)
    if not os.path.isfile(map_path):
        _user_map_cache_sig = None
        _user_map_cache = {}
        return {}
    try:
        st = os.stat(map_path)
        sig = (map_path, st.st_size, st.st_mtime_ns)
    except OSError:
        return {}
    if _user_map_cache_sig == sig:
        return dict(_user_map_cache)

    parsed: Dict[str, str] = {}
    try:
        with open(map_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for k, v in raw.items():
                bucket = str(k or "").strip().lower()
                val = str(v or "").strip()
                if bucket in ALL_BUCKETS and val:
                    parsed[bucket] = val
    except Exception as exc:
        logger.warning(f"[Auto Font Matching] Failed to parse {map_path}: {exc}")
    _user_map_cache_sig = sig
    _user_map_cache = parsed
    return dict(parsed)


def _discover_user_fonts_catalog(user_fonts_dir: Optional[str] = None) -> Dict[str, List[_FontFaceEntry]]:
    """自动扫描用户放入 ``fonts/`` 的自定义字体并按风格归类（跳过仓库内置默认字体）。"""
    global _user_font_cache_sig, _user_font_cache
    from PyQt6.QtGui import QFontDatabase
    from .text_render import _fonts as qt_fonts

    base = user_fonts_dir or USER_FONTS_DIR
    if not os.path.isdir(base):
        _user_font_cache_sig = None
        _user_font_cache = {}
        return {}

    file_records: List[Tuple[str, int, int]] = []
    for root, dirs, filenames in os.walk(base):
        dirs.sort()
        for fn in sorted(filenames):
            low = fn.lower()
            if not low.endswith((".ttf", ".otf", ".ttc", ".otc")):
                continue
            if low in _BUNDLED_DEFAULT_FONT_FILENAMES:
                continue
            full_path = os.path.join(root, fn)
            try:
                st = os.stat(full_path)
            except OSError:
                continue
            file_records.append((full_path, st.st_size, st.st_mtime_ns))

    sig = tuple(file_records)
    if _user_font_cache_sig == sig:
        return {k: list(v) for k, v in _user_font_cache.items()}

    # 按 (bucket, primary_family) 合并同家族多字重自定义字体文件
    grouped: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for full_path, fsize, fmtime in file_records:
        families = tuple(dict.fromkeys(qt_fonts.register_font_file(full_path)))
        if not families:
            continue
        codepoints, name_records = _read_font_codepoints_and_names(full_path)
        bucket = _classify_user_font_bucket(full_path, families, name_records)
        if not bucket:
            continue
        default_family = next(
            (fam for fam in families if _family_matches_region(fam, "SC") or _family_matches_region(fam, "CN")),
            families[0],
        )
        key = (bucket, default_family)
        rec = grouped.setdefault(
            key,
            {
                "paths": [],
                "families": [],
                "codepoints": set(),
                "has_cmap": False,
                "sig": [],
            },
        )
        rec["paths"].append(full_path)
        for fam in families:
            if fam not in rec["families"]:
                rec["families"].append(fam)
        if codepoints is not None:
            rec["codepoints"].update(codepoints)
            rec["has_cmap"] = True
        rec["sig"].append((full_path, fsize, fmtime))

    result: Dict[str, List[_FontFaceEntry]] = {}
    for (bucket, default_family), rec in grouped.items():
        families_t = tuple(rec["families"])
        styles_by_family = {fam: tuple(QFontDatabase.styles(fam) or ()) for fam in families_t}
        entry = _FontFaceEntry(
            bucket=bucket,
            paths=tuple(rec["paths"]),
            family=default_family,
            families=families_t,
            styles_by_family=styles_by_family,
            styles=styles_by_family.get(default_family, ()),
            codepoints=frozenset(rec["codepoints"]) if rec["has_cmap"] else None,
            signature=tuple(rec["sig"]),
            source="user",
        )
        result.setdefault(bucket, []).append(entry)

    _user_font_cache_sig = sig
    _user_font_cache = result
    if result:
        summary = ", ".join(f"{b}={[e.family for e in lst]}" for b, lst in sorted(result.items()))
        logger.info(f"[Auto Font Matching] Discovered custom fonts in fonts/: {summary}")
    return {k: list(v) for k, v in result.items()}


def _resolve_explicit_override_entry(
    bucket: str,
    spec: str,
    user_fonts_dir: Optional[str] = None,
    *,
    allow_system_fonts: bool = False,
) -> Optional[_FontFaceEntry]:
    """解析 ``fonts/auto_font_map.json`` 中单条显式映射（支持字体名、Family::Style 或文件名）。"""
    from PyQt6.QtGui import QFontDatabase
    from .text_render import _fonts as qt_fonts

    raw = str(spec or "").strip()
    if not raw:
        return None

    # 1) 允许直接填写 fonts/ 目录内的文件名或绝对路径
    candidate_path = ""
    if os.path.isfile(raw):
        candidate_path = raw
    else:
        rel = os.path.join(user_fonts_dir or USER_FONTS_DIR, raw)
        if os.path.isfile(rel):
            candidate_path = rel
    if candidate_path:
        families = tuple(dict.fromkeys(qt_fonts.register_font_file(candidate_path)))
        if not families:
            return None
        codepoints, _ = _read_font_codepoints_and_names(candidate_path)
        styles_by_family = {fam: tuple(QFontDatabase.styles(fam) or ()) for fam in families}
        default_family = next(
            (fam for fam in families if _family_matches_region(fam, "SC") or _family_matches_region(fam, "CN")),
            families[0],
        )
        return _FontFaceEntry(
            bucket=bucket,
            paths=(candidate_path,),
            family=default_family,
            families=families,
            styles_by_family=styles_by_family,
            styles=styles_by_family.get(default_family, ()),
            codepoints=codepoints,
            source="override",
        )

    # 2) 按 Qt 家族名 / Family::Style 解析（关闭禁用系统字体库时兼容离屏系统字体注册）
    req_family, req_style = _split_font_family_style(raw)
    matched = qt_fonts._match_family(req_family)
    if not matched and allow_system_fonts and qt_fonts._register_system_fonts():
        matched = qt_fonts._match_family(req_family)
    if not matched:
        return None
    if not allow_system_fonts:
        project_fams = {
            fam.casefold()
            for p in qt_fonts.registered_font_files(include_system=False)
            for fam in qt_fonts.register_font_file(p)
        }
        if matched.casefold() not in project_fams:
            return None
    styles = tuple(QFontDatabase.styles(matched) or ())
    return _FontFaceEntry(
        bucket=bucket,
        paths=(),
        family=matched,
        families=(matched,),
        styles_by_family={matched: styles},
        styles=styles,
        explicit_style=req_style,
        codepoints=None,
        source="override",
    )


def _load_font_pack_catalog(
    model_dir: Optional[str] = None,
    user_fonts_dir: Optional[str] = None,
    *,
    allow_system_fonts: bool = False,
) -> Dict[str, List[_FontFaceEntry]]:
    """注册 OFL 字体包与本地自定义字体，返回每个桶按优先级排好序的候选字体列表。

    优先级：显式映射表 ``fonts/auto_font_map.json`` > 用户放入 ``fonts/`` 的自定义字体 > 按需下载的 SIL OFL 字体包。
    """
    from PyQt6.QtGui import QFontDatabase
    from .text_render import _fonts as qt_fonts

    qt_fonts._ensure_qt_runtime()
    qt_fonts._register_project_fonts()

    base = model_dir or MODEL_DIR
    ofl_catalog: Dict[str, _FontFaceEntry] = {}
    with _font_pack_lock:
        for bucket, filenames in FONT_PACK_BUCKET_FILES.items():
            existing_paths: List[str] = []
            sig_parts: List[Tuple[str, int, int]] = []
            for filename in filenames:
                path = os.path.join(base, filename)
                if not os.path.isfile(path):
                    continue
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                existing_paths.append(path)
                sig_parts.append((path, st.st_size, st.st_mtime_ns))

            if not existing_paths:
                _font_pack_cache.pop(bucket, None)
                continue

            sig = tuple(sig_parts)
            cached = _font_pack_cache.get(bucket)
            if cached is not None and cached.signature == sig:
                ofl_catalog[bucket] = cached
                continue

            all_families: List[str] = []
            merged_codepoints: set[int] = set()
            has_cmap = False
            for path in existing_paths:
                fams = qt_fonts.register_font_file(path)
                for fam in fams:
                    if fam not in all_families:
                        all_families.append(fam)
                cps, _ = _read_font_codepoints_and_names(path)
                if cps is not None:
                    merged_codepoints.update(cps)
                    has_cmap = True

            if not all_families:
                continue
            families_t = tuple(all_families)
            styles_by_family = {fam: tuple(QFontDatabase.styles(fam) or ()) for fam in families_t}
            default_family = next(
                (fam for fam in families_t if _family_matches_region(fam, "SC") or _family_matches_region(fam, "CN")),
                families_t[0],
            )
            entry = _FontFaceEntry(
                bucket=bucket,
                paths=tuple(existing_paths),
                family=default_family,
                families=families_t,
                styles_by_family=styles_by_family,
                styles=styles_by_family.get(default_family, ()),
                codepoints=frozenset(merged_codepoints) if has_cmap else None,
                signature=sig,
                source="ofl",
            )
            _font_pack_cache[bucket] = entry
            ofl_catalog[bucket] = entry

        user_map = _load_user_font_map(user_fonts_dir)
        user_fonts = _discover_user_fonts_catalog(user_fonts_dir)

    combined: Dict[str, List[_FontFaceEntry]] = {}
    for bucket in ALL_BUCKETS:
        entries: List[_FontFaceEntry] = []
        if bucket in user_map:
            override_entry = _resolve_explicit_override_entry(
                bucket,
                user_map[bucket],
                user_fonts_dir,
                allow_system_fonts=allow_system_fonts,
            )
            if override_entry is not None:
                entries.append(override_entry)
        for u_entry in user_fonts.get(bucket, ()):
            entries.append(u_entry)
        if bucket in ofl_catalog:
            entries.append(ofl_catalog[bucket])
        if entries:
            combined[bucket] = entries
    return combined


def _font_covers_text(codepoints: Optional[FrozenSet[int]], text: str) -> bool:
    """检查目标字体是否覆盖译文中的全部字母/汉字/数字字符，避免出现方框或混排回退。"""
    if codepoints is None or not text:
        return True
    for ch in text:
        if ch.isspace():
            continue
        cat = unicodedata.category(ch)
        if cat and cat[0] in ("L", "N"):
            if ord(ch) not in codepoints:
                return False
    return True


def _pick_style_for_weight(
    available_styles: Sequence[str],
    target_weight: float,
    *,
    min_weight: int = 400,
    max_weight: int = 900,
) -> str:
    """从 Qt 暴露的可用样式列表中挑选最接近目标字重的正规（非斜体、非半圆变体）样式名。"""
    if not available_styles:
        return ""
    clamped = max(float(min_weight), min(float(max_weight), float(target_weight)))

    exact_matches: List[Tuple[str, int]] = []
    fuzzy_matches: List[Tuple[str, int]] = []
    for style in available_styles:
        low = style.strip().lower()
        if not low or "italic" in low or "oblique" in low:
            continue
        # 跳过如 Resource Han Rounded 的 SlightlyRounded / SemiRounded 子变体，保留纯正字重名
        if "slightlyrounded" in low or "semirounded" in low:
            continue
        exact_w: Optional[int] = None
        for token, weight_val in STYLE_WEIGHT_ORDER:
            if low == token.lower():
                exact_w = weight_val
                break
        if exact_w is not None and min_weight <= exact_w <= max_weight:
            exact_matches.append((style, exact_w))
            continue
        for token, weight_val in STYLE_WEIGHT_ORDER:
            if token.lower() in low and min_weight <= weight_val <= max_weight:
                fuzzy_matches.append((style, weight_val))
                break

    pool = exact_matches or fuzzy_matches
    if not pool:
        return ""
    best_style, _ = min(pool, key=lambda item: (abs(item[1] - clamped), abs(item[1] - 500)))
    return best_style


def _quantize_manga_weight(estimated_weight: float, *, is_sfx: bool, bucket: str) -> float:
    """将连续估计字重量化到漫画排版的清晰阶梯，避免相邻普通对白微弱抖动。"""
    if bucket == "handwriting":
        # LXGW WenKai Lite 提供 Regular (400) 与 Medium (500)
        return 400.0 if estimated_weight <= 430.0 else 500.0

    if bucket in ("serif", "rounded"):
        if estimated_weight >= 810.0:
            return 900.0
        if estimated_weight >= 695.0:
            return 700.0
        if estimated_weight >= 585.0:
            return 600.0
        if estimated_weight >= 460.0:
            return 500.0
        return 400.0

    # sans（内置 Noto Sans CJK SC 有 Regular 400 / Medium 500 / Bold 700 / Black 900）
    if is_sfx:
        if estimated_weight >= 740.0:
            return 900.0
        if estimated_weight >= 560.0:
            return 700.0
        return 500.0

    if estimated_weight >= 760.0:
        return 900.0
    if estimated_weight >= 615.0:
        return 700.0
    if estimated_weight <= 345.0:
        return 400.0
    return 500.0


def _split_font_family_style(font_value: str) -> Tuple[str, str]:
    family, sep, style = str(font_value or "").rpartition("::")
    if sep and family and style:
        return family.strip(), style.strip()
    return str(font_value or "").strip(), ""


def _resolve_sans_font(
    base_font_value: str,
    estimated_weight: float,
    weight_confidence: float,
    *,
    is_sfx: bool,
    sans_overrides: Sequence[_FontFaceEntry] = (),
    translation_text: str = "",
    target_lang: str = "CHS",
) -> str:
    """在 sans 基础桶中结合显式映射/用户自定义黑体、默认字体与字重估计决定最终字体值。"""
    from PyQt6.QtGui import QFontDatabase

    for entry in sans_overrides:
        if not _font_covers_text(entry.codepoints, translation_text):
            continue
        return _format_entry_font(entry, estimated_weight, weight_confidence, is_sfx=is_sfx, bucket="sans", target_lang=target_lang)

    base_family, base_style = _split_font_family_style(base_font_value or text_render.DEFAULT_FONT_FAMILY)
    if not base_family:
        base_family, base_style = _split_font_family_style(text_render.DEFAULT_FONT_FAMILY)

    if weight_confidence < 0.25:
        return f"{base_family}::{base_style}" if base_style else base_family

    styles = QFontDatabase.styles(base_family)
    if not styles or len(styles) <= 1:
        return f"{base_family}::{base_style}" if base_style else base_family

    quantized = _quantize_manga_weight(estimated_weight, is_sfx=is_sfx, bucket="sans")
    picked = _pick_style_for_weight(styles, quantized, min_weight=400, max_weight=900)
    if picked:
        return f"{base_family}::{picked}"
    return f"{base_family}::{base_style}" if base_style else base_family


def _format_entry_font(
    entry: _FontFaceEntry,
    estimated_weight: float,
    weight_confidence: float,
    *,
    is_sfx: bool,
    bucket: str,
    target_lang: str,
) -> str:
    if entry.explicit_style:
        return f"{entry.family}::{entry.explicit_style}"
    chosen_family, chosen_styles = _select_family_for_lang(entry, target_lang)
    if len(chosen_styles) > 1 and (bucket in _MULTI_WEIGHT_BUCKETS or entry.source in ("user", "override")):
        eff_weight = estimated_weight if weight_confidence >= 0.20 else 500.0
        quantized = _quantize_manga_weight(eff_weight, is_sfx=is_sfx, bucket=bucket)
        style = _pick_style_for_weight(chosen_styles, quantized, min_weight=400, max_weight=900)
        if style:
            return f"{chosen_family}::{style}"
    return chosen_family


def _region_visual_scale_px(region: Any) -> Tuple[float, float]:
    """返回区域的 ``(font_size_px, bbox_minor_side_px)``，用于按页面比例区分大小字。"""
    font_size = float(getattr(region, "font_size", 0) or 0)
    minor_side = 0.0
    xyxy = getattr(region, "xyxy", None)
    if xyxy is not None and len(xyxy) == 4:
        try:
            bw = abs(float(xyxy[2]) - float(xyxy[0]))
            bh = abs(float(xyxy[3]) - float(xyxy[1]))
            minor_side = min(bw, bh)
        except (TypeError, ValueError):
            minor_side = 0.0
    return font_size, minor_side


def select_font_for_prediction(
    prediction: FontPrediction,
    *,
    region: Any,
    base_font_value: str,
    catalog: Dict[str, List[_FontFaceEntry]],
    target_lang: str = "CHS",
    page_height: int = 0,
) -> Tuple[str, str]:
    """根据预测的风格核分布、字重、文本类型与字符覆盖返回 ``(font_value, chosen_bucket)``。"""
    det_label = str(getattr(region, "det_label", None) or "").strip().lower()
    is_sfx = det_label == "onomatopoeia"
    lang_upper = str(target_lang or getattr(region, "target_lang", None) or "CHS").strip().upper()
    is_cjk_target = lang_upper in _CJK_LANG_CODES
    region_font_size, bbox_minor_px = _region_visual_scale_px(region)

    # 按页面高度归一化字号阈值，兼容 1200px 普清页与 3500px+ 高清 DL 扫描页
    large_fs_threshold = max(48.0, 0.032 * float(page_height)) if page_height > 0 else 48.0
    tiny_fs_threshold = max(20.0, 0.011 * float(page_height)) if page_height > 0 else 22.0
    is_large_display = (region_font_size >= large_fs_threshold) or (
        bbox_minor_px >= large_fs_threshold * 1.8
    )
    is_tiny_text = (0.0 < region_font_size < tiny_fs_threshold) and (
        bbox_minor_px < tiny_fs_threshold * 2.2
    )

    kp = prediction.kernel_probs
    bp = prediction.bucket_probs
    sans_p = bp.get("sans", 0.0)
    serif_p = bp.get("serif", 0.0)
    fangsong_p = bp.get("fangsong", 0.0)
    rounded_p = bp.get("rounded", 0.0)
    pop_p = bp.get("pop", 0.0)
    design_p = bp.get("design", 0.0)
    hand_p = bp.get("handwriting", 0.0)
    cursive_p = 0.0
    brush_p = bp.get("brush", 0.0)
    antique_p = kp.get("antique", 0.0)

    # 行书/草书（gyosho/sosho）在小号手写假名拟声词上留在 handwriting（霞鹜文楷 Lite）；
    # 仅在大号标题/大字特效上升级为 cursive（志莽行书）以兼顾清晰度与表现力。
    if is_large_display:
        raw_cursive = sum(kp.get(k, 0.0) for k in _CURSIVE_KERNELS)
        if raw_cursive > 0.0:
            hand_p = max(0.0, hand_p - raw_cursive)
            cursive_p = raw_cursive

    # 日漫「アンチック体 (antique)」在汉字较多时易与 mincho 混出概率，防普通对白误切宋体
    allow_serif = not (antique_p >= 0.18 and serif_p < 0.78)

    chosen_bucket = "sans"
    candidates: List[Tuple[str, float, float]] = [
        ("serif", serif_p if allow_serif else 0.0, 0.55 if not is_sfx else 0.58),
        ("fangsong", fangsong_p if fangsong_p >= serif_p else 0.0, 0.50 if not is_sfx else 0.55),
        ("rounded", rounded_p, 0.42 if not is_sfx else 0.36),
        ("pop", pop_p, 0.45 if not is_sfx else 0.38),
        ("design", 0.0 if is_tiny_text else design_p, 0.55 if not is_sfx else 0.45),
        ("handwriting", hand_p, 0.42 if not is_sfx else 0.38),
        ("cursive", 0.0 if is_tiny_text else cursive_p, 0.50 if not is_sfx else 0.40),
        ("brush", 0.0 if is_tiny_text else brush_p, 0.50 if not is_sfx else 0.40),
    ]
    best_non_sans: Optional[Tuple[str, float]] = None
    for bucket_name, prob, threshold in candidates:
        if bucket_name in ("brush", "cursive", "fangsong") and not is_cjk_target:
            continue
        if prob >= threshold and prob >= sans_p:
            if best_non_sans is None or prob > best_non_sans[1]:
                best_non_sans = (bucket_name, prob)
    if best_non_sans is not None:
        chosen_bucket = best_non_sans[0]

    # 结合字符覆盖检查逐级回退（每个桶按 override -> user fonts/ -> OFL 顺序尝试）
    translation_text = plain_text_of(getattr(region, "translation", "") or "")
    for candidate_bucket in BUCKET_FALLBACK_ORDER.get(chosen_bucket, ("sans",)):
        if candidate_bucket == "sans":
            resolved = _resolve_sans_font(
                base_font_value,
                prediction.estimated_weight,
                prediction.weight_confidence,
                is_sfx=is_sfx,
                sans_overrides=catalog.get("sans", ()),
                translation_text=translation_text,
                target_lang=lang_upper,
            )
            return resolved, "sans"

        entries = catalog.get(candidate_bucket, ())
        for entry in entries:
            if not _font_covers_text(entry.codepoints, translation_text):
                logger.debug(
                    f"[Auto Font Matching] Candidate '{entry.family}' ({entry.source}) for '{candidate_bucket}' "
                    f"missing glyph(s) for '{translation_text[:16]}', trying fallback"
                )
                continue
            return (
                _format_entry_font(
                    entry,
                    prediction.estimated_weight,
                    prediction.weight_confidence,
                    is_sfx=is_sfx,
                    bucket=candidate_bucket,
                    target_lang=lang_upper,
                ),
                candidate_bucket,
            )

    return (
        _resolve_sans_font(
            base_font_value,
            prediction.estimated_weight,
            prediction.weight_confidence,
            is_sfx=is_sfx,
            sans_overrides=catalog.get("sans", ()),
            translation_text=translation_text,
            target_lang=lang_upper,
        ),
        "sans",
    )


# ---------------------------------------------------------------------------
# 区域裁剪与渲染管线入口
# ---------------------------------------------------------------------------

def _ensure_rgb_u8(img: np.ndarray) -> np.ndarray:
    arr = np.asarray(img)
    if arr.ndim == 2:
        arr = cv2.cvtColor(arr, cv2.COLOR_GRAY2RGB)
    elif arr.shape[-1] == 4:
        arr = arr[:, :, :3]
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    return arr


def _extract_region_crop(
    original_img: np.ndarray,
    region: Any,
    canvas_shape: Optional[Tuple[int, int]] = None,
) -> Optional[np.ndarray]:
    if original_img is None or not isinstance(original_img, np.ndarray) or original_img.ndim < 2:
        return None
    img_h, img_w = original_img.shape[:2]
    if img_h < 4 or img_w < 4:
        return None

    x1 = y1 = x2 = y2 = None
    xyxy = getattr(region, "xyxy", None)
    if xyxy is not None and len(xyxy) == 4:
        try:
            x1, y1, x2, y2 = (float(xyxy[0]), float(xyxy[1]), float(xyxy[2]), float(xyxy[3]))
        except (TypeError, ValueError):
            x1 = None
    if x1 is None:
        lines = getattr(region, "lines", None)
        if lines is not None:
            try:
                pts = np.asarray(lines, dtype=np.float32).reshape(-1, 2)
                if pts.shape[0] > 0:
                    x1 = float(pts[:, 0].min())
                    y1 = float(pts[:, 1].min())
                    x2 = float(pts[:, 0].max())
                    y2 = float(pts[:, 1].max())
            except (TypeError, ValueError):
                return None
    if x1 is None or x2 is None or y1 is None or y2 is None:
        return None

    if canvas_shape is not None and len(canvas_shape) >= 2:
        ch, cw = int(canvas_shape[0]), int(canvas_shape[1])
        if ch > 0 and cw > 0 and (ch != img_h or cw != img_w):
            sx = img_w / float(cw)
            sy = img_h / float(ch)
            x1 *= sx
            x2 *= sx
            y1 *= sy
            y2 *= sy

    bw = x2 - x1
    bh = y2 - y1
    if bw < 4.0 or bh < 4.0:
        return None

    pad = max(2.0, min(12.0, 0.06 * min(bw, bh)))
    ix1 = max(0, int(np.floor(x1 - pad)))
    iy1 = max(0, int(np.floor(y1 - pad)))
    ix2 = min(img_w, int(np.ceil(x2 + pad)))
    iy2 = min(img_h, int(np.ceil(y2 + pad)))
    if ix2 - ix1 < 4 or iy2 - iy1 < 4:
        return None
    return original_img[iy1:iy2, ix1:ix2]


def _should_match_region(region: Any, base_font_value: str) -> bool:
    """仅匹配未指定独立字体的区域，保留用户在编辑器中手动设置的局部字体。"""
    current = str(getattr(region, "font_family", "") or "").strip()
    if not current:
        return True
    base = str(base_font_value or text_render.DEFAULT_FONT_FAMILY).strip()
    if current.casefold() == base.casefold():
        return True
    if current.casefold() == text_render.DEFAULT_FONT_FAMILY.casefold():
        return True
    return False


def _log_enabled_notice_once() -> None:
    global _enabled_notice_logged
    if _enabled_notice_logged:
        return
    logger.info("[Auto Font Matching] Automatic font matching is enabled")
    _enabled_notice_logged = True


async def inspect_auto_font_predictions(
    original_img: Optional[np.ndarray],
    text_regions: Sequence[Any],
    config: Any,
    canvas_shape: Optional[Tuple[int, int]] = None,
) -> List[Tuple[int, FontPrediction, str, str]]:
    """对全部文本区域运行推理并返回 ``[(region_idx, prediction, chosen_font, bucket), ...]``。"""
    if original_img is None or not text_regions:
        return []
    if not await _ensure_auto_font_models_downloaded():
        return []

    device = _device_from_config(config)
    detector = await _get_loaded_detector(device)
    if detector is None:
        return []

    render_cfg = getattr(config, "render", None) if config is not None else None
    trans_cfg = getattr(config, "translator", None) if config is not None else None
    base_font = str(getattr(render_cfg, "font_family", None) or text_render.DEFAULT_FONT_FAMILY).strip()
    target_lang = str(getattr(trans_cfg, "target_lang", None) or "CHS").strip()
    allow_system_fonts = not bool(getattr(render_cfg, "disable_system_fonts", True))
    catalog = _load_font_pack_catalog(allow_system_fonts=allow_system_fonts)

    valid_indices: List[int] = []
    crops: List[np.ndarray] = []
    for idx, region in enumerate(text_regions):
        crop = _extract_region_crop(original_img, region, canvas_shape=canvas_shape)
        if crop is not None:
            valid_indices.append(idx)
            crops.append(crop)

    if not crops:
        return []

    page_h = int(canvas_shape[0]) if canvas_shape and len(canvas_shape) >= 2 else int(original_img.shape[0])
    predictions = await detector.infer(crops)
    output: List[Tuple[int, FontPrediction, str, str]] = []
    for idx, pred in zip(valid_indices, predictions):
        region = text_regions[idx]
        chosen_font, bucket = select_font_for_prediction(
            pred,
            region=region,
            base_font_value=base_font,
            catalog=catalog,
            target_lang=target_lang,
            page_height=page_h,
        )
        output.append((idx, pred, chosen_font, bucket))
    return output


async def apply_auto_font_matching_if_enabled(
    original_img: Optional[np.ndarray],
    text_regions: Sequence[Any],
    config: Any,
    *,
    canvas_shape: Optional[Tuple[int, int]] = None,
    skip_font_scaling: bool = False,
) -> bool:
    """若 ``config.render.auto_font_matching`` 开启，则为候选区域自动匹配风格字体与字重。"""
    render_cfg = getattr(config, "render", None) if config is not None else None
    if not bool(getattr(render_cfg, "auto_font_matching", False)):
        return False
    if skip_font_scaling:
        return False
    if original_img is None or not text_regions:
        return False

    _log_enabled_notice_once()

    base_font = str(getattr(render_cfg, "font_family", None) or text_render.DEFAULT_FONT_FAMILY).strip()
    trans_cfg = getattr(config, "translator", None) if config is not None else None
    target_lang = str(getattr(trans_cfg, "target_lang", None) or "CHS").strip()

    candidate_indices: List[int] = []
    crops: List[np.ndarray] = []
    for idx, region in enumerate(text_regions):
        if not _should_match_region(region, base_font):
            continue
        crop = _extract_region_crop(original_img, region, canvas_shape=canvas_shape)
        if crop is not None:
            candidate_indices.append(idx)
            crops.append(crop)

    if not crops:
        return False

    if not await _ensure_auto_font_models_downloaded():
        return False

    device = _device_from_config(config)
    detector = await _get_loaded_detector(device)
    if detector is None:
        return False

    try:
        allow_system_fonts = not bool(getattr(render_cfg, "disable_system_fonts", True))
        catalog = _load_font_pack_catalog(allow_system_fonts=allow_system_fonts)
        predictions = await detector.infer(crops)
    except Exception as exc:
        logger.warning(f"[Auto Font Matching] Inference failed; keeping default font: {exc}")
        return False

    page_h = int(canvas_shape[0]) if canvas_shape and len(canvas_shape) >= 2 else int(original_img.shape[0])
    bucket_counts: Dict[str, int] = {}
    for idx, pred in zip(candidate_indices, predictions):
        region = text_regions[idx]
        chosen_font, bucket = select_font_for_prediction(
            pred,
            region=region,
            base_font_value=base_font,
            catalog=catalog,
            target_lang=target_lang,
            page_height=page_h,
        )
        region.font_family = chosen_font
        bucket_counts[bucket] = bucket_counts.get(bucket, 0) + 1
        logger.debug(
            f"[Auto Font Matching] region#{idx} ({getattr(region, 'det_label', 'text')}) "
            f"top={pred.top_kernel}:{pred.top_kernel_prob:.2f} "
            f"w={pred.estimated_weight:.0f}({pred.weight_confidence:.2f}) "
            f"buckets={{{', '.join(f'{k}:{v:.2f}' for k, v in pred.bucket_probs.items() if v >= 0.05)}}} "
            f"-> {chosen_font} [{bucket}]"
        )

    summary = ", ".join(f"{k}={v}" for k, v in sorted(bucket_counts.items()))
    logger.info(f"[Auto Font Matching] Matched {len(predictions)} regions: {summary}")
    return True
