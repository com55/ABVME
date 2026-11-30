"""Export a Unity model hierarchy as a self-contained glTF 2.0 binary."""

from io import BytesIO
import json
from pathlib import Path
import struct

import numpy as np
from UnityPy.helpers.MeshHelper import MeshHandler

from models.model_animation import transform_tracks


def _xyz(value):
    return [value.x, value.y, value.z]


def game_object_components(game_object):
    for pair in game_object.m_Component:
        pointer = pair[1] if isinstance(pair, tuple) else pair.component
        if pointer:
            yield pointer.deref()


class ModelGlb:
    def __init__(self, assets):
        self.assets = assets
        self.texture_assets = {
            (asset._obj.assets_file, asset._obj.path_id): asset
            for asset in assets if asset.obj_type.name == "Texture2D"
        }
        self.mesh_assets = {
            (asset._obj.assets_file, asset._obj.path_id): asset
            for asset in assets if asset.obj_type.name == "Mesh" and asset.is_changed
        }
        self.document = {"asset": {"version": "2.0", "generator": "ABVME"}, "scene": 0}
        self.binary = bytearray()
        self.nodes = {}
        self.paths = {}
        self.renderers = []
        self.skinned_nodes = []
        self.materials = {}
        self.textures = {}
        self.warnings = set()
        self._source_assets = {}
        self._source_paths = {
            asset._obj.assets_file: asset.source_path for asset in assets if asset.source_path
        }
        self._source_containers = {
            (asset._obj.assets_file, asset._obj.path_id): asset.container
            for asset in assets if asset.container
        }

    def _record_source(self, reader, name):
        path = self._source_paths.get(reader.assets_file)
        if path:
            key = reader.assets_file, reader.path_id
            entry = {
                "type": reader.type.name,
                "name": name,
                "pathId": str(reader.path_id),
                "serializedFile": reader.assets_file.name,
            }
            if container := self._source_containers.get(key):
                entry["container"] = container
            self._source_assets.setdefault(path, {})[key] = entry

    def source_assets(self):
        return {
            path: sorted(
                self._source_assets[path].values(),
                key=lambda asset: (asset["type"], asset["name"].casefold(), asset["serializedFile"], asset["pathId"]),
            )
            for path in sorted(self._source_assets, key=str.casefold)
        }

    def _append(self, collection, value):
        entries = self.document.setdefault(collection, [])
        entries.append(value)
        return len(entries) - 1

    def _view(self, payload):
        self.binary.extend(b"\0" * (-len(self.binary) % 4))
        offset = len(self.binary)
        self.binary.extend(payload)
        return self._append("bufferViews", {
            "buffer": 0, "byteOffset": offset, "byteLength": len(payload),
        })

    def _accessor(self, values, shape, dtype="<f4", *, bounds=False):
        values = np.asarray(values, dtype=dtype)
        item = {
            "bufferView": self._view(values.tobytes()),
            "componentType": {"<f4": 5126, "<u2": 5123, "<u4": 5125}[dtype],
            "count": len(values), "type": shape,
        }
        if bounds:
            columns = values.reshape(len(values), -1)
            item.update(min=columns.min(axis=0).tolist(), max=columns.max(axis=0).tolist())
        return self._append("accessors", item)

    def _node(self, reader, path):
        key = (reader.assets_file, reader.path_id)
        if key in self.nodes:
            return self.nodes[key]
        transform = reader.read()
        game_object = transform.m_GameObject.deref()
        go = game_object.read()
        self._record_source(reader, go.m_Name)
        self._record_source(game_object, go.m_Name)
        x, y, z = _xyz(transform.m_LocalPosition)
        rotation = transform.m_LocalRotation
        item = {
            "name": go.m_Name, "translation": [-x, y, z],
            "rotation": [rotation.x, -rotation.y, -rotation.z, rotation.w],
            "scale": _xyz(transform.m_LocalScale),
            "extras": {"unityActive": bool(go.m_IsActive)},
        }
        index = self._append("nodes", item)
        self.nodes[key] = index
        self.paths[path] = index
        components = {component.type.name: component for component in game_object_components(go)}
        if "SkinnedMeshRenderer" in components:
            renderer = components["SkinnedMeshRenderer"].read()
            if renderer.m_Mesh:
                self._record_source(components["SkinnedMeshRenderer"], go.m_Name)
                self.renderers.append((index, renderer, renderer.m_Mesh))
        if "MeshRenderer" in components and "MeshFilter" in components:
            pointer = components["MeshFilter"].read().m_Mesh
            if pointer:
                self._record_source(components["MeshFilter"], go.m_Name)
                self._record_source(components["MeshRenderer"], go.m_Name)
                self.renderers.append((index, components["MeshRenderer"].read(), pointer))
        children = []
        for child in transform.m_Children:
            child_reader = child.deref()
            name = child_reader.read().m_GameObject.read().m_Name
            child_path = f"{path}/{name}" if path else name
            children.append(self._node(child_reader, child_path))
        if children:
            item["children"] = children
        return index

    def _texture(self, pointer):
        if not pointer:
            return None
        reader = pointer.deref()
        key = reader.assets_file, reader.path_id
        if key not in self.textures:
            edited = self.texture_assets.get(key)
            texture = edited._get_readed_data() if edited and edited.is_changed else reader.read()
            image = BytesIO()
            texture.image.save(image, format="PNG")
            self._record_source(reader, texture.m_Name)
            image_index = self._append("images", {
                "name": texture.m_Name, "mimeType": "image/png", "bufferView": self._view(image.getvalue()),
            })
            self.textures[key] = self._append("textures", {"source": image_index})
        return self.textures[key]

    def _material(self, pointer):
        reader = pointer.deref()
        key = reader.assets_file, reader.path_id
        if key in self.materials:
            return self.materials[key]
        material = reader.read()
        props = material.m_SavedProperties
        colors = {str(name): [color.r, color.g, color.b, color.a] for name, color in props.m_Colors}
        floats = {str(name): value for name, value in props.m_Floats}
        pbr = {"metallicFactor": min(1., max(0., floats.get("_Metallic", 0.))),
               "roughnessFactor": 1. - min(1., max(0., floats.get("_Smoothness", floats.get("_Glossiness", 0.))))}
        tint = colors.get("_BaseColor", colors.get("_Color", [1., 1., 1., 1.]))
        pbr["baseColorFactor"] = [min(1., max(0., value)) for value in tint]
        texture_slots = {}
        for name, tex in props.m_TexEnvs:
            try:
                index = self._texture(tex.m_Texture)
            except (AttributeError, FileNotFoundError, KeyError, NotImplementedError, ValueError):
                self.warnings.add(f"Texture unavailable for {material.m_Name}: {name}")
                continue
            if index is not None:
                texture_slots[str(name)] = {
                    "index": index, "offset": [tex.m_Offset.x, tex.m_Offset.y],
                    "scale": [tex.m_Scale.x, tex.m_Scale.y],
                }
        info = {"name": material.m_Name, "pbrMetallicRoughness": pbr, "extras": {
            "unityColors": colors, "unityFloats": floats, "unityTextureSlots": texture_slots,
            "unityShaderPathID": str(material.m_Shader.m_PathID) if material.m_Shader else None,
        }}
        for name in ("_BaseMap", "_BaseColorMap", "_MainTex"):
            if name in texture_slots:
                pbr["baseColorTexture"] = {"index": texture_slots[name]["index"]}
                break
        if "_BumpMap" in texture_slots:
            info["normalTexture"] = {"index": texture_slots["_BumpMap"]["index"]}
        if floats.get("_AlphaClip", 0) or floats.get("_Mode") == 1:
            info.update(alphaMode="MASK", alphaCutoff=min(1., max(0., floats.get("_Cutoff", 0.5))))
        elif floats.get("_Surface") == 1 or floats.get("_Mode", 0) >= 2 or tint[3] < 1:
            info["alphaMode"] = "BLEND"
        self._record_source(reader, material.m_Name)
        self.materials[key] = self._append("materials", info)
        return self.materials[key]

    def _morph_targets(self, mesh, count):
        shape_data = mesh.m_Shapes
        if not shape_data or not getattr(shape_data, "channels", None):
            return [], [], []
        targets, names, frames = [], [], []
        for channel in shape_data.channels:
            for frame in range(channel.frameIndex, channel.frameIndex + channel.frameCount):
                shape = shape_data.shapes[frame]
                deltas = {"POSITION": np.zeros((count, 3), dtype="<f4")}
                if shape.hasNormals:
                    deltas["NORMAL"] = np.zeros_like(deltas["POSITION"])
                if shape.hasTangents:
                    deltas["TANGENT"] = np.zeros_like(deltas["POSITION"])
                for vertex in shape_data.vertices[shape.firstVertex:shape.firstVertex + shape.vertexCount]:
                    for semantic, field in (("POSITION", "vertex"), ("NORMAL", "normal"), ("TANGENT", "tangent")):
                        if semantic in deltas:
                            x, y, z = _xyz(getattr(vertex, field))
                            deltas[semantic][vertex.index] = (-x, y, z)
                targets.append({
                    attribute: self._accessor(values, "VEC3", bounds=attribute == "POSITION")
                    for attribute, values in deltas.items()
                })
                weight = shape_data.fullWeights[frame]
                names.append(channel.name if channel.frameCount == 1 else f"{channel.name}@{weight:g}")
                frames.append(weight)
        return targets, names, frames

    def _mesh(self, node_index, renderer, pointer):
        reader = pointer.deref()
        edited = self.mesh_assets.get((reader.assets_file, reader.path_id))
        mesh = edited._get_readed_data() if edited else reader.read()
        handler = MeshHandler(mesh)
        handler.process()
        if not handler.m_Vertices:
            return
        count = len(handler.m_Vertices)
        positions = np.asarray(handler.m_Vertices, dtype="<f4")
        positions[:, 0] *= -1
        attributes = {"POSITION": self._accessor(positions, "VEC3", bounds=True)}
        if handler.m_Normals is not None and len(handler.m_Normals) == count:
            normals = np.asarray(handler.m_Normals, dtype="<f4")[:, :3].copy()
            normals[:, 0] *= -1
            lengths = np.linalg.norm(normals, axis=1)
            normals[lengths == 0] = (0, 1, 0)
            normals /= np.linalg.norm(normals, axis=1)[:, None]
            attributes["NORMAL"] = self._accessor(normals, "VEC3")
        if handler.m_Tangents is not None and len(handler.m_Tangents) == count:
            tangents = np.asarray(handler.m_Tangents, dtype="<f4").copy()
            tangents[:, (0, 3)] *= -1
            attributes["TANGENT"] = self._accessor(tangents, "VEC4")
        if handler.m_Colors is not None and len(handler.m_Colors) == count:
            attributes["COLOR_0"] = self._accessor(np.clip(handler.m_Colors, 0., 1.), "VEC4")
        for channel in range(8):
            uv = getattr(handler, f"m_UV{channel}")
            if uv is not None and len(uv) == count:
                coords = np.asarray(uv, dtype="<f4")[:, :2].copy()
                coords[:, 1] = 1 - coords[:, 1]
                attributes[f"TEXCOORD_{channel}"] = self._accessor(coords, "VEC2")

        bones = getattr(renderer, "m_Bones", None)
        if bones:
            # glTF evaluates a skin in its joints' coordinate space. Keep the
            # render node at scene level and animate the original hierarchy.
            node_index = self._append("nodes", {"name": mesh.m_Name})
            self.skinned_nodes.append(node_index)
        node = self.document["nodes"][node_index]
        if bones:
            joints = []
            for bone in bones:
                if bone:
                    bone_reader = bone.deref()
                    joint = self.nodes.get((bone_reader.assets_file, bone_reader.path_id))
                else:
                    joint = None
                if joint is None:
                    raise ValueError(f"Mesh '{mesh.m_Name}' references a bone outside the exported hierarchy.")
                joints.append(joint)
            if len(mesh.m_BindPose) != len(joints) or handler.m_BoneIndices is None:
                raise ValueError(f"Skin data for '{mesh.m_Name}' could not be decoded.")
            bind = np.asarray([
                [[getattr(matrix, f"e{row}{col}") for col in range(4)] for row in range(4)]
                for matrix in mesh.m_BindPose
            ], dtype="<f4")
            bind[:, 0, :] *= -1
            bind[:, :, 0] *= -1
            indices = np.asarray(handler.m_BoneIndices)
            # Unity can omit weights when each vertex has one joint index,
            # even when different vertices are attached to different joints.
            weights = (
                np.ones((count, 1), dtype="<f4")
                if handler.m_BoneWeights is None and indices.shape == (count, 1)
                else np.asarray(handler.m_BoneWeights, dtype="<f4")
            )
            if weights.ndim != 2 or len(weights) != count or indices.shape != weights.shape or weights.shape[1] > 4:
                raise ValueError(f"Skin channels for '{mesh.m_Name}' do not match its vertices.")
            padding = 4 - weights.shape[1]
            weights = np.pad(weights, ((0, 0), (0, padding)))
            indices = np.pad(indices, ((0, 0), (0, padding)))
            total = weights.sum(axis=1)
            weights[total == 0, 0] = 1
            weights /= weights.sum(axis=1)[:, None]
            indices[weights == 0] = 0
            if np.any(indices < 0) or np.any(indices >= len(joints)):
                raise ValueError(f"Mesh '{mesh.m_Name}' has out-of-range bone weights.")
            attributes["JOINTS_0"] = self._accessor(indices, "VEC4", "<u2")
            attributes["WEIGHTS_0"] = self._accessor(weights, "VEC4")
            node["skin"] = self._append("skins", {
                "joints": joints,
                "skeleton": self.paths[""],
                "inverseBindMatrices": self._accessor(bind.transpose(0, 2, 1), "MAT4"),
            })

        targets, target_names, target_frames = self._morph_targets(mesh, count)
        primitives = []
        for slot, triangles in enumerate(handler.get_triangles()):
            if not triangles:
                continue
            indices = np.asarray(triangles)[:, [0, 2, 1]] + (mesh.m_SubMeshes[slot].baseVertex or 0)
            if np.any(indices < 0) or np.any(indices >= count):
                raise ValueError(f"Mesh '{mesh.m_Name}' has invalid indices.")
            index_type = "<u2" if count <= 65535 else "<u4"
            primitive = {"attributes": attributes,
                         "indices": self._accessor(indices.reshape(-1), "SCALAR", index_type)}
            if slot < len(renderer.m_Materials) and renderer.m_Materials[slot]:
                try:
                    primitive["material"] = self._material(renderer.m_Materials[slot])
                except (FileNotFoundError, KeyError, ValueError):
                    self.warnings.add(f"Material unavailable for {mesh.m_Name}, slot {slot + 1}")
            if targets:
                primitive["targets"] = [
                    {name: accessor for name, accessor in target.items() if name in attributes}
                    for target in targets
                ]
            primitives.append(primitive)
        if primitives:
            self._record_source(reader, mesh.m_Name)
            output = {
                "name": mesh.m_Name,
                "primitives": primitives,
                "extras": {"unityPathID": str(reader.path_id)},
            }
            if targets:
                output["extras"].update(targetNames=target_names, unityFrameWeights=target_frames)
                current = getattr(renderer, "m_BlendShapeWeights", None) or []
                channels = mesh.m_Shapes.channels
                if len(current) == len(targets) and all(c.frameCount == 1 for c in channels):
                    node["weights"] = [value / frame if frame else 0 for value, frame in zip(current, target_frames)]
            node["mesh"] = self._append("meshes", output)

    def _animations(self):
        for asset in self.assets:
            if asset.obj_type.name != "AnimationClip":
                continue
            try:
                clip = asset._obj.parse_as_dict()
                tracks = list(transform_tracks(clip, self.paths))
            except (KeyError, TypeError, ValueError, struct.error) as exc:
                self.warnings.add(f"Animation '{asset.name}' could not be decoded: {exc}")
                continue
            if not tracks:
                continue
            channels, samplers = [], []
            inputs = {}
            for node, target, time, values in tracks:
                time = np.asarray(time, dtype="<f4")
                if not np.all(np.isfinite(values)) or not np.all(np.diff(time) > 0):
                    self.warnings.add(f"Animation '{asset.name}' contains an invalid track.")
                    continue
                key = time.tobytes()
                if key not in inputs:
                    inputs[key] = self._accessor(time, "SCALAR", bounds=True)
                channels.append({"sampler": len(samplers), "target": {"node": node, "path": target}})
                samplers.append({
                    "input": inputs[key],
                    "output": self._accessor(values, "VEC4" if target == "rotation" else "VEC3"),
                    "interpolation": "LINEAR",
                })
            if channels:
                self._record_source(asset._obj, asset.name)
                self._append("animations", {"name": asset.name, "channels": channels, "samplers": samplers})

    def export(self, root, destination: Path) -> Path:
        root_index = self._node(root, "")
        for node, renderer, mesh in self.renderers:
            self._mesh(node, renderer, mesh)
        if not self.document.get("meshes"):
            raise ValueError("No renderable meshes were found. Open the model's mesh bundles too.")
        self._animations()
        self.document["scenes"] = [{"nodes": [root_index, *self.skinned_nodes]}]
        self.document["buffers"] = [{"byteLength": len(self.binary)}]
        if self.warnings:
            self.document["extras"] = {"exportWarnings": sorted(self.warnings)}
        metadata = json.dumps(self.document, ensure_ascii=False, allow_nan=False).encode()
        metadata += b" " * (-len(metadata) % 4)
        self.binary.extend(b"\0" * (-len(self.binary) % 4))
        with destination.open("wb") as stream:
            stream.write(struct.pack("<4sII", b"glTF", 2, 28 + len(metadata) + len(self.binary)))
            stream.write(struct.pack("<I4s", len(metadata), b"JSON"))
            stream.write(metadata)
            stream.write(struct.pack("<I4s", len(self.binary), b"BIN\0"))
            stream.write(self.binary)
        return destination
