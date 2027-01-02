# SPDX-FileCopyrightText: 2026 elcafe7
# SPDX-License-Identifier: MIT
import os
import tempfile
import unittest
from io import StringIO
from unittest.mock import patch

from rich.console import Console

import lex


def _quiet_console():
    return Console(file=StringIO(), force_terminal=False, width=100, theme=lex.build_theme("dark"))


class ExportCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agent = lex.LexAgent(bible_id="kjv")

    def _export_patches(self, tmp):
        return [
            patch.object(lex, "console", _quiet_console()),
            patch.object(self.agent, "open_export"),
            patch.object(self.agent, "open_exports_folder"),
            patch.object(self.agent, "study_export_dir", return_value=tmp),
            patch.object(self.agent, "search_export_dir", return_value=tmp),
            patch.object(self.agent, "exports_dir", return_value=tmp) if hasattr(self.agent, "exports_dir") else patch("os.getcwd", return_value=tmp),
        ]

    def test_export_read_png_ratios_and_themes(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(lex, "console", _quiet_console()):
                for ratio in ("16:9", "4:5", "1:1", "9:16"):
                    for mode in ("dark", "light"):
                        lex.ACTIVE_THEME_MODE = mode
                        out = os.path.join(tmp, f"verse_{ratio.replace(':', 'x')}_{mode}.png")
                        res = self.agent.export_read_png(
                            "John 3:16 (KJV)",
                            "For God so loved the world, that he gave his only begotten Son, "
                            "that whosoever believeth in him should not perish, but have everlasting life.",
                            out,
                            ratio=ratio,
                        )
                        self.assertEqual(res, out)
                        self.assertTrue(os.path.isfile(out))
                        self.assertGreater(os.path.getsize(out), 100)

    def test_export_verses_pptx_dark_and_light(self):
        verses = [
            ("John 3:16", "For God so loved the world, that he gave his only begotten Son."),
            ("John 3:17", "For God sent not his Son into the world to condemn the world; " * 5),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(lex, "console", _quiet_console()):
                for mode in ("dark", "light"):
                    lex.ACTIVE_THEME_MODE = mode
                    out = os.path.join(tmp, f"verses_{mode}.pptx")
                    res = self.agent.export_verses_pptx(verses, out, "John 3:16-17")
                    self.assertEqual(res, out)
                    self.assertTrue(os.path.isfile(out))
                    self.assertGreater(os.path.getsize(out), 1000)

    def test_study_export_data_docx_and_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(lex, "console", _quiet_console()), \
                 patch.object(self.agent, "study_export_dir", return_value=tmp), \
                 patch.object(self.agent, "open_export"):
                data = self.agent.build_study_export_data("kjv:John:1:1")
                self.assertIsNotNone(data)
                self.assertIn("display_ref", data)
                self.assertIsNone(self.agent.build_study_export_data("kjv:NotABook:99:99"))

                docx_path = self.agent.export_study_docx("kjv:John:1:1")
                self.assertIsNotNone(docx_path)
                self.assertTrue(os.path.isfile(docx_path))

                pdf_path = self.agent.export_study_pdf("kjv:John:1:1")
                self.assertIsNotNone(pdf_path)
                self.assertTrue(os.path.isfile(pdf_path))

                # OT (Hebrew) verse for Hebrew branch coverage
                ot_data = self.agent.build_study_export_data("kjv:Genesis:1:1")
                self.assertIsNotNone(ot_data)
                ot_pdf = self.agent.export_study_pdf("kjv:Genesis:1:1")
                self.assertIsNotNone(ot_pdf)
                self.assertTrue(os.path.isfile(ot_pdf))

    def test_web_export_data_docx_and_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(lex, "console", _quiet_console()):
                data = self.agent.build_web_export_data("kjv:John:3:16")
                self.assertIsNotNone(data)
                self.assertIsNone(self.agent.build_web_export_data("NotABook 99:99"))

                from docx import Document
                doc = Document()
                self.agent.add_web_to_docx(doc, data)
                out_docx = os.path.join(tmp, "web.docx")
                doc.save(out_docx)
                self.assertTrue(os.path.isfile(out_docx))

                story = self.agent.build_web_pdf_story(data)
                self.assertGreater(len(story), 0)

    def test_search_export_docx_and_pdf(self):
        state = self.agent.resolve_search("covenant", page=1, limit=5)
        self.assertIsNotNone(state)
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(lex, "console", _quiet_console()), \
                 patch.object(self.agent, "search_export_dir", return_value=tmp), \
                 patch.object(self.agent, "open_export"):
                docx_path = self.agent.export_search_docx(state)
                self.assertIsNotNone(docx_path)
                self.assertTrue(os.path.isfile(docx_path))

                pdf_path = self.agent.export_search_pdf(state)
                self.assertIsNotNone(pdf_path)
                self.assertTrue(os.path.isfile(pdf_path))

    def test_handle_bulk_export_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(lex, "console", _quiet_console()), \
                 patch.object(self.agent, "open_export"), \
                 patch.object(self.agent, "open_exports_folder"), \
                 patch.object(self.agent, "study_export_dir", return_value=tmp), \
                 patch.object(self.agent, "search_export_dir", return_value=tmp), \
                 patch.dict(os.environ, {"HOME": tmp}):
                self.agent.handle_bulk_export("John 3:16, Romans 8:28", mode="read", format="pptx", theme="dark")
                self.agent.handle_bulk_export("John 3:16", mode="read", format="png", ratio="4:5", theme="light")
                self.agent.handle_bulk_export("John 1:1", mode="study", format="docx", theme="auto")
                self.agent.handle_bulk_export("John 1:1", mode="study", format="pdf", theme="auto")
                self.agent.handle_bulk_export("John 3:16", mode="web", format="docx", theme="auto")
                self.agent.handle_bulk_export("John 3:16", mode="web", format="pdf", theme="auto")
                self.agent.handle_bulk_export("NotABook 99:99", mode="read", format="pptx")

    def test_prompt_exports_mocked(self):
        state = self.agent.resolve_search("grace", page=1, limit=3)
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(lex, "console", _quiet_console()), \
                 patch.object(self.agent, "open_export"), \
                 patch.object(self.agent, "open_exports_folder"), \
                 patch.object(self.agent, "study_export_dir", return_value=tmp), \
                 patch.object(self.agent, "search_export_dir", return_value=tmp), \
                 patch.dict(os.environ, {"HOME": tmp}):
                with patch.object(lex, "ask", side_effect=["o", "d"]):
                    self.agent.prompt_study_export("kjv:John:1:1")
                with patch.object(lex, "ask", side_effect=["f"]):
                    self.agent.prompt_study_export("kjv:John:1:1")
                with patch.object(lex, "ask", side_effect=["p"]):
                    self.agent.prompt_study_export("kjv:John:1:1")
                with patch.object(lex, "ask", side_effect=["q"]):
                    self.agent.prompt_study_export("kjv:John:1:1")
                with patch.object(lex, "ask", side_effect=["o", "d"]):
                    self.agent.prompt_search_export(state)
                with patch.object(lex, "ask", side_effect=["f"]):
                    self.agent.prompt_search_export(state)
                with patch.object(lex, "ask", side_effect=["p"]):
                    self.agent.prompt_search_export(state)
                with patch.object(lex, "ask", side_effect=["q"]):
                    self.agent.prompt_search_export(state)
                with patch.object(lex, "ask", side_effect=["i", "1", "d"]):
                    self.agent.prompt_bulk_export("John 3:16", "read")
                with patch.object(lex, "ask", side_effect=["q"]):
                    self.agent.prompt_bulk_export("John 3:16", "study")


if __name__ == "__main__":
    unittest.main()
