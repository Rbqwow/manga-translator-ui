"""
Theme runtime helpers.

This module owns:
- current theme tracking
- qfluentwidgets theme application helpers
"""

from __future__ import annotations

import logging

from PyQt6.QtGui import QColor, QFont, QFontDatabase
from PyQt6.QtWidgets import QApplication, QWidget

from theme_registry import AVAILABLE_THEMES, DEFAULT_THEME


logger = logging.getLogger(__name__)

_VALID_THEMES = set(AVAILABLE_THEMES)
_DARK_THEMES = frozenset({"dark", "gray", "forest", "sunset", "rose"})
_THEME_ACCENT_COLORS = {
    "light": "#3F9BF5",
    "dark": "#4A8EE0",
    "gray": "#87A3C4",
    "ocean": "#4A8EE0",
    "forest": "#59B86D",
    "sunset": "#EE974C",
    "rose": "#D86E8C",
}
_CURRENT_THEME = DEFAULT_THEME


def normalize_theme(theme: str | None) -> str:
    return theme if theme in _VALID_THEMES else DEFAULT_THEME


def configure_ui_font(app: QApplication) -> None:
    """Use Qt's native UI family without Fluent's costly multi-family lookup."""
    from qfluentwidgets import setFontFamilies

    # A multi-family request can populate every installed font on Windows just
    # to size the first label. Qt still handles missing-glyph fallback with a
    # single family. This affects UI chrome, not saved manga rendering fonts.
    setFontFamilies([app.font().family()], save=False)


_RESOLVED_MONO_FAMILY: str | None = None
_BUNDLED_MONO_REL_PATHS = (
    "desktop_qt_ui/ui/fonts/MapleMono-NF-CN-Regular.ttf",
    "ui/fonts/MapleMono-NF-CN-Regular.ttf",
)


def ensure_bundled_monospace_font() -> str:
    """Register the bundled Maple Mono NF CN font once for UI monospace controls."""
    global _RESOLVED_MONO_FAMILY
    if _RESOLVED_MONO_FAMILY is not None:
        return _RESOLVED_MONO_FAMILY

    try:
        from utils.resource_helper import iter_existing_resource_paths

        for path in iter_existing_resource_paths(_BUNDLED_MONO_REL_PATHS):
            font_id = QFontDatabase.addApplicationFont(path)
            if font_id >= 0:
                fams = tuple(dict.fromkeys(QFontDatabase.applicationFontFamilies(font_id)))
                if fams:
                    try:
                        from utils.font_fallback import clear_font_fallback_caches

                        clear_font_fallback_caches()
                    except Exception:
                        pass
                    _RESOLVED_MONO_FAMILY = fams[0]
                    return _RESOLVED_MONO_FAMILY
    except Exception as exc:
        logger.debug("Failed to register bundled UI monospace font: %s", exc)

    app = QApplication.instance()
    _RESOLVED_MONO_FAMILY = app.font().family() if app is not None else ""
    return _RESOLVED_MONO_FAMILY


def monospace_font(size: int = 11) -> QFont:
    family = ensure_bundled_monospace_font()
    font = QFont(family, size) if family else QFont()
    if not family:
        font.setPointSize(size)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def resolve_qfluent_theme(theme: str | None = None):
    from qfluentwidgets import Theme

    return Theme.DARK if normalize_theme(theme or _CURRENT_THEME) in _DARK_THEMES else Theme.LIGHT


def resolve_theme_color(theme: str | None = None) -> str:
    return _THEME_ACCENT_COLORS.get(normalize_theme(theme or _CURRENT_THEME), _THEME_ACCENT_COLORS[DEFAULT_THEME])


def set_current_theme(theme: str) -> None:
    global _CURRENT_THEME
    _CURRENT_THEME = normalize_theme(theme)


def get_current_theme() -> str:
    return _CURRENT_THEME


def is_dark_theme(theme: str | None = None) -> bool:
    return normalize_theme(theme or _CURRENT_THEME) in _DARK_THEMES


def apply_native_title_bar_theme(widget: QWidget, theme: str | None = None, logger=None) -> None:
    """Apply the qfluentwidgets theme mode to a native Windows title bar for a widget."""
    import sys

    if sys.platform != "win32":
        return

    # 注意：这里只同步 DWMWA_USE_IMMERSIVE_DARK_MODE。
    # 无边框窗口（qframelesswindow）NC 区已被抹平、标题栏由 Qt 自绘，
    # 再设置 DWMWA_CAPTION_COLOR/DWMWA_TEXT_COLOR 并强制 SWP_FRAMECHANGED
    # 会引入 DWM 与 Qt 双绘制者（标题栏重影的头号候选机制），已移除。
    try:
        import ctypes
        from ctypes import wintypes

        resolved_theme = normalize_theme(theme or _CURRENT_THEME)
        hwnd = int(widget.winId())
        if not hwnd:
            return

        dark_caption = is_dark_theme(resolved_theme)
        dwmapi = ctypes.windll.dwmapi

        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19

        def _set_dwm_attr(attribute: int, data):
            return dwmapi.DwmSetWindowAttribute(
                wintypes.HWND(hwnd),
                ctypes.c_uint(attribute),
                ctypes.byref(data),
                ctypes.sizeof(data),
            )

        dark_mode = ctypes.c_int(1 if dark_caption else 0)
        result = _set_dwm_attr(DWMWA_USE_IMMERSIVE_DARK_MODE, dark_mode)
        if result != 0:
            fallback_result = _set_dwm_attr(DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1, dark_mode)
            if logger is not None:
                logger.debug(
                    "DwmSetWindowAttribute return codes: immersive_dark_mode=%s, before_20h1=%s",
                    result,
                    fallback_result,
                )
    except Exception as exc:
        if logger is not None:
            logger.debug(f"Failed to apply native title bar theme: {exc}")


def apply_application_theme(theme: str, app: QApplication | None = None) -> None:
    app = app or QApplication.instance()
    if app is None:
        return

    resolved_theme = normalize_theme(theme)
    qfluent_theme = resolve_qfluent_theme(resolved_theme)

    set_current_theme(resolved_theme)

    from qfluentwidgets import qconfig, setTheme, setThemeColor

    # Both calls restyle every Fluent widget even if the value is unchanged.
    # Startup applies the same theme before and after constructing the pages.
    theme_changed = qconfig.get(qconfig.themeMode) != qfluent_theme
    if theme_changed:
        # setTheme() emits themeChangedFinished itself; Fluent's Mica window
        # listens for it to repaint its background.
        setTheme(qfluent_theme)
    accent = QColor(resolve_theme_color(resolved_theme))
    accent_changed = qconfig.get(qconfig.themeColor) != accent
    if accent_changed:
        setThemeColor(accent)

    # Themes that only differ in accent (for example dark and ocean, both
    # #4A8EE0) skip setTheme, so nothing emitted themeChangedFinished and the
    # Mica background kept the previous accent. Emit it for the accent-only
    # path; with neither change there is nothing to repaint, which keeps the
    # repeated startup call cheap.
    if accent_changed and not theme_changed:
        qconfig.themeChangedFinished.emit()
