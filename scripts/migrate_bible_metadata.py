#!/usr/bin/env python3
"""Add build-time book catalogs and spelling vocabularies to Bible databases."""
import sqlite3
from pathlib import Path
import os
import shutil

from package_bible import create_bible_metadata_tables, finish_bible_database


ROOT = Path(__file__).resolve().parents[1]
DATABASES = ROOT / "runtime-data" / "bible_versions"


def migrate_database(path):
    path = Path(path)
    check_conn = sqlite3.connect(path)
    try:
        tables = {
            row[0]
            for row in check_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('books', 'vocabulary')"
            )
        }
        if tables == {"books", "vocabulary"} and check_conn.execute(
            "SELECT 1 FROM books LIMIT 1"
        ).fetchone():
            return False
    finally:
        check_conn.close()

    temp_path = path.with_name(path.name + ".metadata.tmp")
    shutil.copy2(path, temp_path)
    try:
        conn = sqlite3.connect(temp_path)
        try:
            create_bible_metadata_tables(conn.cursor())
            finish_bible_database(conn)
        finally:
            conn.close()
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            temp_path.unlink()
    return True


def main():
    for path in sorted(DATABASES.glob("*.db")):
        changed = migrate_database(path)
        status = "Updated" if changed else "Already current"
        print(f"{status}: {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
