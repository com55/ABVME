"""Interactive, orthographic preview of a Unity mesh."""

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QCheckBox, QVBoxLayout, QWidget


class MeshViewer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.wireframe = QCheckBox("Wireframe")
        self.canvas = _MeshCanvas()
        self.wireframe.toggled.connect(self.canvas.set_wireframe)
        layout.addWidget(self.wireframe)
        layout.addWidget(self.canvas, 1)

    def set_mesh(self, mesh):
        import numpy as np

        vertices = mesh.vertices
        lower, upper = vertices.min(axis=0), vertices.max(axis=0)
        self.canvas.vertices = (vertices - (lower + upper) / 2) / max(
            float(np.linalg.norm(upper - lower)), 1e-8
        )
        self.canvas.mesh = mesh
        self.canvas.reset_view()


class _MeshCanvas(QWidget):
    def __init__(self):
        super().__init__()
        self.mesh = None
        self.wireframe = False
        self.setToolTip("Drag to rotate · Right-drag to pan · Scroll to zoom · Double-click to reset")
        self.reset_view()

    def set_wireframe(self, enabled):
        self.wireframe = enabled
        self.update()

    def reset_view(self):
        self.yaw, self.pitch = 0.45, -0.25
        self.zoom = 1.0
        self.pan = QPointF()
        self.last_pos = QPointF()
        self.update()

    def mousePressEvent(self, event):
        self.last_pos = event.position()
        event.accept()

    def mouseMoveEvent(self, event):
        delta = event.position() - self.last_pos
        self.last_pos = event.position()
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.yaw += delta.x() * 0.012
            self.pitch += delta.y() * 0.012
        elif event.buttons() & Qt.MouseButton.RightButton:
            self.pan += delta
        self.update()

    def mouseDoubleClickEvent(self, event):
        self.reset_view()

    def wheelEvent(self, event):
        self.zoom = max(0.15, min(30.0, self.zoom * 1.15 ** (event.angleDelta().y() / 120)))
        self.update()
        event.accept()

    def paintEvent(self, event):
        if self.mesh is None:
            return
        import numpy as np

        cy, sy = math.cos(self.yaw), math.sin(self.yaw)
        cp, sp = math.cos(self.pitch), math.sin(self.pitch)
        rotation = np.array([[cy, 0, sy], [sp * sy, cp, -sp * cy], [-cp * sy, sp, cp * cy]])
        rotated = self.vertices @ rotation.T
        faces = rotated[self.mesh.triangles]
        normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
        lengths = np.linalg.norm(normals, axis=1)
        lighting = np.abs(normals[:, 2]) / np.maximum(lengths, 1e-12)
        scale = min(self.width(), self.height()) * 0.9 * self.zoom
        center = QPointF(self.width() / 2, self.height() / 2) + self.pan
        points = rotated[:, :2] * [scale, -scale] + [center.x(), center.y()]
        wireframe = self.wireframe

        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1f1f1f"))
        painter.setPen(Qt.PenStyle.NoPen)
        for index in np.argsort(faces[:, :, 2].mean(axis=1)):
            hue = int((198 + 53 * self.mesh.submeshes[index]) % 360)
            value = 220 if wireframe else int(90 + lighting[index] * 145)
            color = QColor.fromHsv(hue, 105, value)
            if wireframe:
                painter.setPen(QPen(color, 1))
            else:
                painter.setBrush(color)
            polygon = QPolygonF([QPointF(*point) for point in points[self.mesh.triangles[index]]])
            painter.drawPolygon(polygon)
