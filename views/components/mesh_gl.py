"""Draw meshes with a depth buffer and reuse the GPU buffer during navigation."""

import logging

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QMatrix4x4, QSurfaceFormat, QVector2D
from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram, QOpenGLVertexArrayObject
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from views.components.mesh_viewer import MeshNavigation


_VERTEX_SHADER = """#version 330
layout(location = 0) in vec3 position;
layout(location = 1) in vec3 face_normal;
layout(location = 2) in vec3 tint;
uniform mat4 rotation;
uniform vec2 scale;
uniform vec2 pan;
out vec3 color;
out vec3 edge_distance;
flat out float light;

void main() {
    vec3 point = (rotation * vec4(position, 1.0)).xyz;
    gl_Position = vec4(point.xy * scale + pan, -point.z, 1.0);
    color = tint;
    light = abs((rotation * vec4(face_normal, 0.0)).z);
    int corner = gl_VertexID % 3;
    edge_distance = vec3(corner == 0 ? 1.0 : 0.0,
                         corner == 1 ? 1.0 : 0.0,
                         corner == 2 ? 1.0 : 0.0);
}
"""

_FRAGMENT_SHADER = """#version 330
in vec3 color;
in vec3 edge_distance;
flat in float light;
uniform float wireframe;
out vec4 fragment;

void main() {
    float brightness = 90.0 + light * 145.0;
    if (wireframe > 0.5) {
        vec3 edge_width = fwidth(edge_distance);
        if (all(greaterThan(edge_distance, edge_width * 0.7)))
            discard;
        brightness = 220.0;
    }
    fragment = vec4(color * (brightness / 255.0), 1.0);
}
"""

_COLOR_BUFFER_BIT = 0x4000
_DEPTH_BUFFER_BIT = 0x0100
_DEPTH_TEST = 0x0B71
_TRIANGLES = 0x0004
_FLOAT = 0x1406
_VERTEX_STRIDE = 36
log = logging.getLogger("ABVME")


class MeshGLCanvas(MeshNavigation, QOpenGLWidget):
    failed = Signal()

    def __init__(self):
        super().__init__()
        surface = QSurfaceFormat()
        surface.setVersion(3, 3)
        surface.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        surface.setDepthBufferSize(24)
        self.setFormat(surface)
        self._program = None
        self._failed = False
        self._upload_needed = True

    def set_mesh(self, mesh, vertices):
        self._upload_needed = True
        super().set_mesh(mesh, vertices)

    def _fail(self, reason):
        if not self._failed:
            self._failed = True
            log.warning("Using software mesh rendering: %s", reason)
            self.failed.emit()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isValid():
            self._fail("OpenGL context unavailable")

    def initializeGL(self):
        self._gl = self.context().functions()
        program = QOpenGLShaderProgram()
        if not (
            program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, _VERTEX_SHADER)
            and program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, _FRAGMENT_SHADER)
            and program.link()
        ):
            self._fail(program.log())
            return
        self._buffer = QOpenGLBuffer()
        self._vao = QOpenGLVertexArrayObject(self)
        if not (self._buffer.create() and self._vao.create()):
            self._fail("Could not create OpenGL vertex buffers")
            return
        self._program = program
        self._uniforms = {name: program.uniformLocation(name) for name in ("rotation", "scale", "pan", "wireframe")}
        self._upload_needed = True
        self.context().aboutToBeDestroyed.connect(self._release_gl)

    def _release_gl(self):
        self.makeCurrent()
        self._vao.destroy()
        self._buffer.destroy()
        self._program = None
        self.doneCurrent()

    def _upload_mesh(self):
        import numpy as np

        faces = self.vertices[self.mesh.triangles]
        normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
        groups, indices = np.unique(self.mesh.submeshes, return_inverse=True)
        colors = np.array([
            QColor.fromHsv(int((198 + 53 * group) % 360), 105, 255).getRgbF()[:3]
            for group in groups
        ], dtype=np.float32)
        packed = np.empty((len(faces), 3, 9), dtype=np.float32)
        packed[:, :, :3] = faces
        packed[:, :, 3:6] = normals[:, None, :]
        packed[:, :, 6:] = colors[indices, None, :]
        payload = packed.tobytes()
        self._buffer.bind()
        self._buffer.allocate(payload, len(payload))
        for location in range(3):
            self._program.enableAttributeArray(location)
            self._program.setAttributeBuffer(location, _FLOAT, 12 * location, 3, _VERTEX_STRIDE)
        self._buffer.release()
        self._vertex_count = len(faces) * 3
        self._upload_needed = False

    def paintGL(self):
        gl = self._gl
        gl.glClearColor(31 / 255, 31 / 255, 31 / 255, 1.0)
        gl.glClear(_COLOR_BUFFER_BIT | _DEPTH_BUFFER_BIT)
        if self.mesh is None or self._program is None:
            return
        gl.glEnable(_DEPTH_TEST)
        self._program.bind()
        self._vao.bind()
        if self._upload_needed:
            self._upload_mesh()
        rows = self.rotation_rows()
        rotation = QMatrix4x4(*(value for row in rows for value in (*row, 0)), 0, 0, 0, 1)
        width, height = max(1, self.width()), max(1, self.height())
        scale = min(width, height) * 1.8 * self.zoom
        self._program.setUniformValue(self._uniforms["rotation"], rotation)
        self._program.setUniformValue(self._uniforms["scale"], QVector2D(scale / width, scale / height))
        self._program.setUniformValue(self._uniforms["pan"], QVector2D(2 * self.pan.x() / width, -2 * self.pan.y() / height))
        gl.glUniform1f(self._uniforms["wireframe"], float(self.wireframe))
        gl.glDrawArrays(_TRIANGLES, 0, self._vertex_count)
        self._vao.release()
        self._program.release()
