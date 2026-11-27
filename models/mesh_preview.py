"""Indexed triangle geometry in the same coordinate system as OBJ export."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from numpy import ndarray


@dataclass(frozen=True)
class MeshPreview:
    vertices: "ndarray"
    triangles: "ndarray"
    submeshes: "ndarray"


def read_mesh(mesh) -> MeshPreview:
    import numpy as np
    from UnityPy.helpers.MeshHelper import MeshHandler

    handler = MeshHandler(mesh)
    handler.process()
    vertices = np.asarray(handler.m_Vertices, dtype=np.float32)
    groups = handler.get_triangles()
    faces = [triangle for group in groups for triangle in group]
    if not vertices.size or not faces:
        raise ValueError("This mesh has no triangles to display.")
    triangles = np.asarray(faces, dtype=np.int32)
    if np.any(triangles < 0) or np.any(triangles >= len(vertices)):
        raise ValueError("This mesh contains invalid vertex indices.")
    vertices[:, 0] *= -1
    submeshes = np.repeat(np.arange(len(groups)), [len(group) for group in groups])
    return MeshPreview(vertices, triangles[:, [0, 2, 1]], submeshes)
