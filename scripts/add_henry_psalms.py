#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 elcafe7
# SPDX-License-Identifier: MIT
"""Add Matthew Henry on the Psalms to the Lex Henry commentary database.

The original Henry import missed the Psalms. The source repository
(lyteword/mhenry-complete, CC0-1.0) holds them at
volume-3/psalms/psalm-1.md through psalm-150.md. Download those plain
Markdown files into a directory, then run:

    python3 scripts/add_henry_psalms.py PSALMS_DIR [DB]

DB defaults to runtime-data/commentaries/matthew_henry.db. The script
refuses to run if Psalms rows already exist. Each psalm becomes one
Chapter Overview section (the introduction before the first ``##``
heading) plus one section per ``##`` heading, with the verse range read
from the superscript verse numbers in the quoted passage, matching the
shape of the existing import. The FTS index is rebuilt afterwards.
"""

import re
import sqlite3
import sys
from pathlib import Path

SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
SOURCE = "Matthew Henry's Commentary on the Whole Bible"


def plain(markdown):
    """Plain-text twin of a section, as in the existing import's content."""
    text = re.sub(r"^> ", "", markdown, flags=re.M).replace("**", "")
    text = re.sub(r"(?<!\\)\*([^*]+)\*", r"\1", text).replace("\\.", ".")
    # Quoted verse lines end with two spaces in Markdown, one in content.
    return "\n".join(re.sub(r" {2,}$", " ", line) for line in text.split("\n"))


def parse_psalm(path, number):
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S)
    text = re.sub(r"^# Psalm \d+\n", "", text, flags=re.M)
    parts = re.split(r"^## ", text, flags=re.M)
    overview = parts[0].strip()
    if not overview:
        raise ValueError(f"{path}: no chapter overview")
    sections = [("Chapter Overview", None, None, overview)]
    for part in parts[1:]:
        title, _, body = part.partition("\n")
        body = body.strip()
        verses = [
            int(v.translate(SUPERSCRIPT))
            for v in re.findall(r"^> \*\*([⁰¹²³⁴⁵⁶⁷⁸⁹]+)\*\*", body, flags=re.M)
        ]
        if not verses:
            raise ValueError(f"{path}: section {title!r} has no verse range")
        if verses != list(range(verses[0], verses[-1] + 1)):
            raise ValueError(f"{path}: section {title!r} verses not contiguous: {verses}")
        sections.append((title.strip(), verses[0], verses[-1], body))
    return sections


def main():
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)
    psalms_dir = Path(sys.argv[1])
    db = Path(sys.argv[2]) if len(sys.argv) == 3 else Path(
        "runtime-data/commentaries/matthew_henry.db"
    )
    conn = sqlite3.connect(db)
    existing = conn.execute(
        "SELECT count(*) FROM commentary WHERE book = 'Psalms'"
    ).fetchone()[0]
    if existing:
        raise SystemExit(f"{db} already holds {existing} Psalms sections; refusing")
    rows = []
    for number in range(1, 151):
        path = psalms_dir / f"psalm-{number}.md"
        if not path.exists():
            raise SystemExit(f"missing {path}")
        for order, (title, start, end, markdown) in enumerate(
            parse_psalm(path, number), start=1
        ):
            rows.append(
                (
                    f"mhc:Psalms:{number}",
                    "Psalms",
                    number,
                    order,
                    title,
                    start,
                    end,
                    plain(markdown),
                    markdown,
                    SOURCE,
                    "Volume 3",
                    f"volume-3/psalms/psalm-{number}.md",
                )
            )
    conn.executemany(
        "INSERT INTO commentary (reference, book, chapter, section_order,"
        " section_title, verse_start, verse_end, content, markdown, source,"
        " volume, source_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.execute("INSERT INTO commentary_fts(commentary_fts) VALUES('rebuild')")
    conn.commit()
    books, sections = conn.execute(
        "SELECT count(DISTINCT book), count(*) FROM commentary"
    ).fetchone()
    conn.execute("VACUUM")
    conn.close()
    print(f"added {len(rows)} Psalms sections; database now {sections} sections, {books} books")


if __name__ == "__main__":
    main()
