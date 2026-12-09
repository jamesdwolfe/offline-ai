"""Platform command construction; no desktop windows are opened by unit tests."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import platform_support


class FolderBrowserTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="offline-ai-folder-test-")
        self.folder = Path(self.temporary.name) / "Project ; literal.app"
        self.folder.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def test_mac_reveals_even_app_named_directories_without_executing_them(self):
        with patch.object(platform_support.sys, "platform", "darwin"), \
                patch.object(platform_support.subprocess, "run") as run:
            platform_support.reveal_folder(self.folder)
        self.assertEqual(run.call_args.args[0], ["/usr/bin/open", "-R", str(self.folder.resolve())])
        self.assertFalse(run.call_args.kwargs.get("shell", False))
        self.assertEqual(run.call_args.kwargs["timeout"], 10)

    def test_windows_uses_directory_explore_verb(self):
        with patch.object(platform_support.sys, "platform", "win32"), \
                patch.object(platform_support.os, "startfile", create=True) as start, \
                patch.object(platform_support.subprocess, "run") as run:
            platform_support.reveal_folder(self.folder)
        start.assert_called_once_with(str(self.folder.resolve()), "explore")
        run.assert_not_called()

    def test_linux_uses_fixed_launcher_and_literal_argv(self):
        with patch.object(platform_support.sys, "platform", "linux"), \
                patch.object(platform_support.subprocess, "run") as run:
            platform_support.reveal_folder(self.folder)
        self.assertEqual(run.call_args.args[0], ["/usr/bin/xdg-open", str(self.folder.resolve())])
        self.assertFalse(run.call_args.kwargs.get("shell", False))

    def test_files_missing_folders_and_unsupported_hosts_are_rejected(self):
        target = self.folder / "file.txt"
        target.write_text("not a directory")
        with patch.object(platform_support.subprocess, "run") as run:
            with self.assertRaises(NotADirectoryError):
                platform_support.reveal_folder(target)
            with self.assertRaises(FileNotFoundError):
                platform_support.reveal_folder(self.folder / "missing")
            with patch.object(platform_support.sys, "platform", "unsupported"), self.assertRaises(OSError):
                platform_support.reveal_folder(self.folder)
        run.assert_not_called()
