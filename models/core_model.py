"""
Core Model Layer - MVVM Pattern
Contains core business logic for loading and managing Unity assets
"""

from __future__ import annotations

import logging
import time
from copy import copy
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

from .asset_model import AssetInfo
from . import crc as crc_mod
from .crc import compute_crc32, crc_should_run, decimal_crc_from_stem
from .packers import PackerName, data_flag_has_blocks_info_at_end, resolve_packer
from .resource_patch import apply_resource_patch
from .save_options import (
    CrcMode,
    ResourcePatchMode,
    StreamCapture,
    parse_resource_patch_mode,
)

if TYPE_CHECKING:
    from UnityPy import Environment
    from UnityPy.enums import ClassIDType
    from UnityPy.files import BundleFile, SerializedFile, WebFile
    from UnityPy.streams.EndianBinaryReader import EndianBinaryReader

# Configure logger
log = logging.getLogger("ABVME")


def _available_asset_types() -> list[ClassIDType]:
    from UnityPy.enums import ClassIDType

    return [
        ClassIDType.Texture2D, ClassIDType.TextAsset, ClassIDType.Mesh,
        ClassIDType.Sprite, ClassIDType.SpriteAtlas, ClassIDType.AudioClip,
    ]


def __getattr__(name: str) -> list[ClassIDType]:
    if name == "available_assets":
        value = _available_asset_types()
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def filter_assets_by_available_types(
    assets: list[AssetInfo],
    available_types: list[ClassIDType],
    show_all: bool,
) -> list[AssetInfo]:
    """Return all assets or only those whose type is in available_types."""
    if show_all:
        return list(assets)
    allowed = set(available_types)
    return [asset for asset in assets if asset.obj_type in allowed]


class ABVMECore:
    """
    Core business logic for ABVME
    Handles loading Unity bundle files and managing assets
    """

    def __init__(self):
        self._env: Environment
        self._all_assets: list[AssetInfo] = []
        self._assets_indexed = False
        self._stream_captures: dict[tuple[str, int], StreamCapture] = {}
        self._original_crc32: dict[str, int] = {}

    @property
    def source_paths(
        self,
    ) -> list[dict[str, SerializedFile | BundleFile | WebFile | EndianBinaryReader]]:
        """Get list of loaded source file paths"""
        return [{path: file} for path, file in self._env.files.items()] if hasattr(self, "_env") else []

    def load_files(
        self,
        file_list: list[str],
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        *,
        append: bool = False,
    ) -> list[AssetInfo]:
        """
        Load Unity bundle files from file paths

        Args:
            file_list: List of file paths to load
            progress_callback: Optional callback function(current, total, filename) for progress updates

        Returns:
            List of AssetInfo objects extracted from bundles
        """
        from UnityPy import Environment
        from UnityPy.files import BundleFile

        if append and hasattr(self, "_env"):
            env = self._env
        else:
            env = Environment()
            self._all_assets = []
            self._stream_captures = {}
            self._original_crc32 = {}

        known = {Path(path).resolve() for path in env.files}
        for idx, file in enumerate(file_list, start=1):
            if progress_callback:
                progress_callback(idx, len(file_list), file)
            resolved = Path(file).resolve()
            if resolved in known:
                continue
            try:
                payload = Path(file).read_bytes()
            except OSError as exc:
                log.warning("Could not read %s: %s", file, exc)
                continue
            self._original_crc32[file] = compute_crc32(payload)
            if len(payload) < 8 or payload[:7] != b"UnityFS":
                log.warning("File %s does not have a UnityFS header", file)
                continue
            old_cabs = env.cabs.copy()
            attempts = min(100, len(payload) - 7)
            for trim in range(attempts):
                try:
                    bundle = env.load_file(payload[:-trim] if trim else payload, name=file)
                    if not isinstance(bundle, BundleFile):
                        raise ValueError("File could not be parsed as a bundle")
                except Exception as exc:
                    env.files.pop(file, None)
                    env.cabs.clear()
                    env.cabs.update(old_cabs)
                    if trim == attempts - 1:
                        log.warning("Failed to load %s: %s", file, exc)
                else:
                    known.add(resolved)
                    break

        self._env = env
        self._assets_indexed = False
        return self.get_available_assets()

    def get_available_assets(self, show_all: bool = False) -> list[AssetInfo]:
        """
        Extract available assets from loaded environment

        Args:
            show_all: When True, return every object in the environment.

        Returns:
            List of AssetInfo objects
        """
        if not self._assets_indexed:
            self._index_assets()

        return filter_assets_by_available_types(
            self._all_assets, _available_asset_types(), show_all
        )

    def _index_assets(self) -> None:
        bundle_file_dict = {v: k for k, v in self._env.files.items()}

        existing = {id(asset._obj) for asset in self._all_assets}
        for obj in self._env.objects:
            if id(obj) in existing:
                continue
            target = obj.assets_file
            source_path = bundle_file_dict.get(target) or bundle_file_dict.get(
                getattr(target, "parent", None), ""
            )
            try:
                asset = AssetInfo(
                    obj, source_path, register_stream_capture=self.register_stream_capture,
                )
            except Exception as exc:
                log.warning("Could not index an asset in %s: %s", source_path, exc)
                continue
            self._all_assets.append(asset)

        self._assets_indexed = True

    def original_crc32_for(self, source_path: str) -> int | None:
        return self._original_crc32.get(source_path)

    def register_stream_capture(
        self, source_path: str, path_id: int, capture: StreamCapture
    ) -> None:
        if not source_path:
            return
        key = (source_path, int(path_id))
        existing = self._stream_captures.get(key)
        if existing is not None:
            if capture.image_bytes:
                self._stream_captures[key] = replace(
                    existing, image_bytes=capture.image_bytes
                )
            return
        if not capture.path:
            return
        self._stream_captures[key] = capture

    def _patched_texture_data(self) -> dict[tuple[str, int], object]:
        found: dict[tuple[str, int], object] = {}
        for asset in self._all_assets:
            data = getattr(asset, "_readed_data", None)
            if data is None:
                continue
            try:
                path_id = int(asset._obj.path_id)
            except (TypeError, ValueError):
                continue
            found[(asset.source_path, path_id)] = data
        return found

    def revert_asset(self, asset: AssetInfo) -> bool:
        if not asset.revert():
            return False
        self._stream_captures.pop((asset.source_path, int(asset.path_id)), None)
        return True

    def count_unsaved_assets(self) -> int:
        return sum(asset.has_unsaved_changes for asset in self._all_assets)

    def save_file(
        self,
        file: str,
        output_path: str | Path,
        packer: PackerName = "original",
        *,
        crc_mode: CrcMode | str = CrcMode.AUTO,
        resource_patch_mode: ResourcePatchMode | str = ResourcePatchMode.RESOURCE_PATCH,
    ) -> list[str]:
        """
        Save a specific bundle file to output path

        Args:
            file: File name/path in loaded files
            output_path: Output file path
            packer: Compression method (none, lz4, lz4hc, lzma, or original)
        """
        from UnityPy.streams.EndianBinaryReader import EndianBinaryReader

        target_file = self._env.files.get(file)
        if not target_file or isinstance(target_file, EndianBinaryReader):
            raise FileNotFoundError(f"Bundle {file} is not loaded.")

        output_path = Path(output_path).resolve()
        return self._save_fileobj(
            target_file,
            output_path,
            packer,
            source_path=file,
            original_crc32=self.original_crc32_for(file),
            crc_mode=crc_mode,
            resource_patch_mode=resource_patch_mode,
        )

    def _desired_crc32(
        self,
        output_path: Path,
        source_path: str,
        original_crc32: int | None,
    ) -> int | None:
        if original_crc32 is not None:
            return original_crc32
        src = Path(source_path)
        if output_path.resolve() != src.resolve():
            try:
                return compute_crc32(src.read_bytes())
            except OSError:
                return None
        return decimal_crc_from_stem(src.stem)

    def _save_fileobj(
        self,
        file_obj: SerializedFile | BundleFile | WebFile,
        output_path: Path,
        packer: PackerName,
        *,
        source_path: str,
        original_crc32: int | None,
        crc_mode: CrcMode | str,
        resource_patch_mode: ResourcePatchMode | str,
    ) -> list[str]:
        """Apply resource patch, save, optional CRC, then write."""
        start_time = time.time()
        warnings: list[str] = []
        mode = parse_resource_patch_mode(resource_patch_mode)
        env = getattr(self, "_env", None)
        resolved = resolve_packer(packer)
        if mode is ResourcePatchMode.INLINE or not any(
            path == source_path for path, _ in self._stream_captures
        ):
            raw = file_obj.save(packer=resolved)
        else:
            # Apply resource layout changes to the output only. Revert and retries
            # need the original resource readers and the current inline edits.
            files = file_obj.files.copy()
            cabs = getattr(env, "cabs", {}).copy()
            objects = [
                (obj, obj.data)
                for obj in getattr(env, "objects", [])
                if obj.assets_file is file_obj or getattr(obj.assets_file, "parent", None) is file_obj
            ]
            patched_data = {}
            for key, data in self._patched_texture_data().items():
                if key in self._stream_captures and key[0] == source_path:
                    texture = copy(data)
                    texture.m_StreamData = copy(data.m_StreamData)
                    patched_data[key] = texture
            try:
                warnings.extend(apply_resource_patch(
                    file_obj=file_obj,
                    source_path=source_path,
                    captures=self._stream_captures,
                    mode=mode,
                    env=env,
                    patched_data=patched_data,
                ))
                raw = file_obj.save(packer=resolved)
            finally:
                file_obj.files.clear()
                file_obj.files.update(files)
                if hasattr(env, "cabs"):
                    env.cabs.clear()
                    env.cabs.update(cabs)
                for obj, data in objects:
                    obj.data = data

        if crc_should_run(crc_mode, file_obj):
            if data_flag_has_blocks_info_at_end(file_obj, resolved):
                msg = "CRC not applied: blocks info is at end of file"
                log.warning(msg)
                warnings.append(msg)
            else:
                desired = self._desired_crc32(output_path, source_path, original_crc32)
                if desired is None:
                    msg = "CRC not applied"
                    log.warning(msg)
                    warnings.append(msg)
                else:
                    try:
                        raw = crc_mod.crc_corrector(raw, desired)
                    except Exception as exc:
                        log.warning("CRC not applied: %s", exc)
                        warnings.append("CRC not applied")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "wb") as f:
            f.write(raw)
        for asset in self._all_assets:
            if asset.source_path == source_path:
                asset.mark_saved()
        log.info(f"Took {time.time() - start_time:.2f} seconds to save {output_path}")
        return warnings
