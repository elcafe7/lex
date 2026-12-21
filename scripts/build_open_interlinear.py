#!/usr/bin/env python3
"""Build the Phase 1 STEPBible source-token and Strong's usage databases.

This deliberately reads the STEP TSV files one line at a time.  It is an
offline tool: callers must supply both the checked-out source root and an
output/staging directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import zlib
from collections import Counter
from pathlib import Path
from typing import Iterator


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = "1"
REF_RE = re.compile(r"^([1-3]?[A-Za-z]+)\.(\d+)\.(\d+)")
ROW_RE = re.compile(r"^([1-3]?[A-Za-z]+\.\d+\.\d+(?:\([^)]*\))?)#(\d+)=")
STRONG_RE = re.compile(r"([GHgh])0*(\d+)([A-Za-z]*)")
TR_RE = re.compile(r"^TR»[0-9]+$")
SURFACE_TRANSLIT_RE = re.compile(r"^(.*?)\s+\(([^()]*)\)$")

BOOKS = {
    "Gen": "Genesis", "Exo": "Exodus", "Lev": "Leviticus", "Num": "Numbers", "Deu": "Deuteronomy",
    "Jos": "Joshua", "Jdg": "Judges", "Rut": "Ruth", "1Sa": "1 Samuel", "2Sa": "2 Samuel",
    "1Ki": "1 Kings", "2Ki": "2 Kings", "1Ch": "1 Chronicles", "2Ch": "2 Chronicles",
    "Ezr": "Ezra", "Neh": "Nehemiah", "Est": "Esther", "Job": "Job", "Psa": "Psalms",
    "Pro": "Proverbs", "Ecc": "Ecclesiastes", "Sng": "Song of Solomon", "Isa": "Isaiah",
    "Jer": "Jeremiah", "Lam": "Lamentations", "Eze": "Ezekiel", "Ezk": "Ezekiel", "Dan": "Daniel", "Hos": "Hosea",
    "Jol": "Joel", "Amo": "Amos", "Oba": "Obadiah", "Jon": "Jonah", "Mic": "Micah",
    "Nah": "Nahum", "Nam": "Nahum", "Hab": "Habakkuk", "Zep": "Zephaniah", "Hag": "Haggai", "Zec": "Zechariah",
    "Mal": "Malachi", "Mat": "Matthew", "Mrk": "Mark", "Luk": "Luke", "Jhn": "John",
    "Act": "Acts", "Rom": "Romans", "1Co": "1 Corinthians", "2Co": "2 Corinthians",
    "Gal": "Galatians", "Eph": "Ephesians", "Php": "Philippians", "Col": "Colossians",
    "1Th": "1 Thessalonians", "2Th": "2 Thessalonians", "1Ti": "1 Timothy", "2Ti": "2 Timothy",
    "Tit": "Titus", "Phm": "Philemon", "Heb": "Hebrews", "Jas": "James", "1Pe": "1 Peter",
    "2Pe": "2 Peter", "1Jn": "1 John", "2Jn": "2 John", "3Jn": "3 John", "Jud": "Jude", "Rev": "Revelation",
}


def tr_selected(value: str) -> bool:
    """Return true only for the contract's exact TAGNT TR edition tokens."""
    return any(token == "TR" or bool(TR_RE.fullmatch(token)) for token in value.split("+"))


def strongs(value: str) -> tuple[str | None, str | None]:
    """Return public Strong's key and preserved extended key from one lexical value."""
    match = STRONG_RE.search(value or "")
    if not match:
        return None, None
    prefix, digits, suffix = match.groups()
    normalized = f"{prefix.upper()}{int(digits)}"
    return normalized, (normalized + suffix if suffix else None)


def parse_reference(raw: str) -> tuple[str, int, int] | None:
    match = REF_RE.match(raw)
    if not match:
        return None
    abbrev, chapter, verse = match.groups()
    book = BOOKS.get(abbrev)
    return (book, int(chapter), int(verse)) if book else None


def tsv_rows(path: Path) -> Iterator[tuple[int, list[str]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        for line_number, line in enumerate(source, 1):
            yield line_number, line.rstrip("\r\n").split("\t")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def make_databases(interlinear_path: Path, usage_path: Path) -> tuple[sqlite3.Connection, sqlite3.Connection]:
    for path in (interlinear_path, usage_path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
    interlinear = sqlite3.connect(interlinear_path)
    usage = sqlite3.connect(usage_path)
    interlinear.executescript("""
        CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE source_verses (
          key TEXT PRIMARY KEY, book TEXT NOT NULL, chapter INTEGER NOT NULL, verse INTEGER NOT NULL,
          language TEXT NOT NULL, corpus TEXT NOT NULL, source_ref TEXT NOT NULL, tokens_zlib BLOB NOT NULL
        );
        CREATE INDEX source_verses_ref ON source_verses(book, chapter, verse);
    """)
    usage.executescript("""
        CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE strongs_references (
          strongs TEXT NOT NULL, source_key TEXT NOT NULL, book TEXT NOT NULL, chapter INTEGER NOT NULL,
          verse INTEGER NOT NULL, source_order INTEGER NOT NULL,
          PRIMARY KEY (strongs, source_key, source_order)
        );
        CREATE INDEX strongs_references_lookup ON strongs_references(strongs, book, chapter, verse, source_order);
    """)
    return interlinear, usage


def lemma_from_tahot(fields: list[str], primary: str) -> str | None:
    # Variant annotations may populate the two columns before this one.  The
    # lexical detail remains in the final documented detail column (index 11).
    detail = fields[11] if len(fields) > 11 else ""
    match = re.search(re.escape(primary) + r"=([^=\\}/]+)", detail)
    return match.group(1).strip() if match else None


def build(args: argparse.Namespace) -> dict:
    lock = json.loads(args.lock.read_text(encoding="utf-8"))
    report: dict = {"schema_version": 1, "inputs": [], "rows": Counter(), "rejections": Counter(),
                    "unknown_strongs_forms": [], "duplicate_sequence_slots": [], "bad_references": []}
    interlinear_path = args.out / "interlinear.db"
    usage_path = args.out / "open-strongs-refs.db"
    temp_interlinear = interlinear_path.with_suffix(".db.tmp")
    temp_usage = usage_path.with_suffix(".db.tmp")
    interlinear, usage = make_databases(temp_interlinear, temp_usage)

    def metadata(connection: sqlite3.Connection, values: dict[str, str]) -> None:
        connection.executemany("INSERT INTO schema_meta VALUES (?, ?)", sorted(values.items()))

    metadata_values = {"schema_version": SCHEMA_VERSION, "source": "STEPBible", "usage_corpus": "il:src",
                       "license": "CC BY 4.0", "source_commit": lock["source"]["commit"]}
    metadata(interlinear, metadata_values)
    metadata(usage, metadata_values)

    current_key: str | None = None
    current_info: tuple[str, int, int, str, str, str] | None = None
    current_tokens: list[dict] = []
    seen_slots: set[int] = set()

    def flush() -> None:
        nonlocal current_key, current_info, current_tokens, seen_slots
        if current_key is None or current_info is None:
            return
        book, chapter, verse, language, corpus, source_ref = current_info
        if current_tokens:
            interlinear.execute("INSERT INTO source_verses VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (current_key, book, chapter, verse, language, corpus, source_ref,
                 zlib.compress(json.dumps(current_tokens, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 9)))
            usage.executemany("INSERT OR IGNORE INTO strongs_references VALUES (?, ?, ?, ?, ?, ?)",
                [(token["strongs"], current_key, book, chapter, verse, token["source_order"])
                 for token in current_tokens if token["strongs"]])
            report["rows"]["source_verses"] += 1
            report["rows"]["tokens"] += len(current_tokens)
        current_key = None
        current_info = None
        current_tokens = []
        seen_slots = set()

    for item in lock["inputs"]:
        input_path = args.source_root / item["filename"]
        actual = sha256(input_path)
        if actual != item["sha256"]:
            raise ValueError(f"checksum mismatch for {input_path}: expected {item['sha256']}, got {actual}")
        report["inputs"].append({"role": item["role"], "filename": item["filename"], "sha256": actual})
        is_nt = item["role"] == "TAGNT"
        for line_number, fields in tsv_rows(input_path):
            row_match = ROW_RE.match(fields[0]) if fields else None
            if not row_match:
                continue
            source_ref, sequence_text = row_match.groups()
            parsed = parse_reference(source_ref)
            if not parsed:
                report["rejections"]["bad_reference"] += 1
                report["bad_references"].append({"file": item["filename"], "line": line_number, "reference": source_ref})
                continue
            if is_nt and (len(fields) < 12 or not tr_selected(fields[5])):
                report["rows"]["tagnt_non_tr_skipped"] += 1
                continue
            required = 12
            if len(fields) < required or not fields[1].strip():
                report["rejections"]["missing_required_fields"] += 1
                continue
            book, chapter, verse = parsed
            corpus, language = ("TAGNT-TR", "greek") if is_nt else ("TAHOT", "hebrew")
            key = f"il:src:{book}:{chapter}:{verse}"
            if key != current_key:
                flush()
                current_key = key
                current_info = (book, chapter, verse, language, corpus, source_ref)
            sequence = int(sequence_text)
            if sequence in seen_slots:
                report["rejections"]["duplicate_sequence_slot"] += 1
                report["duplicate_sequence_slots"].append({"key": key, "sequence": sequence, "file": item["filename"], "line": line_number})
                continue
            seen_slots.add(sequence)
            if is_nt:
                primary = fields[11]
                public, extended = strongs(primary)
                surface_match = SURFACE_TRANSLIT_RE.match(fields[1].strip())
                surface = surface_match.group(1) if surface_match else fields[1].strip()
                translit = surface_match.group(2) if surface_match else None
                lemma = fields[4].split("=", 1)[0].strip() or None
                morph = fields[3].split("=", 1)[1].strip() if "=" in fields[3] else None
                gloss = fields[2].strip() or None
            else:
                primary = fields[8]
                public, extended = strongs(primary)
                surface, translit = fields[1].strip(), fields[2].strip() or None
                lemma = lemma_from_tahot(fields, primary)
                morph, gloss = fields[5].strip() or None, fields[3].strip() or None
            if primary.strip() and public is None:
                report["rejections"]["unknown_strongs_form"] += 1
                report["unknown_strongs_forms"].append({"file": item["filename"], "line": line_number, "value": primary})
            current_tokens.append({"source_order": sequence, "strongs": public, "strongs_ext": extended,
                "morph": morph, "english": "", "surface": surface, "translit": translit, "lemma": lemma,
                "lemma_translit": None, "gloss": gloss})
            report["rows"]["tagnt_tr_included" if is_nt else "tahot_included"] += 1
    flush()
    interlinear.commit()
    usage.commit()
    report["rows"] = dict(sorted(report["rows"].items()))
    report["rejections"] = dict(sorted(report["rejections"].items()))
    report["usage_references"] = usage.execute("SELECT COUNT(*) FROM strongs_references").fetchone()[0]
    interlinear.close()
    usage.close()
    temp_interlinear.replace(interlinear_path)
    temp_usage.replace(usage_path)
    args.report_dir.mkdir(parents=True, exist_ok=True)
    (args.report_dir / "open-interlinear-build.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="staging directory only")
    parser.add_argument("--lock", type=Path, default=ROOT / "data-sources/tagging-sources.lock.json")
    parser.add_argument("--report-dir", type=Path)
    args = parser.parse_args()
    args.report_dir = args.report_dir or args.out / "build-reports"
    try:
        report = build(args)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"build failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps({"source_verses": report["rows"].get("source_verses", 0), "tokens": report["rows"].get("tokens", 0), "usage_references": report["usage_references"]}, sort_keys=True))


if __name__ == "__main__":
    main()
