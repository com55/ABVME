"""Rebuild a Unity mesh from a GLB while preserving its renderer and rig."""

from collections import Counter
import json
import re
import struct

import numpy as np
from UnityPy.helpers import TypeTreeHelper
from UnityPy.helpers.MeshHelper import MeshHandler
from UnityPy.streams import EndianBinaryWriter

from models.model_glb import game_object_components


_COMPONENT_TYPES = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}


class ModelReplacementError(ValueError):
    def __init__(self, message: str, details: list[str], hint: str):
        super().__init__(message)
        self.details = details
        self.hint = hint


def _read_glb(path):
    raw = path.read_bytes()
    if len(raw) < 28 or struct.unpack_from("<4sII", raw) != (b"glTF", 2, len(raw)):
        raise ValueError("Choose a valid glTF 2.0 binary (.glb) file.")
    length, kind = struct.unpack_from("<I4s", raw, 12)
    end = 20 + length
    if kind != b"JSON" or end + 8 > len(raw):
        raise ValueError("The GLB has no valid JSON and geometry chunks.")
    document = json.loads(raw[20:end])
    length, kind = struct.unpack_from("<I4s", raw, end)
    if kind != b"BIN\0" or end + 8 + length > len(raw):
        raise ValueError("The GLB has no valid embedded geometry.")
    return document, memoryview(raw)[end + 8:end + 8 + length]


def _accessor(document, binary, index, shape, components, *, allow_normalized=False):
    accessor = document["accessors"][index]
    component_type = accessor["componentType"]
    if (accessor["type"] != shape or component_type not in components
            or accessor.get("sparse") or (accessor.get("normalized") and not allow_normalized)):
        raise ValueError("This GLB uses an unsupported geometry accessor.")
    view = document["bufferViews"][accessor["bufferView"]]
    if view.get("buffer", 0) != 0 or view.get("extensions"):
        raise ValueError("Export the GLB with embedded geometry and compression disabled.")
    width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[shape]
    dtype = np.dtype(_COMPONENT_TYPES[component_type])
    size = width * dtype.itemsize
    stride = view.get("byteStride", size)
    view_start = view.get("byteOffset", 0)
    offset = accessor.get("byteOffset", 0)
    count = accessor["count"]
    if (count <= 0 or stride < size or offset < 0 or view_start < 0
            or offset + (count - 1) * stride + size > view["byteLength"]
            or view_start + view["byteLength"] > len(binary)):
        raise ValueError("A GLB geometry accessor is outside its buffer.")
    values = np.ndarray(
        (count, width), dtype=dtype, buffer=binary, offset=view_start + offset,
        strides=(stride, dtype.itemsize),
    )
    if accessor.get("normalized"):
        if component_type not in (5121, 5123):
            raise ValueError("This GLB uses an invalid normalized geometry accessor.")
        return values.astype(np.float32) / np.iinfo(dtype).max
    return values


def _expand_bounds(bounds, positions):
    if bounds is None or not len(positions):
        return
    lower, upper = positions.min(axis=0), positions.max(axis=0)
    for axis, low, high in zip(("x", "y", "z"), lower, upper):
        center, extent = getattr(bounds.m_Center, axis), getattr(bounds.m_Extent, axis)
        low, high = min(center - extent, float(low)), max(center + extent, float(high))
        setattr(bounds.m_Center, axis, (low + high) / 2)
        setattr(bounds.m_Extent, axis, (high - low) / 2)


def _serialize_mesh(asset, mesh):
    if mesh.m_StreamData and mesh.m_StreamData.path:
        mesh.m_StreamData.path = ""
        mesh.m_StreamData.offset = mesh.m_StreamData.size = 0
    writer = EndianBinaryWriter(endian=asset._obj.reader.endian)
    TypeTreeHelper.write_typetree(mesh, asset._obj._get_typetree_node(), writer, asset._obj.assets_file)
    return writer.bytes


def model_mesh_choices(path):
    model, _ = _read_glb(path)
    choices = []
    seen = set()
    for index, node in enumerate(model.get("nodes", [])):
        if "mesh" in node:
            key = node["mesh"], node.get("skin")
            if key in seen:
                continue
            seen.add(key)
            mesh = model["meshes"][node["mesh"]]
            name = mesh.get("name") or node.get("name") or f"Mesh {index}"
            path_id = mesh.get("extras", {}).get("unityPathID")
            choices.append((index, name, path_id))
    return choices


def _read_binding_reference(pointer, label, missing):
    if not pointer:
        return None
    try:
        return pointer.read()
    except (FileNotFoundError, KeyError, ValueError) as exc:
        source = pointer.assetsfile
        file_id = pointer.m_FileID
        if source is not None and 0 < file_id <= len(source.externals):
            filename = source.externals[file_id - 1].name
        elif source is not None and file_id == 0:
            filename = source.name
        else:
            filename = "unknown serialized file"
        if isinstance(exc, FileNotFoundError):
            reason = "serialized file unavailable"
        elif isinstance(exc, KeyError):
            reason = "referenced object missing"
        else:
            reason = str(exc)
        missing.append(f"{label}: {filename} (File ID {file_id}, Path ID {pointer.m_PathID}) — {reason}")
        return None


def _renderer_binding(assets, target):
    bindings = set()
    for asset in assets:
        kind = asset.obj_type.name
        if kind not in ("SkinnedMeshRenderer", "MeshFilter"):
            continue
        try:
            component = asset._obj.read()
            pointer = component.m_Mesh
            if not pointer:
                continue
            reader = pointer.deref()
        except (FileNotFoundError, KeyError):
            continue
        if reader.assets_file is not target._obj.assets_file or reader.path_id != target._obj.path_id:
            continue
        missing = []
        game_object = _read_binding_reference(component.m_GameObject, "Renderer GameObject", missing)
        renderer_label = f"{kind} (Path ID {asset.path_id})"
        if game_object is not None:
            renderer_label = f"{game_object.m_Name} / {renderer_label}"
        renderer = component
        if kind == "MeshFilter" and not missing:
            try:
                renderer = next(
                    item.read() for item in game_object_components(game_object)
                    if item.type.name == "MeshRenderer"
                )
            except (AttributeError, FileNotFoundError, KeyError, StopIteration) as exc:
                detail = "" if isinstance(exc, StopIteration) else f" ({exc})"
                raise ValueError(f"{renderer_label}: cannot read a MeshRenderer on this GameObject{detail}.") from exc

        materials = []
        bones = []
        if not missing:
            for slot, pointer in enumerate(renderer.m_Materials, 1):
                material = _read_binding_reference(pointer, f"Material slot {slot}", missing)
                materials.append(material.m_Name if material is not None else None)
            for slot, pointer in enumerate(getattr(renderer, "m_Bones", None) or (), 1):
                bone = _read_binding_reference(pointer, f"Bone slot {slot}", missing)
                bone_object = (
                    _read_binding_reference(bone.m_GameObject, f"Bone slot {slot} GameObject", missing)
                    if bone is not None else None
                )
                bones.append(bone_object.m_Name if bone_object is not None else None)
        if missing:
            raise ModelReplacementError(
                f"{renderer_label} has unresolved dependencies.", missing,
                "Open the bundles containing these Unity files and try again.",
            )
        bindings.add((tuple(materials), tuple(bones)))
    if not bindings:
        raise ValueError(f"No loaded renderer references this Mesh (Path ID {target.path_id}). Open the original model and prefab bundles.")
    if len(bindings) > 1:
        raise ValueError("The loaded renderers for this Mesh use different material slots or bone layouts.")
    return bindings.pop()


def _material_slot(document, primitive, materials):
    if len(materials) == 1:
        return 0
    if "material" not in primitive:
        raise ValueError("Each primitive must keep its original material when the Mesh has multiple slots.")
    name = document["materials"][primitive["material"]].get("name")
    slots = [i for i, material in enumerate(materials) if material == name]
    if not slots and name:
        slots = [i for i, material in enumerate(materials) if material == re.sub(r"\.\d{3}$", "", name)]
    if len(slots) != 1:
        raise ValueError(f"Cannot match GLB material '{name}' to one original material slot.")
    return slots[0]


def _skin_binding(document, binary, node, mesh, bone_names):
    bind_poses = mesh.m_BindPose or ()
    if not bone_names and "skin" not in node and not bind_poses:
        return None
    if "skin" not in node or len(bind_poses) != len(bone_names) or not bone_names:
        raise ValueError("Export the GLB mesh with its armature and original bones.")
    skin = document["skins"][node["skin"]]
    imported_names = [document["nodes"][i].get("name") for i in skin["joints"]]
    duplicate = Counter(imported_names)
    old_duplicate = Counter(bone_names)
    mapping = np.array([
        bone_names.index(name) if name and old_duplicate[name] == duplicate[name] == 1 else -1
        for name in imported_names
    ])
    bind = np.array([
        [[getattr(pose, f"e{row}{col}") for col in range(4)] for row in range(4)]
        for pose in bind_poses
    ], dtype=np.float64)
    # glTF and Unity differ by a reflection along X.
    bind[:, 0, :] *= -1
    bind[:, :, 0] *= -1
    imported_bind = _accessor(document, binary, skin["inverseBindMatrices"], "MAT4", (5126,))
    imported_bind = imported_bind.reshape(-1, 4, 4).transpose(0, 2, 1).astype(np.float64)
    if len(imported_bind) != len(mapping) or not np.isfinite(imported_bind).all():
        raise ValueError("The GLB skin contains invalid inverse bind matrices.")
    valid = mapping >= 0
    # Blender can bake a different bind space, particularly for meshes that
    # share one armature. Convert between both bind spaces by named joint.
    to_imported = np.empty_like(imported_bind)
    to_imported[~valid] = np.eye(4)
    to_imported[valid] = np.linalg.solve(imported_bind[valid], bind[mapping[valid]])
    return mapping, to_imported


def _transform_skin(channels, joints, weights, skin, influences):
    mapping, to_imported = skin
    if (not np.isfinite(weights).all() or np.any(weights < 0) or joints.max() >= len(mapping)
            or np.any(weights.sum(axis=1) <= 0)):
        raise ValueError("The GLB contains invalid bone weights.")
    mapped = mapping[joints]
    if np.any((mapped < 0) & (weights > 0)):
        raise ValueError("A weighted joint is missing from the original rig or has an ambiguous name.")
    if np.any(np.count_nonzero(weights, axis=1) > influences):
        raise ValueError(f"The original Mesh layout supports at most {influences} weights per vertex.")
    weights = weights / weights.sum(axis=1, keepdims=True)
    matrices = (to_imported[joints] * weights[..., None, None]).sum(axis=1)
    linear = matrices[:, :3, :3]
    if np.any(np.abs(np.linalg.det(linear)) < 1e-8):
        raise ValueError("The edited skin cannot be transformed back to the original bind pose.")
    positions = channels[0]
    channels[0] = np.linalg.solve(linear, (positions - matrices[:, :3, 3])[..., None])[..., 0]
    if 1 in channels:
        channels[1] = (linear.transpose(0, 2, 1) @ channels[1][..., None])[..., 0]
    if 2 in channels:
        tangent = channels[2]
        tangent[:, :3] = np.linalg.solve(linear, tangent[:, :3, None])[..., 0]
    order = np.argsort(-weights, axis=1)[:, :influences]
    channels[12] = np.take_along_axis(weights, order, axis=1)
    channels[13] = np.take_along_axis(np.where(weights > 0, mapped, 0), order, axis=1)


def _primitive_channels(document, binary, primitive, layout, skin):
    attributes = primitive["attributes"]

    def read(name, shape, components=(5126,), *, normalized=False):
        if name not in attributes:
            raise ValueError(f"The GLB is missing {name}. Keep the original mesh channels enabled in Blender.")
        values = _accessor(document, binary, attributes[name], shape, components, allow_normalized=normalized)
        if not np.isfinite(values).all():
            raise ValueError(f"The GLB has non-finite {name} values.")
        return values.copy()

    channels = {0: read("POSITION", "VEC3")}
    if 1 in layout:
        channels[1] = read("NORMAL", "VEC3")
    if 2 in layout:
        channels[2] = read("TANGENT", "VEC4")
    if 3 in layout:
        shape = document["accessors"][attributes["COLOR_0"]]["type"] if "COLOR_0" in attributes else "VEC4"
        if shape not in ("VEC3", "VEC4"):
            raise ValueError("The GLB has an unsupported color channel.")
        color = read("COLOR_0", shape, (5121, 5123, 5126), normalized=True)
        if color.shape[1] == 3:
            color = np.column_stack((color, np.ones(len(color))))
        channels[3] = color
    for channel in range(4, 12):
        if channel in layout:
            uv = read(f"TEXCOORD_{channel - 4}", "VEC2", (5121, 5123, 5126), normalized=True)
            uv[:, 1] = 1 - uv[:, 1]
            channels[channel] = uv
    if skin is not None:
        if "JOINTS_1" in attributes or 13 not in layout:
            raise ValueError("This version supports one set of up to four bone weights per vertex.")
        joints = read("JOINTS_0", "VEC4", (5121, 5123))
        weights = read("WEIGHTS_0", "VEC4", (5121, 5123, 5126), normalized=True)
        _transform_skin(channels, joints, weights, skin, layout[13].dimension & 15)
    elif 12 in layout or 13 in layout:
        raise ValueError("The target Mesh requires skin weights.")

    channels[0][:, 0] *= -1
    for index in (1, 2):
        if index in channels:
            vectors = channels[index][:, :3]
            vectors[:, 0] *= -1
            length = np.linalg.norm(vectors, axis=1, keepdims=True)
            vectors /= np.maximum(length, 1e-12)
    if 2 in channels:
        channels[2][:, 3] *= -1

    count = len(channels[0])
    if any(len(array) != count for array in channels.values()):
        raise ValueError("The GLB mesh channels do not have matching vertex counts.")
    return channels


def _rebuild_mesh(asset, mesh, handler, layout, channels, slot_indices):
    data = mesh.m_VertexData
    positions = channels[0]
    count = len(positions)
    streams = handler.get_streams(data.m_Channels, count)
    end = max(stream.offset + stream.stride * count for stream in streams)
    raw = bytearray((end + 15) & ~15)
    for index, channel in layout.items():
        stream = streams[channel.stream]
        width = channel.dimension & 15
        values = channels[index]
        # A one-bone mesh may store joint indices without a weights channel.
        if values.shape != (count, width):
            raise ValueError("The GLB does not fit an original vertex channel dimension.")
        dtype = np.dtype(asset._obj.reader.endian + handler.get_channel_dtype(channel))
        if channel.format in (2, 3):
            values = np.rint(np.clip(values, 0, 1) * np.iinfo(dtype).max)
        elif channel.format not in (0, 1, 6, 8, 10):
            raise ValueError(f"Unsupported Unity vertex channel format {channel.format}.")
        destination = np.ndarray(
            (count, width), dtype=dtype, buffer=raw, offset=stream.offset + channel.offset,
            strides=(stream.stride, dtype.itemsize),
        )
        destination[:] = values
        if not np.isfinite(destination).all():
            raise ValueError("Vertex data exceeds the original Unity channel's numeric range.")

    use_short = count <= 65536
    index_size = 2 if use_short else 4
    buffer = bytearray()
    for submesh, groups in zip(mesh.m_SubMeshes, slot_indices):
        indices = np.concatenate(groups) if groups else np.empty(0, dtype=np.intp)
        submesh.firstByte = len(buffer)
        submesh.firstVertex = int(indices.min()) if len(indices) else 0
        submesh.vertexCount = int(indices.max()) - submesh.firstVertex + 1 if len(indices) else 0
        submesh.indexCount = len(indices)
        submesh.baseVertex = 0
        submesh.topology = 0
        if submesh.triangleCount is not None:
            submesh.triangleCount = len(indices) // 3
        _expand_bounds(submesh.localAABB, positions[indices])
        buffer.extend(indices.astype(f"<u{index_size}").tobytes())
    mesh.m_IndexBuffer = list(buffer)
    mesh.m_IndexFormat = 0 if use_short else 1
    if mesh.m_Use16BitIndices is not None:
        mesh.m_Use16BitIndices = int(use_short)
    data.m_DataSize = bytes(raw)
    data.m_VertexCount = count
    _expand_bounds(mesh.m_LocalAABB, positions)
    if mesh.m_BonesAABB:
        joint_indices = channels[13]
        weights = channels[12]
        for index, bounds in enumerate(mesh.m_BonesAABB):
            vertices = np.any((joint_indices == index) & (weights > 0), axis=1)
            if np.any(vertices):
                selected = positions[vertices]
                for axis, low, high in zip(("x", "y", "z"), selected.min(axis=0), selected.max(axis=0)):
                    setattr(bounds.m_Min, axis, min(getattr(bounds.m_Min, axis), float(low)))
                    setattr(bounds.m_Max, axis, max(getattr(bounds.m_Max, axis), float(high)))
    return _serialize_mesh(asset, mesh)


def _outline_base(assets, asset, mesh):
    if not asset.name.startswith("OL_"):
        return None
    matches = [
        item for item in assets if item.obj_type.name == "Mesh"
        and item.name == asset.name[3:] and item._obj.assets_file is asset._obj.assets_file
    ]
    if len(matches) != 1:
        return None
    base = matches[0]
    original = MeshHandler(base._obj.read())
    outline = MeshHandler(mesh)
    original.process()
    outline.process()
    differences = []
    base_count, outline_count = len(original.m_Vertices), len(outline.m_Vertices)
    if base_count != outline_count:
        differences.append(f"Vertices: base {base_count:,}, outline {outline_count:,}.")
    elif original.m_Vertices != outline.m_Vertices:
        differences.append("Vertex positions or their order differ.")
    base_faces, outline_faces = original.get_triangles(), outline.get_triangles()
    if len(base_faces) != len(outline_faces):
        differences.append(f"Submeshes: base {len(base_faces)}, outline {len(outline_faces)}.")
    for slot, (left, right, base_slot, outline_slot) in enumerate(
        zip(base_faces, outline_faces, original.src.m_SubMeshes, mesh.m_SubMeshes), 1
    ):
        if len(left) != len(right):
            differences.append(f"Submesh {slot} triangles: base {len(left):,}, outline {len(right):,}.")
        elif left != right or (base_slot.baseVertex or 0) != (outline_slot.baseVertex or 0):
            differences.append(f"Submesh {slot}: triangle indices or base vertex offset differ.")
    if original.src.m_BindPose != mesh.m_BindPose:
        differences.append("Bone bind poses differ.")
    if base_count == outline_count:
        if original.m_BoneIndices != outline.m_BoneIndices:
            differences.append("Vertex bone indices differ.")
        if original.m_BoneWeights != outline.m_BoneWeights:
            differences.append("Vertex bone weights differ.")
    if differences:
        details = [
            f"Base: {base.name} (Path ID {base.path_id})",
            f"Outline: {asset.name} (Path ID {asset.path_id})",
            "",
            *differences,
        ]
        raise ModelReplacementError(
            "The loaded base Mesh and outline Mesh do not match, so ABVME stopped the replacement.",
            details,
            "If only one Mesh was edited before, reopen the original bundle and replace the pair together.",
        )
    return base, outline


def _outline_tangents(original, positions, normals, slot_indices):
    tangents = np.asarray(original.m_Tangents, dtype=np.float32)
    if (tangents.shape != (len(original.m_Vertices), 4)
            or not np.allclose(tangents[:, 3], 1)
            or not np.allclose(np.linalg.norm(tangents[:, :3], axis=1), 1, atol=1e-4)):
        raise ValueError("This outline Mesh does not have the supported outline tangent layout.")
    # The outline stores a shared unit vector at coincident positions.
    stored = {}
    for position, tangent in zip(np.round(np.asarray(original.m_Vertices), 5), tangents):
        stored.setdefault(tuple(position), tangent)
    rounded = np.round(positions, 5)
    _, groups = np.unique(rounded, axis=0, return_inverse=True)
    triangles = np.concatenate([indices for slot in slot_indices for indices in slot]).reshape(-1, 3)
    faces = positions[triangles]
    area_normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
    if np.sum(area_normals * normals[triangles].mean(axis=1)) < 0:
        area_normals *= -1
    smooth = np.zeros((int(groups.max()) + 1, 3), dtype=positions.dtype)
    np.add.at(smooth, groups[triangles.reshape(-1)], np.repeat(area_normals, 3, axis=0))
    smooth = smooth[groups]
    lengths = np.linalg.norm(smooth, axis=1, keepdims=True)
    smooth = np.where(lengths > 1e-12, smooth / np.maximum(lengths, 1e-12), normals)
    rebuilt = np.column_stack((smooth, np.ones(len(positions))))
    for index, position in enumerate(rounded):
        saved = stored.get(tuple(position))
        if saved is not None:
            rebuilt[index] = saved
    return rebuilt


def prepare_model_replacements(assets, glb, matches):
    document, binary = _read_glb(glb)
    replacements = []
    for node_index, asset in matches:
        try:
            mesh, raw = _prepare_mesh_replacement(assets, document, binary, node_index, asset)
        except ModelReplacementError as exc:
            raise ModelReplacementError(f"{asset.name}: {exc}", exc.details, exc.hint) from exc
        except (AttributeError, KeyError, IndexError, TypeError, ValueError, np.linalg.LinAlgError) as exc:
            raise ValueError(f"{asset.name}: {exc}") from exc
        replacements.append((asset, mesh, raw))
    return replacements


def _prepare_mesh_replacement(assets, document, binary, node_index, asset):
    node = document["nodes"][node_index]
    incoming = document["meshes"][node["mesh"]]
    mesh = asset._obj.read()
    handler = MeshHandler(mesh, endianess=asset._obj.reader.endian)
    data = mesh.m_VertexData
    if handler.version[:2] < (2019, 1) or mesh.m_MeshCompression or not data or not data.m_Channels:
        raise ValueError("Whole Mesh replacement requires a modern uncompressed Unity vertex layout.")
    if (getattr(mesh.m_Shapes, "vertices", None) or getattr(mesh.m_Shapes, "channels", None)
            or mesh.m_ShapeVertices or mesh.m_BakedConvexCollisionMesh or mesh.m_BakedTriangleCollisionMesh
            or mesh.m_CollisionTriangles or mesh.m_Skin
            or getattr(mesh.m_VariableBoneCountWeights, "m_Data", None)
            or getattr(mesh.m_MeshLodInfo, "m_NumLevels", 1) > 1):
        raise ValueError("The target Mesh has blend shapes, baked collision, legacy skin data, or multiple LODs.")
    if not incoming["primitives"]:
        raise ValueError("The GLB mesh has no geometry.")
    if any(primitive.get("targets") for primitive in incoming["primitives"]):
        raise ValueError("This version cannot import blend shapes.")
    outline = _outline_base(assets, asset, mesh)
    materials, bones = _renderer_binding(assets, outline[0] if outline else asset)
    if len(materials) < len(mesh.m_SubMeshes):
        raise ValueError("The original renderers do not expose every submesh material slot.")
    layout = {index: channel for index, channel in enumerate(data.m_Channels) if channel.dimension & 15}
    if not layout.keys() <= set(range(14)):
        raise ValueError("The target Mesh uses unsupported vertex channels.")
    skin = _skin_binding(document, binary, node, mesh, bones)
    input_layout = layout
    if outline:
        if 1 not in layout or 2 not in layout:
            raise ValueError("The outline Mesh requires normal and tangent channels.")
        input_layout = {key: value for key, value in layout.items() if key != 2}
    parts = {key: [] for key in input_layout}
    slots = [[] for _ in mesh.m_SubMeshes]
    offset = 0
    for primitive in incoming["primitives"]:
        if primitive.get("mode", 4) != 4 or "extensions" in primitive:
            raise ValueError("Export uncompressed triangle geometry.")
        channels = _primitive_channels(document, binary, primitive, input_layout, skin)
        count = len(channels[0])
        indices = _accessor(document, binary, primitive["indices"], "SCALAR", (5121, 5123, 5125))[:, 0]
        if len(indices) % 3 or np.any(indices >= count):
            raise ValueError("The GLB has invalid triangle indices.")
        slot = _material_slot(document, primitive, materials[:len(slots)])
        slots[slot].append(indices.astype(np.intp).reshape(-1, 3)[:, [0, 2, 1]].reshape(-1) + offset)
        for key, series in parts.items():
            series.append(channels[key])
        offset += count
    channels = {key: np.concatenate(series) for key, series in parts.items()}
    if outline:
        channels[2] = _outline_tangents(outline[1], channels[0], channels[1], slots)
    if skin is not None and 12 not in channels:
        channels[12] = np.ones_like(channels[13])
    raw = _rebuild_mesh(asset, mesh, handler, layout, channels, slots)
    return mesh, raw
