"""Playback controls for a decoded Unity audio clip."""

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QLabel, QPushButton, QSlider, QVBoxLayout, QWidget


class AudioPlayer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.player.setAudioOutput(self.output)
        self.source = QBuffer(self)
        self.play_button = QPushButton("Play")
        self.play_button.clicked.connect(self._toggle)
        self.position = QSlider(Qt.Orientation.Horizontal)
        self.position.sliderMoved.connect(self.player.setPosition)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addStretch()
        layout.addWidget(self.play_button)
        layout.addWidget(self.position)
        layout.addWidget(self.status)
        layout.addStretch()
        self.player.playbackStateChanged.connect(self._state_changed)
        self.player.durationChanged.connect(self._duration_changed)
        self.player.positionChanged.connect(self.position.setValue)
        self.player.errorOccurred.connect(self._on_error)

    def set_audio(self, audio):
        self.clear()
        self.status.clear()
        self.play_button.setEnabled(True)
        self.source.setData(QByteArray(audio.payload))
        self.source.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(self.source, QUrl(f"clip{audio.suffix}"))

    def clear(self):
        self.player.stop()
        self.player.setSource(QUrl())
        self.source.close()
        self.source.setData(QByteArray())
        self.position.setRange(0, 0)

    def _toggle(self):
        if self.player.isPlaying():
            self.player.pause()
        else:
            self.player.play()

    def _state_changed(self, state):
        self.play_button.setText("Pause" if state == QMediaPlayer.PlaybackState.PlayingState else "Play")

    def _duration_changed(self, milliseconds):
        self.position.setRange(0, milliseconds)

    def _on_error(self, error, message):
        if error != QMediaPlayer.Error.NoError:
            self.status.setText(message)
            self.play_button.setEnabled(False)
