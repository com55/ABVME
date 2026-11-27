"""Background loading for Unity bundle files."""

import logging

from PySide6.QtCore import QThread, Signal

from models import ABVMECore


log = logging.getLogger("ABVME")


class LoaderWorker(QThread):
    progress = Signal(int, int, str)

    def __init__(self, core: ABVMECore, files: list[str], *, append: bool = False):
        super().__init__()
        self.core = core
        self.files = files
        self.append = append
        self.added_count = 0
        self.error_message: str | None = None

    def run(self):
        initial_count = len(self.core.source_paths)
        try:
            self.core.load_files(
                self.files, progress_callback=self.progress.emit, append=self.append,
            )
        except Exception as exc:
            log.exception("Could not load bundle files")
            self.error_message = str(exc)
        self.added_count = len(self.core.source_paths) - initial_count
