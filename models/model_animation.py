"""Sample Unity transform animation channels for glTF."""

from collections import defaultdict
import math
import struct
from zlib import crc32

import numpy as np


_TRANSFORMS = {
    1: ("translation", 3),
    2: ("rotation", 4),
    3: ("scale", 3),
}


def _packed_tracks(clip, paths):
    muscle = clip.get("m_MuscleClip")
    bindings = (clip.get("m_ClipBindingConstant") or {}).get("genericBindings", [])
    if not muscle or not bindings:
        return
    packed = muscle["m_Clip"]["data"]
    streams = packed["m_StreamedClip"]
    dense = packed["m_DenseClip"]
    constants = (packed.get("m_ConstantClip") or {}).get("data", [])
    stream_count = int(streams["curveCount"])
    dense_count = int(dense["m_CurveCount"])
    start, stop = muscle["m_StartTime"], muscle["m_StopTime"]
    rate = clip.get("m_SampleRate") or 30
    if not all(math.isfinite(v) for v in (start, stop, rate)) or rate <= 0 or stop <= start:
        return
    time = np.linspace(start, stop, max(2, int(round((stop - start) * rate)) + 1))

    keys = defaultdict(list)
    words = np.asarray(streams["data"], dtype="<u4").tobytes()
    frame_header = struct.Struct("<fi")
    curve_key = struct.Struct("<i4f")
    cursor = 0
    while cursor < len(words):
        stamp, count = frame_header.unpack_from(words, cursor)
        cursor += frame_header.size
        end = cursor + count * curve_key.size
        if count < 0 or end > len(words):
            raise ValueError("Invalid streamed animation frame.")
        if math.isfinite(stamp):
            for channel, cubic, quadratic, slope, value in curve_key.iter_unpack(words[cursor:end]):
                keys[channel].append((stamp, cubic, quadratic, slope, value))
        cursor = end

    data = np.asarray(dense["m_SampleArray"], dtype="<f4").reshape(-1, dense_count) if dense_count else None
    dense_times = (
        dense["m_BeginTime"] + np.arange(len(data)) / dense["m_SampleRate"]
        if data is not None else None
    )

    def sample(index):
        if index < stream_count:
            key = np.asarray(keys[index])
            if not len(key):
                return None
            interval = np.maximum(0, np.searchsorted(key[:, 0], time + 1e-6, side="right") - 1)
            origin, cubic, quadratic, slope, value = key[interval].T
            elapsed = np.maximum(time - origin, 0)
            return ((cubic * elapsed + quadratic) * elapsed + slope) * elapsed + value
        column = index - stream_count
        if column < dense_count:
            return np.interp(time, dense_times, data[:, column])
        column -= dense_count
        return np.full(len(time), constants[column]) if column < len(constants) else None

    path_hashes = {crc32(name.encode()): node for name, node in paths.items()}
    channel = 0
    for binding in bindings:
        transform = binding["typeID"] == 4
        attribute = binding["attribute"]
        layout = _TRANSFORMS.get(attribute) if transform else None
        width = layout[1] if layout else 3 if transform and attribute == 4 else 1
        node = path_hashes.get(binding["path"])
        if layout is not None and node is not None:
            components = [sample(channel + axis) for axis in range(width)]
            if all(part is not None for part in components):
                yield node, layout[0], time - start, np.column_stack(components)
        channel += width


def transform_tracks(clip, paths):
    tracks = {(node, name): (times, values) for node, name, times, values in _packed_tracks(clip, paths)}
    for field, name, components in (
        ("m_PositionCurves", "translation", "xyz"),
        ("m_RotationCurves", "rotation", "xyzw"),
        ("m_ScaleCurves", "scale", "xyz"),
    ):
        for curve in clip.get(field, []):
            node = paths.get(curve["path"])
            keys = curve["curve"]["m_Curve"]
            if node is not None and keys:
                times = np.asarray([key["time"] for key in keys])
                values = np.asarray([[key["value"][axis] for axis in components] for key in keys])
                tracks[node, name] = (times, values)
    if not tracks:
        return
    start = min(times[0] for times, _ in tracks.values())
    for (node, name), (times, values) in tracks.items():
        if name == "translation":
            values[:, 0] *= -1
        elif name == "rotation":
            values[:, 1:3] *= -1
            length = np.linalg.norm(values, axis=1)
            values[length < 1e-12] = (0, 0, 0, 1)
            values /= np.linalg.norm(values, axis=1)[:, None]
            flips = np.sum(values[1:] * values[:-1], axis=1) < 0
            values[1:] *= np.where(np.cumsum(flips) % 2, -1, 1)[:, None]
        yield node, name, times - start, values
