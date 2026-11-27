import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from models.asset_model import AssetInfo
from models.core_model import ABVMECore
from views.main_window import ABVMEMainWindow


class WorkspaceChangesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.settings = QSettings(str(Path(directory.name) / "settings.ini"), QSettings.Format.IniFormat)
        self.window = ABVMEMainWindow(self.settings)

    def test_file_menu_remains_available_during_load(self):
        self.window._on_loading_started("Loading")
        self.assertTrue(self.window.menuBar().isEnabled())
        self.assertTrue(self.window._file_menu.isEnabled())
        self.assertFalse(self.window.open_action.isEnabled())
        self.assertFalse(self.window.centralWidget().isEnabled())

        self.window._on_loading_finished("Finished")
        self.assertTrue(self.window.open_action.isEnabled())
        self.assertTrue(self.window.centralWidget().isEnabled())

    def test_append_bypasses_discard_confirmation(self):
        vm = self.window.viewmodel
        vm.core = Mock(spec=ABVMECore)
        vm.core.count_unsaved_assets.return_value = 2
        with (
            patch.object(vm, "load_files_from_paths", return_value=True) as load,
            patch.object(self.window, "_ask_yes_no", return_value=False) as confirm,
        ):
            self.assertFalse(self.window._open_bundle_paths(["bundle.ab"]))
            confirm.assert_called_once()
            load.assert_not_called()
            self.assertTrue(self.window._open_bundle_paths(["bundle.ab"], append=True))
            confirm.assert_called_once()
            load.assert_called_once_with(["bundle.ab"], append=True)

    def test_drop_chooser_forwards_only_the_selected_mode(self):
        with patch.object(self.window, "_open_bundle_paths") as open_bundles:
            for label, append in (("Add Files", True), ("Open New", False)):
                self.window._offer_bundle_drop(["bundle.ab"])
                box = self.app.activeModalWidget()
                self.assertIs(box, self.window._bundle_drop_dialog)
                self.assertIsInstance(box, QMessageBox)
                buttons = sorted(box.buttons(), key=lambda button: button.x())
                self.assertEqual(
                    [button.text().replace("&", "") for button in buttons],
                    ["Cancel", "Open New", "Add Files"],
                )
                next(button for button in buttons if button.text() == label).click()
                open_bundles.assert_called_once_with(["bundle.ab"], append=append)
                open_bundles.reset_mock()

            self.window._offer_bundle_drop(["bundle.ab"])
            box = self.app.activeModalWidget()
            box.button(QMessageBox.StandardButton.Cancel).click()
            open_bundles.assert_not_called()

    def test_recent_sets_are_persisted_bounded_and_deduplicated(self):
        vm = self.window.viewmodel
        root = Path(self.settings.fileName()).parent
        for index in range(12):
            vm._remember_recent_files([str(root / f"{index}.bundle")])
        pair = [str(root / name) for name in ("a.bundle", "b.bundle")]
        vm._remember_recent_files(pair)
        vm._remember_recent_files(pair[::-1])
        reread = ABVMEMainWindow(self.settings).viewmodel
        self.assertEqual(reread.recent_file_sets()[0], pair)
        self.assertEqual(reread.recent_file_sets().count(pair), 1)
        self.assertEqual(len(reread.recent_file_sets()), 10)
        reread.clear_recent_files()
        self.assertEqual(vm.recent_file_sets(), [])

    def test_recent_menu_keeps_long_labels_compact_and_opens_full_paths(self):
        paths = [
            f"/bundles/characters/ch0339/{'long-character-asset-name-' * 5}{index}.bundle"
            for index in range(4)
        ]
        menu = self.window.recent_menu
        with (
            patch.object(self.window.viewmodel, "recent_file_sets", return_value=[paths]),
            patch.object(self.window, "_open_recent") as open_recent,
        ):
            self.window._populate_recent_menu()
            action = menu.actions()[0]
            self.assertIn("…", action.text())
            self.assertTrue(action.text().endswith(" (+2)"))
            self.assertLessEqual(menu.fontMetrics().horizontalAdvance(action.text()), 340)
            self.assertTrue(menu.toolTipsVisible())
            self.assertIn("<br>", action.toolTip())
            self.assertIn("3.bundle", action.toolTip())
            for item in menu.actions():
                if not item.isSeparator():
                    self.assertFalse(item.icon().isNull())
            action.trigger()
            open_recent.assert_called_once_with(paths)

    def test_mixed_export_skips_unsupported_and_disambiguates_filenames(self):
        vm = self.window.viewmodel
        first, second = (Mock(spec=AssetInfo) for _ in range(2))
        for asset in (first, second):
            asset.is_exportable = True
            asset.export_filename.return_value = "banner.png"
            asset.export.return_value = SimpleNamespace(is_success=True, message="Exported")
        unsupported = Mock(spec=AssetInfo)
        unsupported.is_exportable = False
        root = Path(self.settings.fileName()).parent
        self.assertEqual(vm.export_multiple_assets([first, unsupported, second], root), (2, 2))
        first.export.assert_called_once_with(root, "banner.png")
        second.export.assert_called_once_with(root, "banner_2.png")
        unsupported.export.assert_not_called()
