# SPDX-FileCopyrightText: 2026 elcafe7
# SPDX-License-Identifier: MIT
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from io import StringIO
from unittest.mock import MagicMock, patch

from rich.console import Console

import lex


def _quiet_console():
    return Console(file=StringIO(), force_terminal=False, width=100, theme=lex.build_theme("dark"))


class DisplayAndHelperCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agent = lex.LexAgent(bible_id="kjv")

    def test_display_intro_and_credits(self):
        with patch.object(lex, "console", _quiet_console()):
            self.agent.display_intro()
            self.agent.display_credits()

    def test_display_lxx_and_vulgate_study(self):
        with patch.object(lex, "console", _quiet_console()):
            # LXX study
            lxx_agent = lex.LexAgent(bible_id="lxx")
            mock_tokens = [
                {
                    "word_num": 1, "source_order": 1, "surface": "ἐν", "translit": "en", "lemma": "ἐν", "lemma_translit": "en",
                    "strongs": "G1722", "strong": "G1722", "candidate_strong": "", "candidate_confidence": None,
                    "candidate_count": None, "candidate_total": 0, "morph": "P", "pos": "Preposition", "gloss": "in", "english": "in",
                    "head": 0, "dependency": "", "bridge_greek": "", "bridge_hebrew": "בְּ",
                    "bridge_hebrew_strong": "H9003", "lexical_source": "strongs", "mapped_strongs": "G1722",
                    "candidate_strongs": "", "hebrew_strongs": "H9003", "hebrew_text": "בְּ",
                },
                {
                    "word_num": 2, "source_order": 2, "surface": "ἀρχῇ", "translit": "arche", "lemma": "ἀρχή", "lemma_translit": "arche",
                    "strongs": "", "strong": "", "candidate_strong": "G746", "candidate_strongs": "G746",
                    "candidate_confidence": 0.95, "candidate_count": 12, "candidate_total": 15, "morph": "N-DSF", "pos": "Noun",
                    "gloss": "beginning", "english": "beginning", "head": 1, "dependency": "obj",
                    "bridge_greek": "", "bridge_hebrew": "רֵאשִׁית", "bridge_hebrew_strong": "H7225",
                    "lexical_source": "candidate", "mapped_strongs": "", "hebrew_strongs": "H7225", "hebrew_text": "רֵאשִׁית",
                },
            ]
            with patch.object(lxx_agent, "get_lxx_tokens", return_value=mock_tokens):
                self.assertTrue(lxx_agent.display_lxx_study("lxx:Genesis:1:1", animate=False))
            self.assertFalse(lxx_agent.display_lxx_study("lxx:NotABook:99:99", animate=False))
            # Vulgate study
            vulg_agent = lex.LexAgent(bible_id="vulg")
            vulg_ref = f"{vulg_agent.bible_prefix}:Genesis:1:1"
            res_v = vulg_agent.display_vulgate_study(vulg_ref, animate=False)
            self.assertIsInstance(res_v, bool)
            vulg_agent.display_vulgate_study(f"{vulg_agent.bible_prefix}:John:1:1", animate=False)
            self.assertFalse(vulg_agent.display_vulgate_study("vulg:NotABook:99:99", animate=False))

    def test_render_manuscript_verse_and_profile(self):
        verse_payload = {
            "reference": "John 1:1",
            "coverage": {"witnessCount": 2, "matchCount": 2, "source": "CSNTM"},
            "witnesses": [
                {
                    "id": "P66",
                    "gaNum": "P66",
                    "primaryName": "Papyrus 66",
                    "dateRange": "c. 200",
                    "category": "Papyrus",
                    "text": "εν αρχη ην ο λογος",
                    "notes": "Complete opening verse",
                },
                {
                    "id": "01",
                    "gaNum": "01",
                    "primaryName": "Codex Sinaiticus",
                    "dateRange": "4th c.",
                    "category": "Majuscule",
                    "text": "εν αρχη ην ο λογος",
                },
            ],
        }
        profile_payload = {
            "profile": {
                "id": "01",
                "gaNum": "01",
                "primaryName": "Codex Sinaiticus",
                "dateRange": "4th century",
                "century": "4th",
                "language": "Greek",
                "material": "Parchment",
                "repository": "British Library",
                "city": "London",
                "contents": "Complete NT and partial OT",
                "notes": "Discovered at St. Catherine's",
                "url": "https://codexsinaiticus.org",
            },
            "verses": [
                {"reference": "John 1:1", "text": "εν αρχη ην ο λογος"},
                {"reference": "John 1:2", "text": "ουτος ην εν αρχη"},
            ],
        }
        with patch.object(lex, "console", _quiet_console()):
            self.agent.render_manuscript_verse(verse_payload, limit=5)
            self.agent.render_manuscript_verse({"reference": "John 1:1", "witnesses": []}, limit=5)
            self.agent.render_manuscript_profile(profile_payload, limit=5)
            self.agent.render_manuscript_profile({"profile": {"id": "P52"}, "verses": []}, limit=5)

    def test_display_creeds_navigator_sections_and_reader(self):
        with patch.object(lex, "console", _quiet_console()):
            with patch.object(lex, "stdin_is_interactive", return_value=False):
                self.agent.display_creed_navigator(None)
                self.agent.display_creed_navigator("nicene")
                self.agent.display_creed_navigator("westminster")
                self.agent.display_creed_navigator("nonexistent-creed-xyz")
            # Reader with mocked keys: next, prev, quit
            sections = [
                {"title": "Article 1", "body_parts": ["First section text."], "proofs": ["John 3:16"], "source": "TheologAI"},
                {"title": "Article 2", "body_parts": ["Second section text."], "proofs": [], "source": "TheologAI"},
            ]
            with patch.object(lex, "ask", side_effect=["n", "p", "q"]):
                with self.assertRaises(SystemExit):
                    self.agent.display_creed_reader("Sample Creed", sections, start_idx=0)
            self.agent.display_creed_reader("Empty", [], start_idx=0)

    def test_display_verse_web_search_naves_encyclopedia(self):
        with patch.object(lex, "console", _quiet_console()):
            self.assertTrue(self.agent.display_verse_web("John 3:16", limit=5))
            self.assertFalse(self.agent.display_verse_web("John 3", limit=5))
            self.assertFalse(self.agent.display_verse_web("NotABook 99:99", limit=5))

            self.assertTrue(self.agent.display_search("covenant", page=1, limit=5, interactive=False))
            self.assertFalse(self.agent.display_search("zzzznonexistentwordxyz", page=1, limit=5, interactive=False))

            self.agent.display_naves("grace")
            self.assertFalse(self.agent.display_naves("   "))
            self.agent.display_reverse_naves("John 3:16")
            self.assertFalse(self.agent.display_reverse_naves("John 3"))

            self.agent.display_encyclopedia("Jerusalem")
            self.assertFalse(self.agent.display_encyclopedia("   "))

    def test_get_adjacent_chapter_reference(self):
        nxt = self.agent.get_adjacent_chapter_reference("Genesis", 1, "next")
        self.assertIsNotNone(nxt)
        self.assertIn("Genesis:2:", nxt)
        prv = self.agent.get_adjacent_chapter_reference("Genesis", 2, "prev")
        self.assertIsNotNone(prv)
        self.assertIn("Genesis:1:", prv)
        before_gen1 = self.agent.get_adjacent_chapter_reference("Genesis", 1, "prev")
        self.assertIsNone(before_gen1)

    def test_theme_from_terminal_profiles(self):
        # iTerm2 light & dark profiles
        light_plist = plistlib.dumps({
            "New Bookmarks": [{
                "Name": "Default",
                "Background Color": {"Red Component": 0.95, "Green Component": 0.95, "Blue Component": 0.95},
            }]
        })
        dark_plist = plistlib.dumps({
            "New Bookmarks": [{
                "Name": "Default",
                "Background Color": {"Red Component": 0.05, "Green Component": 0.05, "Blue Component": 0.08},
            }]
        })
        with patch.object(sys, "platform", "darwin"), patch.dict(os.environ, {"TERM_PROGRAM": "iTerm.app", "ITERM_PROFILE": "Default"}):
            with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout=light_plist)):
                self.assertEqual(lex.theme_from_iterm_profile(), "light")
            with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout=dark_plist)):
                self.assertEqual(lex.theme_from_iterm_profile(), "dark")
            with patch("subprocess.run", side_effect=OSError("no defaults")):
                self.assertIsNone(lex.theme_from_iterm_profile())

        # Apple Terminal profile
        term_plist = plistlib.dumps({
            "Default Window Settings": "Basic",
            "Window Settings": {
                "Basic": {
                    "BackgroundColor": plistlib.dumps({
                        "$objects": ["$null", {"NSRGB": b"0.98 0.98 0.98"}]
                    })
                }
            }
        })
        with patch.object(sys, "platform", "darwin"), patch.dict(os.environ, {"TERM_PROGRAM": "Apple_Terminal"}):
            with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout=term_plist)):
                res = lex.theme_from_apple_terminal_profile()
                self.assertIn(res, ("light", "dark", None))
            with patch("subprocess.run", side_effect=OSError("no defaults")):
                self.assertIsNone(lex.theme_from_apple_terminal_profile())

    def test_run_setup_script(self):
        c = _quiet_console()
        with tempfile.TemporaryDirectory() as tmp:
            # No setup.sh / .venv -> None
            self.assertIsNone(lex.run_setup_script(c, tmp))
            os.makedirs(os.path.join(tmp, ".venv"))
            with open(os.path.join(tmp, "setup.sh"), "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\nexit 0\n")
            with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="", stderr="")):
                self.assertIsNone(lex.run_setup_script(c, tmp))
            with patch("subprocess.run", return_value=MagicMock(returncode=1, stdout="", stderr="boom")):
                err = lex.run_setup_script(c, tmp)
                self.assertIsNotNone(err)
            with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("bash", 10)):
                err = lex.run_setup_script(c, tmp)
                self.assertIsNotNone(err)


    def test_interactive_search_study_dictionary_and_open_export(self):
        with patch.object(lex, "console", _quiet_console()):
            # Interactive search loop: next, prev, read 1, export->quit, invalid, quit
            with patch.object(self.agent, "prompt_search_export"), \
                 patch.object(lex, "ask", side_effect=["n", "p", "r 1", "", "e", "", "x", "q"]):
                self.assertTrue(self.agent.display_search("covenant", page=1, limit=3, interactive=True))

            # prompt_study_actions: read, web, next, prev, export, quit
            with patch.object(self.agent, "prompt_study_export"), \
                 patch.object(lex, "ask", side_effect=["r", "w", "n", "p", "e", "q"]):
                self.agent.prompt_study_actions("kjv:John:1:1")

            # study_analysis_text
            txt = lex.study_analysis_text({
                "surface": "λόγος",
                "translit": "logos",
                "lemma": "λόγος",
                "lemma_translit": "logos",
                "strongs": "G3056",
                "morph": "N-NSM",
                "gloss": "word",
                "english": "Word",
            })
            self.assertIn("logos", txt.plain)

            # display_dictionary
            self.agent.display_dictionary("grace")
            self.agent.display_dictionary("zzznoentryxyz")
            self.assertFalse(self.agent.display_dictionary("   "))

            # display_creed_sections & interactive navigator
            with patch.object(lex, "stdin_is_interactive", return_value=True), \
                 patch.object(lex, "ask", side_effect=["q"]):
                self.agent.display_creed_navigator(None)

            # open_export on darwin & linux
            with tempfile.TemporaryDirectory() as tmp:
                f = os.path.join(tmp, "out.pdf")
                open(f, "wb").close()
                with patch.object(sys, "platform", "darwin"), patch("subprocess.Popen"):
                    self.agent.open_export(f)
                with patch.object(sys, "platform", "linux"), patch("shutil.which", return_value="/usr/bin/xdg-open"), patch("subprocess.Popen"):
                    self.agent.open_export(f)


if __name__ == "__main__":
    unittest.main()
