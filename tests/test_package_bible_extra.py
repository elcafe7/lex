# SPDX-FileCopyrightText: 2026 elcafe7
# SPDX-License-Identifier: MIT
import json
import os
import sqlite3
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(REPO_ROOT, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import package_bible  # noqa: E402  # reason: scripts/ added to sys.path above


class PackageBibleExtraTests(unittest.TestCase):
    def test_strip_named_markup_elements(self):
        src = "In the beginning <note type='x'>footnote</note> God <rf>ref</rf> created."
        cleaned = package_bible.strip_named_markup_elements(src, {"note", "rf"})
        self.assertIn("In the beginning", cleaned)
        self.assertNotIn("footnote", cleaned)
        self.assertNotIn("ref", cleaned)
        # Unclosed tag edge case
        self.assertEqual(package_bible.strip_named_markup_elements("abc <note>unclosed", {"note"}), "abc ")

    def test_package_kjv_modern(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "kjv")
            os.makedirs(src_dir)
            with open(os.path.join(src_dir, "Gen.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "Gen": {"Gen|1": {"Gen|1|1": {"en": "In the beginning God created the heaven and the earth."}}}
                }, f)
            out_db = os.path.join(tmp, "kjv.db")
            package_bible.package_kjv_modern(src_dir, out_db)
            conn = sqlite3.connect(out_db)
            try:
                rows = conn.execute("SELECT reference, text FROM bible").fetchall()
                self.assertEqual(len(rows), 1)
                self.assertIn("Genesis:1:1", rows[0][0])
            finally:
                conn.close()

    def test_package_lxx(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_db = os.path.join(tmp, "src_lxx.sqlite")
            conn = sqlite3.connect(src_db)
            conn.execute("CREATE TABLE books (book_number INTEGER, long_name TEXT)")
            conn.execute("INSERT INTO books VALUES (10, 'Genesis')")
            conn.execute("CREATE TABLE verses (book_number INTEGER, chapter INTEGER, verse INTEGER, text TEXT)")
            conn.execute("INSERT INTO verses VALUES (10, 1, 1, 'Ἐν <S>1722</S> ἀρχῇ ἐποίησεν ὁ θεὸς')")
            conn.commit()
            conn.close()
            out_db = os.path.join(tmp, "lxx.db")
            package_bible.package_lxx(src_db, out_db)
            conn = sqlite3.connect(out_db)
            try:
                rows = conn.execute("SELECT reference, text FROM bible").fetchall()
                self.assertEqual(len(rows), 1)
            finally:
                conn.close()

    def test_package_vulgate(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "vulgate.csv")
            with open(csv_path, "w", encoding="utf-8") as f:
                f.write("Book,Chapter,Verse,Text\nGenesis,1,1,In principio creavit Deus caelum et terram.\n")
            out_db = os.path.join(tmp, "vulgate.db")
            package_bible.package_vulgate(csv_path, out_db)
            conn = sqlite3.connect(out_db)
            try:
                rows = conn.execute("SELECT reference, text FROM bible").fetchall()
                self.assertEqual(len(rows), 1)
            finally:
                conn.close()

    def test_package_geneva_1587(self):
        with tempfile.TemporaryDirectory() as tmp:
            xml_path = os.path.join(tmp, "geneva.xml")
            with open(xml_path, "w", encoding="utf-8") as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<osis xmlns="http://www.bibletechnologies.net/2003/OSIS/namespace">'
                    '<osisText><div type="book" osisID="Gen">'
                    '<chapter osisID="Gen.1">'
                    '<verse osisID="Gen.1.1">In the beginning God created the heauen and the earth.</verse>'
                    '</chapter></div></osisText></osis>'
                )
            out_db = os.path.join(tmp, "geneva.db")
            package_bible.package_geneva_1587(xml_path, out_db)
            conn = sqlite3.connect(out_db)
            try:
                rows = conn.execute("SELECT reference, text FROM bible").fetchall()
                self.assertEqual(len(rows), 1)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
