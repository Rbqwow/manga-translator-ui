"""Local model catalog, active-setting dependency analyzer, downloader, and cleaner."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from PyQt6.QtCore import QObject, pyqtSignal

logger = logging.getLogger(__name__)


MODEL_CATEGORIES: Tuple[str, ...] = (
    "detection",
    "ocr",
    "inpainting",
    "upscaling",
    "colorization",
    "rendering",
)

_SHARED_OCR_48PX: Tuple[str, ...] = (
    "ocr/ocr_ar_48px.ckpt",
    "ocr/alphabet-all-v7.txt",
)
_SHARED_OCR_V5_DICT: Tuple[str, ...] = ("ocr/alphabet-all-v5.txt",)

_HAYAI_FILES: Tuple[str, ...] = (
    "ocr/hayai-ocr-v2.7-supernova/README.md",
    "ocr/hayai-ocr-v2.7-supernova/config.json",
    "ocr/hayai-ocr-v2.7-supernova/configuration_hayai.py",
    "ocr/hayai-ocr-v2.7-supernova/model.safetensors",
    "ocr/hayai-ocr-v2.7-supernova/modeling_hayai.py",
    "ocr/hayai-ocr-v2.7-supernova/preprocessor_config.json",
    "ocr/hayai-ocr-v2.7-supernova/processing_hayai.py",
    "ocr/hayai-ocr-v2.7-supernova/processor_config.json",
    "ocr/hayai-ocr-v2.7-supernova/tokenizer.json",
    "ocr/hayai-ocr-v2.7-supernova/tokenizer_config.json",
)

_PADDLEOCR_VL_FILES: Tuple[str, ...] = (
    "ocr/PaddleOCR-VL-1.6/added_tokens.json",
    "ocr/PaddleOCR-VL-1.6/chat_template.jinja",
    "ocr/PaddleOCR-VL-1.6/config.json",
    "ocr/PaddleOCR-VL-1.6/configuration_paddleocr_vl.py",
    "ocr/PaddleOCR-VL-1.6/generation_config.json",
    "ocr/PaddleOCR-VL-1.6/image_processing_paddleocr_vl.py",
    "ocr/PaddleOCR-VL-1.6/inference.yml",
    "ocr/PaddleOCR-VL-1.6/model.safetensors",
    "ocr/PaddleOCR-VL-1.6/modeling_paddleocr_vl.py",
    "ocr/PaddleOCR-VL-1.6/preprocessor_config.json",
    "ocr/PaddleOCR-VL-1.6/processing_paddleocr_vl.py",
    "ocr/PaddleOCR-VL-1.6/processor_config.json",
    "ocr/PaddleOCR-VL-1.6/special_tokens_map.json",
    "ocr/PaddleOCR-VL-1.6/tokenizer.json",
    "ocr/PaddleOCR-VL-1.6/tokenizer.model",
    "ocr/PaddleOCR-VL-1.6/tokenizer_config.json",
)

_MOCR_FILES: Tuple[str, ...] = (
    "ocr/manga_ocr/config.json",
    "ocr/manga_ocr/preprocessor_config.json",
    "ocr/manga_ocr/pytorch_model.bin",
    "ocr/manga_ocr/special_tokens_map.json",
    "ocr/manga_ocr/tokenizer_config.json",
    "ocr/manga_ocr/vocab.txt",
)

_FLUX2_FILES: Tuple[str, ...] = (
    "inpainting/flux2-klein/model_index.json",
    "inpainting/flux2-klein/scheduler/scheduler_config.json",
    "inpainting/flux2-klein/transformer/config.json",
    "inpainting/flux2-klein/transformer/flux-2-klein-4b-Q4_K_M.gguf",
    "inpainting/flux2-klein/vae/config.json",
    "inpainting/flux2-klein/vae/diffusion_pytorch_model.safetensors",
    "inpainting/flux2-klein/flux2_inpaint_prompt.safetensors",
)

_MANGAJANAI_X2_FILES: Tuple[str, ...] = (
    "upscaling/mangajanai/2x_MangaJaNai_1200p_V1_ESRGAN_70k.pth",
    "upscaling/mangajanai/2x_MangaJaNai_1300p_V1_ESRGAN_75k.pth",
    "upscaling/mangajanai/2x_MangaJaNai_1400p_V1_ESRGAN_70k.pth",
    "upscaling/mangajanai/2x_MangaJaNai_1500p_V1_ESRGAN_90k.pth",
    "upscaling/mangajanai/2x_MangaJaNai_1600p_V1_ESRGAN_90k.pth",
    "upscaling/mangajanai/2x_MangaJaNai_1920p_V1_ESRGAN_70k.pth",
    "upscaling/mangajanai/2x_MangaJaNai_2048p_V1_ESRGAN_95k.pth",
)

_MANGAJANAI_X4_FILES: Tuple[str, ...] = (
    "upscaling/mangajanai/4x_MangaJaNai_1200p_V1_ESRGAN_70k.pth",
    "upscaling/mangajanai/4x_MangaJaNai_1300p_V1_ESRGAN_75k.pth",
    "upscaling/mangajanai/4x_MangaJaNai_1400p_V1_ESRGAN_105k.pth",
    "upscaling/mangajanai/4x_MangaJaNai_1500p_V1_ESRGAN_105k.pth",
    "upscaling/mangajanai/4x_MangaJaNai_1600p_V1_ESRGAN_70k.pth",
    "upscaling/mangajanai/4x_MangaJaNai_1920p_V1_ESRGAN_105k.pth",
    "upscaling/mangajanai/4x_MangaJaNai_2048p_V1_ESRGAN_70k.pth",
)

_MANGAJANAI_SHARED_ILLUST: Tuple[str, ...] = (
    "upscaling/mangajanai/2x_IllustrationJaNai_V1_ESRGAN_120k.pth",
    "upscaling/mangajanai/4x_IllustrationJaNai_V1_ESRGAN_135k.pth",
)

REALCUGAN_VARIANTS: Dict[str, str] = {
    "2x-conservative": "up2x-latest-conservative.pth",
    "2x-conservative-pro": "pro-conservative-up2x.pth",
    "2x-no-denoise": "up2x-latest-no-denoise.pth",
    "2x-no-denoise-pro": "pro-no-denoise-up2x.pth",
    "2x-denoise1x": "up2x-latest-denoise1x.pth",
    "2x-denoise2x": "up2x-latest-denoise2x.pth",
    "2x-denoise3x": "up2x-latest-denoise3x.pth",
    "2x-denoise3x-pro": "pro-denoise3x-up2x.pth",
    "3x-conservative": "up3x-latest-conservative.pth",
    "3x-conservative-pro": "pro-conservative-up3x.pth",
    "3x-no-denoise": "up3x-latest-no-denoise.pth",
    "3x-no-denoise-pro": "pro-no-denoise-up3x.pth",
    "3x-denoise3x": "up3x-latest-denoise3x.pth",
    "3x-denoise3x-pro": "pro-denoise3x-up3x.pth",
    "4x-conservative": "up4x-latest-conservative.pth",
    "4x-no-denoise": "up4x-latest-no-denoise.pth",
    "4x-denoise3x": "up4x-latest-denoise3x.pth",
}

_OCRS_REQUIRING_48PX_COLOR: Set[str] = {
    "hayai_ocr",
    "mocr",
    "paddleocr",
    "paddleocr_korean",
    "paddleocr_latin",
    "paddleocr_thai",
    "paddleocr_vl",
    "openai_ocr",
    "gemini_ocr",
}

_OCR_DISPLAY_NAMES: Dict[str, str] = {
    "hayai_ocr": "Hayai OCR",
    "48px": "48px OCR",
    "48px_ctc": "48px CTC OCR",
    "32px": "32px OCR",
    "mocr": "Manga OCR",
    "paddleocr": "PaddleOCR",
    "paddleocr_korean": "PaddleOCR (Korean)",
    "paddleocr_latin": "PaddleOCR (Latin)",
    "paddleocr_thai": "PaddleOCR (Thai)",
    "paddleocr_vl": "PaddleOCR-VL 1.6",
    "openai_ocr": "OpenAI OCR",
    "gemini_ocr": "Gemini OCR",
}


def _platform_ncnn_info(tool: str) -> Tuple[str, Tuple[str, ...]]:
    if sys.platform == "win32":
        folder = f"upscaling/{tool}-win"
        if tool == "esrgan":
            return folder, (f"{folder}/realesrgan-ncnn-vulkan.exe", f"{folder}/models")
        return folder, (f"{folder}/waifu2x-ncnn-vulkan.exe",)
    if sys.platform == "darwin":
        folder = f"upscaling/{tool}-macos"
        if tool == "esrgan":
            return folder, (f"{folder}/realesrgan-ncnn-vulkan", f"{folder}/models")
        return folder, (f"{folder}/waifu2x-ncnn-vulkan",)
    folder = f"upscaling/{tool}-linux"
    if tool == "esrgan":
        return folder, (f"{folder}/realesrgan-ncnn-vulkan", f"{folder}/models")
    return folder, (f"{folder}/waifu2x-ncnn-vulkan",)


def _norm_rel(path: str) -> str:
    return path.replace("\\", "/").strip("/")


def format_bytes(num_bytes: int) -> str:
    size = float(max(0, int(num_bytes or 0)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            if size >= 100:
                return f"{size:.0f} {unit}"
            if size >= 10:
                return f"{size:.1f} {unit}"
            return f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{int(num_bytes)} B"


def _dir_size(abs_dir: str) -> int:
    total = 0
    if not os.path.isdir(abs_dir):
        return 0
    for root, _dirs, files in os.walk(abs_dir):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _file_size(abs_path: str) -> int:
    try:
        return os.path.getsize(abs_path) if os.path.isfile(abs_path) else 0
    except OSError:
        return 0


def _config_get(obj: Any, attr: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(attr, default)
    return getattr(obj, attr, default)


def _normalize_ocr_key(raw: Any) -> str:
    value = str(raw.value if hasattr(raw, "value") else (raw or "")).strip()
    if value == "hayai_ocr_v2":
        return "hayai_ocr"
    return value


def _normalize_enum_str(raw: Any) -> str:
    return str(raw.value if hasattr(raw, "value") else (raw or "")).strip()


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    category: str
    config_key: str
    display_name: str
    description_key: str
    exclusive_files: Tuple[str, ...] = ()
    shared_files: Tuple[str, ...] = ()
    owned_dirs: Tuple[str, ...] = ()
    required_markers: Tuple[str, ...] = ()
    cleanup_dirs: Tuple[str, ...] = ()
    downloadable: bool = True
    only_if_present_or_active: bool = False
    path_summary: str = ""

    def all_required_files(self) -> Set[str]:
        return {_norm_rel(p) for p in (*self.exclusive_files, *self.shared_files)}

    def all_owned_dirs(self) -> Set[str]:
        return {_norm_rel(p) for p in self.owned_dirs}


@dataclass
class ModelStatus:
    spec: ModelSpec
    status: str  # "downloaded" | "partial" | "not_downloaded"
    present_required_count: int
    total_required_count: int
    has_part_files: bool
    exclusive_size_bytes: int
    shared_size_bytes: int
    in_use: bool
    usage_reasons: List[Tuple[str, Dict[str, str]]] = field(default_factory=list)
    is_downloading: bool = False
    is_queued: bool = False
    existing_paths: List[str] = field(default_factory=list)


@dataclass
class OrphanEntry:
    rel_path: str
    abs_path: str
    is_dir: bool
    size_bytes: int


@dataclass
class CleanupPlan:
    model_ids: List[str] = field(default_factory=list)
    model_names: List[str] = field(default_factory=list)
    model_reclaim_bytes: Dict[str, int] = field(default_factory=dict)
    files_to_delete: List[str] = field(default_factory=list)
    dirs_to_delete: List[str] = field(default_factory=list)
    protected_shared_files: List[str] = field(default_factory=list)
    reclaimable_bytes: int = 0


@dataclass
class ModelsSnapshot:
    models_root: str
    entries: List[ModelStatus]
    orphans: List[OrphanEntry]
    total_disk_bytes: int
    downloaded_count: int
    partial_count: int
    active_count: int
    active_ready_count: int
    missing_active_ids: List[str]
    unused_cleanup_plan: CleanupPlan


@dataclass
class DeleteResult:
    deleted_model_ids: List[str] = field(default_factory=list)
    deleted_files: List[str] = field(default_factory=list)
    deleted_dirs: List[str] = field(default_factory=list)
    skipped_shared_files: List[str] = field(default_factory=list)
    failed_paths: List[Tuple[str, str]] = field(default_factory=list)
    freed_bytes: int = 0


def build_realcugan_spec(variant: str) -> ModelSpec:
    filename = REALCUGAN_VARIANTS[variant]
    rel_file = f"upscaling/realcugan/{filename}"
    return ModelSpec(
        model_id=f"upscaler:realcugan:{variant}",
        category="upscaling",
        config_key=f"realcugan/{variant}",
        display_name=f"Real-CUGAN ({variant})",
        description_key="Model Desc RealCUGAN",
        exclusive_files=(rel_file,),
        cleanup_dirs=("upscaling/realcugan",),
        path_summary=f"models/{rel_file}",
    )


def build_base_model_specs() -> List[ModelSpec]:
    """Build deterministic catalog specs without importing torch/transformers."""
    esrgan_dir, esrgan_markers = _platform_ncnn_info("esrgan")
    waifu2x_dir, waifu2x_markers = _platform_ncnn_info("waifu2x")

    return [
        # --- Detection ---
        ModelSpec(
            model_id="detector:koharu_layout_highres",
            category="detection",
            config_key="koharu_layout_highres",
            display_name="Koharu Layout HighRes",
            description_key="Model Desc Koharu Layout HighRes",
            exclusive_files=(
                "detection/koharu_layout_highres/model.safetensors",
                "detection/koharu_layout_highres/config.json",
            ),
            cleanup_dirs=("detection/koharu_layout_highres",),
            path_summary="models/detection/koharu_layout_highres/",
        ),
        ModelSpec(
            model_id="detector:default",
            category="detection",
            config_key="default",
            display_name="Default (DBNet + ResNet34)",
            description_key="Model Desc Detector Default",
            exclusive_files=("detection/detect-20241225.ckpt",),
            path_summary="models/detection/detect-20241225.ckpt",
        ),
        ModelSpec(
            model_id="detector:ctd",
            category="detection",
            config_key="ctd",
            display_name="Comic Text Detector (CTD)",
            description_key="Model Desc Detector CTD",
            exclusive_files=(
                "detection/comictextdetector.pt",
                "detection/comictextdetector.pt.onnx",
            ),
            path_summary="models/detection/comictextdetector.pt (+ .onnx)",
        ),
        ModelSpec(
            model_id="detector:craft",
            category="detection",
            config_key="craft",
            display_name="CRAFT",
            description_key="Model Desc Detector CRAFT",
            exclusive_files=(
                "detection/craft_mlt_25k.pth",
                "detection/craft_refiner_CTW1500.pth",
            ),
            path_summary="models/detection/craft_mlt_25k.pth (+ refiner)",
        ),
        ModelSpec(
            model_id="detector:dbconvnext",
            category="detection",
            config_key="dbconvnext",
            display_name="DBNet ConvNeXt",
            description_key="Model Desc Detector DBConvNext",
            exclusive_files=("detection/dbnet_convnext.ckpt",),
            downloadable=False,
            only_if_present_or_active=True,
            path_summary="models/detection/dbnet_convnext.ckpt",
        ),
        ModelSpec(
            model_id="detector:yolo_obb",
            category="detection",
            config_key="yolo_obb",
            display_name="YOLO OBB Auxiliary",
            description_key="Model Desc Detector YOLO OBB",
            exclusive_files=("detection/ysgyolo_yolo26_2.0.pt",),
            path_summary="models/detection/ysgyolo_yolo26_2.0.pt",
        ),
        ModelSpec(
            model_id="detector:mangalens",
            category="detection",
            config_key="mangalens",
            display_name="MangaLens Bubble Detector",
            description_key="Model Desc Detector MangaLens",
            exclusive_files=("detection/mangalens.pt",),
            path_summary="models/detection/mangalens.pt",
        ),
        # --- OCR ---
        ModelSpec(
            model_id="ocr:hayai_ocr",
            category="ocr",
            config_key="hayai_ocr",
            display_name="Hayai OCR v2.7 Supernova",
            description_key="Model Desc OCR Hayai",
            exclusive_files=_HAYAI_FILES,
            shared_files=_SHARED_OCR_48PX,
            cleanup_dirs=("ocr/hayai-ocr-v2.7-supernova",),
            path_summary="models/ocr/hayai-ocr-v2.7-supernova/",
        ),
        ModelSpec(
            model_id="ocr:48px",
            category="ocr",
            config_key="48px",
            display_name="48px OCR (+ Color Estimator)",
            description_key="Model Desc OCR 48px",
            exclusive_files=_SHARED_OCR_48PX,
            path_summary="models/ocr/ocr_ar_48px.ckpt + alphabet-all-v7.txt",
        ),
        ModelSpec(
            model_id="ocr:48px_ctc",
            category="ocr",
            config_key="48px_ctc",
            display_name="48px CTC OCR",
            description_key="Model Desc OCR 48px CTC",
            exclusive_files=("ocr/ocr-ctc.ckpt",),
            shared_files=_SHARED_OCR_V5_DICT,
            path_summary="models/ocr/ocr-ctc.ckpt + alphabet-all-v5.txt",
        ),
        ModelSpec(
            model_id="ocr:32px",
            category="ocr",
            config_key="32px",
            display_name="32px OCR",
            description_key="Model Desc OCR 32px",
            exclusive_files=("ocr/ocr.ckpt",),
            shared_files=_SHARED_OCR_V5_DICT,
            path_summary="models/ocr/ocr.ckpt + alphabet-all-v5.txt",
        ),
        ModelSpec(
            model_id="ocr:mocr",
            category="ocr",
            config_key="mocr",
            display_name="Manga OCR (mocr)",
            description_key="Model Desc OCR MangaOCR",
            exclusive_files=_MOCR_FILES,
            shared_files=_SHARED_OCR_48PX,
            cleanup_dirs=("ocr/manga_ocr",),
            path_summary="models/ocr/manga_ocr/",
        ),
        ModelSpec(
            model_id="ocr:paddleocr",
            category="ocr",
            config_key="paddleocr",
            display_name="PaddleOCR (Multilingual)",
            description_key="Model Desc OCR PaddleOCR",
            exclusive_files=(
                "ocr/PP-OCRv6_medium_rec.onnx",
                "ocr/PP-OCRv6_medium_rec.yml",
            ),
            shared_files=_SHARED_OCR_48PX,
            path_summary="models/ocr/PP-OCRv6_medium_rec.onnx (+ .yml)",
        ),
        ModelSpec(
            model_id="ocr:paddleocr_korean",
            category="ocr",
            config_key="paddleocr_korean",
            display_name="PaddleOCR (Korean)",
            description_key="Model Desc OCR PaddleOCR Korean",
            exclusive_files=(
                "ocr/korean_PP-OCRv5_rec_mobile_infer.onnx",
                "ocr/ppocrv5_korean_dict.txt",
            ),
            shared_files=_SHARED_OCR_48PX,
            path_summary="models/ocr/korean_PP-OCRv5_rec_mobile_infer.onnx",
        ),
        ModelSpec(
            model_id="ocr:paddleocr_latin",
            category="ocr",
            config_key="paddleocr_latin",
            display_name="PaddleOCR (Latin / English)",
            description_key="Model Desc OCR PaddleOCR Latin",
            exclusive_files=(
                "ocr/latin_PP-OCRv5_rec_mobile_infer.onnx",
                "ocr/ppocrv5_latin_dict.txt",
            ),
            shared_files=_SHARED_OCR_48PX,
            path_summary="models/ocr/latin_PP-OCRv5_rec_mobile_infer.onnx",
        ),
        ModelSpec(
            model_id="ocr:paddleocr_thai",
            category="ocr",
            config_key="paddleocr_thai",
            display_name="PaddleOCR (Thai)",
            description_key="Model Desc OCR PaddleOCR Thai",
            exclusive_files=(
                "ocr/thai_PP-OCRv5_rec_mobile_infer.onnx",
                "ocr/ppocrv5_thai_dict.txt",
            ),
            shared_files=_SHARED_OCR_48PX,
            path_summary="models/ocr/thai_PP-OCRv5_rec_mobile_infer.onnx",
        ),
        ModelSpec(
            model_id="ocr:paddleocr_vl",
            category="ocr",
            config_key="paddleocr_vl",
            display_name="PaddleOCR-VL 1.6",
            description_key="Model Desc OCR PaddleOCR VL",
            exclusive_files=_PADDLEOCR_VL_FILES,
            shared_files=_SHARED_OCR_48PX,
            cleanup_dirs=("ocr/PaddleOCR-VL-1.6",),
            path_summary="models/ocr/PaddleOCR-VL-1.6/",
        ),
        # --- Inpainting ---
        ModelSpec(
            model_id="inpainter:lama_large",
            category="inpainting",
            config_key="lama_large",
            display_name="LaMa Large",
            description_key="Model Desc Inpainter LaMa Large",
            exclusive_files=(
                "inpainting/lama_large_512px.ckpt",
                "inpainting/lamalarge.onnx",
            ),
            path_summary="models/inpainting/lama_large_512px.ckpt + lamalarge.onnx",
        ),
        ModelSpec(
            model_id="inpainter:lama_mpe",
            category="inpainting",
            config_key="lama_mpe",
            display_name="LaMa MPE",
            description_key="Model Desc Inpainter LaMa MPE",
            exclusive_files=(
                "inpainting/inpainting_lama_mpe.ckpt",
                "inpainting/lamampe.onnx",
            ),
            path_summary="models/inpainting/inpainting_lama_mpe.ckpt + lamampe.onnx",
        ),
        ModelSpec(
            model_id="inpainter:default",
            category="inpainting",
            config_key="default",
            display_name="AOT (Default Inpainter)",
            description_key="Model Desc Inpainter AOT",
            exclusive_files=("inpainting/inpainting.ckpt",),
            path_summary="models/inpainting/inpainting.ckpt",
        ),
        ModelSpec(
            model_id="inpainter:flux2-klein",
            category="inpainting",
            config_key="flux2-klein",
            display_name="FLUX.2 Klein 4B",
            description_key="Model Desc Inpainter FLUX2",
            exclusive_files=_FLUX2_FILES,
            cleanup_dirs=(
                "inpainting/flux2-klein/scheduler",
                "inpainting/flux2-klein/transformer",
                "inpainting/flux2-klein/vae",
                "inpainting/flux2-klein",
            ),
            path_summary="models/inpainting/flux2-klein/",
        ),
        ModelSpec(
            model_id="inpainter:sd",
            category="inpainting",
            config_key="sd",
            display_name="Stable Diffusion Inpainting",
            description_key="Model Desc Inpainter SD",
            exclusive_files=(
                "inpainting/abyssorangemix2_Hard-inpainting.safetensors",
                "inpainting/wd_swinv2.onnx",
                "inpainting/selected_tags.csv",
            ),
            path_summary="models/inpainting/abyssorangemix2_Hard-inpainting.safetensors",
        ),
        # --- Upscaling ---
        ModelSpec(
            model_id="upscaler:mangajanai:x2",
            category="upscaling",
            config_key="mangajanai / x2",
            display_name="MangaJaNai x2 Pack",
            description_key="Model Desc Upscaler MangaJaNai x2",
            exclusive_files=_MANGAJANAI_X2_FILES,
            shared_files=_MANGAJANAI_SHARED_ILLUST,
            cleanup_dirs=("upscaling/mangajanai",),
            path_summary="models/upscaling/mangajanai/ (2x + IllustrationJaNai)",
        ),
        ModelSpec(
            model_id="upscaler:mangajanai:x4",
            category="upscaling",
            config_key="mangajanai / x4",
            display_name="MangaJaNai x4 Pack",
            description_key="Model Desc Upscaler MangaJaNai x4",
            exclusive_files=_MANGAJANAI_X4_FILES,
            shared_files=_MANGAJANAI_SHARED_ILLUST,
            cleanup_dirs=("upscaling/mangajanai",),
            path_summary="models/upscaling/mangajanai/ (4x + IllustrationJaNai)",
        ),
        ModelSpec(
            model_id="upscaler:mangajanai:DAT2 x4",
            category="upscaling",
            config_key="mangajanai / DAT2 x4",
            display_name="IllustrationJaNai DAT2 x4",
            description_key="Model Desc Upscaler MangaJaNai DAT2",
            exclusive_files=("upscaling/mangajanai/4x_IllustrationJaNai_V1_DAT2_190k.pth",),
            cleanup_dirs=("upscaling/mangajanai",),
            path_summary="models/upscaling/mangajanai/4x_IllustrationJaNai_V1_DAT2_190k.pth",
        ),
        ModelSpec(
            model_id="upscaler:esrgan",
            category="upscaling",
            config_key="esrgan",
            display_name="Real-ESRGAN (NCNN)",
            description_key="Model Desc Upscaler ESRGAN",
            owned_dirs=(esrgan_dir,),
            required_markers=esrgan_markers,
            path_summary=f"models/{esrgan_dir}/",
        ),
        ModelSpec(
            model_id="upscaler:4xultrasharp",
            category="upscaling",
            config_key="4xultrasharp",
            display_name="4x-UltraSharp (PyTorch)",
            description_key="Model Desc Upscaler 4xUltraSharp",
            exclusive_files=("upscaling/4xESRGAN.pth",),
            path_summary="models/upscaling/4xESRGAN.pth",
        ),
        ModelSpec(
            model_id="upscaler:waifu2x",
            category="upscaling",
            config_key="waifu2x",
            display_name="Waifu2x (NCNN)",
            description_key="Model Desc Upscaler Waifu2x",
            owned_dirs=(waifu2x_dir,),
            required_markers=waifu2x_markers,
            path_summary=f"models/{waifu2x_dir}/",
        ),
        # --- Colorization ---
        ModelSpec(
            model_id="colorizer:mc2",
            category="colorization",
            config_key="mc2",
            display_name="Manga Colorization v2",
            description_key="Model Desc Colorizer MC2",
            exclusive_files=(
                "colorization/manga-colorization-v2/generator.zip",
                "colorization/manga-colorization-v2/net_rgb.pth",
            ),
            cleanup_dirs=("colorization/manga-colorization-v2",),
            path_summary="models/colorization/manga-colorization-v2/",
        ),
        # --- Rendering ---
        ModelSpec(
            model_id="render:hanlp",
            category="rendering",
            config_key="semantic_linebreak",
            display_name="HanLP Chinese Semantic Line Break",
            description_key="Model Desc Render HanLP",
            owned_dirs=(
                "rendering/hanlp/coarse_electra_small_20220616_012050",
                "rendering/hanlp/ctb9_con_electra_small_20220215_230116",
            ),
            required_markers=(
                "rendering/hanlp/coarse_electra_small_20220616_012050/config.json",
                "rendering/hanlp/coarse_electra_small_20220616_012050/model.pt",
                "rendering/hanlp/coarse_electra_small_20220616_012050/vocabs.json",
                "rendering/hanlp/ctb9_con_electra_small_20220215_230116/config.json",
                "rendering/hanlp/ctb9_con_electra_small_20220215_230116/model.pt",
                "rendering/hanlp/ctb9_con_electra_small_20220215_230116/vocabs.json",
            ),
            cleanup_dirs=("rendering/hanlp",),
            path_summary="models/rendering/hanlp/",
        ),
        ModelSpec(
            model_id="render:auto_font",
            category="rendering",
            config_key="auto_font_matching",
            display_name="YuzuMarker Auto Font Matching (+ OFL Fonts)",
            description_key="Model Desc Render AutoFont",
            exclusive_files=(
                "rendering/auto_font/model.safetensors",
                "rendering/auto_font/kernels.json",
                "rendering/auto_font/fonts.json",
                "rendering/auto_font/NotoSerifCJK-VF.otf.ttc",
                "rendering/auto_font/ZhuqueFangsong-Regular.ttf",
                "rendering/auto_font/ResourceHanRoundedCN-Regular.ttf",
                "rendering/auto_font/ResourceHanRoundedCN-Medium.ttf",
                "rendering/auto_font/ResourceHanRoundedCN-Bold.ttf",
                "rendering/auto_font/ZCOOLKuaiLe-Regular.ttf",
                "rendering/auto_font/LXGWMarkerGothic-Regular.ttf",
                "rendering/auto_font/ZCOOLQingKeHuangYou-Regular.ttf",
                "rendering/auto_font/LXGWWenKaiLite-Regular.ttf",
                "rendering/auto_font/LXGWWenKaiLite-Medium.ttf",
                "rendering/auto_font/ZhiMangXing-Regular.ttf",
                "rendering/auto_font/MaShanZheng-Regular.ttf",
            ),
            cleanup_dirs=("rendering/auto_font",),
            path_summary="models/rendering/auto_font/",
        ),
    ]


def _is_upscale_enabled(upscale_ratio: Any) -> bool:
    if upscale_ratio is None:
        return False
    if isinstance(upscale_ratio, bool):
        return False
    if isinstance(upscale_ratio, (int, float)):
        return upscale_ratio > 1
    text = str(upscale_ratio).strip()
    if not text or text in ("1", "none", "None", "不使用"):
        return False
    return True


def resolve_active_model_usage(config: Any) -> Dict[str, List[Tuple[str, Dict[str, str]]]]:
    """Determine every local model required by ``config`` with localized reason tuples."""
    reasons: Dict[str, List[Tuple[str, Dict[str, str]]]] = {}

    def _add(model_id: str, key: str, **kwargs: str) -> None:
        lst = reasons.setdefault(model_id, [])
        entry = (key, kwargs)
        if entry not in lst:
            lst.append(entry)

    detector_cfg = _config_get(config, "detector")
    ocr_cfg = _config_get(config, "ocr")
    inpainter_cfg = _config_get(config, "inpainter")
    render_cfg = _config_get(config, "render")
    upscale_cfg = _config_get(config, "upscale")
    colorizer_cfg = _config_get(config, "colorizer")
    app_cfg = _config_get(config, "app")
    cli_cfg = _config_get(config, "cli")

    # 1. Detector + YOLO OBB + MangaLens
    det_key = _normalize_enum_str(_config_get(detector_cfg, "detector", "koharu_layout_highres"))
    if det_key in {"koharu_layout_highres", "default", "ctd", "craft", "dbconvnext"}:
        _add(f"detector:{det_key}", "Model Reason Primary Detector")

    # Koharu Layout HighRes natively provides SFX/panel/bubble segmentation and skips YOLO OBB & MangaLens.
    skips_yolo_obb = det_key == "koharu_layout_highres"
    native_bubble_mask = det_key == "koharu_layout_highres"
    use_yolo_obb = bool(_config_get(detector_cfg, "use_yolo_obb", False))
    load_text = bool(_config_get(cli_cfg, "load_text", False))
    if use_yolo_obb and not skips_yolo_obb and det_key != "none" and not load_text:
        _add("detector:yolo_obb", "Model Reason Auxiliary YOLO OBB")

    needs_bubble_mask = any(
        (
            _normalize_enum_str(_config_get(render_cfg, "layout_mode", "")) == "balloon_fill",
            bool(_config_get(render_cfg, "center_text_in_bubble", False)),
            bool(_config_get(ocr_cfg, "use_model_bubble_filter", False)),
            bool(_config_get(ocr_cfg, "use_model_bubble_repair_intersection", False)),
            bool(_config_get(ocr_cfg, "limit_mask_dilation_to_bubble_mask", False)),
            bool(_config_get(inpainter_cfg, "solid_fill_pure_bubbles", False)),
            (
                use_yolo_obb
                and not skips_yolo_obb
                and bool(_config_get(detector_cfg, "use_sfx_filter", False))
                and not bool(_config_get(detector_cfg, "sfx_filter_include_bubble_text", False))
                and not load_text
            ),
        )
    )
    if needs_bubble_mask and not native_bubble_mask:
        _add("detector:mangalens", "Model Reason Bubble Mask MangaLens")

    # 2. OCR (primary + optional hybrid secondary + editor OCR) + shared 48px color estimator
    local_ocr_keys = {
        "hayai_ocr",
        "48px",
        "48px_ctc",
        "32px",
        "mocr",
        "paddleocr",
        "paddleocr_korean",
        "paddleocr_latin",
        "paddleocr_thai",
        "paddleocr_vl",
    }
    active_ocr_entries: List[Tuple[str, str]] = []
    primary_ocr = _normalize_ocr_key(_config_get(ocr_cfg, "ocr", "hayai_ocr"))
    if primary_ocr:
        active_ocr_entries.append((primary_ocr, "Model Reason Primary OCR"))
    if bool(_config_get(ocr_cfg, "use_hybrid_ocr", False)):
        secondary_ocr = _normalize_ocr_key(_config_get(ocr_cfg, "secondary_ocr", "mocr"))
        if secondary_ocr:
            active_ocr_entries.append((secondary_ocr, "Model Reason Hybrid OCR"))
    editor_ocr = _normalize_ocr_key(_config_get(app_cfg, "editor_ocr", ""))
    if editor_ocr and editor_ocr != primary_ocr:
        active_ocr_entries.append((editor_ocr, "Model Reason Editor OCR"))

    color_dependents: List[str] = []
    for ocr_key, reason_key in active_ocr_entries:
        if ocr_key in local_ocr_keys:
            _add(f"ocr:{ocr_key}", reason_key)
        if ocr_key in _OCRS_REQUIRING_48PX_COLOR:
            dep_name = _OCR_DISPLAY_NAMES.get(ocr_key, ocr_key)
            if dep_name not in color_dependents:
                color_dependents.append(dep_name)

    if color_dependents:
        _add(
            "ocr:48px",
            "Model Reason Shared Color Estimator",
            dependents=", ".join(color_dependents),
        )

    # 3. Inpainter
    inpainter_key = _normalize_enum_str(_config_get(inpainter_cfg, "inpainter", "lama_large"))
    if inpainter_key in {"lama_large", "lama_mpe", "default", "flux2-klein", "sd"}:
        _add(f"inpainter:{inpainter_key}", "Model Reason Inpainter")

    # 4. Upscaler (only when upscale_ratio is active)
    upscale_ratio = _config_get(upscale_cfg, "upscale_ratio", None)
    if _is_upscale_enabled(upscale_ratio):
        upscaler_key = _normalize_enum_str(_config_get(upscale_cfg, "upscaler", "mangajanai"))
        if upscaler_key == "mangajanai":
            ratio_str = str(upscale_ratio).strip()
            if ratio_str.lower() == "dat2 x4":
                _add("upscaler:mangajanai:DAT2 x4", "Model Reason Upscaler")
            elif upscale_ratio == 2 or "x2" in ratio_str.lower():
                _add("upscaler:mangajanai:x2", "Model Reason Upscaler")
            else:
                _add("upscaler:mangajanai:x4", "Model Reason Upscaler")
        elif upscaler_key == "realcugan":
            variant = str(_config_get(upscale_cfg, "realcugan_model", None) or "4x-denoise3x").strip()
            if variant not in REALCUGAN_VARIANTS:
                variant = "4x-denoise3x"
            _add(f"upscaler:realcugan:{variant}", "Model Reason Upscaler")
        elif upscaler_key in {"esrgan", "4xultrasharp", "waifu2x"}:
            _add(f"upscaler:{upscaler_key}", "Model Reason Upscaler")

    # 5. Colorizer
    colorizer_key = _normalize_enum_str(_config_get(colorizer_cfg, "colorizer", "none"))
    if colorizer_key == "mc2":
        _add("colorizer:mc2", "Model Reason Colorizer")

    # 6. Rendering (HanLP Chinese semantic line breaking & auto font matching)
    if bool(_config_get(render_cfg, "semantic_linebreak", False)):
        _add("render:hanlp", "Model Reason Semantic Line Break")
    if bool(_config_get(render_cfg, "auto_font_matching", True)):
        _add("render:auto_font", "Model Reason Auto Font Matching")

    return reasons


class ModelManagerService(QObject):
    """Scans, downloads, and safely cleans local models under ``models/``."""

    models_changed = pyqtSignal()
    download_started = pyqtSignal(str, str, int, int)  # model_id, display_name, queue_pos, queue_total
    download_progress = pyqtSignal(str, str, str, int, int, float)  # model_id, stage, filename, downloaded, total, speed_bps
    download_finished = pyqtSignal(str, bool, str)  # model_id, success, message
    download_queue_finished = pyqtSignal(int, int, bool)  # succeeded, failed, cancelled

    def __init__(
        self,
        root_dir: str,
        config_service: Any = None,
        state_manager: Any = None,
        mcp_service: Any = None,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.root_dir = os.path.normpath(os.path.abspath(root_dir))
        self.models_root = os.path.join(self.root_dir, "models")
        self.config_service = config_service
        self.state_manager = state_manager
        self.mcp_service = mcp_service

        self._lock = threading.Lock()
        self._download_queue: deque[str] = deque()
        self._active_download_id: Optional[str] = None
        self._download_thread: Optional[threading.Thread] = None
        self._cancel_event = threading.Event()
        self._batch_total = 0
        self._batch_done = 0
        self._batch_succeeded = 0
        self._batch_failed = 0

    def get_models_root(self) -> str:
        return self.models_root

    def _abs_path(self, rel_path: str) -> str:
        rel = _norm_rel(rel_path)
        full = os.path.normpath(os.path.join(self.models_root, *rel.split("/")))
        root_norm = os.path.normcase(os.path.abspath(self.models_root))
        full_norm = os.path.normcase(os.path.abspath(full))
        if full_norm != root_norm and not full_norm.startswith(root_norm + os.sep):
            raise ValueError(f"Path escapes models root: {rel_path!r}")
        return full

    def is_translation_busy(self) -> bool:
        try:
            if self.state_manager is not None and self.state_manager.is_translating():
                return True
        except Exception:
            pass
        try:
            if self.mcp_service is not None and self.mcp_service.has_active_job():
                return True
        except Exception:
            pass
        return False

    def is_downloading(self) -> bool:
        with self._lock:
            return self._active_download_id is not None or bool(self._download_queue)

    def _collect_specs(self, config: Any, active_usage: Dict[str, List[Tuple[str, Dict[str, str]]]]) -> List[ModelSpec]:
        specs: List[ModelSpec] = []
        base_specs = build_base_model_specs()

        # Insert Real-CUGAN variants right after MangaJaNai entries so upscaling stays grouped.
        rc_variants_to_include: List[str] = []
        upscale_cfg = _config_get(config, "upscale")
        configured_rc = str(_config_get(upscale_cfg, "realcugan_model", None) or "").strip()
        if configured_rc in REALCUGAN_VARIANTS:
            rc_variants_to_include.append(configured_rc)

        # Include any Real-CUGAN variant already present on disk (or with .part file).
        rc_dir = os.path.join(self.models_root, "upscaling", "realcugan")
        if os.path.isdir(rc_dir):
            for variant, filename in REALCUGAN_VARIANTS.items():
                fp = os.path.join(rc_dir, filename)
                if (os.path.isfile(fp) or os.path.isfile(fp + ".part")) and variant not in rc_variants_to_include:
                    rc_variants_to_include.append(variant)

        # Include any variant currently active or queued for download.
        with self._lock:
            inflight_ids = list(self._download_queue)
            if self._active_download_id:
                inflight_ids.append(self._active_download_id)
        for mid in list(active_usage.keys()) + inflight_ids:
            if mid.startswith("upscaler:realcugan:"):
                variant = mid.split(":", 2)[2]
                if variant in REALCUGAN_VARIANTS and variant not in rc_variants_to_include:
                    rc_variants_to_include.append(variant)

        if not rc_variants_to_include:
            rc_variants_to_include.append("4x-denoise3x")

        inserted_rc = False
        for spec in base_specs:
            if spec.only_if_present_or_active:
                is_active = spec.model_id in active_usage
                any_exists = any(
                    os.path.exists(self._abs_path(f)) or os.path.exists(self._abs_path(f) + ".part")
                    for f in spec.exclusive_files
                )
                if not is_active and not any_exists:
                    continue
            specs.append(spec)
            if spec.model_id == "upscaler:mangajanai:DAT2 x4":
                for variant in rc_variants_to_include:
                    specs.append(build_realcugan_spec(variant))
                inserted_rc = True

        if not inserted_rc:
            for variant in rc_variants_to_include:
                specs.append(build_realcugan_spec(variant))

        return specs

    def _evaluate_spec(
        self,
        spec: ModelSpec,
        active_reasons: List[Tuple[str, Dict[str, str]]],
        active_download_id: Optional[str],
        queued_ids: Set[str],
    ) -> ModelStatus:
        existing_paths: List[str] = []
        exclusive_size = 0
        shared_size = 0
        has_part = False

        if spec.owned_dirs:
            total_own = len(spec.required_markers) if spec.required_markers else len(spec.owned_dirs)
            present_own = 0
            any_dir_exists = False
            for d in spec.owned_dirs:
                abs_d = self._abs_path(d)
                if os.path.isdir(abs_d):
                    any_dir_exists = True
                    existing_paths.append(_norm_rel(d))
                    exclusive_size += _dir_size(abs_d)
            if spec.required_markers:
                for marker in spec.required_markers:
                    if os.path.exists(self._abs_path(marker)):
                        present_own += 1
            else:
                present_own = len(existing_paths)

            total_req = total_own
            present_req = present_own
            if not any_dir_exists and present_own == 0:
                status = "not_downloaded"
            elif present_own >= total_own:
                status = "downloaded"
            else:
                status = "partial"
        else:
            own_total = len(spec.exclusive_files)
            own_present = 0
            for rel in spec.exclusive_files:
                abs_f = self._abs_path(rel)
                if os.path.isfile(abs_f):
                    own_present += 1
                    exclusive_size += _file_size(abs_f)
                    existing_paths.append(_norm_rel(rel))
                if os.path.isfile(abs_f + ".part"):
                    has_part = True
                    exclusive_size += _file_size(abs_f + ".part")
                    existing_paths.append(_norm_rel(rel) + ".part")

            shared_total = len(spec.shared_files)
            shared_present = 0
            for rel in spec.shared_files:
                abs_f = self._abs_path(rel)
                if os.path.isfile(abs_f):
                    shared_present += 1
                    shared_size += _file_size(abs_f)

            total_req = own_total + shared_total
            present_req = own_present + shared_present

            if own_present == 0 and not has_part:
                status = "not_downloaded"
                # Do not count unrelated shared files toward an uninstalled model's progress.
                present_req = 0
            elif own_present == own_total and shared_present == shared_total:
                status = "downloaded"
            else:
                status = "partial"

        return ModelStatus(
            spec=spec,
            status=status,
            present_required_count=present_req,
            total_required_count=total_req,
            has_part_files=has_part,
            exclusive_size_bytes=exclusive_size,
            shared_size_bytes=shared_size,
            in_use=bool(active_reasons),
            usage_reasons=list(active_reasons),
            is_downloading=(spec.model_id == active_download_id),
            is_queued=(spec.model_id in queued_ids),
            existing_paths=existing_paths,
        )

    def _scan_orphans_and_total_bytes(self, specs: Sequence[ModelSpec]) -> Tuple[List[OrphanEntry], int]:
        if not os.path.isdir(self.models_root):
            return [], 0

        known_files: Set[str] = set()
        known_dirs: Set[str] = set()
        for spec in specs:
            for f in spec.all_required_files():
                known_files.add(f)
                known_files.add(f + ".part")
            for d in spec.all_owned_dirs():
                known_dirs.add(d)

        # Also recognize all Real-CUGAN filenames even if not yet listed.
        for filename in REALCUGAN_VARIANTS.values():
            rel = f"upscaling/realcugan/{filename}"
            known_files.add(rel)
            known_files.add(rel + ".part")

        total_bytes = 0
        orphans: List[OrphanEntry] = []

        def _is_under_known_dir(rel_path: str) -> bool:
            for kd in known_dirs:
                if rel_path == kd or rel_path.startswith(kd + "/"):
                    return True
            return False

        for root, dirs, files in os.walk(self.models_root):
            rel_root = os.path.relpath(root, self.models_root)
            rel_root_norm = "" if rel_root == "." else _norm_rel(rel_root)
            for name in files:
                abs_f = os.path.join(root, name)
                fsize = _file_size(abs_f)
                total_bytes += fsize
                rel_f = f"{rel_root_norm}/{name}" if rel_root_norm else name
                if rel_f in known_files or _is_under_known_dir(rel_f):
                    continue
                orphans.append(
                    OrphanEntry(
                        rel_path=rel_f,
                        abs_path=abs_f,
                        is_dir=False,
                        size_bytes=fsize,
                    )
                )

        orphans.sort(key=lambda o: (-o.size_bytes, o.rel_path))
        return orphans, total_bytes

    def _plan_deletion(
        self,
        entries: Sequence[ModelStatus],
        target_ids: Set[str],
    ) -> CleanupPlan:
        """Compute exact file/dir deletion plan using file-level reference counting."""
        by_id = {e.spec.model_id: e for e in entries}
        targets = [
            by_id[mid]
            for mid in target_ids
            if mid in by_id and by_id[mid].status in ("downloaded", "partial")
        ]
        if not targets:
            return CleanupPlan()

        target_id_set = {e.spec.model_id for e in targets}

        # Every surviving model (active OR still downloaded and not being deleted) protects its required files.
        protected_files: Set[str] = set()
        protected_dirs: Set[str] = set()
        for entry in entries:
            if entry.spec.model_id in target_id_set:
                continue
            if entry.in_use or entry.status in ("downloaded", "partial"):
                protected_files.update(entry.spec.all_required_files())
                protected_dirs.update(entry.spec.all_owned_dirs())

        files_to_delete_set: Set[str] = set()
        dirs_to_delete_set: Set[str] = set()
        skipped_shared_set: Set[str] = set()
        model_reclaim: Dict[str, int] = {}

        for entry in targets:
            reclaim = 0
            for d in entry.spec.all_owned_dirs():
                if d in protected_dirs:
                    continue
                abs_d = self._abs_path(d)
                if os.path.isdir(abs_d):
                    dirs_to_delete_set.add(d)
                    reclaim += _dir_size(abs_d)
            for f in entry.spec.all_required_files():
                if f in protected_files:
                    if os.path.isfile(self._abs_path(f)):
                        skipped_shared_set.add(f)
                    continue
                abs_f = self._abs_path(f)
                if os.path.isfile(abs_f):
                    files_to_delete_set.add(f)
                    reclaim += _file_size(abs_f)
                if os.path.isfile(abs_f + ".part"):
                    files_to_delete_set.add(f + ".part")
                    reclaim += _file_size(abs_f + ".part")
            model_reclaim[entry.spec.model_id] = reclaim

        total_reclaim = 0
        for d in dirs_to_delete_set:
            total_reclaim += _dir_size(self._abs_path(d))
        for f in files_to_delete_set:
            total_reclaim += _file_size(self._abs_path(f))

        return CleanupPlan(
            model_ids=[e.spec.model_id for e in targets],
            model_names=[e.spec.display_name for e in targets],
            model_reclaim_bytes=model_reclaim,
            files_to_delete=sorted(files_to_delete_set),
            dirs_to_delete=sorted(dirs_to_delete_set),
            protected_shared_files=sorted(skipped_shared_set),
            reclaimable_bytes=total_reclaim,
        )

    def scan(self, config: Any = None) -> ModelsSnapshot:
        """Scan ``models/`` on disk and reconcile with current settings."""
        if config is None and self.config_service is not None:
            config = self.config_service.get_config()

        active_usage = resolve_active_model_usage(config)
        specs = self._collect_specs(config, active_usage)

        with self._lock:
            active_dl = self._active_download_id
            queued_ids = set(self._download_queue)

        entries = [
            self._evaluate_spec(
                spec,
                active_usage.get(spec.model_id, []),
                active_dl,
                queued_ids,
            )
            for spec in specs
        ]

        orphans, total_disk_bytes = self._scan_orphans_and_total_bytes(specs)

        downloaded_count = sum(1 for e in entries if e.status == "downloaded")
        partial_count = sum(1 for e in entries if e.status == "partial")
        active_entries = [e for e in entries if e.in_use]
        active_ready_count = sum(1 for e in active_entries if e.status == "downloaded")
        missing_active_ids = [
            e.spec.model_id
            for e in active_entries
            if e.status != "downloaded" and e.spec.downloadable
        ]

        unused_ids = {
            e.spec.model_id
            for e in entries
            if not e.in_use and e.status in ("downloaded", "partial")
        }
        unused_plan = self._plan_deletion(entries, unused_ids)

        return ModelsSnapshot(
            models_root=self.models_root,
            entries=entries,
            orphans=orphans,
            total_disk_bytes=total_disk_bytes,
            downloaded_count=downloaded_count,
            partial_count=partial_count,
            active_count=len(active_entries),
            active_ready_count=active_ready_count,
            missing_active_ids=missing_active_ids,
            unused_cleanup_plan=unused_plan,
        )

    def plan_single_delete(self, model_id: str, config: Any = None) -> CleanupPlan:
        snapshot = self.scan(config)
        return self._plan_deletion(snapshot.entries, {model_id})

    def plan_unused_cleanup(self, config: Any = None) -> CleanupPlan:
        return self.scan(config).unused_cleanup_plan

    def _unload_loaded_models_safely(self) -> None:
        try:
            from manga_translator.utils.model_cleanup import cleanup_model_caches_sync

            cleanup_model_caches_sync(unload_models=True)
        except Exception as exc:
            logger.warning("Failed to unload cached models before deletion: %s", exc)

    def _cleanup_empty_dirs(self, rel_dirs: Iterable[str]) -> None:
        for rel in sorted({_norm_rel(d) for d in rel_dirs}, key=lambda p: -p.count("/")):
            if not rel:
                continue
            try:
                abs_d = self._abs_path(rel)
                if os.path.isdir(abs_d) and not os.listdir(abs_d):
                    os.rmdir(abs_d)
            except OSError:
                pass

    def _execute_plan(self, plan: CleanupPlan, specs_by_id: Dict[str, ModelSpec]) -> DeleteResult:
        result = DeleteResult(
            skipped_shared_files=list(plan.protected_shared_files),
        )
        if not plan.files_to_delete and not plan.dirs_to_delete:
            return result

        self._unload_loaded_models_safely()

        # Windows 上已注册进 Qt 的字体文件可能被系统句柄占用；删除前先注销。
        if "render:auto_font" in plan.model_ids or any(
            rel.lower().endswith((".ttf", ".otf", ".ttc", ".otc", ".pfb"))
            for rel in plan.files_to_delete
        ):
            try:
                from manga_translator.rendering.auto_font import unregister_auto_font_pack_fonts

                unregister_auto_font_pack_fonts(os.path.join(self.models_root, "rendering", "auto_font"))
            except Exception as exc:
                logger.warning("Failed to unregister auto-font pack fonts before deletion: %s", exc)
            try:
                from manga_translator.rendering.text_render._fonts import unregister_font_file

                for rel_f in plan.files_to_delete:
                    if rel_f.lower().endswith((".ttf", ".otf", ".ttc", ".otc", ".pfb")):
                        unregister_font_file(self._abs_path(rel_f))
            except Exception:
                pass

        for rel_d in plan.dirs_to_delete:
            try:
                abs_d = self._abs_path(rel_d)
                if os.path.isdir(abs_d):
                    size = _dir_size(abs_d)
                    shutil.rmtree(abs_d)
                    result.deleted_dirs.append(rel_d)
                    result.freed_bytes += size
            except Exception as exc:
                result.failed_paths.append((rel_d, str(exc)))

        for rel_f in plan.files_to_delete:
            try:
                abs_f = self._abs_path(rel_f)
                if os.path.isfile(abs_f):
                    size = _file_size(abs_f)
                    os.remove(abs_f)
                    result.deleted_files.append(rel_f)
                    result.freed_bytes += size
            except Exception as exc:
                result.failed_paths.append((rel_f, str(exc)))

        cleanup_dirs: List[str] = []
        for mid in plan.model_ids:
            spec = specs_by_id.get(mid)
            if spec is not None:
                cleanup_dirs.extend(spec.cleanup_dirs)
        self._cleanup_empty_dirs(cleanup_dirs)

        if not result.failed_paths:
            result.deleted_model_ids = list(plan.model_ids)
        else:
            failed_set = {p for p, _ in result.failed_paths}
            for mid in plan.model_ids:
                spec = specs_by_id.get(mid)
                if spec is None:
                    continue
                if not any(p in failed_set for p in (*spec.all_required_files(), *spec.all_owned_dirs())):
                    result.deleted_model_ids.append(mid)

        self.models_changed.emit()
        return result

    def delete_model(self, model_id: str, config: Any = None) -> DeleteResult:
        if self.is_translation_busy():
            raise RuntimeError("Cannot delete models while a translation task is running.")
        if self.is_downloading():
            raise RuntimeError("Cannot delete models while a download is in progress.")
        snapshot = self.scan(config)
        plan = self._plan_deletion(snapshot.entries, {model_id})
        specs_by_id = {e.spec.model_id: e.spec for e in snapshot.entries}
        return self._execute_plan(plan, specs_by_id)

    def delete_unused_models(
        self,
        config: Any = None,
        selected_model_ids: Optional[Sequence[str]] = None,
    ) -> DeleteResult:
        if self.is_translation_busy():
            raise RuntimeError("Cannot delete models while a translation task is running.")
        if self.is_downloading():
            raise RuntimeError("Cannot delete models while a download is in progress.")
        snapshot = self.scan(config)
        unused_ids = {
            e.spec.model_id
            for e in snapshot.entries
            if not e.in_use and e.status in ("downloaded", "partial")
        }
        if selected_model_ids is not None:
            unused_ids &= set(selected_model_ids)
        plan = self._plan_deletion(snapshot.entries, unused_ids)
        specs_by_id = {e.spec.model_id: e.spec for e in snapshot.entries}
        return self._execute_plan(plan, specs_by_id)

    def delete_orphan_path(self, rel_path: str) -> int:
        if self.is_translation_busy():
            raise RuntimeError("Cannot delete files while a translation task is running.")
        if self.is_downloading():
            raise RuntimeError("Cannot delete files while a download is in progress.")
        abs_p = self._abs_path(rel_path)
        freed = 0
        if os.path.isdir(abs_p):
            freed = _dir_size(abs_p)
            shutil.rmtree(abs_p)
        elif os.path.isfile(abs_p):
            freed = _file_size(abs_p)
            os.remove(abs_p)
            parent_rel = os.path.dirname(_norm_rel(rel_path))
            if parent_rel:
                self._cleanup_empty_dirs([parent_rel])
        self.models_changed.emit()
        return freed

    # ------------------------------------------------------------------
    # Background downloads
    # ------------------------------------------------------------------
    def _create_download_wrapper(self, model_id: str) -> Any:
        """Lazily construct the backend ModelWrapper for ``model_id``."""
        from manga_translator.utils.inference import ModelWrapper

        ModelWrapper._MODEL_DIR = self.models_root

        if model_id == "detector:koharu_layout_highres":
            from manga_translator.detection.koharu_layout_highres import KoharuLayoutHighresDetector
            return KoharuLayoutHighresDetector()
        if model_id == "detector:default":
            from manga_translator.detection.default import DefaultDetector
            return DefaultDetector()
        if model_id == "detector:ctd":
            from manga_translator.detection.ctd import ComicTextDetector
            return ComicTextDetector()
        if model_id == "detector:craft":
            from manga_translator.detection.craft import CRAFTDetector
            return CRAFTDetector()
        if model_id == "detector:yolo_obb":
            from manga_translator.detection.yolo_obb import YOLOOBBDetector
            return YOLOOBBDetector()
        if model_id == "detector:mangalens":
            from manga_translator.utils.mangalens_detector import MangaLensBubbleDetector
            return MangaLensBubbleDetector()

        if model_id == "ocr:hayai_ocr":
            from manga_translator.ocr.model_hayai import ModelHayaiOCR
            return ModelHayaiOCR()
        if model_id == "ocr:48px":
            from manga_translator.ocr.model_48px import Model48pxOCR
            return Model48pxOCR()
        if model_id == "ocr:48px_ctc":
            from manga_translator.ocr.model_48px_ctc import Model48pxCTCOCR
            return Model48pxCTCOCR()
        if model_id == "ocr:32px":
            from manga_translator.ocr.model_32px import Model32pxOCR
            return Model32pxOCR()
        if model_id == "ocr:mocr":
            from manga_translator.ocr.model_manga_ocr import ModelMangaOCR
            return ModelMangaOCR()
        if model_id == "ocr:paddleocr":
            from manga_translator.ocr.model_paddleocr import ModelPaddleOCR
            return ModelPaddleOCR(model_type="ch")
        if model_id == "ocr:paddleocr_korean":
            from manga_translator.ocr.model_paddleocr import ModelPaddleOCR
            return ModelPaddleOCR(model_type="korean")
        if model_id == "ocr:paddleocr_latin":
            from manga_translator.ocr.model_paddleocr import ModelPaddleOCR
            return ModelPaddleOCR(model_type="latin")
        if model_id == "ocr:paddleocr_thai":
            from manga_translator.ocr.model_paddleocr import ModelPaddleOCR
            return ModelPaddleOCR(model_type="thai")
        if model_id == "ocr:paddleocr_vl":
            from manga_translator.ocr.model_paddleocr_vl import ModelPaddleOCRVL
            return ModelPaddleOCRVL()

        if model_id == "inpainter:lama_large":
            from manga_translator.inpainting.inpainting_lama_mpe import LamaLargeInpainter
            return LamaLargeInpainter()
        if model_id == "inpainter:lama_mpe":
            from manga_translator.inpainting.inpainting_lama_mpe import LamaMPEInpainter
            return LamaMPEInpainter()
        if model_id == "inpainter:default":
            from manga_translator.inpainting.inpainting_aot import AotInpainter
            return AotInpainter()
        if model_id == "inpainter:flux2-klein":
            from manga_translator.inpainting.inpainting_flux import Flux2KleinInpainter
            return Flux2KleinInpainter()
        if model_id == "inpainter:sd":
            from manga_translator.inpainting.inpainting_sd import StableDiffusionInpainter
            return StableDiffusionInpainter()

        if model_id.startswith("upscaler:mangajanai:"):
            from manga_translator.upscaling.mangajanai import MangaJaNaiUpscaler
            mode = model_id.split(":", 2)[2]
            return MangaJaNaiUpscaler(model_name=mode)
        if model_id.startswith("upscaler:realcugan:"):
            from manga_translator.upscaling.realcugan import RealCUGANUpscaler
            variant = model_id.split(":", 2)[2]
            return RealCUGANUpscaler(model_name=variant)
        if model_id == "upscaler:esrgan":
            from manga_translator.upscaling.esrgan import ESRGANUpscaler
            return ESRGANUpscaler()
        if model_id == "upscaler:4xultrasharp":
            from manga_translator.upscaling.esrgan_pytorch import ESRGANUpscalerPytorch
            return ESRGANUpscalerPytorch()
        if model_id == "upscaler:waifu2x":
            from manga_translator.upscaling.waifu2x import Waifu2xUpscaler
            return Waifu2xUpscaler()

        if model_id == "colorizer:mc2":
            from manga_translator.colorization.manga_colorization_v2 import MangaColorizationV2
            return MangaColorizationV2()

        if model_id == "render:hanlp":
            from manga_translator.rendering.chinese_linebreak import (
                MODEL_SUB_DIR,
                get_chinese_linebreak_model_mapping,
            )

            class _HanlpBundle(ModelWrapper):
                _KEY = "ChineseLineBreak"
                _MODEL_SUB_DIR = MODEL_SUB_DIR
                _MODEL_MAPPING = get_chinese_linebreak_model_mapping()

                async def _load(self, device: str, *args, **kwargs):
                    return None

                async def _unload(self):
                    return None

                async def _infer(self, *args, **kwargs):
                    return None

            return _HanlpBundle()

        if model_id == "render:auto_font":
            from manga_translator.rendering.auto_font import YuzuMarkerFontDetector
            return YuzuMarkerFontDetector()

        raise ValueError(f"Unsupported downloadable model_id: {model_id}")

    def _display_name_for_id(self, model_id: str) -> str:
        if model_id.startswith("upscaler:realcugan:"):
            variant = model_id.split(":", 2)[2]
            return f"Real-CUGAN ({variant})"
        for spec in build_base_model_specs():
            if spec.model_id == model_id:
                return spec.display_name
        return model_id

    def enqueue_downloads(self, model_ids: Sequence[str]) -> List[str]:
        """Queue one or more model IDs for sequential background download."""
        added: List[str] = []
        should_start = False
        with self._lock:
            existing = set(self._download_queue)
            if self._active_download_id:
                existing.add(self._active_download_id)
            for mid in model_ids:
                if not mid or mid in existing:
                    continue
                self._download_queue.append(mid)
                existing.add(mid)
                added.append(mid)

            if added:
                if self._download_thread is None or not self._download_thread.is_alive():
                    self._cancel_event.clear()
                    self._batch_total = len(self._download_queue)
                    self._batch_done = 0
                    self._batch_succeeded = 0
                    self._batch_failed = 0
                    should_start = True
                else:
                    self._batch_total += len(added)

        if added:
            self.models_changed.emit()

        if should_start:
            thread = threading.Thread(
                target=self._run_download_worker,
                name="ModelManagerDownloader",
                daemon=True,
            )
            with self._lock:
                self._download_thread = thread
            thread.start()

        return added

    def cancel_downloads(self) -> None:
        with self._lock:
            self._cancel_event.set()
            self._download_queue.clear()
        self.models_changed.emit()

    def _run_download_worker(self) -> None:
        cancelled = False
        while True:
            with self._lock:
                if self._cancel_event.is_set() or not self._download_queue:
                    self._active_download_id = None
                    succeeded = self._batch_succeeded
                    failed = self._batch_failed
                    cancelled = self._cancel_event.is_set()
                    break
                model_id = self._download_queue.popleft()
                self._active_download_id = model_id
                self._batch_done += 1
                queue_pos = self._batch_done
                queue_total = max(self._batch_total, queue_pos)

            display_name = self._display_name_for_id(model_id)
            self.download_started.emit(model_id, display_name, queue_pos, queue_total)
            self.models_changed.emit()

            def _on_progress(filename: str, downloaded: int, total: int, speed_bps: float) -> None:
                self.download_progress.emit(
                    model_id,
                    "downloading",
                    filename,
                    int(downloaded),
                    int(total),
                    float(speed_bps),
                )

            def _on_stage(stage: str, detail: str) -> None:
                self.download_progress.emit(model_id, stage, detail, 0, 0, 0.0)

            success = False
            message = ""
            from manga_translator.utils.generic import (
                DownloadCancelledError,
                download_progress_context,
            )
            from manga_translator.utils.inference import ModelVerificationException

            try:
                with download_progress_context(
                    progress_cb=_on_progress,
                    stage_cb=_on_stage,
                    cancel_check=self._cancel_event.is_set,
                ):
                    wrapper = self._create_download_wrapper(model_id)
                    asyncio.run(wrapper._download())
                    wrapper._downloaded = wrapper._check_downloaded()
                    if not wrapper._downloaded:
                        raise RuntimeError("Model files are still incomplete after download.")
                if model_id == "render:hanlp":
                    try:
                        from manga_translator.rendering.chinese_linebreak import (
                            unload_chinese_linebreak_models,
                        )

                        unload_chinese_linebreak_models()
                    except Exception:
                        pass
                elif model_id == "render:auto_font":
                    try:
                        from manga_translator.rendering.auto_font import (
                            unload_auto_font_matcher,
                        )

                        unload_auto_font_matcher()
                    except Exception:
                        pass
                success = True
            except DownloadCancelledError:
                cancelled = True
                message = "cancelled"
            except ModelVerificationException:
                message = "SHA256 verification failed"
                logger.error("Model %s SHA256 verification failed", model_id)
            except Exception as exc:
                message = str(exc) or type(exc).__name__
                logger.error("Failed to download model %s: %s", model_id, exc, exc_info=True)

            with self._lock:
                if success:
                    self._batch_succeeded += 1
                elif not cancelled:
                    self._batch_failed += 1
                self._active_download_id = None

            self.download_finished.emit(model_id, success, message)
            self.models_changed.emit()

            if cancelled:
                with self._lock:
                    self._download_queue.clear()
                    succeeded = self._batch_succeeded
                    failed = self._batch_failed
                break

        self.download_queue_finished.emit(succeeded, failed, cancelled)
        self.models_changed.emit()

    def shutdown(self, timeout_s: float = 3.0) -> None:
        self.cancel_downloads()
        with self._lock:
            thread = self._download_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout_s)
