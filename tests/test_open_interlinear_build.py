import argparse
import hashlib
import json
import sys
import tempfile
import unittest
import zlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_open_interlinear as builder  # noqa: E402


class OpenInterlinearBuildTests(unittest.TestCase):
    def test_contract_predicate_and_normalization(self):
        self.assertTrue(builder.tr_selected("NA28+TR+Byz"))
        self.assertTrue(builder.tr_selected("TR»12"))
        self.assertFalse(builder.tr_selected("Treg+TR»x"))
        self.assertEqual(builder.strongs("{H0871a}"), ("H871", "H871a"))
        self.assertEqual(builder.parse_reference("Ezk.1.1"), ("Ezekiel", 1, 1))
        self.assertEqual(builder.parse_reference("Jol.2.28(3.1)"), ("Joel", 2, 28))

    def test_streaming_build_writes_only_selected_nt_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "source"
            root.mkdir()
            tahot = root / "ot.tsv"
            tagnt = root / "nt.tsv"
            tahot.write_text("Gen.1.1#01=L\tאָב\ta.v\tfather\t{H0001a}\tHN\t\t\tH0001a\t\t\t{H0001a=אָב=father}\n", encoding="utf-8")
            tagnt.write_text(
                "Jhn.3.16#01=NKO\tλόγος (logos)\tword\tG3056=N-NSM\tλόγος=word\tTR\t\t\t\t\t#01\tG3056\n"
                "Jhn.3.16#02=NKO\tbad (bad)\tbad\tG1=N\tbad=bad\tTreg\t\t\t\t\t#02\tG1\n", encoding="utf-8")
            def digest(path):
                return hashlib.sha256(path.read_bytes()).hexdigest()
            lock = root / "lock.json"
            lock.write_text(json.dumps({"source": {"commit": "test"}, "inputs": [
                {"role": "TAHOT", "filename": "ot.tsv", "sha256": digest(tahot)},
                {"role": "TAGNT", "filename": "nt.tsv", "sha256": digest(tagnt)},
            ]}), encoding="utf-8")
            out = Path(temporary) / "staging"
            report = builder.build(argparse.Namespace(source_root=root, out=out, lock=lock, report_dir=out / "reports"))
            self.assertEqual(report["rows"]["tagnt_tr_included"], 1)
            self.assertEqual(report["rows"]["tagnt_non_tr_skipped"], 1)
            import sqlite3
            con = sqlite3.connect(out / "interlinear.db")
            token = json.loads(zlib.decompress(con.execute("SELECT tokens_zlib FROM source_verses WHERE key = 'il:src:Genesis:1:1'").fetchone()[0]).decode("utf-8"))[0]
            self.assertEqual(token["strongs"], "H1")
            self.assertEqual(token["strongs_ext"], "H1a")
            self.assertEqual(token["english"], "")
            con.close()


if __name__ == "__main__":
    unittest.main()
