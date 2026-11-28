"""Summary dialog for replacing several dropped files at once."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QMouseEvent, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from models.texture_replace_options import TextureReplaceOptions
from utilities.replace_matcher import FileMatch, MatchStatus, ReplaceTarget

_COL_CHECK, _COL_FILE, _COL_TARGET, _COL_STATUS = range(4)
_HEADERS = ["", "File", "Replace object", "Status"]
_PLACEHOLDER = "Select object..."
_CHECK_SIZE = 16
_CHECK_COLUMN_WIDTH = 30
_TARGET_PATH_ID_ROLE = Qt.ItemDataRole.UserRole + 1
_TARGET_CONTAINER_ROLE = Qt.ItemDataRole.UserRole + 2

_MATCHED_TEXT = "Matched by name"
_NO_MATCH_TEXT = "No match - choose one"
_SKIPPED_TEXT = "Skipped"
_DUPLICATE_TEXT = "Same object chosen twice"
_MANUAL_TEXT = "Chosen manually"
# Status shown while a row has no object chosen; a matched row the user
# cleared falls back to the no-match wording via .get().
_STATUS_TEXT = {
    MatchStatus.AMBIGUOUS: "Same name - choose one",
    MatchStatus.NO_MATCH: _NO_MATCH_TEXT,
}

TextureOptionsChooser = Callable[
    [str, ReplaceTarget | None], TextureReplaceOptions | None
]


class _ReplaceTargetCombo(QComboBox):
    def __init__(self):
        super().__init__()
        self.view().setMinimumWidth(520)
        self.setItemDelegate(_ReplaceTargetDelegate(self))

    def wheelEvent(self, event):
        event.ignore()


class _ReplaceTargetDelegate(QStyledItemDelegate):
    @staticmethod
    def _fonts(font):
        heading = QFont(font)
        heading.setBold(True)
        detail = QFont(font)
        if detail.pointSizeF() > 0:
            detail.setPointSizeF(detail.pointSizeF() * 0.85)
        else:
            detail.setPixelSize(max(1, round(detail.pixelSize() * 0.85)))
        return heading, detail

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        if index.data(_TARGET_PATH_ID_ROLE):
            heading, detail = self._fonts(option.font)
            size.setHeight(QFontMetrics(heading).height() + QFontMetrics(detail).height() + 8)
        return size

    def paint(self, painter, option, index):
        path_id = index.data(_TARGET_PATH_ID_ROLE)
        if not path_id:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        title, opt.text = opt.text, ""
        opt.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        heading, detail = self._fonts(opt.font)
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        rect = opt.rect.adjusted(8, 4, -8, -4)
        heading_metrics, detail_metrics = QFontMetrics(heading), QFontMetrics(detail)
        path_id = detail_metrics.elidedText(path_id, Qt.TextElideMode.ElideMiddle, max(0, rect.width()))
        path_width = detail_metrics.horizontalAdvance(path_id)
        title_width = max(0, rect.width() - path_width - 12)
        baseline = rect.y() + heading_metrics.ascent()
        primary = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        secondary = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.PlaceholderText
        painter.save()
        painter.setFont(heading)
        painter.setPen(opt.palette.color(primary))
        painter.drawText(rect.x(), baseline, heading_metrics.elidedText(title, Qt.TextElideMode.ElideRight, title_width))
        painter.setFont(detail)
        painter.setPen(opt.palette.color(secondary))
        painter.drawText(rect.x() + rect.width() - path_width, baseline, path_id)
        container = detail_metrics.elidedText(
            index.data(_TARGET_CONTAINER_ROLE) or "", Qt.TextElideMode.ElideMiddle, rect.width()
        )
        painter.drawText(rect.x(), rect.y() + heading_metrics.height() + detail_metrics.ascent(), container)
        painter.restore()


class _ClickCell(QWidget):
    """Cell host where a click anywhere toggles its checkbox."""

    def __init__(self, check: QCheckBox) -> None:
        super().__init__()
        self._check = check

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._check.toggle()
        super().mouseReleaseEvent(event)


class BatchReplaceDialog(QDialog):
    def __init__(
        self,
        matches: list[FileMatch],
        targets: list[ReplaceTarget],
        choose_texture_options: TextureOptionsChooser | None,
        parent: QWidget | None = None,
        *,
        title: str | None = None,
        source_labels: dict[str, str] | None = None,
        outline_targets: dict[int, int] | None = None,
        outline_rows: dict[int, int] | None = None,
    ) -> None:
        super().__init__(parent)
        self._targets = {target.index: target for target in targets}
        self._choose_texture_options = choose_texture_options
        self._matches = matches
        self._source_labels = source_labels
        self._texture_options: TextureReplaceOptions | None = None
        self._combos: list[QComboBox] = []
        self._checks: list[QCheckBox] = []

        self.setWindowTitle(title or f"Replace {len(matches)} files")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setMinimumSize(780, 320)
        self.resize(780, 520)

        self.table = QTableWidget(len(matches), len(_HEADERS), self)
        self.table.setHorizontalHeaderLabels(
            _HEADERS if source_labels is None else ["", "GLB mesh", "Unity mesh", "Status"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(_COL_CHECK, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_CHECK, _CHECK_COLUMN_WIDTH)
        header.setSectionResizeMode(_COL_FILE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_COL_TARGET, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_COL_STATUS, QHeaderView.ResizeMode.Fixed)
        status_texts = ("Status", _MATCHED_TEXT, _SKIPPED_TEXT, _DUPLICATE_TEXT, _MANUAL_TEXT, *_STATUS_TEXT.values())
        width = max(self.table.fontMetrics().horizontalAdvance(text) for text in status_texts)
        self.table.setColumnWidth(_COL_STATUS, width + 24)

        for row, match in enumerate(matches):
            self._build_row(row, match)

        self.texture_options_button = QPushButton("Texture Options...")
        self.texture_options_button.clicked.connect(self._on_texture_options)
        self.texture_options_button.setVisible(
            choose_texture_options is not None and any(match.kind == "Texture2D" for match in matches)
        )
        self.hint_label = QLabel("")
        self.hint_label.setWordWrap(True)
        self.cancel_button = QPushButton("Cancel")
        self.replace_button = QPushButton("Replace")
        self.replace_button.setDefault(True)
        self.cancel_button.clicked.connect(self.reject)
        self.replace_button.clicked.connect(self.accept)

        buttons = QHBoxLayout()
        buttons.addWidget(self.texture_options_button)
        select_all = QPushButton("Select All")
        select_none = QPushButton("Clear Selection")
        for button in (select_all, select_none):
            button.setStyleSheet("QPushButton { padding: 3px 8px; min-width: 0; }")
        select_all.clicked.connect(lambda: self._set_all_checked(True))
        select_none.clicked.connect(lambda: self._set_all_checked(False))
        selection = QHBoxLayout()
        selection.addWidget(select_all)
        selection.addWidget(select_none)
        selection.addStretch(1)
        buttons.addWidget(self.hint_label, 1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.replace_button)

        layout = QVBoxLayout(self)
        layout.addLayout(selection)
        layout.addWidget(self.table, 1)
        layout.addLayout(buttons)
        outline_targets = outline_targets or {}
        for base, outline in (outline_rows or {}).items():
            self._checks[base].toggled.connect(
                lambda _checked, base=base, outline=outline: self._sync_outline(base, outline, outline_targets)
            )
            self._combos[base].currentIndexChanged.connect(
                lambda _index, base=base, outline=outline: self._sync_outline(base, outline, outline_targets)
            )
            self._sync_outline(base, outline, outline_targets)
        self._refresh()

    def _build_row(self, row: int, match: FileMatch) -> None:
        # A real QCheckBox picks up the app's QCheckBox theme; item check
        # indicators do not.
        check = QCheckBox()
        check.setChecked(True)
        # The theme reserves 6px of label spacing, which skews a text-less box.
        check.setStyleSheet(
            "QCheckBox { spacing: 0px; }"
            f"QCheckBox::indicator {{ width: {_CHECK_SIZE}px; height: {_CHECK_SIZE}px; }}"
        )
        check.toggled.connect(lambda _checked: self._refresh())
        host = _ClickCell(check)
        host_layout = QHBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.addWidget(check, 0, Qt.AlignmentFlag.AlignCenter)
        self.table.setCellWidget(row, _COL_CHECK, host)
        self._checks.append(check)

        if self._source_labels is None:
            label = Path(match.file_path).name
            tooltip = match.file_path
        else:
            label = tooltip = self._source_labels[match.file_path]
        name = QTableWidgetItem(label)
        name.setToolTip(tooltip)
        name.setFlags(Qt.ItemFlag.ItemIsEnabled)
        self.table.setItem(row, _COL_FILE, name)

        combo = _ReplaceTargetCombo()
        combo.addItem(_PLACEHOLDER, None)
        for target in self._targets.values():
            if target.kind == match.kind:
                display_name = target.name or "(unnamed)"
                path_id = target.path_id
                combo.addItem(display_name, target.index)
                index = combo.count() - 1
                combo.setItemData(index, path_id, _TARGET_PATH_ID_ROLE)
                combo.setItemData(index, target.container, _TARGET_CONTAINER_ROLE)
                tooltip = f"{display_name}    {path_id}"
                if target.container:
                    tooltip += f"\n{target.container}"
                combo.setItemData(index, tooltip, Qt.ItemDataRole.ToolTipRole)
        if match.target_index is not None:
            combo.setCurrentIndex(combo.findData(match.target_index))
        combo.currentIndexChanged.connect(lambda _index: self._refresh())
        self.table.setCellWidget(row, _COL_TARGET, combo)
        self._combos.append(combo)

        status = QTableWidgetItem("")
        status.setFlags(Qt.ItemFlag.ItemIsEnabled)
        status.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        for column in (_COL_CHECK, _COL_TARGET):
            background = QTableWidgetItem()
            background.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(row, column, background)
        self.table.setItem(row, _COL_STATUS, status)

    def _is_checked(self, row: int) -> bool:
        return self._checks[row].isChecked()

    def _sync_outline(self, base, outline, outline_targets):
        target = outline_targets.get(self._combos[base].currentData())
        combo = self._combos[outline]
        combo.setCurrentIndex(0 if target is None else combo.findData(target))
        self.table.setRowHidden(outline, target is None)
        self._checks[outline].setChecked(target is not None and self._is_checked(base))
        self._refresh()

    def _set_all_checked(self, checked: bool) -> None:
        for row, check in enumerate(self._checks):
            previous = check.blockSignals(True)
            check.setChecked(checked and not self.table.isRowHidden(row))
            check.blockSignals(previous)
        self._refresh()

    def _refresh(self) -> None:
        checked_rows = [row for row in range(len(self._matches)) if self._is_checked(row)]
        chosen = Counter(
            self._combos[row].currentData()
            for row in checked_rows
            if self._combos[row].currentData() is not None
        )
        valid = bool(checked_rows)
        self.table.ensurePolished()
        palette = self.table.palette()
        dark = palette.color(QPalette.ColorRole.Base).lightness() < 128
        for row, match in enumerate(self._matches):
            target_index = self._combos[row].currentData()
            problem = False
            if not self._is_checked(row):
                text = _SKIPPED_TEXT
                color = palette.color(QPalette.ColorRole.PlaceholderText)
                background = "#343434" if dark else "#eeeeee"
            elif target_index is None:
                text = _STATUS_TEXT.get(match.status, _NO_MATCH_TEXT)
                color = QColor("#f2bb58" if dark else "#885700")
                background = "#3d311d" if dark else "#fff2d7"
                problem = True
            elif chosen[target_index] > 1:
                text = _DUPLICATE_TEXT
                color = QColor("#ff9292" if dark else "#ad2828")
                background = "#442728" if dark else "#fde6e6"
                problem = True
            elif target_index == match.target_index:
                text = _MATCHED_TEXT
                color = QColor("#87d49b" if dark else "#23733b")
                background = "#23392a" if dark else "#e5f4e9"
            else:
                text = _MANUAL_TEXT
                color = QColor("#8ec6ff" if dark else "#2466a8")
                background = "#24364a" if dark else "#e6f0fb"
            item = self.table.item(row, _COL_STATUS)
            item.setText(text)
            valid = valid and not problem
            item.setForeground(QBrush(color))
            brush = QBrush(QColor(background))
            item.setBackground(brush)
            for column in (_COL_CHECK, _COL_FILE, _COL_TARGET):
                self.table.item(row, column).setBackground(brush if problem else QBrush())
        self.replace_button.setText(f"Replace {len(checked_rows)}")
        self.replace_button.setEnabled(valid)
        self.hint_label.setText(
            "" if valid or not checked_rows else "Resolve the rows marked in Status"
        )

    def _on_texture_options(self) -> None:
        if self._choose_texture_options is None:
            return
        for row, match in enumerate(self._matches):
            if match.kind != "Texture2D" or not self._is_checked(row):
                continue
            index = self._combos[row].currentData()
            target = self._targets.get(index) if index is not None else None
            options = self._choose_texture_options(match.file_path, target)
            if options is not None:
                self._texture_options = options
            return

    def texture_options(self) -> TextureReplaceOptions | None:
        return self._texture_options

    def selected_jobs(self) -> list[tuple[str, ReplaceTarget]]:
        jobs: list[tuple[str, ReplaceTarget]] = []
        for row, match in enumerate(self._matches):
            index = self._combos[row].currentData()
            if self._is_checked(row) and index is not None:
                jobs.append((match.file_path, self._targets[index]))
        return jobs
