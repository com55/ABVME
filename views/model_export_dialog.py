"""Choose a model hierarchy and inspect its mesh before exporting."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel, QListWidget, QSizePolicy, QVBoxLayout,
)

from models.model_export_preview import preview_model
from views.components.mesh_raster import mesh_thumbnail


class _DetailLabel(QLabel):
    def __init__(self):
        super().__init__()
        self._value = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def set_value(self, value):
        self._value = value
        self._update_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_text()

    def _update_text(self):
        text = self.fontMetrics().elidedText(
            self._value, Qt.TextElideMode.ElideMiddle, self.contentsRect().width()
        )
        self.setText(text)
        self.setToolTip(self._value if text != self._value else "")


class ModelExportDialog(QDialog):
    def __init__(self, models, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export Model")
        self.resize(800, 520)
        self.models = models
        self._previews = {}

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Select a model to export as GLB"))
        content = QHBoxLayout()
        layout.addLayout(content, 1)

        self.model_list = QListWidget()
        for name, root, source_path in models:
            self.model_list.addItem(name)
            item = self.model_list.item(self.model_list.count() - 1)
            item.setToolTip(f"{name}\n{source_path or 'Unknown bundle'}\nPath ID: {root.path_id}")
        content.addWidget(self.model_list, 2)

        details = QVBoxLayout()
        content.addLayout(details, 3)
        self.heading = _DetailLabel()
        font = self.heading.font()
        font.setBold(True)
        self.heading.setFont(font)
        details.addWidget(self.heading)
        metadata = QGridLayout()
        metadata.setColumnStretch(2, 1)
        details.addLayout(metadata)
        self.source = _DetailLabel()
        self.path_id = _DetailLabel()
        self.mesh_count = _DetailLabel()
        self.preview_label = _DetailLabel()
        for row, (title, value) in enumerate((
            ("Source bundle", self.source),
            ("Path ID", self.path_id),
            ("Meshes", self.mesh_count),
            ("Preview mesh", self.preview_label),
        )):
            metadata.addWidget(QLabel(title), row, 0)
            metadata.addWidget(QLabel(":"), row, 1)
            metadata.addWidget(value, row, 2)
        self.thumbnail = QLabel()
        self.thumbnail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumbnail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.thumbnail.setMinimumSize(340, 260)
        details.addWidget(self.thumbnail, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Continue…")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.model_list.currentRowChanged.connect(self._update_preview)
        self.model_list.setCurrentRow(0)
        self.model_list.setFocus()

    def selected_model(self):
        return self.models[self.model_list.currentRow()]

    def _update_preview(self, row):
        if row < 0:
            return
        name, root, source_path = self.models[row]
        self.heading.set_value(name)
        bundle = Path(source_path).name if source_path else "Unknown bundle"
        self.source.set_value(bundle)
        self.path_id.set_value(str(root.path_id))
        if row not in self._previews:
            count, mesh_name, mesh = preview_model(root)
            image = mesh_thumbnail(mesh) if mesh is not None else None
            self._previews[row] = count, mesh_name, image

        count, mesh_name, image = self._previews[row]
        self.mesh_count.set_value(str(count))
        self.preview_label.set_value((mesh_name or "Unnamed mesh") if image is not None else "—")
        if image is None:
            self.thumbnail.setText("No mesh preview available")
        else:
            self.thumbnail.setPixmap(image)
