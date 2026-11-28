"""Interactive, orthographic preview of a Unity mesh."""

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QMatrix4x4, QPainter, QPen, QPolygonF, QQuaternion
from PySide6.QtWidgets import QApplication, QCheckBox, QVBoxLayout, QWidget


class MeshViewer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout_box = QVBoxLayout(self)
        self.mesh = None
        self.wireframe = QCheckBox("Wireframe")
        self.layout_box.addWidget(self.wireframe)
        if QApplication.platformName() in ("offscreen", "minimal"):
            self.canvas = _MeshCanvas()
        else:
            from views.components.mesh_gl import MeshGLCanvas

            self.canvas = MeshGLCanvas()
            self.canvas.failed.connect(self._use_software, Qt.ConnectionType.QueuedConnection)
        self.wireframe.toggled.connect(self.canvas.set_wireframe)
        self.layout_box.addWidget(self.canvas, 1)

    def _use_software(self):
        old = self.canvas
        self.wireframe.toggled.disconnect(old.set_wireframe)
        self.layout_box.removeWidget(old)
        old.hide()
        old.deleteLater()
        self.canvas = _MeshCanvas()
        self.wireframe.toggled.connect(self.canvas.set_wireframe)
        self.canvas.set_wireframe(self.wireframe.isChecked())
        self.layout_box.addWidget(self.canvas, 1)
        if self.mesh is not None:
            self.canvas.set_mesh(self.mesh, self.vertices)

    def set_mesh(self, mesh):
        import numpy as np

        vertices = mesh.vertices
        lower, upper = vertices.min(axis=0), vertices.max(axis=0)
        self.vertices = (vertices - (lower + upper) / 2) / max(
            float(np.linalg.norm(upper - lower)), 1e-8
        )
        self.mesh = mesh
        self.canvas.set_mesh(mesh, self.vertices)


class MeshNavigation:
    def set_mesh(self, mesh, vertices):
        self.mesh, self.vertices = mesh, vertices
        self.reset_view()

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
        self.orientation = (
            QQuaternion.fromAxisAndAngle(1, 0, 0, math.degrees(-0.25))
            * QQuaternion.fromAxisAndAngle(0, 1, 0, math.degrees(0.45))
        )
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
            distance = math.hypot(delta.x(), delta.y())
            if distance:
                turn = QQuaternion.fromAxisAndAngle(
                    delta.y(), delta.x(), 0, math.degrees(distance * 0.012)
                )
                self.orientation = (turn * self.orientation).normalized()
        elif event.buttons() & Qt.MouseButton.RightButton:
            self.pan += delta
        self.update()

    def mouseDoubleClickEvent(self, event):
        self.reset_view()

    def wheelEvent(self, event):
        self.zoom = max(0.15, min(30.0, self.zoom * 1.15 ** (event.angleDelta().y() / 120)))
        self.update()
        event.accept()

    def rotation_matrix(self):
        matrix = QMatrix4x4()
        matrix.rotate(self.orientation)
        return matrix


class _MeshCanvas(MeshNavigation, QWidget):
    def paintEvent(self, event):
        if self.mesh is None:
            return
        import numpy as np

        matrix = self.rotation_matrix()
        rows = [matrix.row(index) for index in range(3)]
        rotation = np.asarray([(row.x(), row.y(), row.z()) for row in rows], dtype=np.float32)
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
