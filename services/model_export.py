"""Background export of a loaded Unity model to GLB."""

import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QThread

log = logging.getLogger("ABVME")


def export_info_path(destination: Path) -> Path:
    return destination.with_suffix(".export-info.json")


class ModelExportWorker(QThread):
    def __init__(self, assets, root, destination: Path, parent=None):
        super().__init__(parent)
        self.assets = assets
        self.root = root
        self.destination = destination
        self.warnings: list[str] = []
        self.error: str | None = None

    def run(self):
        try:
            from models.model_glb import ModelGlb

            with TemporaryDirectory(prefix=".abvme-model-", dir=self.destination.parent) as directory:
                temporary = Path(directory) / self.destination.name
                exporter = ModelGlb(self.assets)
                exporter.export(self.root, temporary)
                self.warnings = sorted(exporter.warnings)
                info = {
                    "model": exporter.document["nodes"][exporter.paths[""]]["name"],
                    "output": self.destination.name,
                    "sourceFiles": sorted(exporter.sources, key=str.casefold),
                    "warnings": self.warnings,
                }
                info_file = export_info_path(temporary)
                info_file.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                temporary.replace(self.destination)
                info_file.replace(export_info_path(self.destination))
        except Exception as exc:
            self.error = str(exc)
            log.exception("Model export failed")
