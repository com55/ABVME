"""Software drawing shared by mesh thumbnails and the fallback viewer."""

from math import degrees

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QMatrix4x4, QPainter, QPen, QPixmap, QPolygonF, QQuaternion


def default_orientation():
    return (
        QQuaternion.fromAxisAndAngle(1, 0, 0, degrees(-0.25))
        * QQuaternion.fromAxisAndAngle(0, 1, 0, degrees(0.45))
    )


def mesh_thumbnail(mesh):
    import numpy as np

    image = QPixmap(340, 260)
    image.fill(QColor("#1f1f1f"))
    matrix = QMatrix4x4()
    matrix.rotate(default_orientation())
    vertices = mesh.vertices
    lower, upper = vertices.min(axis=0), vertices.max(axis=0)
    vertices = (vertices - (lower + upper) / 2) / max(float(np.linalg.norm(upper - lower)), 1e-8)
    painter = QPainter(image)
    try:
        draw_mesh(painter, mesh, vertices, matrix, 234, QPointF(170, 130), False)
    finally:
        painter.end()
    return image


def draw_mesh(painter, mesh, vertices, matrix, scale, center, wireframe):
    import numpy as np

    rows = [matrix.row(index) for index in range(3)]
    rotation = np.asarray([(row.x(), row.y(), row.z()) for row in rows], dtype=np.float32)
    rotated = vertices @ rotation.T
    faces = rotated[mesh.triangles]
    normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    lighting = np.abs(normals[:, 2]) / np.maximum(lengths, 1e-12)
    points = rotated[:, :2] * [scale, -scale] + [center.x(), center.y()]
    painter.setPen(Qt.PenStyle.NoPen)
    for index in np.argsort(faces[:, :, 2].mean(axis=1)):
        hue = int((198 + 53 * mesh.submeshes[index]) % 360)
        value = 220 if wireframe else int(90 + lighting[index] * 145)
        color = QColor.fromHsv(hue, 105, value)
        if wireframe:
            painter.setPen(QPen(color, 1))
        else:
            painter.setBrush(color)
        polygon = QPolygonF([QPointF(*point) for point in points[mesh.triangles[index]]])
        painter.drawPolygon(polygon)
