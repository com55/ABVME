"""
Application Entry Point
Main application launcher for Asset Bundles Viewer Modifier and Exporter
"""

import logging
import multiprocessing
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from utilities.launch_coalescer import LaunchCoalescer
from utilities.resource_path import get_resource_path


# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s.%(msecs)03d] %(levelname)s (%(funcName)s): %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)


def get_file_args() -> list[str]:
    """
    Extract valid file paths from command line arguments.

    Returns:
        List of valid file paths from sys.argv[1:]
    """
    file_paths = []
    for arg in sys.argv[1:]:
        path = Path(arg)
        if path.is_file():
            file_paths.append(str(path.resolve()))
    return file_paths


def load_stylesheet(app: QApplication):
    """Load QSS stylesheet"""
    try:
        stylesheet_path = get_resource_path("styles.qss")
        assets_path = get_resource_path("assets").as_posix()

        with open(stylesheet_path, "r", encoding="utf-8") as f:
            style = f.read()
            # Replace relative asset paths with absolute paths for exe compatibility
            style = style.replace("url(assets/", f"url({assets_path}/")
            app.setStyleSheet(style)
    except Exception as e:
        logging.error(f"Could not load stylesheet: {e}")


def configure_x11_screen_fallback() -> None:
    """Use the X11 root screen when RandR advertises no monitors."""
    if not sys.platform.startswith("linux") or not os.environ.get("DISPLAY"):
        return
    if "QT_XCB_NO_XRANDR" in os.environ:
        return
    platform = os.environ.get("QT_QPA_PLATFORM", "").split(":", 1)[0]
    if platform and platform != "xcb":
        return
    if not platform and (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland"):
        return
    try:
        result = subprocess.run(
            ["xrandr", "--listactivemonitors"],
            capture_output=True, text=True, check=True, timeout=1,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.SubprocessError):
        return
    first_line = result.stdout.splitlines()[:1]
    if first_line == ["Monitors: 0"]:
        # Qt otherwise reports a 0×0 screen, leaving menus and dialogs invisible.
        os.environ["QT_XCB_NO_XRANDR"] = "1"


def main():
    """Main application entry point"""
    # Required for Windows multiprocessing support
    multiprocessing.freeze_support()

    file_args = get_file_args()

    app = QApplication.instance()
    if not isinstance(app, QApplication):
        configure_x11_screen_fallback()
        app = QApplication(sys.argv)

    # Coalesce concurrent launches (e.g. multi-select Open in Explorer spawns
    # one process per file) into a single instance. Sequential launches outside
    # the collection window each spawn their own window.
    coalescer = LaunchCoalescer("ABVME_Launch")
    paths = coalescer.collect(file_args)
    if paths is None:
        # Files forwarded to an in-flight collector — exit silently.
        return

    # Import the window only in the process that will show it, so sibling
    # launches can forward paths without loading UnityPy / the full UI.
    from views.main_window import ABVMEMainWindow

    app.setStyle("Fusion")
    load_stylesheet(app)

    window = ABVMEMainWindow()
    window.show()

    if paths:
        window.viewmodel.load_files_from_paths(paths)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
