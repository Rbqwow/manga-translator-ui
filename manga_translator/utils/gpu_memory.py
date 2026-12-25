"""Release unused accelerator allocations at batch and model boundaries."""
import logging
import threading

logger = logging.getLogger(__name__)

_CONCURRENT_GPU_LOCK = threading.Lock()
_CONCURRENT_GPU_DEPTH = 0


def enter_concurrent_gpu() -> None:
    global _CONCURRENT_GPU_DEPTH
    with _CONCURRENT_GPU_LOCK:
        _CONCURRENT_GPU_DEPTH += 1


def exit_concurrent_gpu() -> None:
    global _CONCURRENT_GPU_DEPTH
    with _CONCURRENT_GPU_LOCK:
        if _CONCURRENT_GPU_DEPTH > 0:
            _CONCURRENT_GPU_DEPTH -= 1


def is_concurrent_gpu_active() -> bool:
    with _CONCURRENT_GPU_LOCK:
        return _CONCURRENT_GPU_DEPTH > 0


def cuda_supports_native_bf16() -> bool:
    """Return True only when the active CUDA device natively supports BF16 (without emulation)."""
    try:
        import torch

        if not torch.cuda.is_available():
            return False
        checker = getattr(torch.cuda, 'is_bf16_supported', None)
        if checker is None:
            return False
        try:
            return bool(checker(including_emulation=False))
        except TypeError:
            return bool(checker())
    except Exception:
        return False


def release_gpu_memory(device=None, *, aggressive=True):
    import torch

    released = False
    device = str(device) if device is not None else None
    try:
        if (device is None or device.startswith('cuda')) and torch.cuda.is_available():
            torch.cuda.synchronize()
            if aggressive:
                torch.cuda.empty_cache()
                if hasattr(torch.cuda, 'ipc_collect'):
                    torch.cuda.ipc_collect()
            released = True
        # Per-image cleanup need not stall every other pipeline stage.
        if aggressive and (device is None or device.startswith('mps')) and torch.backends.mps.is_available():
            torch.mps.synchronize()
            torch.mps.empty_cache()
            released = True
    except Exception:
        logger.debug('Accelerator memory cleanup failed', exc_info=True)
    return released
