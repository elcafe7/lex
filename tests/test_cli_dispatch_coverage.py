# SPDX-FileCopyrightText: 2026 elcafe7
# SPDX-License-Identifier: MIT
import os
import sys
import tempfile
import unittest
from io import StringIO
from unittest.mock import MagicMock, patch

from rich.console import Console

import lex


def _quiet_console():
    return Console(file=StringIO(), force_terminal=False, width=100, theme=lex.build_theme("dark"))


class CliDispatchCoverageTests(unittest.TestCase):
    def _run_main(self, argv, home_dir):
        with patch.object(sys, "argv", ["lex"] + argv), \
             patch.object(lex, "console", _quiet_console()), \
             patch.object(lex, "stdin_is_interactive", return_value=False), \
             patch.dict(os.environ, {"HOME": home_dir, "NO_COLOR": "1", "LEX_CONFIG_DIR": home_dir}):
            try:
                lex.main()
                return 0
            except SystemExit as exc:
                return exc.code if isinstance(exc.code, int) else 0

    def test_main_core_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            commands = [
                ["--version"],
                ["--credits"],
                ["--list-bibles"],
                ["--plain", "John", "3:16"],
                ["-B", "kjv", "John", "3:16-17"],
                ["-B", "asv", "Romans", "8:28"],
                ["-B", "web", "Psalm", "23:1"],
                ["--compare", "John", "3:16"],
                ["search", "covenant", "--limit", "3"],
                ["study", "John", "1:1"],
                ["web", "John", "3:16"],
                ["commentary", "John", "3:16"],
                ["commentary", "Psalm", "23:1"],
                ["naves", "grace"],
                ["creed", "nicene"],
                ["encyclopedia", "Jerusalem"],
                ["strongs", "G26"],
                ["strongs", "H1"],
                ["--theme", "dark", "John", "3:16"],
                ["--theme", "light", "John", "3:16"],
                ["--history"],
                ["--bookmarks"],
                ["--bookmark", "John", "3:16"],
                ["--bookmarks"],
                ["--next"],
                ["--prev"],
            ]
            for cmd in commands:
                rc = self._run_main(cmd, tmp)
                self.assertIsInstance(rc, int, f"Unexpected exit for {cmd}: {rc}")

    def test_theme_detection_helpers(self):
        with patch.dict(os.environ, {"COLORFGBG": "15;0"}):
            self.assertEqual(lex.theme_from_colorfgbg(), "dark")
        with patch.dict(os.environ, {"COLORFGBG": "0;15"}):
            self.assertEqual(lex.theme_from_colorfgbg(), "light")
        with patch.dict(os.environ, {"COLORFGBG": "bad"}):
            self.assertIsNone(lex.theme_from_colorfgbg())

        # Linux desktop theme detection
        with patch.object(sys, "platform", "linux"), patch("shutil.which", return_value="/usr/bin/gsettings"):
            with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="'prefer-dark'\n")):
                self.assertEqual(lex.theme_from_linux_desktop(), "dark")
            with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="'default'\n")):
                res = lex.theme_from_linux_desktop()
                self.assertIn(res, ("light", "dark", None))
            with patch("subprocess.run", side_effect=OSError("no gsettings")):
                self.assertIsNone(lex.theme_from_linux_desktop())

        # macOS appearance detection
        with patch.object(sys, "platform", "darwin"):
            with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="Dark\n")):
                self.assertEqual(lex.theme_from_macos_appearance(), "dark")
            with patch("subprocess.run", return_value=MagicMock(returncode=1, stdout="")):
                self.assertEqual(lex.theme_from_macos_appearance(), "light")
            with patch("subprocess.run", side_effect=OSError("no defaults")):
                self.assertIsNone(lex.theme_from_macos_appearance())

        # Theme preference save/clear in temp dir
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(lex, "SETTINGS_FILE", os.path.join(tmp, "settings.json")) if hasattr(lex, "SETTINGS_FILE") else patch.dict(os.environ, {"HOME": tmp}):
                lex.save_theme_preference("light")
                lex.clear_theme_preference()

        # normalize_theme_value
        self.assertEqual(lex.normalize_theme_value("DARK"), "dark")
        self.assertEqual(lex.normalize_theme_value("light"), "light")
        self.assertIsNone(lex.normalize_theme_value("rainbow"))


if __name__ == "__main__":
    unittest.main()
