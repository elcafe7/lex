"""Tests for Lex's read-only, reusable SQLite access layer."""
import importlib.util
import os
import sqlite3
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = importlib.util.spec_from_file_location("lex_db_under_test", os.path.join(ROOT, "lex.py"))
lex = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lex)


class LexDBTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp_dir.name, "text.db")
        conn = sqlite3.connect(self.path)
        try:
            conn.execute("CREATE TABLE bible (reference TEXT, text TEXT)")
            conn.executemany(
                "INSERT INTO bible VALUES (?, ?)",
                [("esv:John:1:1", "In the beginning"), ("esv:John:1:2", "The word was with God")],
            )
            conn.commit()
        finally:
            conn.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_reuses_connection_and_supports_result_shapes(self):
        db = lex.LexDB(self.path)
        self.assertEqual(db.query_one("SELECT reference FROM bible ORDER BY reference")[0], "esv:John:1:1")
        first_connection = db.conn
        self.assertEqual(db.query_scalar("SELECT COUNT(*) FROM bible"), 2)
        self.assertIs(db.conn, first_connection)
        self.assertEqual(
            [row[0] for row in db.query_iter("SELECT reference FROM bible ORDER BY reference")],
            ["esv:John:1:1", "esv:John:1:2"],
        )
        db.close()
        self.assertIsNone(db._conn)

    def test_file_connections_are_read_only(self):
        db = lex.LexDB(self.path)
        with self.assertRaises(sqlite3.OperationalError):
            db.query("DELETE FROM bible")
        db.close()

    def test_context_manager_closes_connection(self):
        with lex.LexDB(self.path) as db:
            connection = db.conn
            self.assertEqual(db.query_scalar("SELECT COUNT(*) FROM bible"), 2)
        self.assertIsNone(db._conn)
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")

    def test_shutdown_cleanup_closes_live_connections(self):
        db = lex.LexDB(self.path)
        connection = db.conn
        lex.close_open_lex_dbs()
        self.assertIsNone(db._conn)
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")

    def test_word_frequencies_stream_from_reused_connection(self):
        db = lex.LexDB(self.path)
        counts = db.word_frequencies()
        self.assertEqual(counts["the"], 2)
        self.assertEqual(counts["beginning"], 1)
        self.assertIsNotNone(db._conn)
        db.close()


if __name__ == "__main__":
    unittest.main()
