"""Windows-safe font fallback resolution avoiding Qt's full font database scan.

On Windows (Qt 6 DirectWrite), encountering a character missing from a widget's
primary QFont family triggers QWindowsDirectWriteFontDatabase::fallbacksForFamily(),
which synchronously populates all installed system font families on the GUI thread
and causes a multi-second freeze.

This module resolves missing glyphs directly via Windows IDWriteFontFallback
(DirectWrite MapCharacters) and QRawFont glyph coverage checks, then renders with
explicit single-family NoFontMerging QFonts so Qt never runs its full fallback scan.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import html
import logging
import math
import sys
import threading
import unicodedata
import uuid
from typing import Optional

from PyQt6.QtCore import QObject, QPointF, QRect, QSize, Qt
from PyQt6.QtGui import (
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QGuiApplication,
    QPainter,
    QPalette,
    QRawFont,
    QSyntaxHighlighter,
    QTextCharFormat,
)
from PyQt6.QtWidgets import (
    QApplication,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QStyle,
    QStyleOptionViewItem,
    QStyledItemDelegate,
    QTableView,
    QTextEdit,
    QWidget,
)

try:
    from qfluentwidgets.components.widgets.table_view import (
        TableItemDelegate as _TableItemDelegateBase,
    )
except Exception:
    class _TableItemDelegateBase(QStyledItemDelegate):
        margin = 2

logger = logging.getLogger(__name__)

_WINDOWS_FALLBACK_PROBES: tuple[str, ...] = (
    "Segoe UI Symbol",
    "Segoe UI Emoji",
    "MS UI Gothic",
    "Meiryo UI",
    "Yu Gothic UI",
    "SimSun",
    "SimSun-ExtB",
    "Cambria Math",
    "Tahoma",
    "Segoe UI",
    "Malgun Gothic",
    "Microsoft JhengHei UI",
    "Noto Sans CJK SC",
    "Noto Sans SC",
    "Arial Unicode MS",
)

_IGNORABLE_CODEPOINTS = frozenset({0x00A0, 0x200B, 0x200C, 0x200D, 0xFE0E, 0xFE0F})
_ATTACH_CODEPOINTS = frozenset({0x200D, 0xFE0E, 0xFE0F})

_INSTALLED_FAMILIES_CI: Optional[dict[str, str]] = None
_RAW_FONT_CACHE: dict[str, QRawFont] = {}
_CHAR_SUPPORT_CACHE: dict[tuple[str, int], bool] = {}
_RESOLVED_FAMILY_CACHE: dict[tuple[str, int], str] = {}
_CONNECTED_APP: Optional[QGuiApplication] = None

_DW_FALLBACK: Optional["_DirectWriteFontFallback"] = None
_DW_FALLBACK_ATTEMPTED = False


def is_safe_fallback_active() -> bool:
    """Return True on platforms where Qt's native fallback scan stalls the GUI."""
    return sys.platform == "win32"


def clear_font_fallback_caches() -> None:
    """Reset cached family maps and per-character glyph lookups."""
    global _INSTALLED_FAMILIES_CI
    _INSTALLED_FAMILIES_CI = None
    _RAW_FONT_CACHE.clear()
    _CHAR_SUPPORT_CACHE.clear()
    _RESOLVED_FAMILY_CACHE.clear()


def _ensure_installed_families() -> dict[str, str]:
    global _INSTALLED_FAMILIES_CI, _CONNECTED_APP
    app = QGuiApplication.instance()
    if app is None:
        return {}
    if _CONNECTED_APP is not app:
        app.fontDatabaseChanged.connect(clear_font_fallback_caches)
        _CONNECTED_APP = app
    if _INSTALLED_FAMILIES_CI is None:
        _INSTALLED_FAMILIES_CI = {
            name.casefold(): name
            for name in QFontDatabase.families()
            if name
        }
    return _INSTALLED_FAMILIES_CI


def _installed_family_name(family: str) -> Optional[str]:
    if not family:
        return None
    return _ensure_installed_families().get(family.casefold())


def _is_ignorable_codepoint(cp: int) -> bool:
    return cp <= 0x20 or cp in _IGNORABLE_CODEPOINTS


def _attaches_to_previous(ch: str) -> bool:
    return ord(ch) in _ATTACH_CODEPOINTS or unicodedata.category(ch) in ("Mn", "Mc", "Me")


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


# ─── Windows DirectWrite IDWriteFontFallback resolver ───


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, value: str) -> "_GUID":
        parsed = uuid.UUID(value)
        return cls(
            parsed.time_low,
            parsed.time_mid,
            parsed.time_hi_version,
            (ctypes.c_ubyte * 8)(*parsed.bytes[8:]),
        )


def _vtbl_fn(ptr: ctypes.c_void_p, index: int, restype, *argtypes):
    vtable = ctypes.cast(
        ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
    ).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])


def _release_com(ptr: Optional[ctypes.c_void_p]) -> None:
    if ptr and ptr.value:
        try:
            _vtbl_fn(ptr, 2, ctypes.c_uint32)(ptr)
        except Exception:
            pass


class _DirectWriteFontFallback:
    """Thin ctypes wrapper around Windows IDWriteFontFallback::MapCharacters."""

    _IID_IDWRITE_FACTORY2 = "0439fc60-ca44-4994-8dee-3a9af7b732ec"
    _DWRITE_FACTORY_TYPE_SHARED = 0
    _E_NOINTERFACE = ctypes.c_long(0x80004002).value

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._factory: Optional[ctypes.c_void_p] = None
        self._fallback: Optional[ctypes.c_void_p] = None
        self._locale_name = "zh-CN"
        self._state: dict[str, object] = {
            "buf": None,
            "len": 0,
            "locale": ctypes.create_unicode_buffer(self._locale_name),
        }

        dwrite = ctypes.windll.dwrite
        dwrite.DWriteCreateFactory.argtypes = [
            ctypes.c_uint32,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        dwrite.DWriteCreateFactory.restype = ctypes.c_long

        factory = ctypes.c_void_p()
        hr = dwrite.DWriteCreateFactory(
            self._DWRITE_FACTORY_TYPE_SHARED,
            ctypes.byref(_GUID.from_str(self._IID_IDWRITE_FACTORY2)),
            ctypes.byref(factory),
        )
        if hr != 0 or not factory.value:
            raise OSError(f"DWriteCreateFactory(IDWriteFactory2) failed: 0x{hr & 0xFFFFFFFF:08X}")
        self._factory = factory

        fallback = ctypes.c_void_p()
        # IDWriteFactory2::GetSystemFontFallback is at vtable index 26.
        hr = _vtbl_fn(factory, 26, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(
            factory, ctypes.byref(fallback)
        )
        if hr != 0 or not fallback.value:
            _release_com(factory)
            self._factory = None
            raise OSError(f"GetSystemFontFallback failed: 0x{hr & 0xFFFFFFFF:08X}")
        self._fallback = fallback

        qi_fn = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        addref_fn = ctypes.WINFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
        release_fn = ctypes.WINFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
        get_text_fn = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_uint32),
        )
        get_dir_fn = ctypes.WINFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
        get_locale_fn = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_void_p),
        )
        get_numsub_fn = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_void_p),
        )

        class _TextSourceVTable(ctypes.Structure):
            _fields_ = [
                ("QueryInterface", qi_fn),
                ("AddRef", addref_fn),
                ("Release", release_fn),
                ("GetTextAtPosition", get_text_fn),
                ("GetTextBeforePosition", get_text_fn),
                ("GetParagraphReadingDirection", get_dir_fn),
                ("GetLocaleName", get_locale_fn),
                ("GetNumberSubstitution", get_numsub_fn),
            ]

        class _TextSourceObj(ctypes.Structure):
            _fields_ = [("lpVtbl", ctypes.POINTER(_TextSourceVTable))]

        state = self._state
        e_nointerface = self._E_NOINTERFACE

        def _qi(_this, _riid, ppv):
            if ppv:
                ppv[0] = None
            return e_nointerface

        def _addref(_this):
            return 1

        def _release(_this):
            return 1

        def _get_text_at(_this, pos, pp_text, p_len):
            buf = state["buf"]
            total_len = int(state["len"])
            if buf is None or pos >= total_len:
                pp_text[0] = None
                p_len[0] = 0
            else:
                pp_text[0] = ctypes.addressof(buf) + pos * 2
                p_len[0] = total_len - pos
            return 0

        def _get_text_before(_this, pos, pp_text, p_len):
            buf = state["buf"]
            total_len = int(state["len"])
            if buf is None or pos == 0 or pos > total_len:
                pp_text[0] = None
                p_len[0] = 0
            else:
                pp_text[0] = ctypes.addressof(buf)
                p_len[0] = pos
            return 0

        def _get_dir(_this):
            return 0

        def _get_locale(_this, pos, p_len, pp_loc):
            total_len = int(state["len"])
            p_len[0] = max(0, total_len - pos)
            pp_loc[0] = ctypes.addressof(state["locale"])
            return 0

        def _get_numsub(_this, pos, p_len, pp_sub):
            total_len = int(state["len"])
            p_len[0] = max(0, total_len - pos)
            pp_sub[0] = None
            return 0

        # Pin all callbacks, vtable, and source struct so GC cannot collect them.
        self._callbacks = (
            qi_fn(_qi),
            addref_fn(_addref),
            release_fn(_release),
            get_text_fn(_get_text_at),
            get_text_fn(_get_text_before),
            get_dir_fn(_get_dir),
            get_locale_fn(_get_locale),
            get_numsub_fn(_get_numsub),
        )
        self._vtable = _TextSourceVTable(*self._callbacks)
        self._source_obj = _TextSourceObj(ctypes.pointer(self._vtable))

        self._map_characters = _vtbl_fn(
            fallback,
            3,
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_float),
        )

    def map_codepoint(self, cp: int, locale: str = "zh-CN") -> list[str]:
        if self._fallback is None:
            return []
        u16 = chr(cp).encode("utf-16-le")
        n_u16 = len(u16) // 2
        if n_u16 <= 0:
            return []

        with self._lock:
            buf = ctypes.create_string_buffer(u16 + b"\x00\x00")
            self._state["buf"] = buf
            self._state["len"] = n_u16
            if locale != self._locale_name:
                self._locale_name = locale
                self._state["locale"] = ctypes.create_unicode_buffer(locale)

            mapped_len = ctypes.c_uint32(0)
            mapped_font = ctypes.c_void_p()
            scale = ctypes.c_float(1.0)
            font_family = ctypes.c_void_p()
            names = ctypes.c_void_p()
            try:
                hr = self._map_characters(
                    self._fallback,
                    ctypes.byref(self._source_obj),
                    0,
                    n_u16,
                    None,
                    "",
                    400,
                    0,
                    5,
                    ctypes.byref(mapped_len),
                    ctypes.byref(mapped_font),
                    ctypes.byref(scale),
                )
                if hr != 0 or not mapped_font.value:
                    return []

                # IDWriteFont::GetFontFamily (index 3)
                hr = _vtbl_fn(
                    mapped_font, 3, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p)
                )(mapped_font, ctypes.byref(font_family))
                if hr != 0 or not font_family.value:
                    return []

                # IDWriteFontFamily::GetFamilyNames (index 6)
                hr = _vtbl_fn(
                    font_family, 6, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p)
                )(font_family, ctypes.byref(names))
                if hr != 0 or not names.value:
                    return []

                return self._read_localized_strings(names)
            except Exception as exc:
                logger.debug("DirectWrite MapCharacters failed for U+%04X: %s", cp, exc)
                return []
            finally:
                self._state["buf"] = None
                self._state["len"] = 0
                _release_com(names)
                _release_com(font_family)
                _release_com(mapped_font)

    @staticmethod
    def _read_localized_strings(names: ctypes.c_void_p) -> list[str]:
        get_count = _vtbl_fn(names, 3, ctypes.c_uint32)
        find_locale = _vtbl_fn(
            names,
            4,
            ctypes.c_long,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(wt.BOOL),
        )
        get_str_len = _vtbl_fn(
            names, 7, ctypes.c_long, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)
        )
        get_str = _vtbl_fn(
            names,
            8,
            ctypes.c_long,
            ctypes.c_uint32,
            ctypes.c_wchar_p,
            ctypes.c_uint32,
        )

        def read_at(index: int) -> Optional[str]:
            slen = ctypes.c_uint32(0)
            if get_str_len(names, index, ctypes.byref(slen)) != 0:
                return None
            sbuf = ctypes.create_unicode_buffer(slen.value + 1)
            if get_str(names, index, sbuf, slen.value + 1) != 0:
                return None
            return sbuf.value.strip() or None

        result: list[str] = []
        seen: set[str] = set()
        en_idx = ctypes.c_uint32(0)
        exists = wt.BOOL(0)
        if (
            find_locale(names, "en-US", ctypes.byref(en_idx), ctypes.byref(exists)) == 0
            and exists.value
        ):
            val = read_at(en_idx.value)
            if val and val.casefold() not in seen:
                seen.add(val.casefold())
                result.append(val)

        count = get_count(names)
        for idx in range(count):
            val = read_at(idx)
            if val and val.casefold() not in seen:
                seen.add(val.casefold())
                result.append(val)
        return result


def _get_directwrite_fallback() -> Optional[_DirectWriteFontFallback]:
    global _DW_FALLBACK, _DW_FALLBACK_ATTEMPTED
    if sys.platform != "win32":
        return None
    if not _DW_FALLBACK_ATTEMPTED:
        _DW_FALLBACK_ATTEMPTED = True
        try:
            _DW_FALLBACK = _DirectWriteFontFallback()
        except Exception as exc:
            logger.debug("DirectWrite font fallback unavailable: %s", exc)
            _DW_FALLBACK = None
    return _DW_FALLBACK


# ─── Public glyph resolution & safe NoFontMerging helpers ───


def make_no_fallback_font(base_font: QFont, family: Optional[str] = None) -> QFont:
    """Return a copy of base_font locked to one existing family with NoFontMerging."""
    font = QFont(base_font)
    target = family if family is not None else base_font.family()
    canonical = _installed_family_name(target)
    if canonical is None and QGuiApplication.instance() is not None:
        canonical = _installed_family_name(QGuiApplication.font().family())
    if canonical is not None:
        font.setFamilies([canonical])
    font.setStyleStrategy(
        QFont.StyleStrategy(base_font.styleStrategy() | QFont.StyleStrategy.NoFontMerging)
    )
    return font


def family_supports_char(family: str, cp: int) -> bool:
    """Return True if an installed font family provides a glyph for codepoint cp."""
    canonical = _installed_family_name(family)
    if canonical is None:
        return False
    key = (canonical, cp)
    cached = _CHAR_SUPPORT_CACHE.get(key)
    if cached is not None:
        return cached

    raw_font = _RAW_FONT_CACHE.get(canonical)
    if raw_font is None:
        probe = QFont()
        probe.setFamilies([canonical])
        probe.setPointSize(12)
        probe.setStyleStrategy(QFont.StyleStrategy.NoFontMerging)
        raw_font = QRawFont.fromFont(probe)
        _RAW_FONT_CACHE[canonical] = raw_font

    supported = bool(raw_font.isValid() and raw_font.supportsCharacter(cp))
    _CHAR_SUPPORT_CACHE[key] = supported
    return supported


def _canonical_base_family(base_family: str) -> str:
    canonical = _installed_family_name(base_family)
    if canonical is not None:
        return canonical
    if QGuiApplication.instance() is not None:
        app_fam = _installed_family_name(QGuiApplication.font().family())
        if app_fam is not None:
            return app_fam
    return base_family


def resolve_char_family(base_family: str, cp: int) -> str:
    """Resolve an installed font family capable of rendering cp without Qt fallback scans."""
    canonical_base = _canonical_base_family(base_family)
    cache_key = (canonical_base, cp)
    cached = _RESOLVED_FAMILY_CACHE.get(cache_key)
    if cached is not None:
        return cached

    if _is_ignorable_codepoint(cp) or family_supports_char(canonical_base, cp):
        _RESOLVED_FAMILY_CACHE[cache_key] = canonical_base
        return canonical_base

    dw = _get_directwrite_fallback()
    if dw is not None:
        for candidate in dw.map_codepoint(cp):
            qt_name = _installed_family_name(candidate)
            if qt_name and family_supports_char(qt_name, cp):
                _RESOLVED_FAMILY_CACHE[cache_key] = qt_name
                return qt_name

    for probe in _WINDOWS_FALLBACK_PROBES:
        qt_name = _installed_family_name(probe)
        if qt_name and family_supports_char(qt_name, cp):
            _RESOLVED_FAMILY_CACHE[cache_key] = qt_name
            return qt_name

    _RESOLVED_FAMILY_CACHE[cache_key] = canonical_base
    return canonical_base


def split_font_runs(text: str, base_family: str) -> list[tuple[str, str]]:
    """Split text into contiguous (family, substring) runs."""
    if not text:
        return []
    runs: list[tuple[str, str]] = []
    for ch in text:
        if runs and _attaches_to_previous(ch):
            prev_fam, prev_txt = runs[-1]
            runs[-1] = (prev_fam, prev_txt + ch)
            continue
        fam = resolve_char_family(base_family, ord(ch))
        if runs and runs[-1][0] == fam:
            runs[-1] = (fam, runs[-1][1] + ch)
        else:
            runs.append((fam, ch))
    return runs


def single_font_for_text(text: str, base_font: QFont) -> Optional[QFont]:
    """Return a single NoFontMerging QFont if one family can render all of text.

    Returns None when safe fallback is inactive or when text requires multiple
    font families (mixed-script text).
    """
    if not is_safe_fallback_active():
        return None
    if not text:
        return make_no_fallback_font(base_font)

    base_family = _canonical_base_family(base_font.family())
    non_ignorable_families: set[str] = set()
    for ch in text:
        if _attaches_to_previous(ch):
            continue
        cp = ord(ch)
        if _is_ignorable_codepoint(cp):
            continue
        non_ignorable_families.add(resolve_char_family(base_family, cp))
        if len(non_ignorable_families) > 1:
            return None

    if not non_ignorable_families:
        return make_no_fallback_font(base_font, base_family)

    target_family = next(iter(non_ignorable_families))
    if target_family.casefold() != base_family.casefold():
        for ch in text:
            if _attaches_to_previous(ch):
                continue
            cp = ord(ch)
            if not _is_ignorable_codepoint(cp) or cp == 0x20:
                if not family_supports_char(target_family, cp):
                    return None
    return make_no_fallback_font(base_font, target_family)


def measure_fallback_text_size(text: str, base_font: QFont) -> QSize:
    """Measure mixed-script text dimensions safely across resolved font runs."""
    runs = split_font_runs(text, base_font.family())
    if not runs:
        metrics = QFontMetricsF(make_no_fallback_font(base_font))
        return QSize(0, math.ceil(metrics.height()))

    total_width = 0.0
    max_height = 0.0
    for family, run_text in runs:
        metrics = QFontMetricsF(make_no_fallback_font(base_font, family))
        total_width += metrics.horizontalAdvance(run_text)
        max_height = max(max_height, metrics.height())
    return QSize(math.ceil(total_width), math.ceil(max_height))


def paint_fallback_runs(
    painter: QPainter,
    rect: QRect,
    text: str,
    base_font: QFont,
    alignment: Qt.AlignmentFlag,
    elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
) -> None:
    """Paint mixed-script text run-by-run without invoking Qt font fallback."""
    if not text or rect.width() <= 0 or rect.height() <= 0:
        return

    runs = split_font_runs(text, base_font.family())
    if not runs:
        return

    run_items: list[tuple[str, QFont, float]] = []
    total_width = 0.0
    for family, run_text in runs:
        run_font = make_no_fallback_font(base_font, family)
        advance = QFontMetricsF(run_font).horizontalAdvance(run_text)
        run_items.append((run_text, run_font, advance))
        total_width += advance

    if elide_mode == Qt.TextElideMode.ElideRight and total_width > float(rect.width()):
        ellipsis_font = make_no_fallback_font(
            base_font, resolve_char_family(base_font.family(), ord("…"))
        )
        ellipsis_width = QFontMetricsF(ellipsis_font).horizontalAdvance("…")
        budget = max(0.0, float(rect.width()) - ellipsis_width)
        elided_items: list[tuple[str, QFont, float]] = []
        used = 0.0
        for run_text, run_font, advance in run_items:
            if used + advance <= budget:
                elided_items.append((run_text, run_font, advance))
                used += advance
                continue
            metrics = QFontMetricsF(run_font)
            kept = ""
            kept_w = 0.0
            for ch in run_text:
                cand = kept + ch
                cand_w = metrics.horizontalAdvance(cand)
                if used + cand_w <= budget:
                    kept = cand
                    kept_w = cand_w
                else:
                    break
            if kept:
                elided_items.append((kept, run_font, kept_w))
                used += kept_w
            break
        elided_items.append(("…", ellipsis_font, ellipsis_width))
        run_items = elided_items
        total_width = used + ellipsis_width

    h_align = alignment & Qt.AlignmentFlag.AlignHorizontal_Mask
    if h_align & Qt.AlignmentFlag.AlignRight:
        x = float(rect.x() + rect.width()) - total_width
    elif h_align & Qt.AlignmentFlag.AlignHCenter:
        x = float(rect.x()) + (float(rect.width()) - total_width) / 2.0
    else:
        x = float(rect.x())

    base_metrics = QFontMetricsF(make_no_fallback_font(base_font))
    v_align = alignment & Qt.AlignmentFlag.AlignVertical_Mask
    if v_align & Qt.AlignmentFlag.AlignTop:
        baseline_y = float(rect.y()) + base_metrics.ascent()
    elif v_align & Qt.AlignmentFlag.AlignBottom:
        baseline_y = float(rect.y() + rect.height()) - base_metrics.descent()
    else:
        baseline_y = (
            float(rect.y())
            + (float(rect.height()) + base_metrics.ascent() - base_metrics.descent()) / 2.0
        )

    painter.save()
    try:
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
        for run_text, run_font, advance in run_items:
            painter.setFont(run_font)
            painter.drawText(QPointF(x, baseline_y), run_text)
            x += advance
    finally:
        painter.restore()


# ─── QSyntaxHighlighter & widget installers ───


def apply_safe_fallback_formats(
    highlighter: QSyntaxHighlighter,
    text: str,
    base_font: QFont,
) -> None:
    """Apply safe per-run fallback fonts inside a QSyntaxHighlighter block."""
    if not text or not is_safe_fallback_active():
        return

    base_family = _canonical_base_family(base_font.family())
    runs = split_font_runs(text, base_family)
    if len(runs) == 1 and runs[0][0].casefold() == base_family.casefold():
        return

    utf16_pos = 0
    for run_family, run_text in runs:
        run_len = _utf16_length(run_text)
        if run_family.casefold() != base_family.casefold() and run_len > 0:
            target_font = make_no_fallback_font(base_font, run_family)
            pos = utf16_pos
            end = utf16_pos + run_len
            while pos < end:
                existing = highlighter.format(pos)
                span_end = pos + 1
                while span_end < end and highlighter.format(span_end) == existing:
                    span_end += 1

                fmt = QTextCharFormat(existing)
                run_font = QFont(target_font)
                if existing.hasProperty(QTextCharFormat.Property.FontItalic):
                    run_font.setItalic(existing.fontItalic())
                if existing.hasProperty(QTextCharFormat.Property.FontWeight):
                    run_font.setWeight(QFont.Weight(existing.fontWeight()))
                fmt.setFont(run_font)
                highlighter.setFormat(pos, span_end - pos, fmt)
                pos = span_end
        utf16_pos += run_len


class SafeFontFallbackHighlighter(QSyntaxHighlighter):
    """Per-character fallback font highlighter for QPlainTextEdit / QTextEdit."""

    def highlightBlock(self, text: str) -> None:
        doc = self.document()
        if doc is None:
            return
        apply_safe_fallback_formats(self, text, doc.defaultFont())


def install_safe_font_fallback_editor(
    editor: QPlainTextEdit | QTextEdit,
) -> Optional[SafeFontFallbackHighlighter]:
    """Enable safe Windows fallback rendering on a QPlainTextEdit or QTextEdit."""
    if not is_safe_fallback_active():
        return None
    existing = getattr(editor, "_safe_font_fallback_highlighter", None)
    if existing is not None:
        return existing
    editor.setFont(make_no_fallback_font(editor.font()))
    highlighter = SafeFontFallbackHighlighter(editor.document())
    editor._safe_font_fallback_highlighter = highlighter
    return highlighter


class _LineEditFontGuard(QObject):
    """Keep single-script QLineEdit on a NoFontMerging font while supporting mixed text."""

    def __init__(self, line_edit: QLineEdit) -> None:
        super().__init__(line_edit)
        self._line_edit = line_edit
        self._base_font = QFont(line_edit.font())
        self._last_key: Optional[tuple[str, QFont.StyleStrategy]] = None
        line_edit.textChanged.connect(self._sync_font)
        self._sync_font(line_edit.text())

    def _sync_font(self, text: str) -> None:
        target = single_font_for_text(text, self._base_font) or QFont(self._base_font)
        key = (target.family(), target.styleStrategy())
        if key != self._last_key:
            self._last_key = key
            self._line_edit.setFont(target)


def install_safe_font_fallback_line_edit(line_edit: QLineEdit) -> None:
    """Attach safe Windows font fallback handling to a QLineEdit."""
    if not is_safe_fallback_active():
        return
    if getattr(line_edit, "_safe_font_fallback_guard", None) is not None:
        return
    line_edit._safe_font_fallback_guard = _LineEditFontGuard(line_edit)


def apply_safe_font_to_widget_text(widget: QWidget, text: str) -> None:
    """Set a single NoFontMerging font on static-text widgets when possible."""
    if not is_safe_fallback_active():
        return
    font = single_font_for_text(text, widget.font())
    if font is not None:
        widget.setFont(font)


def _escape_html_font_family(family: str) -> str:
    return html.escape(family, quote=True).replace("'", "&#39;")


def set_safe_fallback_label_text(label: QLabel, text: str) -> None:
    """Set plain text on a QLabel without triggering Qt's Windows font fallback scan.

    Uses PlainText with a single NoFontMerging QFont whenever one family covers
    all characters. For mixed-script text (e.g. symbols missing from the UI font),
    renders escaped runs via RichText with explicit per-run font families so Qt
    never populates all installed system fonts on the GUI thread.
    """
    normalized = "" if text is None else str(text)
    if not is_safe_fallback_active():
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(normalized)
        return

    word_wrap = label.wordWrap()
    if (
        getattr(label, "_safe_fallback_plain_text", None) == normalized
        and getattr(label, "_safe_fallback_word_wrap", None) == word_wrap
    ):
        return

    base_family = getattr(label, "_safe_fallback_base_family", None)
    if not base_family:
        base_family = _canonical_base_family(label.font().family())
        label._safe_fallback_base_family = base_family

    base_font = QFont(label.font())
    if base_family:
        base_font.setFamilies([base_family])

    if not normalized:
        label.setFont(make_no_fallback_font(base_font, base_family))
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText("")
        label._safe_fallback_plain_text = ""
        label._safe_fallback_word_wrap = word_wrap
        return

    single = single_font_for_text(normalized, base_font)
    if single is not None:
        label.setFont(single)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(normalized)
        label._safe_fallback_plain_text = normalized
        label._safe_fallback_word_wrap = word_wrap
        return

    clean_text = normalized.replace("\r\n", "\n").replace("\r", "\n")
    runs = split_font_runs(clean_text, base_family)
    label.setFont(make_no_fallback_font(base_font, base_family))

    parts: list[str] = []
    for run_family, run_text in runs:
        escaped = html.escape(run_text)
        if run_family.casefold() != base_family.casefold():
            fam_attr = _escape_html_font_family(run_family)
            parts.append(f"<span style=\"font-family:'{fam_attr}';\">{escaped}</span>")
        else:
            parts.append(escaped)

    white_space = "pre-wrap" if word_wrap else "pre"
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setText(f'<div style="white-space: {white_space};">{"".join(parts)}</div>')
    label._safe_fallback_plain_text = normalized
    label._safe_fallback_word_wrap = word_wrap


class SafeFontFallbackTableDelegate(_TableItemDelegateBase):
    """TableItemDelegate that resolves fallback glyphs safely on Windows."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._suppress_mixed_text_for_paint = False

    def _apply_safe_fallback_option(self, option) -> None:
        if is_safe_fallback_active() and option.text:
            single_font = single_font_for_text(option.text, option.font)
            if single_font is not None:
                option.font = single_font
            else:
                option.font = make_no_fallback_font(option.font)
                if self._suppress_mixed_text_for_paint:
                    option.text = ""
                    option.features &= ~option.ViewItemFeature.HasDisplay

    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        self._apply_safe_fallback_option(option)

    def paint(self, painter, option, index) -> None:
        if not is_safe_fallback_active():
            super().paint(painter, option, index)
            return

        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        if not opt.text or single_font_for_text(opt.text, opt.font) is not None:
            super().paint(painter, option, index)
            return

        self._suppress_mixed_text_for_paint = True
        try:
            super().paint(painter, option, index)
        finally:
            self._suppress_mixed_text_for_paint = False

        margin = getattr(self, "margin", 2)
        opt.rect = opt.rect.adjusted(0, margin, 0, -margin)
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        text_rect = style.subElementRect(
            QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget
        )
        text_margin = (
            style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, opt, opt.widget) + 1
        )
        text_rect = text_rect.adjusted(text_margin, 0, -text_margin, 0)

        if not (opt.state & QStyle.StateFlag.State_Enabled):
            color_group = QPalette.ColorGroup.Disabled
        elif not (opt.state & QStyle.StateFlag.State_Active):
            color_group = QPalette.ColorGroup.Inactive
        else:
            color_group = QPalette.ColorGroup.Active
        color_role = (
            QPalette.ColorRole.HighlightedText
            if (opt.state & QStyle.StateFlag.State_Selected)
            else QPalette.ColorRole.Text
        )

        painter.save()
        try:
            painter.setPen(opt.palette.color(color_group, color_role))
            paint_fallback_runs(
                painter,
                text_rect,
                opt.text,
                opt.font,
                opt.displayAlignment,
                opt.textElideMode,
            )
        finally:
            painter.restore()

    def sizeHint(self, option, index) -> QSize:
        if not is_safe_fallback_active():
            return super().sizeHint(option, index)

        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        base = super().sizeHint(option, index)
        if opt.text and single_font_for_text(opt.text, opt.font) is None:
            margin = getattr(self, "margin", 2)
            text_size = measure_fallback_text_size(opt.text, opt.font)
            return QSize(
                max(base.width(), text_size.width() + 36),
                max(base.height(), text_size.height() + 2 * margin),
            )
        return base

    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        if isinstance(editor, QLineEdit):
            install_safe_font_fallback_line_edit(editor)
        return editor


def install_safe_font_fallback_table(table: QTableView) -> Optional[SafeFontFallbackTableDelegate]:
    """Attach safe Windows font fallback rendering to a QTableView / QTableWidget."""
    if not is_safe_fallback_active():
        return None
    existing = getattr(table, "_safe_font_fallback_delegate", None)
    if existing is not None:
        return existing
    delegate = SafeFontFallbackTableDelegate(table)
    table.setItemDelegate(delegate)
    table._safe_font_fallback_delegate = delegate
    return delegate
