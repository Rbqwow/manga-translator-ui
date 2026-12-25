import json
import logging

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    HorizontalSeparator,
    IndeterminateProgressBar,
    PushButton,
    ScrollArea,
    SegmentedWidget,
    SimpleCardWidget,
    StrongBodyLabel,
    TitleLabel,
)

from utils.resource_helper import resource_path


def _resolve_settings_tab_layout_file() -> str:
    """打包/开发环境通用地定位 settings_tab_layout.json。"""
    return resource_path("desktop_qt_ui/ui/main_page/settings_tab_layout.json")


_SETTINGS_TAB_LAYOUT_FILE = _resolve_settings_tab_layout_file()


def _make_settings_route_key(raw_key: str) -> str:
    suffix = "".join(
        char.lower() if char.isascii() and char.isalnum() else "_"
        for char in str(raw_key or "")
    ).strip("_")
    return f"settings_{suffix or 'tab'}"


def _load_reclassify_settings_layout():
    """从 ui/main_page/settings_tab_layout.json 加载设置页分类排序布局。"""
    try:
        with open(_SETTINGS_TAB_LAYOUT_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("tabs", [])
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "Failed to load settings_tab_layout.json (%s): %s", _SETTINGS_TAB_LAYOUT_FILE, exc
        )
        return []


def _create_settings_tab_page() -> tuple[QWidget, QWidget]:
    tab_content_widget = QWidget()
    tab_layout = QVBoxLayout(tab_content_widget)
    tab_layout.setContentsMargins(0, 0, 0, 0)
    tab_layout.setSpacing(0)

    scroll = ScrollArea(tab_content_widget)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    tab_layout.addWidget(scroll)

    settings_rows_widget = QWidget(scroll)
    settings_rows_layout = QVBoxLayout(settings_rows_widget)
    settings_rows_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
    settings_rows_layout.setSpacing(8)
    settings_rows_layout.setContentsMargins(0, 8, 10, 8)
    settings_rows_layout.addStretch(1)

    scroll.setWidget(settings_rows_widget)
    scroll.enableTransparentBackground()
    return tab_content_widget, settings_rows_widget


def create_settings_page(self) -> QWidget:
    page = QWidget()
    page_layout = QVBoxLayout(page)
    page_layout.setContentsMargins(18, 16, 18, 14)
    page_layout.setSpacing(14)

    header = QWidget(page)
    header_layout = QHBoxLayout(header)
    header_layout.setContentsMargins(0, 0, 0, 0)
    header_layout.setSpacing(10)

    title_col = QVBoxLayout()
    title_col.setSpacing(2)
    self.settings_page_title = TitleLabel(self._t("Settings Page Title"))
    self.settings_page_subtitle = BodyLabel(
        self._t("Settings Page Subtitle")
    )
    self.settings_page_subtitle.setWordWrap(True)
    title_col.addWidget(self.settings_page_title)
    title_col.addWidget(self.settings_page_subtitle)
    header_layout.addLayout(title_col, 1)

    self.restore_page_defaults_button = PushButton(self._t("Restore Page Defaults"))
    self.restore_all_defaults_button = PushButton(self._t("Restore All Defaults"))
    self.export_config_button = PushButton(self._t("Export Config"))
    self.import_config_button = PushButton(self._t("Import Config"))
    header_layout.addWidget(self.restore_page_defaults_button)
    header_layout.addWidget(self.restore_all_defaults_button)
    header_layout.addWidget(self.export_config_button)
    header_layout.addWidget(self.import_config_button)
    page_layout.addWidget(header)
    self._settings_loading_bar = IndeterminateProgressBar(page, start=False)
    self._settings_loading_bar.hide()
    page_layout.addWidget(self._settings_loading_bar)

    self.export_config_button.clicked.connect(self.controller.export_config)
    self.import_config_button.clicked.connect(self.controller.import_config)

    settings_body = QWidget(page)
    settings_body_layout = QHBoxLayout(settings_body)
    settings_body_layout.setContentsMargins(0, 0, 0, 0)
    settings_body_layout.setSpacing(14)
    page_layout.addWidget(settings_body, 1)

    settings_tabs_panel = QWidget(settings_body)
    settings_tabs_layout = QVBoxLayout(settings_tabs_panel)
    settings_tabs_layout.setContentsMargins(0, 0, 0, 0)
    settings_tabs_layout.setSpacing(10)

    self.settings_tabs = SegmentedWidget(settings_tabs_panel)
    self.settings_pages_panel = QWidget(settings_tabs_panel)
    self.settings_pages_layout = QVBoxLayout(self.settings_pages_panel)
    self.settings_pages_layout.setContentsMargins(0, 0, 0, 0)
    self.settings_pages_layout.setSpacing(0)
    self.settings_tab_routes = []
    self.settings_tab_route_indexes = {}
    self.settings_tab_route_widgets = {}
    self.settings_tab_keys_by_route = {}
    self._current_settings_route_key = None
    settings_tabs_layout.addWidget(self.settings_tabs)
    settings_tabs_layout.addWidget(self.settings_pages_panel, 1)

    def switch_settings_tab(route_key: str):
        self._current_settings_route_key = route_key
        for current_route, widget in self.settings_tab_route_widgets.items():
            widget.setVisible(current_route == route_key)

    self.settings_tabs.currentItemChanged.connect(switch_settings_tab)
    settings_body_layout.addWidget(settings_tabs_panel, 3)

    desc_panel = QWidget(settings_body)
    desc_panel_layout = QVBoxLayout(desc_panel)
    desc_panel_layout.setContentsMargins(10, 8, 0, 8)
    desc_panel_layout.setSpacing(12)

    self.settings_desc_header_label = StrongBodyLabel(self._t("Settings Desc Header"))
    desc_panel_layout.addWidget(self.settings_desc_header_label)

    desc_panel_layout.addWidget(HorizontalSeparator())

    self.settings_desc_name = StrongBodyLabel("")
    self.settings_desc_name.setWordWrap(True)
    desc_panel_layout.addWidget(self.settings_desc_name)

    self.settings_desc_key = CaptionLabel("")
    self.settings_desc_key.setWordWrap(True)
    self.settings_desc_key.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    desc_panel_layout.addWidget(self.settings_desc_key)

    self.settings_desc_text = BodyLabel(self._t("Settings Desc Placeholder"))
    self.settings_desc_text.setWordWrap(True)
    self.settings_desc_text.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    desc_panel_layout.addWidget(self.settings_desc_text, 1)

    settings_body_layout.addWidget(desc_panel, 1)

    self.tab_frames = {}
    self.settings_tab_layout = _load_reclassify_settings_layout()
    self._settings_tabs_use_reclassify = bool(self.settings_tab_layout)
    self.settings_tab_title_keys = []
    self.settings_tab_title_key_by_route = {}

    def add_settings_tab(route_key: str, widget: QWidget, text: str):
        index = len(self.settings_tab_routes)
        self.settings_pages_layout.addWidget(widget)
        widget.setVisible(index == 0)
        self.settings_tab_routes.append(route_key)
        self.settings_tab_route_indexes[route_key] = index
        self.settings_tab_route_widgets[route_key] = widget
        self.settings_tabs.addItem(route_key, text)
        if index == 0:
            self._current_settings_route_key = route_key
            self.settings_tabs.setCurrentItem(route_key)

    if self._settings_tabs_use_reclassify:
        for tab in self.settings_tab_layout:
            tab_id = tab["id"]
            tab_title_key = str(tab.get("title", "")).strip() or "Group"
            tab_display_name = self._t(tab_title_key)

            tab_content_widget, form_host = _create_settings_tab_page()
            route_key = _make_settings_route_key(tab_id)
            add_settings_tab(route_key, tab_content_widget, tab_display_name)
            self.settings_tab_title_keys.append(tab_title_key)
            self.settings_tab_title_key_by_route[route_key] = tab_title_key
            self.settings_tab_keys_by_route[route_key] = [
                str(item).strip()
                for item in tab.get("items", [])
                if isinstance(item, str) and str(item).strip()
            ]
            self.tab_frames[tab_id] = form_host
    else:
        legacy_tab_keys = {
            "Application Settings": ["app.theme", "app.ui_language", "app.auto_check_updates", "app.use_system_proxy", "app.unload_models_after_translation"],
            "Basic Settings": ["translator", "ocr", "detector", "inpainter"],
            "Advanced Settings": ["render", "upscale", "colorizer"],
            "Options": ["cli", "filter_text_enabled", "force_simple_sort", "kernel_size", "mask_dilation_offset", "use_custom_api_params"],
        }
        tabs_config = [
            ("Application Settings", self._t("Application Settings")),
            ("Basic Settings", self._t("Basic Settings")),
            ("Advanced Settings", self._t("Advanced Settings")),
            ("Options", self._t("Options")),
        ]
        for tab_key, tab_display_name in tabs_config:
            tab_content_widget, form_host = _create_settings_tab_page()
            route_key = _make_settings_route_key(tab_key)
            add_settings_tab(route_key, tab_content_widget, tab_display_name)
            self.settings_tab_title_keys.append(tab_key)
            self.settings_tab_title_key_by_route[route_key] = tab_key
            self.settings_tab_keys_by_route[route_key] = list(legacy_tab_keys.get(tab_key, []))
            self.tab_frames[tab_key] = form_host

    def _on_restore_page_defaults():
        route_key = self._current_settings_route_key or (
            self.settings_tab_routes[0] if self.settings_tab_routes else None
        )
        if not route_key:
            return
        keys = list(self.settings_tab_keys_by_route.get(route_key, []))
        title_key = self.settings_tab_title_key_by_route.get(route_key, "")
        page_label = self._t(title_key) if title_key else self._t("Settings Page Title")
        self.controller.reset_settings_keys(
            keys,
            scope_label=page_label,
            parent=self._dialog_parent(),
        )

    def _on_restore_all_defaults():
        prev_cfg = self.config_service.get_config()
        prev_theme = prev_cfg.app.theme
        prev_lang = prev_cfg.app.ui_language
        if self.controller.reset_all_settings(parent=self._dialog_parent()):
            new_cfg = self.config_service.get_config()
            if new_cfg.app.theme != prev_theme and hasattr(self, "theme_change_requested"):
                self.theme_change_requested.emit(new_cfg.app.theme)
            if new_cfg.app.ui_language != prev_lang and hasattr(self, "language_change_requested"):
                self.language_change_requested.emit(new_cfg.app.ui_language)

    self.restore_page_defaults_button.clicked.connect(_on_restore_page_defaults)
    self.restore_all_defaults_button.clicked.connect(_on_restore_all_defaults)

    return page
