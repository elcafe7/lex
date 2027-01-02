# SPDX-FileCopyrightText: 2026 elcafe7
# SPDX-License-Identifier: MIT
"""Tests for Lex's read-only, reusable SQLite access layer."""
import hashlib
import importlib.util
import io
import os
import shutil
import sqlite3
import tempfile
import unittest
import warnings
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest import mock

from rich.console import Console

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


class LexDBUriTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.addCleanup(lex.close_open_lex_dbs)

    def make_db(self, name):
        path = Path(self.temp_dir.name) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        try:
            conn.execute("CREATE TABLE bible (text TEXT)")
            conn.execute("INSERT INTO bible VALUES (?)", (name,))
            conn.commit()
        finally:
            conn.close()
        return path

    def captured_connection(self, path, resolved=None):
        db = lex.LexDB(path)
        if resolved is None:
            with mock.patch.object(lex.sqlite3, "connect") as connect:
                db.conn
        else:
            with warnings.catch_warnings():
                # Python 3.14 deprecates as_uri() on pure paths; production uses Path.
                warnings.simplefilter("ignore", DeprecationWarning)
                with mock.patch.object(lex, "Path") as mocked_path, mock.patch.object(lex.sqlite3, "connect") as connect:
                    mocked_path.return_value.resolve.return_value = resolved
                    db.conn
        connect.assert_called_once()
        uri = connect.call_args.args[0]
        self.assertEqual(connect.call_args.kwargs, {"uri": True})
        return uri

    def test_posix_path_uri(self):
        path = PurePosixPath("/opt/lex/runtime-data/lexicon.db")
        self.assertEqual(
            self.captured_connection(str(path), path),
            "file:///opt/lex/runtime-data/lexicon.db?mode=ro",
        )
        actual = self.make_db("lexicon.db")
        self.assertEqual(self.captured_connection(actual), actual.resolve().as_uri() + "?mode=ro")

    def test_spaces_and_uri_characters_are_encoded(self):
        name = "lex data/a #b?c%d.db"
        if os.name == "nt":
            name = "lex data/a #bc%d.db"
        path = self.make_db(name)
        uri = self.captured_connection(path)
        self.assertIn("lex%20data/a%20%23b", uri)
        self.assertIn("%25d.db?mode=ro", uri)
        if os.name != "nt":
            self.assertIn("%3F", uri)
        self.assertEqual(uri.count("?"), 1)
        with lex.LexDB(path) as db:
            self.assertEqual(db.query_scalar("SELECT text FROM bible"), name)
            with self.assertRaises(sqlite3.OperationalError):
                db.query("DELETE FROM bible")

    def test_windows_path_uri(self):
        path = PureWindowsPath(r"C:\Lex Data\runtime-data\a #b%?.db")
        uri = self.captured_connection(str(path), path)
        self.assertEqual(
            uri,
            "file:///C:/Lex%20Data/runtime-data/a%20%23b%25%3F.db?mode=ro",
        )

    def test_file_prefixed_path_is_only_a_read_only_filename(self):
        if os.name == "nt":
            self.skipTest("Windows filenames cannot contain a colon")
        path = self.make_db("file:text.db")
        previous = os.getcwd()
        os.chdir(self.temp_dir.name)
        try:
            with lex.LexDB("file:text.db") as db:
                self.assertEqual(db.query_scalar("SELECT text FROM bible"), "file:text.db")
                with self.assertRaises(sqlite3.OperationalError):
                    db.query("DELETE FROM bible")
            missing = lex.LexDB("file:" + path.name + "?mode=rwc")
            with self.assertRaises(sqlite3.OperationalError):
                missing.query("SELECT 1")
            self.assertEqual([p.name for p in Path(self.temp_dir.name).iterdir()], ["file:text.db"])
        finally:
            os.chdir(previous)


class LexDBUpdateTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.addCleanup(lex.close_open_lex_dbs)
        self.root = Path(self.temp_dir.name)
        self.path = self.root / "text.db"
        self.old = self.database_bytes(self.path, "old")
        new_path = self.root / "new-source"
        self.new = self.database_bytes(new_path, "new")
        self.console = Console(record=True, width=140, theme=lex.custom_theme, file=io.StringIO())

    def database_bytes(self, path, value):
        conn = sqlite3.connect(path)
        try:
            conn.execute("CREATE TABLE bible (text TEXT)")
            conn.execute("INSERT INTO bible VALUES (?)", (value,))
            conn.commit()
        finally:
            conn.close()
        return path.read_bytes()

    def assert_closed(self, connection):
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")

    def update_data(self):
        key = "runtime-data/text.db"
        manager = lex.LexUpdateManager(self.console, data_dir=str(self.root))
        manifest = {
            "version": "2.6.9",
            "assets": {key: {"hash": hashlib.sha256(self.new).hexdigest(), "size": len(self.new)}},
        }
        with mock.patch.object(manager, "fetch_remote_manifest", return_value=manifest), \
                mock.patch.object(lex, "open_trusted_https", side_effect=lambda *a, **k: io.BytesIO(self.new)):
            return manager.perform_update()

    def test_data_update_closes_database_before_replacing(self):
        db = lex.LexDB(str(self.path))
        self.assertEqual(db.query_scalar("SELECT text FROM bible"), "old")
        connection = db.conn
        real_replace = os.replace
        replaced = []

        def replace(source, target):
            self.assertIsNone(db._conn)
            self.assert_closed(connection)
            replaced.append(os.path.realpath(target))
            return real_replace(source, target)

        with mock.patch.object(lex.os, "replace", side_effect=replace):
            self.assertTrue(self.update_data())
        self.assertEqual(replaced, [os.path.realpath(self.path)])
        self.assertEqual(db.query_scalar("SELECT text FROM bible"), "new")

    def test_git_backup_and_release_rollback_close_databases(self):
        db = lex.LexDB(str(self.path))
        backup_root = self.root / "backups"
        connection = db.conn
        real_move = shutil.move

        def move(source, target):
            self.assert_closed(connection)
            return real_move(source, target)

        with mock.patch.object(lex.shutil, "move", side_effect=move):
            backup = lex._move_aside(str(self.path), str(backup_root), "text.db")
        real_move(backup, str(self.path))

        shutil.copy2(self.path, self.root / "saved.db")
        self.path.write_bytes(self.new)
        connection = db.conn
        self.assertEqual(db.query_scalar("SELECT text FROM bible"), "new")
        real_copy = shutil.copy2

        def copy(source, target):
            self.assert_closed(connection)
            return real_copy(source, target)

        with mock.patch.object(lex.shutil, "copy2", side_effect=copy):
            lex._roll_back([(str(self.path), str(self.root / "saved.db"))])
        self.assertEqual(db.query_scalar("SELECT text FROM bible"), "old")


if __name__ == "__main__":
    unittest.main()
