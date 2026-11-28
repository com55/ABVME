"""Find a representative mesh without assembling the export or decoding textures."""

import logging

import numpy as np

from models.mesh_preview import read_mesh
from models.model_glb import game_object_components


log = logging.getLogger("ABVME")
_READ_ERRORS = (AttributeError, FileNotFoundError, KeyError, OSError, ValueError)


def preview_model(root):
    pending = [(root, ())]
    transforms = set()
    meshes = {}
    while pending:
        reader, ancestors = pending.pop()
        key = reader.assets_file, reader.path_id
        if key in transforms:
            continue
        transforms.add(key)
        try:
            transform = reader.read()
            hierarchy = (transform, *ancestors)
            for child in transform.m_Children:
                try:
                    pending.append((child.deref(), hierarchy))
                except _READ_ERRORS:
                    log.debug("Could not resolve a model preview child", exc_info=True)
            components = list(game_object_components(transform.m_GameObject.read()))
        except _READ_ERRORS:
            log.debug("Could not read model preview hierarchy", exc_info=True)
            continue
        for component in components:
            if component.type.name not in ("SkinnedMeshRenderer", "MeshFilter"):
                continue
            try:
                pointer = component.read().m_Mesh
                if pointer:
                    mesh_reader = pointer.deref()
                    mesh_key = mesh_reader.assets_file, mesh_reader.path_id
                    if mesh_key not in meshes:
                        meshes[mesh_key] = mesh_reader.read(), hierarchy
            except _READ_ERRORS:
                log.debug("Could not resolve a model preview mesh", exc_info=True)

    def vertex_count(mesh):
        return getattr(mesh.m_VertexData, "m_VertexCount", 0) or len(mesh.m_Vertices or ())

    candidates = sorted(meshes.values(), key=lambda item: vertex_count(item[0]), reverse=True)
    for mesh, hierarchy in candidates:
        try:
            preview = read_mesh(mesh)
            # The viewer centers the result, so only apply scale and rotation.
            for transform in hierarchy:
                scale = transform.m_LocalScale
                rotation = transform.m_LocalRotation
                axis = (rotation.x, -rotation.y, -rotation.z)
                preview.vertices[:] *= (scale.x, scale.y, scale.z)
                turn = 2 * np.cross(axis, preview.vertices)
                preview.vertices[:] += rotation.w * turn + np.cross(axis, turn)
            return len(meshes), mesh.m_Name, preview
        except (*_READ_ERRORS, IndexError, TypeError):
            log.debug("Could not decode a model preview mesh", exc_info=True)
    return len(meshes), "", None
