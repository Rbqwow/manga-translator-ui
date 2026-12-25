"""Local model management Fluent UI page."""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import Qt, QUrl, pyqtSlot
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    FluentIcon as FIF,
    IconWidget,
    IndeterminateProgressBar,
    InfoBar,
    InfoBarPosition,
    LineEdit,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    ScrollArea,
    SegmentedWidget,
    StrongBodyLabel,
    TitleLabel,
    isDarkTheme,
)

from services import (
    get_config_service,
    get_model_manager_service,
    get_state_manager,
)
from services.model_manager_service import (
    MODEL_CATEGORIES,
    REALCUGAN_VARIANTS,
    CleanupPlan,
    ModelManagerService,
    ModelStatus,
    ModelsSnapshot,
    OrphanEntry,
    format_bytes,
)
from ui.secondary_pages.themed_message_box import show_error_dialog
from ui.theme import monospace_font
from ui.widgets.wheel_filter import NoWheelComboBox, install_wheel_filter


_CATEGORY_LABEL_KEYS: Dict[str, str] = {
    "detection": "Model Category Detection",
    "ocr": "Model Category OCR",
    "inpainting": "Model Category Inpainting",
    "upscaling": "Model Category Upscaling",
    "colorization": "Model Category Colorization",
    "rendering": "Model Category Rendering",
}


class ModelManagerPagePanel(QWidget):
    """Fluent page for inspecting, downloading, and cleaning local inference models."""

    def __init__(
        self,
        *,
        controller: Any,
        t_func: Callable[..., str],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.controller = controller
        self._t = t_func
        self.config_service = get_config_service()
        self.state_manager = get_state_manager()
        self.model_manager: Optional[ModelManagerService] = get_model_manager_service()

        self._snapshot: Optional[ModelsSnapshot] = None
        self._status_filter: str = "all"
        self._category_filter: str = "all"
        self._search_text: str = ""
        self._active_dl_model_id: str = ""
        self._active_dl_name: str = ""
        self._active_dl_pos: int = 0
        self._active_dl_total: int = 0
        self._badge_widgets: List[tuple[QLabel, str]] = []
        self._metric_frames: List[QFrame] = []
        self._action_buttons_busy: List[PushButton] = []
        self._last_list_render_key: Optional[tuple] = None

        self._build_ui()
        self._connect_signals()
        self.apply_theme()
        install_wheel_filter(self)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(12)

        # 1. Header card
        header_card = CardWidget(self)
        header_layout = QHBoxLayout(header_card)
        header_layout.setContentsMargins(18, 14, 18, 14)
        header_layout.setSpacing(12)

        header_text_col = QVBoxLayout()
        header_text_col.setSpacing(4)
        self.title_label = TitleLabel(self._t("Model Management"), header_card)
        self.subtitle_label = BodyLabel(self._t("Model Manager Subtitle"), header_card)
        self.subtitle_label.setWordWrap(True)
        header_text_col.addWidget(self.title_label)
        header_text_col.addWidget(self.subtitle_label)
        header_layout.addLayout(header_text_col, 1)

        header_btns = QHBoxLayout()
        header_btns.setSpacing(8)
        self.open_dir_button = PushButton(FIF.FOLDER, self._t("Model Open Directory"), header_card)
        self.open_dir_button.clicked.connect(self._on_open_models_dir)
        self.refresh_button = PushButton(FIF.SYNC, self._t("Refresh"), header_card)
        self.refresh_button.clicked.connect(self.refresh)
        header_btns.addWidget(self.open_dir_button)
        header_btns.addWidget(self.refresh_button)
        header_layout.addLayout(header_btns)
        outer.addWidget(header_card)

        # 2. Summary & Quick Actions card
        summary_card = CardWidget(self)
        summary_layout = QVBoxLayout(summary_card)
        summary_layout.setContentsMargins(18, 14, 18, 14)
        summary_layout.setSpacing(12)

        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(10)
        self.metric_disk_title, self.metric_disk_value, self.metric_disk_hint = self._create_metric_tile(
            summary_card, metrics_row
        )
        self.metric_dl_title, self.metric_dl_value, self.metric_dl_hint = self._create_metric_tile(
            summary_card, metrics_row
        )
        self.metric_active_title, self.metric_active_value, self.metric_active_hint = self._create_metric_tile(
            summary_card, metrics_row
        )
        self.metric_unused_title, self.metric_unused_value, self.metric_unused_hint = self._create_metric_tile(
            summary_card, metrics_row
        )
        summary_layout.addLayout(metrics_row)

        actions_row = QHBoxLayout()
        actions_row.setSpacing(10)
        self.download_missing_button = PrimaryPushButton(
            FIF.DOWNLOAD,
            self._t("Model Download Missing Active"),
            summary_card,
        )
        self.download_missing_button.clicked.connect(self._on_download_missing_active)
        self.clean_unused_button = PushButton(
            FIF.BROOM,
            self._t("Model Clean Unused Button"),
            summary_card,
        )
        self.clean_unused_button.clicked.connect(self._on_clean_unused_clicked)
        actions_row.addWidget(self.download_missing_button)
        actions_row.addWidget(self.clean_unused_button)
        actions_row.addStretch(1)
        summary_layout.addLayout(actions_row)
        outer.addWidget(summary_card)

        # 3. Live download progress card (hidden when idle)
        self.download_card = CardWidget(self)
        self.download_card.setObjectName("model_manager_download_card")
        dl_layout = QVBoxLayout(self.download_card)
        dl_layout.setContentsMargins(18, 12, 18, 12)
        dl_layout.setSpacing(8)

        dl_top_row = QHBoxLayout()
        dl_top_row.setSpacing(10)
        dl_icon = IconWidget(FIF.CLOUD_DOWNLOAD, self.download_card)
        dl_icon.setFixedSize(18, 18)
        self.download_title_label = StrongBodyLabel("", self.download_card)
        self.download_detail_label = CaptionLabel("", self.download_card)
        self.download_detail_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.cancel_download_button = PushButton(FIF.CANCEL, self._t("Cancel"), self.download_card)
        self.cancel_download_button.clicked.connect(self._on_cancel_download)
        dl_top_row.addWidget(dl_icon)
        dl_top_row.addWidget(self.download_title_label, 1)
        dl_top_row.addWidget(self.download_detail_label)
        dl_top_row.addWidget(self.cancel_download_button)
        dl_layout.addLayout(dl_top_row)

        self.download_progress_bar = ProgressBar(self.download_card)
        self.download_progress_bar.setRange(0, 1000)
        self.download_progress_bar.setValue(0)
        self.download_progress_bar.setFixedHeight(6)
        dl_layout.addWidget(self.download_progress_bar)

        self.download_indeterminate_bar = IndeterminateProgressBar(self.download_card)
        self.download_indeterminate_bar.setFixedHeight(6)
        self.download_indeterminate_bar.hide()
        dl_layout.addWidget(self.download_indeterminate_bar)

        self.download_card.hide()
        outer.addWidget(self.download_card)

        # 4. Filter & search toolbar
        filter_row = QHBoxLayout()
        filter_row.setSpacing(10)

        self.status_segment = SegmentedWidget(self)
        self.status_segment.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.status_segment.addItem("all", self._t("Model Filter All"))
        self.status_segment.addItem("not_downloaded", self._t("Model Filter Not Downloaded"))
        self.status_segment.addItem("downloaded", self._t("Model Filter Downloaded"))
        self.status_segment.addItem("unused", self._t("Model Filter Unused"))
        self.status_segment.setCurrentItem("all")
        self.status_segment.currentItemChanged.connect(self._on_status_filter_changed)
        filter_row.addWidget(self.status_segment, 0, Qt.AlignmentFlag.AlignVCenter)

        self.category_combo = NoWheelComboBox(self)
        self.category_combo.setMinimumWidth(145)
        self._populate_category_combo()
        self.category_combo.currentIndexChanged.connect(self._on_category_filter_changed)
        filter_row.addWidget(self.category_combo, 0, Qt.AlignmentFlag.AlignVCenter)

        self.search_input = LineEdit(self)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setPlaceholderText(self._t("Model Search Placeholder"))
        self.search_input.textChanged.connect(self._on_search_changed)
        filter_row.addWidget(self.search_input, 1, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(filter_row)

        # Optional Real-CUGAN quick-download bar (shown when filtering upscaling)
        self.realcugan_bar = CardWidget(self)
        rc_layout = QHBoxLayout(self.realcugan_bar)
        rc_layout.setContentsMargins(14, 10, 14, 10)
        rc_layout.setSpacing(10)
        self.realcugan_bar_label = BodyLabel(self._t("Model RealCUGAN Picker Label"), self.realcugan_bar)
        self.realcugan_variant_combo = NoWheelComboBox(self.realcugan_bar)
        self.realcugan_variant_combo.setMinimumWidth(190)
        for variant in REALCUGAN_VARIANTS:
            self.realcugan_variant_combo.addItem(variant, userData=variant)
        idx_default = self.realcugan_variant_combo.findData("4x-denoise3x")
        if idx_default >= 0:
            self.realcugan_variant_combo.setCurrentIndex(idx_default)
        self.realcugan_download_button = PushButton(
            FIF.DOWNLOAD,
            self._t("Model Download Selected Variant"),
            self.realcugan_bar,
        )
        self.realcugan_download_button.clicked.connect(self._on_download_realcugan_variant)
        rc_layout.addWidget(self.realcugan_bar_label)
        rc_layout.addWidget(self.realcugan_variant_combo)
        rc_layout.addWidget(self.realcugan_download_button)
        rc_layout.addStretch(1)
        self.realcugan_bar.hide()
        outer.addWidget(self.realcugan_bar)

        # 5. Scrollable model list
        self.scroll_area = ScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(ScrollArea.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.list_container = QWidget(self.scroll_area)
        self.list_container.setObjectName("model_list_container")
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 6, 8)
        self.list_layout.setSpacing(10)
        self.scroll_area.setWidget(self.list_container)
        self.scroll_area.enableTransparentBackground()
        self.list_container.setStyleSheet("#model_list_container { background: transparent; border: none; }")
        outer.addWidget(self.scroll_area, 1)

    def _create_metric_tile(
        self,
        parent: QWidget,
        parent_layout: QHBoxLayout,
    ) -> tuple[CaptionLabel, StrongBodyLabel, CaptionLabel]:
        frame = QFrame(parent)
        frame.setObjectName("model_metric_tile")
        frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(3)

        title = CaptionLabel("", frame)
        value = StrongBodyLabel("-", frame)
        hint = CaptionLabel("", frame)
        hint.setWordWrap(True)

        layout.addWidget(title)
        layout.addWidget(value)
        layout.addWidget(hint)
        parent_layout.addWidget(frame, 1)
        self._metric_frames.append(frame)
        return title, value, hint

    def _populate_category_combo(self) -> None:
        current_data = self.category_combo.currentData() or self._category_filter or "all"
        self.category_combo.blockSignals(True)
        try:
            self.category_combo.clear()
            self.category_combo.addItem(self._t("Model Category All"), userData="all")
            for cat in MODEL_CATEGORIES:
                self.category_combo.addItem(self._t(_CATEGORY_LABEL_KEYS[cat]), userData=cat)
            idx = self.category_combo.findData(current_data)
            self.category_combo.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.category_combo.blockSignals(False)

    # ------------------------------------------------------------------
    # Signal wiring
    # ------------------------------------------------------------------
    def _connect_signals(self) -> None:
        if self.model_manager is not None:
            self.model_manager.models_changed.connect(
                self.refresh, Qt.ConnectionType.QueuedConnection
            )
            self.model_manager.download_started.connect(
                self._on_download_started, Qt.ConnectionType.QueuedConnection
            )
            self.model_manager.download_progress.connect(
                self._on_download_progress, Qt.ConnectionType.QueuedConnection
            )
            self.model_manager.download_finished.connect(
                self._on_download_finished, Qt.ConnectionType.QueuedConnection
            )
            self.model_manager.download_queue_finished.connect(
                self._on_download_queue_finished, Qt.ConnectionType.QueuedConnection
            )
        if self.config_service is not None and hasattr(self.config_service, "config_changed"):
            self.config_service.config_changed.connect(self._on_config_changed)
        if self.state_manager is not None and hasattr(self.state_manager, "is_translating_changed"):
            self.state_manager.is_translating_changed.connect(
                self._on_translating_changed, Qt.ConnectionType.QueuedConnection
            )

    @pyqtSlot(dict)
    def _on_config_changed(self, _config_dict: dict) -> None:
        if self.isVisible():
            self.refresh()

    @pyqtSlot(bool)
    def _on_translating_changed(self, _is_translating: bool) -> None:
        if self.isVisible():
            self.refresh()

    # ------------------------------------------------------------------
    # Refresh & rendering
    # ------------------------------------------------------------------
    @pyqtSlot()
    def refresh(self) -> None:
        if self.model_manager is None:
            return
        config = self.config_service.get_config() if self.config_service is not None else None
        self._snapshot = self.model_manager.scan(config)
        self._update_summary()
        self._rebuild_model_list()

    def _update_summary(self) -> None:
        snap = self._snapshot
        if snap is None:
            return

        total_models = len(snap.entries)
        orphan_count = len(snap.orphans)

        self.metric_disk_title.setText(self._t("Model Metric Total Size"))
        self.metric_disk_value.setText(format_bytes(snap.total_disk_bytes))
        if orphan_count > 0:
            orphan_bytes = sum(o.size_bytes for o in snap.orphans)
            self.metric_disk_hint.setText(
                self._t("Model Metric Orphans Hint", count=orphan_count, size=format_bytes(orphan_bytes))
            )
        else:
            self.metric_disk_hint.setText("models/")

        self.metric_dl_title.setText(self._t("Model Metric Downloaded"))
        self.metric_dl_value.setText(f"{snap.downloaded_count} / {total_models}")
        if snap.partial_count > 0:
            self.metric_dl_hint.setText(self._t("Model Metric Partial Hint", count=snap.partial_count))
        else:
            self.metric_dl_hint.setText(self._t("Model Metric All Complete Hint"))

        self.metric_active_title.setText(self._t("Model Metric Active Settings"))
        missing_count = len(snap.missing_active_ids)
        self.metric_active_value.setText(f"{snap.active_ready_count} / {snap.active_count}")
        if missing_count > 0:
            self.metric_active_hint.setText(self._t("Model Metric Active Missing Hint", count=missing_count))
        else:
            self.metric_active_hint.setText(self._t("Model Metric Active Ready Hint"))

        plan = snap.unused_cleanup_plan
        unused_count = len(plan.model_ids)
        self.metric_unused_title.setText(self._t("Model Metric Unused"))
        self.metric_unused_value.setText(
            format_bytes(plan.reclaimable_bytes) if unused_count > 0 else "0 B"
        )
        if unused_count > 0:
            self.metric_unused_hint.setText(self._t("Model Metric Unused Count Hint", count=unused_count))
        else:
            self.metric_unused_hint.setText(self._t("Model Metric Nothing To Clean Hint"))

        downloading = self.model_manager.is_downloading() if self.model_manager else False
        busy = self.model_manager.is_translation_busy() if self.model_manager else False

        if missing_count > 0:
            self.download_missing_button.setText(
                self._t("Model Download Missing Active Count", count=missing_count)
            )
            self.download_missing_button.setEnabled(True)
        else:
            self.download_missing_button.setText(self._t("Model Download Missing Active"))
            self.download_missing_button.setEnabled(False)

        if unused_count > 0:
            self.clean_unused_button.setText(
                self._t(
                    "Model Clean Unused Button Count",
                    count=unused_count,
                    size=format_bytes(plan.reclaimable_bytes),
                )
            )
            self.clean_unused_button.setEnabled(not downloading and not busy)
        else:
            self.clean_unused_button.setText(self._t("Model Clean Unused Button"))
            self.clean_unused_button.setEnabled(False)

        self.realcugan_bar.setVisible(self._category_filter == "upscaling")
        self.realcugan_download_button.setEnabled(True)

    def _clear_layout(self, layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
            sub_layout = item.layout()
            if sub_layout is not None:
                while sub_layout.count():
                    sub_item = sub_layout.takeAt(0)
                    sub_w = sub_item.widget()
                    if sub_w is not None:
                        sub_w.deleteLater()

    def _matches_filters(self, entry: ModelStatus) -> bool:
        if self._category_filter != "all" and entry.spec.category != self._category_filter:
            return False

        if self._status_filter == "not_downloaded" and entry.status == "downloaded":
            return False
        if self._status_filter == "downloaded" and entry.status not in ("downloaded", "partial"):
            return False
        if self._status_filter == "unused" and (
            entry.in_use or entry.status not in ("downloaded", "partial")
        ):
            return False

        if self._search_text:
            q = self._search_text
            haystack = " ".join(
                (
                    entry.spec.display_name,
                    entry.spec.config_key,
                    entry.spec.model_id,
                    entry.spec.path_summary,
                    self._t(entry.spec.description_key),
                )
            ).lower()
            if q not in haystack:
                return False
        return True

    def _compute_list_render_key(
        self,
        snap: ModelsSnapshot,
        *,
        downloading: bool,
        busy: bool,
    ) -> tuple:
        return (
            self._status_filter,
            self._category_filter,
            self._search_text,
            downloading,
            busy,
            tuple(
                (
                    e.spec.model_id,
                    e.status,
                    e.in_use,
                    e.is_downloading,
                    e.is_queued,
                    e.exclusive_size_bytes,
                    e.shared_size_bytes,
                    e.present_required_count,
                    e.total_required_count,
                    tuple((rk, tuple(sorted(rkw.items()))) for rk, rkw in e.usage_reasons),
                )
                for e in snap.entries
            ),
            tuple((o.rel_path, o.size_bytes) for o in snap.orphans),
        )

    def _rebuild_model_list(self) -> None:
        snap = self._snapshot
        if snap is None:
            self._last_list_render_key = None
            self._clear_layout(self.list_layout)
            self._badge_widgets.clear()
            self._action_buttons_busy.clear()
            return

        downloading = self.model_manager.is_downloading() if self.model_manager else False
        busy = self.model_manager.is_translation_busy() if self.model_manager else False
        render_key = self._compute_list_render_key(snap, downloading=downloading, busy=busy)
        if render_key == self._last_list_render_key:
            return

        self.list_container.setUpdatesEnabled(False)
        try:
            self._rebuild_model_list_inner(snap, downloading=downloading, busy=busy)
            self._last_list_render_key = render_key
        finally:
            self.list_container.setUpdatesEnabled(True)

    def _rebuild_model_list_inner(
        self,
        snap: ModelsSnapshot,
        *,
        downloading: bool,
        busy: bool,
    ) -> None:
        self._clear_layout(self.list_layout)
        self._badge_widgets.clear()
        self._action_buttons_busy.clear()

        filtered = [e for e in snap.entries if self._matches_filters(e)]

        if not filtered and not (self._status_filter == "all" and self._category_filter == "all" and snap.orphans):
            empty_card = CardWidget(self.list_container)
            empty_layout = QVBoxLayout(empty_card)
            empty_layout.setContentsMargins(20, 28, 20, 28)
            empty_label = BodyLabel(self._t("Model List Empty"), empty_card)
            empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_layout.addWidget(empty_label)
            self.list_layout.addWidget(empty_card)
            self.list_layout.addStretch(1)
            return

        # Group by category in canonical order; within each category put active -> downloaded -> not downloaded.
        def _sort_key(e: ModelStatus) -> tuple[int, int, str]:
            active_rank = 0 if e.in_use else 1
            dl_rank = 0 if e.status == "downloaded" else (1 if e.status == "partial" else 2)
            return (active_rank, dl_rank, e.spec.display_name.lower())

        for cat in MODEL_CATEGORIES:
            cat_entries = [e for e in filtered if e.spec.category == cat]
            if not cat_entries:
                continue
            cat_entries.sort(key=_sort_key)

            cat_dl = sum(1 for e in cat_entries if e.status == "downloaded")
            section_row = QHBoxLayout()
            section_row.setContentsMargins(4, 6, 4, 2)
            section_title = StrongBodyLabel(
                f"{self._t(_CATEGORY_LABEL_KEYS[cat])}  ({cat_dl}/{len(cat_entries)})",
                self.list_container,
            )
            section_row.addWidget(section_title)
            section_row.addStretch(1)
            self.list_layout.addLayout(section_row)

            for entry in cat_entries:
                card = self._build_model_card(entry, downloading=downloading, busy=busy)
                self.list_layout.addWidget(card)

        # Orphan / unrecognized files section
        show_orphans = (
            snap.orphans
            and self._status_filter in ("all", "downloaded")
            and self._category_filter == "all"
        )
        if show_orphans:
            matching_orphans = [
                o
                for o in snap.orphans
                if not self._search_text or self._search_text in o.rel_path.lower()
            ]
            if matching_orphans:
                orphan_total = sum(o.size_bytes for o in matching_orphans)
                orphan_header_row = QHBoxLayout()
                orphan_header_row.setContentsMargins(4, 10, 4, 2)
                orphan_title = StrongBodyLabel(
                    self._t(
                        "Model Orphan Section Title",
                        count=len(matching_orphans),
                        size=format_bytes(orphan_total),
                    ),
                    self.list_container,
                )
                orphan_header_row.addWidget(orphan_title)
                orphan_header_row.addStretch(1)
                self.list_layout.addLayout(orphan_header_row)

                orphan_hint = CaptionLabel(self._t("Model Orphan Section Hint"), self.list_container)
                orphan_hint.setWordWrap(True)
                orphan_hint.setContentsMargins(4, 0, 4, 4)
                self.list_layout.addWidget(orphan_hint)

                for orphan in matching_orphans:
                    self.list_layout.addWidget(self._build_orphan_card(orphan, downloading=downloading, busy=busy))

        self.list_layout.addStretch(1)
        self._apply_badge_styles()

    def _create_badge(self, text: str, tone: str, parent: QWidget) -> QLabel:
        badge = QLabel(text, parent)
        badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._badge_widgets.append((badge, tone))
        return badge

    def _build_model_card(self, entry: ModelStatus, *, downloading: bool, busy: bool) -> CardWidget:
        card = CardWidget(self.list_container)
        row = QHBoxLayout(card)
        row.setContentsMargins(16, 12, 16, 12)
        row.setSpacing(14)

        left = QVBoxLayout()
        left.setSpacing(5)

        # Title + key + badges
        top = QHBoxLayout()
        top.setSpacing(8)
        name_label = StrongBodyLabel(entry.spec.display_name, card)
        key_label = CaptionLabel(entry.spec.config_key, card)
        key_label.setFont(monospace_font(9))
        top.addWidget(name_label)
        top.addWidget(key_label)

        if entry.in_use:
            top.addWidget(self._create_badge(self._t("Model Badge In Use"), "accent", card))

        if entry.is_downloading:
            top.addWidget(self._create_badge(self._t("Model Badge Downloading"), "info", card))
        elif entry.is_queued:
            top.addWidget(self._create_badge(self._t("Model Badge Queued"), "info", card))
        elif entry.status == "downloaded":
            size_text = format_bytes(entry.exclusive_size_bytes)
            badge = self._create_badge(
                f"{self._t('Model Badge Downloaded')} · {size_text}",
                "success",
                card,
            )
            if entry.shared_size_bytes > 0:
                badge.setToolTip(
                    self._t(
                        "Model Shared Size Tooltip",
                        exclusive=size_text,
                        shared=format_bytes(entry.shared_size_bytes),
                    )
                )
            top.addWidget(badge)
        elif entry.status == "partial":
            size_text = format_bytes(entry.exclusive_size_bytes)
            top.addWidget(
                self._create_badge(
                    self._t(
                        "Model Badge Partial",
                        present=entry.present_required_count,
                        total=entry.total_required_count,
                        size=size_text,
                    ),
                    "warning",
                    card,
                )
            )
        else:
            top.addWidget(self._create_badge(self._t("Model Badge Not Downloaded"), "muted", card))

        top.addStretch(1)
        left.addLayout(top)

        # Description
        desc_label = CaptionLabel(self._t(entry.spec.description_key), card)
        desc_label.setWordWrap(True)
        left.addWidget(desc_label)

        # Usage reasons (when active in current settings)
        if entry.in_use and entry.usage_reasons:
            reason_texts = [self._t(r_key, **r_kwargs) for r_key, r_kwargs in entry.usage_reasons]
            reason_label = CaptionLabel(
                self._t("Model Usage Reason Prefix", reasons=" / ".join(reason_texts)),
                card,
            )
            reason_label.setWordWrap(True)
            left.addWidget(reason_label)

        # Path + shared files note
        path_parts = [entry.spec.path_summary]
        if entry.spec.shared_files:
            shared_names = ", ".join(os.path.basename(p) for p in entry.spec.shared_files)
            path_parts.append(self._t("Model Shared Files Note", files=shared_names))
        path_label = CaptionLabel("   |   ".join(path_parts), card)
        path_label.setFont(monospace_font(9))
        path_label.setWordWrap(True)
        left.addWidget(path_label)

        row.addLayout(left, 1)

        # Action buttons
        actions = QHBoxLayout()
        actions.setSpacing(8)

        model_id = entry.spec.model_id
        if entry.status != "downloaded":
            dl_text = (
                self._t("Model Action Complete Download")
                if entry.status == "partial"
                else self._t("Model Action Download")
            )
            if entry.in_use:
                dl_btn = PrimaryPushButton(FIF.DOWNLOAD, dl_text, card)
            else:
                dl_btn = PushButton(FIF.DOWNLOAD, dl_text, card)

            if not entry.spec.downloadable:
                dl_btn.setEnabled(False)
                dl_btn.setToolTip(self._t("Model Manual Download Only"))
            elif entry.is_downloading or entry.is_queued:
                dl_btn.setEnabled(False)
            else:
                dl_btn.clicked.connect(lambda _checked=False, mid=model_id: self._on_download_single(mid))
            actions.addWidget(dl_btn)

        if entry.status in ("downloaded", "partial"):
            locate_btn = PushButton(FIF.FOLDER, self._t("Model Action Locate"), card)
            locate_btn.clicked.connect(
                lambda _checked=False, paths=list(entry.existing_paths): self._on_locate_paths(paths)
            )
            actions.addWidget(locate_btn)

            del_btn = PushButton(FIF.DELETE, self._t("Delete"), card)
            del_btn.setEnabled(not downloading and not busy)
            del_btn.clicked.connect(lambda _checked=False, mid=model_id: self._on_delete_single(mid))
            actions.addWidget(del_btn)
            self._action_buttons_busy.append(del_btn)

        row.addLayout(actions)
        return card

    def _build_orphan_card(self, orphan: OrphanEntry, *, downloading: bool, busy: bool) -> CardWidget:
        card = CardWidget(self.list_container)
        row = QHBoxLayout(card)
        row.setContentsMargins(16, 10, 16, 10)
        row.setSpacing(12)

        left = QVBoxLayout()
        left.setSpacing(3)
        name_label = BodyLabel(f"models/{orphan.rel_path}", card)
        name_label.setFont(monospace_font(9))
        name_label.setWordWrap(True)
        size_label = CaptionLabel(format_bytes(orphan.size_bytes), card)
        left.addWidget(name_label)
        left.addWidget(size_label)
        row.addLayout(left, 1)

        locate_btn = PushButton(FIF.FOLDER, self._t("Model Action Locate"), card)
        locate_btn.clicked.connect(
            lambda _checked=False, rel=orphan.rel_path: self._on_locate_paths([rel])
        )
        del_btn = PushButton(FIF.DELETE, self._t("Delete"), card)
        del_btn.setEnabled(not downloading and not busy)
        del_btn.clicked.connect(
            lambda _checked=False, rel=orphan.rel_path, sz=orphan.size_bytes: self._on_delete_orphan(rel, sz)
        )
        row.addWidget(locate_btn)
        row.addWidget(del_btn)
        return card

    # ------------------------------------------------------------------
    # Filter slots
    # ------------------------------------------------------------------
    def _on_status_filter_changed(self, route_key: str) -> None:
        self._status_filter = route_key or "all"
        self._rebuild_model_list()

    def _on_category_filter_changed(self, index: int) -> None:
        data = self.category_combo.itemData(index)
        self._category_filter = str(data or "all")
        self.realcugan_bar.setVisible(self._category_filter == "upscaling")
        self._rebuild_model_list()

    def _on_search_changed(self, text: str) -> None:
        self._search_text = str(text or "").strip().lower()
        self._rebuild_model_list()

    # ------------------------------------------------------------------
    # User actions
    # ------------------------------------------------------------------
    def _on_open_models_dir(self) -> None:
        if self.model_manager is None:
            return
        models_root = self.model_manager.get_models_root()
        os.makedirs(models_root, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(models_root))

    def _on_locate_paths(self, rel_paths: List[str]) -> None:
        if self.model_manager is None:
            return
        models_root = self.model_manager.get_models_root()
        target_dir = models_root
        for rel in rel_paths:
            candidate = os.path.normpath(os.path.join(models_root, *rel.split("/")))
            if os.path.isdir(candidate):
                target_dir = candidate
                break
            if os.path.isfile(candidate):
                target_dir = os.path.dirname(candidate)
                break
        os.makedirs(target_dir, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(target_dir))

    def _on_download_single(self, model_id: str) -> None:
        if self.model_manager is None:
            return
        self.model_manager.enqueue_downloads([model_id])

    def _on_download_realcugan_variant(self) -> None:
        if self.model_manager is None:
            return
        variant = self.realcugan_variant_combo.currentData()
        if not variant:
            return
        self.model_manager.enqueue_downloads([f"upscaler:realcugan:{variant}"])

    def _on_download_missing_active(self) -> None:
        if self.model_manager is None or self._snapshot is None:
            return
        missing = list(self._snapshot.missing_active_ids)
        if not missing:
            return
        self.model_manager.enqueue_downloads(missing)

    def _on_cancel_download(self) -> None:
        if self.model_manager is None:
            return
        self.cancel_download_button.setEnabled(False)
        self.model_manager.cancel_downloads()

    def _ensure_can_delete(self) -> bool:
        if self.model_manager is None:
            return False
        if self.model_manager.is_translation_busy():
            InfoBar.warning(
                title=self._t("Model Management"),
                content=self._t("Model Delete Blocked Busy"),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=4000,
                parent=self,
            )
            return False
        if self.model_manager.is_downloading():
            InfoBar.warning(
                title=self._t("Model Management"),
                content=self._t("Model Delete Blocked Downloading"),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=4000,
                parent=self,
            )
            return False
        return True

    def _on_delete_single(self, model_id: str) -> None:
        if not self._ensure_can_delete() or self.model_manager is None:
            return
        config = self.config_service.get_config() if self.config_service is not None else None
        snapshot = self.model_manager.scan(config)
        entry = next((e for e in snapshot.entries if e.spec.model_id == model_id), None)
        if entry is None:
            return

        plan = self.model_manager.plan_single_delete(model_id, config)
        if not plan.files_to_delete and not plan.dirs_to_delete:
            shared_text = ", ".join(plan.protected_shared_files) or entry.spec.path_summary
            InfoBar.warning(
                title=self._t("Model Delete Shared Protected Title"),
                content=self._t("Model Delete Shared Protected Message", files=shared_text),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=5000,
                parent=self,
            )
            return

        lines = [
            self._t(
                "Model Delete Single Confirm Body",
                name=entry.spec.display_name,
                size=format_bytes(plan.reclaimable_bytes),
            )
        ]
        if entry.in_use:
            lines.append("")
            lines.append(self._t("Model Delete Active Warning"))
        if plan.protected_shared_files:
            shared_lines = "\n".join(f"  - {p}" for p in plan.protected_shared_files)
            lines.append("")
            lines.append(
                self._t(
                    "Model Delete Shared Kept Note",
                    files=shared_lines,
                )
            )

        reply = show_error_dialog(
            self,
            self._t("Model Delete Confirm Title"),
            "",
            "\n".join(lines),
            icon=QMessageBox.Icon.Question,
            buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            default_button=QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        try:
            result = self.model_manager.delete_model(model_id, config)
        except Exception as exc:
            InfoBar.error(
                title=self._t("Error"),
                content=str(exc),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=5000,
                parent=self,
            )
            return

        self._show_delete_feedback(result.freed_bytes, len(result.deleted_model_ids), result.failed_paths)

    def _on_clean_unused_clicked(self) -> None:
        if not self._ensure_can_delete() or self.model_manager is None:
            return
        config = self.config_service.get_config() if self.config_service is not None else None
        plan: CleanupPlan = self.model_manager.plan_unused_cleanup(config)
        if not plan.model_ids or (not plan.files_to_delete and not plan.dirs_to_delete):
            InfoBar.info(
                title=self._t("Model Management"),
                content=self._t("Model Nothing Unused To Clean"),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=3500,
                parent=self,
            )
            return

        model_lines = [
            f"  - {name} ({format_bytes(plan.model_reclaim_bytes.get(mid, 0))})"
            for mid, name in zip(plan.model_ids, plan.model_names)
        ]
        header_block = (
            self._t(
                "Model Clean Unused Confirm Header",
                count=len(plan.model_ids),
                size=format_bytes(plan.reclaimable_bytes),
            )
            + "\n"
            + "\n".join(model_lines)
        )
        details_parts = [header_block]
        if plan.protected_shared_files:
            shared_lines = "\n".join(f"  - {p}" for p in plan.protected_shared_files)
            details_parts.append(
                self._t(
                    "Model Delete Shared Kept Note",
                    files=shared_lines,
                )
            )
        details_parts.append(self._t("Model Clean Unused Confirm Footer"))

        reply = show_error_dialog(
            self,
            self._t("Model Clean Unused Confirm Title"),
            "",
            "\n\n".join(details_parts),
            icon=QMessageBox.Icon.Question,
            buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            default_button=QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        try:
            result = self.model_manager.delete_unused_models(config)
        except Exception as exc:
            InfoBar.error(
                title=self._t("Error"),
                content=str(exc),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=5000,
                parent=self,
            )
            return

        self._show_delete_feedback(result.freed_bytes, len(result.deleted_model_ids), result.failed_paths)

    def _on_delete_orphan(self, rel_path: str, size_bytes: int) -> None:
        if not self._ensure_can_delete() or self.model_manager is None:
            return
        reply = show_error_dialog(
            self,
            self._t("Model Delete Confirm Title"),
            "",
            self._t(
                "Model Delete Orphan Confirm Body",
                path=f"models/{rel_path}",
                size=format_bytes(size_bytes),
            ),
            icon=QMessageBox.Icon.Question,
            buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            default_button=QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            freed = self.model_manager.delete_orphan_path(rel_path)
            InfoBar.success(
                title=self._t("Model Management"),
                content=self._t("Model Delete Orphan Success", size=format_bytes(freed)),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=3500,
                parent=self,
            )
        except Exception as exc:
            InfoBar.error(
                title=self._t("Error"),
                content=str(exc),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=5000,
                parent=self,
            )

    def _show_delete_feedback(
        self,
        freed_bytes: int,
        deleted_count: int,
        failed_paths: List[tuple[str, str]],
    ) -> None:
        if failed_paths:
            failed_text = "; ".join(f"{p}: {err}" for p, err in failed_paths[:3])
            InfoBar.warning(
                title=self._t("Model Management"),
                content=self._t(
                    "Model Delete Partial Failed",
                    size=format_bytes(freed_bytes),
                    error=failed_text,
                ),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=6000,
                parent=self,
            )
        else:
            InfoBar.success(
                title=self._t("Model Management"),
                content=self._t(
                    "Model Delete Success",
                    count=deleted_count,
                    size=format_bytes(freed_bytes),
                ),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=4000,
                parent=self,
            )

    # ------------------------------------------------------------------
    # Download progress slots
    # ------------------------------------------------------------------
    @pyqtSlot(str, str, int, int)
    def _on_download_started(self, model_id: str, display_name: str, pos: int, total: int) -> None:
        self._active_dl_model_id = model_id
        self._active_dl_name = display_name
        self._active_dl_pos = pos
        self._active_dl_total = total

        self.download_card.show()
        self.cancel_download_button.setEnabled(True)
        self.download_title_label.setText(
            self._t("Model Download Progress Title", name=display_name, pos=pos, total=total)
        )
        self.download_detail_label.setText(self._t("Model Download Preparing"))
        self.download_progress_bar.hide()
        self.download_indeterminate_bar.show()

    @pyqtSlot(str, str, str, int, int, float)
    def _on_download_progress(
        self,
        model_id: str,
        stage: str,
        filename: str,
        downloaded: int,
        total: int,
        speed_bps: float,
    ) -> None:
        if model_id != self._active_dl_model_id:
            return
        if stage == "verifying":
            self.download_progress_bar.hide()
            self.download_indeterminate_bar.show()
            self.download_detail_label.setText(self._t("Model Download Verifying", file=filename))
            return
        if stage == "extracting":
            self.download_progress_bar.hide()
            self.download_indeterminate_bar.show()
            self.download_detail_label.setText(self._t("Model Download Extracting", file=filename))
            return

        if total > 0:
            self.download_indeterminate_bar.hide()
            self.download_progress_bar.show()
            ratio = min(max(downloaded / float(total), 0.0), 1.0)
            self.download_progress_bar.setValue(int(round(ratio * 1000)))
            pct = int(round(ratio * 100))
            parts = [filename, f"{format_bytes(downloaded)} / {format_bytes(total)} ({pct}%)"]
            if speed_bps > 0:
                parts.append(f"{format_bytes(int(speed_bps))}/s")
            self.download_detail_label.setText(" · ".join(parts))
        else:
            self.download_progress_bar.hide()
            self.download_indeterminate_bar.show()
            parts = [filename]
            if downloaded > 0:
                parts.append(format_bytes(downloaded))
            if speed_bps > 0:
                parts.append(f"{format_bytes(int(speed_bps))}/s")
            self.download_detail_label.setText(" · ".join(parts))

    @pyqtSlot(str, bool, str)
    def _on_download_finished(self, model_id: str, success: bool, message: str) -> None:
        if success:
            return
        if message == "cancelled":
            return
        display_name = (
            self.model_manager._display_name_for_id(model_id)
            if self.model_manager is not None
            else model_id
        )
        InfoBar.error(
            title=self._t("Model Download Failed Title"),
            content=self._t("Model Download Failed Message", name=display_name, error=message),
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP,
            duration=6000,
            parent=self,
        )

    @pyqtSlot(int, int, bool)
    def _on_download_queue_finished(self, succeeded: int, failed: int, cancelled: bool) -> None:
        self._active_dl_model_id = ""
        self.download_card.hide()
        self.download_progress_bar.setValue(0)
        if cancelled:
            InfoBar.info(
                title=self._t("Model Management"),
                content=self._t("Model Download Cancelled"),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=3500,
                parent=self,
            )
        elif succeeded > 0 and failed == 0:
            InfoBar.success(
                title=self._t("Model Management"),
                content=self._t("Model Download Batch Success", count=succeeded),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=4000,
                parent=self,
            )

    # ------------------------------------------------------------------
    # Theme, i18n, and shutdown
    # ------------------------------------------------------------------
    def _apply_badge_styles(self) -> None:
        dark = isDarkTheme()
        palettes = {
            "accent": (
                "background-color: rgba(0, 159, 170, 0.22); color: #5ce1e6; border: 1px solid rgba(92, 225, 230, 0.45);"
                if dark
                else "background-color: rgba(0, 120, 212, 0.12); color: #005a9e; border: 1px solid rgba(0, 120, 212, 0.35);"
            ),
            "success": (
                "background-color: rgba(46, 204, 113, 0.18); color: #6ee7b7; border: 1px solid rgba(110, 231, 183, 0.40);"
                if dark
                else "background-color: rgba(16, 124, 16, 0.10); color: #107c10; border: 1px solid rgba(16, 124, 16, 0.30);"
            ),
            "warning": (
                "background-color: rgba(243, 156, 18, 0.20); color: #fbbf24; border: 1px solid rgba(251, 191, 36, 0.45);"
                if dark
                else "background-color: rgba(216, 132, 0, 0.12); color: #9a5b00; border: 1px solid rgba(216, 132, 0, 0.38);"
            ),
            "info": (
                "background-color: rgba(59, 130, 246, 0.22); color: #93c5fd; border: 1px solid rgba(147, 197, 253, 0.45);"
                if dark
                else "background-color: rgba(37, 99, 235, 0.10); color: #1d4ed8; border: 1px solid rgba(37, 99, 235, 0.30);"
            ),
            "muted": (
                "background-color: rgba(255, 255, 255, 0.06); color: rgba(255, 255, 255, 0.65); border: 1px solid rgba(255, 255, 255, 0.14);"
                if dark
                else "background-color: rgba(0, 0, 0, 0.05); color: rgba(0, 0, 0, 0.60); border: 1px solid rgba(0, 0, 0, 0.12);"
            ),
        }
        base = "padding: 2px 8px; border-radius: 10px; font-size: 11px; font-weight: 600;"
        for badge, tone in list(self._badge_widgets):
            try:
                badge.setStyleSheet(f"QLabel {{ {base} {palettes.get(tone, palettes['muted'])} }}")
            except RuntimeError:
                pass

    def apply_theme(self) -> None:
        dark = isDarkTheme()
        tile_style = (
            "#model_metric_tile { background-color: rgba(255, 255, 255, 0.04); "
            "border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 8px; }"
            if dark
            else "#model_metric_tile { background-color: rgba(0, 0, 0, 0.025); "
            "border: 1px solid rgba(0, 0, 0, 0.06); border-radius: 8px; }"
        )
        for frame in self._metric_frames:
            frame.setStyleSheet(tile_style)
        self._apply_badge_styles()

    def refresh_ui_texts(self) -> None:
        self.title_label.setText(self._t("Model Management"))
        self.subtitle_label.setText(self._t("Model Manager Subtitle"))
        self.open_dir_button.setText(self._t("Model Open Directory"))
        self.refresh_button.setText(self._t("Refresh"))
        self.cancel_download_button.setText(self._t("Cancel"))
        self.status_segment.setItemText("all", self._t("Model Filter All"))
        self.status_segment.setItemText("not_downloaded", self._t("Model Filter Not Downloaded"))
        self.status_segment.setItemText("downloaded", self._t("Model Filter Downloaded"))
        self.status_segment.setItemText("unused", self._t("Model Filter Unused"))
        self.status_segment.adjustSize()
        self.status_segment.update()
        self._populate_category_combo()
        self.search_input.setPlaceholderText(self._t("Model Search Placeholder"))
        self.realcugan_bar_label.setText(self._t("Model RealCUGAN Picker Label"))
        self.realcugan_download_button.setText(self._t("Model Download Selected Variant"))
        self._last_list_render_key = None
        if self.isVisible():
            self.refresh()

    def shutdown(self) -> None:
        if self.model_manager is not None:
            for sig, slot in (
                (self.model_manager.models_changed, self.refresh),
                (self.model_manager.download_started, self._on_download_started),
                (self.model_manager.download_progress, self._on_download_progress),
                (self.model_manager.download_finished, self._on_download_finished),
                (self.model_manager.download_queue_finished, self._on_download_queue_finished),
            ):
                try:
                    sig.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
            self.model_manager.shutdown()
        if self.config_service is not None and hasattr(self.config_service, "config_changed"):
            try:
                self.config_service.config_changed.disconnect(self._on_config_changed)
            except (TypeError, RuntimeError):
                pass
        if self.state_manager is not None and hasattr(self.state_manager, "is_translating_changed"):
            try:
                self.state_manager.is_translating_changed.disconnect(self._on_translating_changed)
            except (TypeError, RuntimeError):
                pass


def create_model_manager_page(self) -> QWidget:
    """Create the Local Model Management Fluent page and bind it to MainView."""
    panel = ModelManagerPagePanel(
        controller=self.controller,
        t_func=self._t,
    )
    self.model_manager_panel = panel
    return panel
