"""Mocked platform routing: no macOS claims without execution on a real Mac."""
from pathlib import Path
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app
import platform_support as desktop


class PlatformRoutingTests(unittest.TestCase):
    def test_macos_state_uses_application_support(self):
        with patch.object(sys, "platform", "darwin"):
            self.assertEqual(app.state_root(), Path.home() / "Library/Application Support/XPostTraffic/jobs")

    def test_macos_open_folder_uses_separate_arguments(self):
        with tempfile.TemporaryDirectory(prefix="folder with spaces ") as folder, \
             patch.object(sys, "platform", "darwin"), patch.object(desktop.subprocess, "Popen") as launch:
            desktop.open_folder(folder)
            launch.assert_called_once_with(["/usr/bin/open", str(Path(folder).resolve())])

    def test_macos_picker_does_not_require_tk(self):
        result = subprocess.CompletedProcess([], 0, stdout="/Users/example/My Projects/\n", stderr="")
        with patch.object(sys, "platform", "darwin"), patch.object(desktop.subprocess, "run", return_value=result) as run:
            self.assertEqual(desktop.choose_folder(), "/Users/example/My Projects/")
            self.assertEqual(run.call_args.args[0][0], "/usr/bin/osascript")

    def test_macos_picker_cancel_is_empty(self):
        result = subprocess.CompletedProcess([], 1, stdout="", stderr="User canceled. (-128)")
        with patch.object(sys, "platform", "darwin"), patch.object(desktop.subprocess, "run", return_value=result):
            self.assertEqual(desktop.choose_folder(), "")

    def test_launcher_retains_unquoted_paths_with_spaces(self):
        spec = importlib.util.spec_from_file_location("local_launcher", ROOT / "scripts/launch.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        command = "/Users/example/My Projects/.venv/bin/python -X utf8 /Users/example/My Projects/app.py"
        responses = [subprocess.CompletedProcess([], 0, "Thu Dec 10 12:00:00 2026\n", ""),
                     subprocess.CompletedProcess([], 0, command + "\n", "")]
        with patch.object(sys, "platform", "darwin"), patch.object(module.subprocess, "run", side_effect=responses):
            self.assertEqual(module.process_identity(123), ("Thu Dec 10 12:00:00 2026", command))


if __name__ == "__main__":
    unittest.main()
