# SPDX-FileCopyrightText: 2026 elcafe7
# SPDX-License-Identifier: MIT
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(REPO_ROOT, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import indexer  # noqa: E402  # reason: scripts/ added to sys.path above
import init_lxx_db  # noqa: E402  # reason: scripts/ added to sys.path above
import download_lxxmorph  # noqa: E402  # reason: scripts/ added to sys.path above
import import_lxxmorph  # noqa: E402  # reason: scripts/ added to sys.path above
import protected_server_reference_check  # noqa: E402  # reason: scripts/ added to sys.path above


class IndexerCoverageTests(unittest.TestCase):
    def test_indexer_full_pipeline_in_temp_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "lexicon.db")
            # Build minimal fixture files matching indexer.py layout
            esv_dir = os.path.join(tmp, "esv-data", "data", "esv")
            os.makedirs(esv_dir)
            with open(os.path.join(esv_dir, "esv.json"), "w", encoding="utf-8") as f:
                json.dump([{"r": "Gen 1:1", "t": "*p In the beginning God created"}], f)

            lang_dir = os.path.join(tmp, "theolog-ai", "data", "biblical-languages")
            os.makedirs(lang_dir)
            with open(os.path.join(lang_dir, "strongs-greek.json"), "w", encoding="utf-8") as f:
                json.dump({"G26": {"lemma": "agape", "def": "love"}}, f)
            with open(os.path.join(lang_dir, "strongs-hebrew.json"), "w", encoding="utf-8") as f:
                json.dump({"H1": {"lemma": "ab", "definition": "father"}}, f)

            hist_dir = os.path.join(tmp, "theolog-ai", "data", "historical-documents")
            os.makedirs(hist_dir)
            with open(os.path.join(hist_dir, "sec.json"), "w", encoding="utf-8") as f:
                json.dump({"title": "Creed A", "sections": [{"title": "Art 1", "content": "Body 1"}]}, f)
            with open(os.path.join(hist_dir, "chap.json"), "w", encoding="utf-8") as f:
                json.dump({"title": "Creed B", "chapters": [{"title": "Ch 1", "content": "Body 2"}]}, f)
            with open(os.path.join(hist_dir, "blob.json"), "w", encoding="utf-8") as f:
                json.dump({"title": "Creed C", "text": "Plain blob"}, f)
            with open(os.path.join(hist_dir, "bad.json"), "w", encoding="utf-8") as f:
                f.write("{not valid json")

            geo_dir = os.path.join(tmp, "Bible-Geocoding-Data", "data")
            os.makedirs(geo_dir)
            with open(os.path.join(geo_dir, "ancient.jsonl"), "w", encoding="utf-8") as f:
                f.write(json.dumps({
                    "friendly_id": "Jerusalem",
                    "lonlat": "35.2137,31.7683",
                    "desc": "City of David"
                }) + "\n")

            with patch.object(indexer, "BASE_DIR", tmp), patch.object(indexer, "DB_PATH", db_path):
                conn = indexer.init_db()
                try:
                    indexer.load_esv(conn)
                    indexer.load_strongs(conn)
                    indexer.load_historical_docs(conn)
                    indexer.load_geodata(conn)
                    conn.commit()
                    cur = conn.cursor()
                    self.assertEqual(cur.execute("SELECT COUNT(*) FROM bible_fts").fetchone()[0], 1)
                    self.assertEqual(cur.execute("SELECT COUNT(*) FROM strongs_fts").fetchone()[0], 2)
                    self.assertGreaterEqual(cur.execute("SELECT COUNT(*) FROM dictionary_fts").fetchone()[0], 3)
                finally:
                    conn.close()


class LxxScriptsCoverageTests(unittest.TestCase):
    def test_init_lxx_db_creates_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "sub", "lxx.db")
            init_lxx_db.init_lxx_db(db_path)
            self.assertTrue(os.path.isfile(db_path))
            conn = sqlite3.connect(db_path)
            try:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertIn("lxx_text", tables)
                self.assertIn("lxx_bridge_text", tables)
                self.assertIn("lxx_lemma_strong_map", tables)
            finally:
                conn.close()

    def test_download_lxxmorph_manifest_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = b"Gen 1:1\nE)N      P     E)N\n"
            digest = hashlib.sha256(sample).hexdigest()
            manifest_path = os.path.join(tmp, "lxxmorph.sha256")
            with open(manifest_path, "w", encoding="utf-8") as f:
                f.write(f"# comment\n{digest}  01.Gen.1.mlxx\n")
            data_path = os.path.join(tmp, "01.Gen.1.mlxx")
            with open(data_path, "wb") as f:
                f.write(sample)
            self.assertEqual(download_lxxmorph.sha256_file(data_path), digest)
            if hasattr(download_lxxmorph, "parse_manifest"):
                parsed = download_lxxmorph.parse_manifest(manifest_path)
                self.assertEqual(parsed["01.Gen.1.mlxx"], digest)

    def test_import_lxxmorph_parsers_and_import(self):
        # beta_to_greek
        self.assertTrue(len(import_lxxmorph.beta_to_greek("E)N A)RXH=| *QEO/S")) > 0)
        self.assertEqual(import_lxxmorph.beta_to_greek(""), "")
        # parse_ref
        self.assertEqual(import_lxxmorph.parse_ref("Gen 1:1"), (1, 1))
        self.assertIsNone(import_lxxmorph.parse_ref("not a ref"))
        # decode_parse across noun, verb, adj, prep, pronoun
        for tcode, pcode in [("N1", "NSM"), ("VAI", "AAI3S"), ("A1", "GNP"), ("P", ""), ("RD", "ASM"), ("C", "")]:
            decoded = import_lxxmorph.decode_parse(tcode, pcode)
            self.assertIsInstance(decoded, dict)
        # parse_line & import_rows
        parsed = import_lxxmorph.parse_line("E)N                      P         E)N")
        self.assertIsNotNone(parsed)
        self.assertIsNone(import_lxxmorph.parse_line(""))
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "src")
            os.makedirs(src_dir)
            mlxx = os.path.join(src_dir, "01.Gen.1.mlxx")
            with open(mlxx, "w", encoding="utf-8") as f:
                f.write("Gen 1:1\nE)N                      P         E)N\nA)RXH=|                  N1 DNSF   A)RXH/\n\n")
            db_path = os.path.join(tmp, "lxx.db")
            init_lxx_db.init_lxx_db(db_path)
            count = import_lxxmorph.import_rows(db_path, src_dir, replace=True)
            self.assertGreaterEqual(count, 1)

    def test_download_lxxmorph_helpers(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = b"Gen 1:1\nE)N P E)N\n"
            digest = hashlib.sha256(sample).hexdigest()
            target = os.path.join(tmp, "01.Gen.1.mlxx")
            # confined_target valid & traversal rejected
            self.assertEqual(download_lxxmorph.confined_target(tmp, "01.Gen.1.mlxx"), os.path.realpath(target))
            with self.assertRaises(download_lxxmorph.UnsafePathError):
                download_lxxmorph.confined_target(tmp, "../evil.mlxx")
            # fetch_verified with mocked curl writing sample
            def fake_curl(cmd, **kwargs):
                out_idx = cmd.index("-o") + 1
                with open(cmd[out_idx], "wb") as f:
                    f.write(sample)
                return MagicMock(returncode=0, stdout="", stderr="")
            with patch("subprocess.run", side_effect=fake_curl):
                download_lxxmorph.fetch_verified("https://example.com/01.Gen.1.mlxx", target, digest)
                self.assertTrue(os.path.isfile(target))
            # bad checksum raises ValueError
            with patch("subprocess.run", side_effect=fake_curl):
                with self.assertRaises(ValueError):
                    download_lxxmorph.fetch_verified("https://example.com/01.Gen.1.mlxx", target, "0" * 64)


class ProtectedServerRefMainTests(unittest.TestCase):
    def test_main_valid_and_error_paths(self):
        diff_text = "+++ b/docs/note.md\n@@ -0,0 +1,2 @@\n+plain line\n+poeta mention\n"
        with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout=diff_text)):
            rc = protected_server_reference_check.main(["aaaaaaa..bbbbbbb"])
            self.assertEqual(rc, 0)
        with patch("subprocess.run", return_value=MagicMock(returncode=1, stdout="")):
            rc = protected_server_reference_check.main(["aaaaaaa..bbbbbbb"])
            self.assertEqual(rc, 0)
        with self.assertRaises(SystemExit):
            protected_server_reference_check.main(["not-a-valid-range"])


if __name__ == "__main__":
    unittest.main()
