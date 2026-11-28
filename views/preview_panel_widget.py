"""
Preview Panel Widget - View component for displaying asset previews
"""

import logging
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QStackedWidget, QTextEdit, QPlainTextEdit, QLabel, QTabWidget
)
from PIL.Image import Image

from views.components.photoviewer import PhotoViewer
from views.components.mesh_viewer import MeshViewer
from models import AssetInfo
from models.audio_preview import AudioPreview
from models.mesh_preview import MeshPreview

log = logging.getLogger("ABVME")

class PreviewPanelWidget(QWidget):
    """
    Widget for displaying asset previews
    Supports Image, Text, and Placeholder views
    """
    
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._dump_asset: AssetInfo | None = None
        self._audio_player = None
        self._setup_ui()
        
    def _setup_ui(self):
        """Setup UI components"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        # Create tab widget as main container
        self.tab_widget = QTabWidget()
        self.tab_widget.setTabPosition(QTabWidget.TabPosition.North)
        
        # ===== Tab 1: Preview =====
        # Create stacked widget for different preview types
        self.stack = QStackedWidget()
        self.stack.setStyleSheet(
            "QStackedWidget {"
            " border: 1px solid #616161;"
            " border-radius: 4px;"
            " background-color: #1f1f1f;"
            "}"
        )
        
        # 1. Image Viewer (for Texture2D)
        self.image_viewer = PhotoViewer(self.stack)
        
        # 2. Text Editor (for TextAsset)
        self.text_editor = QTextEdit(self.stack)
        self.text_editor.setReadOnly(True)
        
        # 3. Placeholder (for Mesh/Unsupported)
        self.placeholder = QLabel("Preview not available")
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setWordWrap(True)
        
        # Add widgets to stack
        self.image_index = self.stack.addWidget(self.image_viewer)
        self.text_index = self.stack.addWidget(self.text_editor)
        self.placeholder_index = self.stack.addWidget(self.placeholder)
        
        # Install the OpenGL widget before the top-level window is shown so Qt
        # does not have to recreate the window surface on the first mesh preview.
        self._mesh_viewer = MeshViewer(self.stack)
        self.stack.addWidget(self._mesh_viewer)

        # Initialize with placeholder
        self.stack.setCurrentIndex(self.placeholder_index)
        
        # Add Preview tab
        self.preview_tab_index = self.tab_widget.addTab(self.stack, "Preview")
        
        # ===== Tab 2: Dump (parsed object text) =====
        self.dump_editor = QPlainTextEdit()
        self.dump_editor.setReadOnly(True)
        self.dump_editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.dump_editor.setPlaceholderText(
            "Select an asset, then open this tab to load parsed data."
        )
        self.dump_tab_index = self.tab_widget.addTab(self.dump_editor, "Dump")
        self.tab_widget.currentChanged.connect(self._on_tab_changed)
        
        layout.addWidget(self.tab_widget)
        
    def show_placeholder(self, message: str = "Select an asset from the list to view its preview."):
        """Show placeholder with message and clear dump editor (for no asset selected)"""
        self._dump_asset = None
        self._clear_audio()
        self._show_preview_placeholder(message)
        self.dump_editor.clear()
        
    def _show_preview_placeholder(self, message: str):
        """Show placeholder in Preview tab only (keeps dump editor content)"""
        self.placeholder.setText(message)
        self.stack.setCurrentIndex(self.placeholder_index)

    def _clear_audio(self) -> None:
        if self._audio_player is not None:
            self._audio_player.clear()

    def _on_tab_changed(self, index: int) -> None:
        if index == self.dump_tab_index:
            if self._audio_player is not None:
                self._audio_player.player.pause()
            self._fill_dump()

    def _fill_dump(self) -> None:
        if self._dump_asset is None:
            self.dump_editor.clear()
            return
        try:
            self.dump_editor.setPlainText(self._dump_asset.get_dump_text())
        except Exception as exc:
            self.dump_editor.setPlainText(f"Dump is unavailable.\n{exc}")
        
    def show_asset_preview(self, asset: AssetInfo):
        """
        Show preview for given asset
        
        Args:
            asset: AssetInfo object to preview
        """
        if not asset:
            self.show_placeholder("No asset selected")
            return

        self._clear_audio()
        self._dump_asset = asset
        if self.tab_widget.currentIndex() == self.dump_tab_index:
            self._fill_dump()
        else:
            self.dump_editor.clear()

        try:
            result = asset.get_preview()
            if not result.has_preview:
                self._show_preview_placeholder(result.message or "Preview is unavailable.")
            elif isinstance(result.data, Image):
                self.image_viewer.setPhoto(result.data.toqpixmap())
                self.stack.setCurrentWidget(self.image_viewer)
            elif isinstance(result.data, AudioPreview):
                if self._audio_player is None:
                    from views.components.audio_player import AudioPlayer

                    self._audio_player = AudioPlayer(self.stack)
                    self.stack.addWidget(self._audio_player)
                self._audio_player.set_audio(result.data)
                self.stack.setCurrentWidget(self._audio_player)
            elif isinstance(result.data, MeshPreview):
                self._mesh_viewer.set_mesh(result.data)
                self.stack.setCurrentWidget(self._mesh_viewer)
            elif result.asset_type == "TextAsset":
                self.text_editor.setPlainText(str(result.data))
                self.stack.setCurrentWidget(self.text_editor)
        except Exception as exc:
            log.warning("Could not preview %s: %s", asset.name, exc)
            self._show_preview_placeholder(f"Preview is unavailable.\n{exc}")

    def get_preview_widgets(self) -> set[QWidget]:
        """Get set of widgets that can receive drops"""
        return {
            self.tab_widget,
            self.stack,
            self.image_viewer,
            self.image_viewer.viewport(),
            self.text_editor,
            self.placeholder,
            self.dump_editor,
        }
