"""Backward-compatibility tests for editions without the new metadata tables."""
import importlib.util
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = importlib.util.spec_from_file_location("lex_bible_metadata_under_test", os.path.join(ROOT, "lex.py"))
lex = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lex)


class LegacyBibleMetadataTest(unittest.TestCase):
    def test_book_scan_and_vocabulary_fallback_remain_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "legacy.db")
            conn = sqlite3.connect(db_path)
            try:
                conn.executescript(
                    "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                    "CREATE TABLE bible (id INTEGER PRIMARY KEY, reference TEXT, text TEXT);"
                    "INSERT INTO metadata VALUES ('reference_prefix', 'esv');"
                    "INSERT INTO bible VALUES (1, 'esv:John:1:1', 'The word was God');"
                )
                conn.commit()
            finally:
                conn.close()

            with mock.patch.object(lex, "get_bible_path", return_value=db_path), \
                 mock.patch.object(lex, "HISTORY_FILE", os.path.join(tmp, "history")):
                agent = lex.LexAgent("esv")

            self.assertEqual(agent.canon_map["john"], "John")
            self.assertEqual(agent.reverse_canon_map["John"], "John")
            self.assertEqual(agent.bible_db.word_frequencies()["word"], 1)

    def test_precomputed_vocabulary_preserves_and_extends_corrections(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            lex, "HISTORY_FILE", os.path.join(tmp, "history")
        ):
            agent = lex.LexAgent("esv")
            self.assertEqual(agent.fuzzy_search_query("covennt")[0], "covenant")
            self.assertEqual(agent.fuzzy_search_query("xovenant")[0], "covenant")
            self.assertEqual(agent.fuzzy_search_query("govenant")[0], "covenant")


if __name__ == "__main__":
    unittest.main()
