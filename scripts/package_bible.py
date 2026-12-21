#!/usr/bin/env python3
"""
Bible Packager Tool
Converts structured Bible data (JSON, XML, CSV, VPL) into standardized SQLite
databases compatible with the Lex CLI engine.
"""
import csv
from collections import Counter
import sqlite3
import json
import os
import re
import sys
from defusedxml import ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from safe_paths import MissingSourceFile, UnsafePathError, safe_source_file  # noqa: E402


SURFACE_WORD_RE = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")


def strip_markup_tags(text):
    """Remove tag delimiters in linear time from imported source text."""
    output = []
    in_tag = False
    for char in text:
        if char == "<":
            in_tag = True
        elif char == ">" and in_tag:
            in_tag = False
        elif not in_tag:
            output.append(char)
    return "".join(output)


def strip_named_markup_elements(text, names):
    """Remove selected simple XML-like elements and their content linearly."""
    output = []
    active_name = None
    index = 0
    while index < len(text):
        if text[index] != "<":
            if active_name is None:
                output.append(text[index])
            index += 1
            continue
        tag_end = text.find(">", index + 1)
        if tag_end == -1:
            if active_name is None:
                output.append(text[index])
            index += 1
            continue
        tag = text[index + 1:tag_end].strip()
        closing = tag.startswith("/")
        name = tag.lstrip("/").split(None, 1)[0].rstrip("/") if tag else ""
        if active_name is None and not closing and name in names:
            active_name = name
        elif active_name == name and closing:
            active_name = None
        index = tag_end + 1
    return "".join(output)

def init_target_db(db_path, metadata):
    """Initializes the target Bible SQLite database with the required schema."""
    if os.path.exists(db_path):
        os.remove(db_path)
    
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    # Metadata table
    cursor.execute('''CREATE TABLE metadata (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )''')
    
    for k, v in metadata.items():
        cursor.execute("INSERT INTO metadata (key, value) VALUES (?, ?)", (k, v))
    
    # Bible text table
    cursor.execute('''CREATE TABLE bible (
        id INTEGER PRIMARY KEY,
        reference TEXT NOT NULL UNIQUE,
        text TEXT NOT NULL
    )''')

    create_bible_metadata_tables(cursor)
    
    # FTS5 table for fast searching
    cursor.execute('''CREATE VIRTUAL TABLE bible_fts USING fts5(
        reference,
        text,
        tokenize='porter'
    )''')
    
    conn.commit()
    return conn


def create_bible_metadata_tables(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS books (
        name TEXT PRIMARY KEY,
        canonical_name TEXT NOT NULL,
        canonical_order INTEGER NOT NULL
    ) WITHOUT ROWID''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS vocabulary (
        word TEXT PRIMARY KEY,
        frequency INTEGER NOT NULL,
        length INTEGER NOT NULL,
        initial TEXT NOT NULL
    ) WITHOUT ROWID''')
    cursor.execute("CREATE INDEX IF NOT EXISTS vocabulary_candidates ON vocabulary(length)")


def finish_bible_database(conn):
    """Build compact book and spelling indexes once after importing an edition."""
    create_bible_metadata_tables(conn.cursor())
    conn.execute("DELETE FROM books")
    conn.execute("DELETE FROM vocabulary")
    books = []
    seen_books = set()
    frequencies = Counter()
    for reference, text in conn.execute("SELECT reference, text FROM bible ORDER BY id"):
        ref_body = reference.split(":", 1)[1] if ":" in reference else reference
        ref_parts = ref_body.rsplit(":", 2)
        if len(ref_parts) == 3 and ref_parts[0] not in seen_books:
            name = ref_parts[0]
            seen_books.add(name)
            books.append((name, name, len(books)))
        frequencies.update(match.group(0).lower() for match in SURFACE_WORD_RE.finditer(text or ""))

    conn.executemany(
        "INSERT INTO books (name, canonical_name, canonical_order) VALUES (?, ?, ?)",
        books,
    )
    conn.executemany(
        "INSERT INTO vocabulary (word, frequency, length, initial) VALUES (?, ?, ?, ?)",
        ((word, frequency, len(word), word[0]) for word, frequency in frequencies.items()),
    )
    conn.execute("ANALYZE")
    conn.execute("PRAGMA optimize")
    conn.commit()

def clean_text(text):
    """Cleans raw text for FTS indexing (removes Strong's tags, formatting, etc.)"""
    # Remove Strong's tags like [H7225] or [G123]
    text = re.sub(r'\[[HG]\d+\]', '', text)
    # Remove other formatting like *p, *r, [i], [/i]
    text = re.sub(r'\*[a-z]+', '', text)
    text = text.replace('[i]', '').replace('[/i]', '')
    # Remove HTML-like tags if any
    text = strip_markup_tags(text)
    return text.strip()

def package_kjv_modern(json_dir, db_path):
    """Packages Modern KJV (Oxford 1769) from the kaiserlik/kjv format."""
    metadata = {
        'edition_id': 'kjv',
        'edition_name': 'King James Version (Oxford 1769)',
        'language': 'en',
        'reference_prefix': 'kjv'
    }
    conn = init_target_db(db_path, metadata)
    
    book_map = {
        "Gen": "Genesis", "Exo": "Exodus", "Lev": "Leviticus", "Num": "Numbers", "Deu": "Deuteronomy",
        "Jos": "Joshua", "Jdg": "Judges", "Rth": "Ruth", "1Sa": "1 Samuel", "2Sa": "2 Samuel",
        "1Ki": "1 Kings", "2Ki": "2 Kings", "1Ch": "1 Chronicles", "2Ch": "2 Chronicles", "Ezr": "Ezra",
        "Neh": "Nehemiah", "Est": "Esther", "Job": "Job", "Psa": "Psalms", "Pro": "Proverbs",
        "Ecc": "Ecclesiastes", "Sng": "Song of Solomon", "Isa": "Isaiah", "Jer": "Jeremiah", "Lam": "Lamentations",
        "Eze": "Ezekiel", "Dan": "Daniel", "Hos": "Hosea", "Joe": "Joel", "Amo": "Amos",
        "Oba": "Obadiah", "Jon": "Jonah", "Mic": "Micah", "Nah": "Nahum", "Hab": "Habakkuk",
        "Zep": "Zephaniah", "Hag": "Haggai", "Zec": "Zechariah", "Mal": "Malachi", "Mat": "Matthew",
        "Mar": "Mark", "Luk": "Luke", "Jhn": "John", "Act": "Acts", "Rom": "Romans",
        "1Co": "1 Corinthians", "2Co": "2 Corinthians", "Gal": "Galatians", "Eph": "Ephesians", "Phl": "Philippians",
        "Col": "Colossians", "1Th": "1 Thessalonians", "2Th": "2 Thessalonians", "1Ti": "1 Timothy", "2Ti": "2 Timothy",
        "Tit": "Titus", "Phm": "Philemon", "Heb": "Hebrews", "Jas": "James", "1Pe": "1 Peter",
        "2Pe": "2 Peter", "1Jo": "1 John", "2Jo": "2 John", "3Jo": "3 John", "Jde": "Jude", "Rev": "Revelation"
    }

    bible_entries = []
    fts_entries = []
    
    # Iterate book_map (canonical Bible order) so row ids follow the canonical
    # sequence; alphabetical filename order would break id-based navigation.
    for book_abbr in book_map:
        filename = f"{book_abbr}.json"
        try:
            source_path = safe_source_file(json_dir, filename)
        except MissingSourceFile:
            print(f"Missing source file: {filename}")
            continue
        except UnsafePathError as exc:
            print(f"Skipping unsafe source file: {exc}")
            continue
        full_book = book_map[book_abbr]
        with open(source_path, 'r', encoding='utf-8') as f:
                try:
                    data = json.load(f)
                    book_data = data.get(book_abbr, {})
                    for chapter_key, chapter_data in book_data.items():
                        chapter_num = chapter_key.split("|")[-1]
                        for verse_key, verse_data in chapter_data.items():
                            verse_num = verse_key.split("|")[-1]
                            raw_text = verse_data.get("en", "")
                            ref = f"kjv:{full_book}:{chapter_num}:{verse_num}"
                            bible_entries.append((ref, raw_text))
                            fts_entries.append((ref, clean_text(raw_text)))
                except Exception as e:
                    print(f"Error skipping {filename}: {e}")

    conn.executemany("INSERT INTO bible (reference, text) VALUES (?, ?)", bible_entries)
    conn.executemany("INSERT INTO bible_fts (reference, text) VALUES (?, ?)", fts_entries)
    finish_bible_database(conn)
    conn.close()
    print(f"Packaged Modern KJV into {db_path}")

def package_kjv_1611(json_dir, db_path):
    """Packages KJV 1611 from the aruljohn/Bible-kjv-1611 format."""
    metadata = {
        'edition_id': 'kjv1611',
        'edition_name': 'King James Version (1611 Original)',
        'language': 'en',
        'reference_prefix': 'kj16'
    }
    conn = init_target_db(db_path, metadata)
    
    bible_entries = []
    fts_entries = []
    
    for filename in sorted(os.listdir(json_dir)):
        if filename.endswith(".json") and filename not in ["Books.json", "Books_chapter_count.json", "README.md"]:
            # Names come from a downloaded checkout's listing: confine them.
            try:
                source_path = safe_source_file(json_dir, filename)
            except UnsafePathError as exc:
                print(f"Skipping unsafe source file: {exc}")
                continue
            with open(source_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                full_book = data.get("book")
                for chapter_data in data.get("chapters", []):
                    chapter_num = chapter_data.get("chapter")
                    for verse_data in chapter_data.get("verses", []):
                        verse_num = verse_data.get("verse")
                        raw_text = verse_data.get("text", "")
                        ref = f"kj16:{full_book}:{chapter_num}:{verse_num}"
                        bible_entries.append((ref, raw_text))
                        fts_entries.append((ref, clean_text(raw_text)))

    conn.executemany("INSERT INTO bible (reference, text) VALUES (?, ?)", bible_entries)
    conn.executemany("INSERT INTO bible_fts (reference, text) VALUES (?, ?)", fts_entries)
    finish_bible_database(conn)
    conn.close()
    print(f"Packaged KJV 1611 into {db_path}")

def package_nasb_1995(json_file, db_path):
    """Packages NASB 1995 from the jburson/bible-data format."""
    metadata = {
        'edition_id': 'nasb95',
        'edition_name': 'New American Standard Bible (1995)',
        'language': 'en',
        'reference_prefix': 'nasb'
    }
    conn = init_target_db(db_path, metadata)
    
    bible_map = {}
    
    with open(json_file, 'r', encoding='utf-8') as f:
        data = json.load(f)
        for verse_data in data:
            ref_raw = verse_data.get("r")
            if not ref_raw:
                continue
            
            parts = ref_raw.split(":")
            if len(parts) == 4 and parts[3] == "0":
                continue # Skip chapter headings
            
            raw_text = verse_data.get("t", "").strip()
            if ref_raw in bible_map:
                bible_map[ref_raw] += " " + raw_text
            else:
                bible_map[ref_raw] = raw_text

    bible_entries = []
    fts_entries = []
    for ref, text in bible_map.items():
        bible_entries.append((ref, text))
        fts_entries.append((ref, clean_text(text)))

    conn.executemany("INSERT INTO bible (reference, text) VALUES (?, ?)", bible_entries)
    conn.executemany("INSERT INTO bible_fts (reference, text) VALUES (?, ?)", fts_entries)
    finish_bible_database(conn)
    conn.close()
    print(f"Packaged NASB 1995 into {db_path}")


def package_lxx(source_db_path, target_db_path):
    """Packages Greek Septuagint (LXX) from eliranwong's SQLite format."""
    metadata = {
        'edition_id': 'lxx',
        'edition_name': 'Septuagint (Rahlfs 1935)',
        'language': 'grc',
        'reference_prefix': 'lxx'
    }
    
    source_conn = sqlite3.connect(source_db_path)
    
    # Get book mapping from the source DB
    # eliranwong format uses book_number in 'verses', names in 'books'
    books_res = source_conn.execute("SELECT book_number, long_name FROM books").fetchall()
    book_map = {row[0]: row[1] for row in books_res}
    
    target_conn = init_target_db(target_db_path, metadata)
    
    bible_entries = []
    fts_entries = []
    
    # eliranwong format: book_number, chapter, verse, text
    verses = source_conn.execute("SELECT book_number, chapter, verse, text FROM verses").fetchall()
    for b_num, chap, verse, raw_text in verses:
        book_name = book_map.get(b_num, str(b_num))
        
        # Strip morphological tags like <S>704639</S><m>lxx.P</m>
        clean_v_text = strip_named_markup_elements(raw_text, {"S", "m"})
        clean_v_text = strip_markup_tags(clean_v_text)
        clean_v_text = clean_v_text.strip()
        
        ref = f"lxx:{book_name}:{chap}:{verse}"
        bible_entries.append((ref, clean_v_text))
        fts_entries.append((ref, clean_text(clean_v_text)))

    target_conn.executemany("INSERT INTO bible (reference, text) VALUES (?, ?)", bible_entries)
    target_conn.executemany("INSERT INTO bible_fts (reference, text) VALUES (?, ?)", fts_entries)
    finish_bible_database(target_conn)
    target_conn.close()
    source_conn.close()
    print(f"Packaged LXX into {target_db_path}")

def package_vulgate(csv_path, target_db_path):
    """Packages Latin Vulgate from scrollmapper's CSV format."""
    metadata = {
        'edition_id': 'vulg',
        'edition_name': 'Clementine Vulgate',
        'language': 'la',
        'reference_prefix': 'vulg'
    }
    conn = init_target_db(target_db_path, metadata)
    
    bible_entries = []
    fts_entries = []
    
    with open(csv_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            book = row['Book']
            chap = row['Chapter']
            verse = row['Verse']
            text = row['Text'].strip()
            
            ref = f"vulg:{book}:{chap}:{verse}"
            bible_entries.append((ref, text))
            fts_entries.append((ref, clean_text(text)))

    conn.executemany("INSERT INTO bible (reference, text) VALUES (?, ?)", bible_entries)
    conn.executemany("INSERT INTO bible_fts (reference, text) VALUES (?, ?)", fts_entries)
    finish_bible_database(conn)
    conn.close()
    print(f"Packaged Vulgate into {target_db_path}")

def package_geneva_1587(xml_path, db_path):
    """Packages Geneva Bible 1587 from OSIS XML format."""
    metadata = {
        'edition_id': 'gen1587',
        'edition_name': 'Geneva Bible (1587)',
        'language': 'en',
        'reference_prefix': 'gen'
    }
    conn = init_target_db(db_path, metadata)
    
    tree = ET.parse(xml_path)
    root = tree.getroot()
    ns = {'osis': 'http://www.bibletechnologies.net/2003/OSIS/namespace'}
    
    bible_entries = []
    fts_entries = []
    
    for book_div in root.findall('.//osis:div[@type="book"]', ns):
        book_id = book_div.get('osisID')
        for chapter in book_div.findall('osis:chapter', ns):
            chapter_id = chapter.get('osisID').split('.')[-1]
            for verse in chapter.findall('osis:verse', ns):
                verse_num = verse.get('osisID').split('.')[-1]
                
                # Extract text excluding notes but including their tails
                text_parts = []
                if verse.text:
                    text_parts.append(verse.text)
                for elem in verse:
                    if elem.tag == f"{{{ns['osis']}}}note":
                        if elem.tail:
                            text_parts.append(elem.tail)
                    else:
                        if elem.text:
                            text_parts.append(elem.text)
                        if elem.tail:
                            text_parts.append(elem.tail)
                
                raw_text = "".join(text_parts).replace('\n', ' ').strip()
                raw_text = re.sub(r'\s+', ' ', raw_text)
                
                ref = f"gen:{book_id}:{chapter_id}:{verse_num}"
                bible_entries.append((ref, raw_text))
                fts_entries.append((ref, clean_text(raw_text)))

    conn.executemany("INSERT INTO bible (reference, text) VALUES (?, ?)", bible_entries)
    conn.executemany("INSERT INTO bible_fts (reference, text) VALUES (?, ?)", fts_entries)
    finish_bible_database(conn)
    conn.close()
    print(f"Packaged Geneva 1587 into {db_path}")

# eBible engDRA VPL book codes, in Catholic canon order.
# Protestant overlapping books keep the same English names as KJV/ESV.
DRA_1899_BOOKS = (
    ("GEN", "Genesis"),
    ("EXO", "Exodus"),
    ("LEV", "Leviticus"),
    ("NUM", "Numbers"),
    ("DEU", "Deuteronomy"),
    ("JOS", "Joshua"),
    ("JDG", "Judges"),
    ("RUT", "Ruth"),
    ("1SA", "1 Samuel"),
    ("2SA", "2 Samuel"),
    ("1KI", "1 Kings"),
    ("2KI", "2 Kings"),
    ("1CH", "1 Chronicles"),
    ("2CH", "2 Chronicles"),
    ("EZR", "Ezra"),
    ("NEH", "Nehemiah"),
    ("TOB", "Tobit"),
    ("JDT", "Judith"),
    ("EST", "Esther"),
    ("JOB", "Job"),
    ("PSA", "Psalms"),
    ("PRO", "Proverbs"),
    ("ECC", "Ecclesiastes"),
    ("SOL", "Song of Solomon"),
    ("WIS", "Wisdom"),
    ("SIR", "Sirach"),
    ("ISA", "Isaiah"),
    ("JER", "Jeremiah"),
    ("LAM", "Lamentations"),
    ("BAR", "Baruch"),
    ("EZE", "Ezekiel"),
    ("DAN", "Daniel"),
    ("HOS", "Hosea"),
    ("JOE", "Joel"),
    ("AMO", "Amos"),
    ("OBA", "Obadiah"),
    ("JON", "Jonah"),
    ("MIC", "Micah"),
    ("NAH", "Nahum"),
    ("HAB", "Habakkuk"),
    ("ZEP", "Zephaniah"),
    ("HAG", "Haggai"),
    ("ZEC", "Zechariah"),
    ("MAL", "Malachi"),
    ("1MA", "1 Maccabees"),
    ("2MA", "2 Maccabees"),
    ("MAT", "Matthew"),
    ("MAR", "Mark"),
    ("LUK", "Luke"),
    ("JOH", "John"),
    ("ACT", "Acts"),
    ("ROM", "Romans"),
    ("1CO", "1 Corinthians"),
    ("2CO", "2 Corinthians"),
    ("GAL", "Galatians"),
    ("EPH", "Ephesians"),
    ("PHI", "Philippians"),
    ("COL", "Colossians"),
    ("1TH", "1 Thessalonians"),
    ("2TH", "2 Thessalonians"),
    ("1TI", "1 Timothy"),
    ("2TI", "2 Timothy"),
    ("TIT", "Titus"),
    ("PHM", "Philemon"),
    ("HEB", "Hebrews"),
    ("JAM", "James"),
    ("1PE", "1 Peter"),
    ("2PE", "2 Peter"),
    ("1JO", "1 John"),
    ("2JO", "2 John"),
    ("3JO", "3 John"),
    ("JUD", "Jude"),
    ("REV", "Revelation"),
)
DRA_VPL_LINE = re.compile(r"^([0-9]?[A-Z]{2,3}) (\d+):(\d+) (.*)$")

def package_dra_1899(vpl_path, db_path):
    """Packages Douay-Rheims 1899 American Edition from eBible VPL text."""
    metadata = {
        'edition_id': 'dra',
        'edition_name': 'Douay-Rheims (1899 American Edition)',
        'language': 'en',
        'reference_prefix': 'dra'
    }

    # Confine the operator-supplied VPL basename inside its parent
    # directory, the same way the other packagers use safe_source_file.
    if not isinstance(vpl_path, str) or not vpl_path or "\x00" in vpl_path:
        raise ValueError(f"invalid VPL path: {vpl_path!r}")
    source_dir = os.path.dirname(os.path.abspath(vpl_path))
    source_name = os.path.basename(vpl_path)
    source_dir_real = os.path.realpath(source_dir)
    candidate = os.path.realpath(os.path.join(source_dir_real, source_name))
    prefix = source_dir_real if source_dir_real.endswith(os.sep) else source_dir_real + os.sep
    if not candidate.startswith(prefix):
        raise ValueError(f"VPL path escapes source directory: {vpl_path!r}")
    try:
        vpl_path = safe_source_file(source_dir_real, source_name)
    except MissingSourceFile as exc:
        raise FileNotFoundError(str(exc)) from exc
    except UnsafePathError as exc:
        raise ValueError(f"unsafe DRA VPL path: {exc}") from exc

    conn = init_target_db(db_path, metadata)

    code_to_name = {code: name for code, name in DRA_1899_BOOKS}
    verses_by_book = {name: {} for _, name in DRA_1899_BOOKS}
    unknown_codes = set()

    with open(vpl_path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.rstrip('\n')
            if not line:
                continue
            match = DRA_VPL_LINE.match(line)
            if not match:
                continue
            code, chap, verse, text = match.groups()
            book_name = code_to_name.get(code)
            if not book_name:
                unknown_codes.add(code)
                continue
            key = (int(chap), int(verse))
            if key not in verses_by_book[book_name]:
                verses_by_book[book_name][key] = (chap, verse, text.strip())

    if unknown_codes:
        raise ValueError(f"Unknown DRA book codes: {sorted(unknown_codes)}")

    bible_entries = []
    fts_entries = []
    for _, book_name in DRA_1899_BOOKS:
        for key in sorted(verses_by_book[book_name]):
            chap, verse, text = verses_by_book[book_name][key]
            if not text:
                continue
            ref = f"dra:{book_name}:{chap}:{verse}"
            bible_entries.append((ref, text))
            fts_entries.append((ref, clean_text(text)))

    conn.executemany("INSERT INTO bible (reference, text) VALUES (?, ?)", bible_entries)
    conn.executemany("INSERT INTO bible_fts (reference, text) VALUES (?, ?)", fts_entries)
    finish_bible_database(conn)
    conn.close()
    print(f"Packaged Douay-Rheims 1899 into {db_path}")

# eBible.org eng-Brenton VPL book codes -> Lex book names, in Lex order:
# the books shared with the Protestant Old Testament first (Greek Esther and
# Greek Daniel in their usual places), then the Apocrypha in Brenton's order.
# Shared books keep the same English names as KJV/DRA so references and
# scopes line up across editions.
BRENTON_1851_BOOKS = (
    ("GEN", "Genesis"),
    ("EXO", "Exodus"),
    ("LEV", "Leviticus"),
    ("NUM", "Numbers"),
    ("DEU", "Deuteronomy"),
    ("JOS", "Joshua"),
    ("JDG", "Judges"),
    ("RUT", "Ruth"),
    ("1SA", "1 Samuel"),
    ("2SA", "2 Samuel"),
    ("1KI", "1 Kings"),
    ("2KI", "2 Kings"),
    ("1CH", "1 Chronicles"),
    ("2CH", "2 Chronicles"),
    ("EZR", "Ezra"),
    ("EZR+", "Nehemiah"),  # EZR chapters 11-23, see BRENTON_EZRA_LAST_CHAPTER
    ("ESG", "Esther"),
    ("JOB", "Job"),
    ("PSA", "Psalms"),
    ("PRO", "Proverbs"),
    ("ECC", "Ecclesiastes"),
    ("SOL", "Song of Solomon"),
    ("ISA", "Isaiah"),
    ("JER", "Jeremiah"),
    ("LAM", "Lamentations"),
    ("EZE", "Ezekiel"),
    ("DNG", "Daniel"),
    ("HOS", "Hosea"),
    ("JOE", "Joel"),
    ("AMO", "Amos"),
    ("OBA", "Obadiah"),
    ("JON", "Jonah"),
    ("MIC", "Micah"),
    ("NAH", "Nahum"),
    ("HAB", "Habakkuk"),
    ("ZEP", "Zephaniah"),
    ("HAG", "Haggai"),
    ("ZEC", "Zechariah"),
    ("MAL", "Malachi"),
    ("TOB", "Tobit"),
    ("JDT", "Judith"),
    ("WIS", "Wisdom of Solomon"),
    ("SIR", "Sirach"),
    ("BAR", "Baruch"),
    ("EPJ", "Letter of Jeremiah"),
    ("SUS", "Susanna"),
    ("BEL", "Bel and the Dragon"),
    ("1MA", "1 Maccabees"),
    ("2MA", "2 Maccabees"),
    ("1ES", "1 Esdras"),
    ("PRM", "Prayer of Manasseh"),
    ("3MA", "3 Maccabees"),
    ("4MA", "4 Maccabees"),
)
# Brenton numbers some Septuagint additions as lettered verses (Gen 31:50a,
# 3 Kingdoms 2:35a-o). The schema needs integer verses, so a lettered verse is
# appended to the verse it follows; no text is dropped or renumbered.
BRENTON_VPL_LINE = re.compile(r"^([0-9]?[A-Z]{2,3}) (\d+):(\d+)([a-z]?) (.*)$")
# eng-Brenton carries Nehemiah twice: EZR is Brenton's Esdras B (Ezra as
# chapters 1-10, Nehemiah as 11-23, Septuagint verse numbers) and NEH is a
# second transcription re-versified to the English Bible (e.g. 3:33-37 moved
# to 4:1-5). Lex keeps EZR 11-23 as Nehemiah 1-13, because its numbering
# matches the Greek LXX edition verse for verse, and drops NEH.
BRENTON_EZRA_LAST_CHAPTER = 10
BRENTON_SKIPPED_CODES = {"NEH"}
# eng-Brenton has no Sirach 6:1-2; it letters them "6:2a" and "6:2b". In
# Brenton's 1851 print (and the KJV Apocrypha) 6:1 is "Instead of a friend
# become not an enemy" and 6:2 "Extol not thyself", which Rahlfs also numbers
# 6:2. Restore those numbers rather than merging them into a missing verse.
BRENTON_VERSE_FIXES = {
    ("SIR", 6, 2, "a"): (6, 1),
    ("SIR", 6, 2, "b"): (6, 2),
}


def confined_source_file(source_path, label):
    """Confine an operator-supplied source file to its parent directory."""
    if not isinstance(source_path, str) or not source_path or "\x00" in source_path:
        raise ValueError(f"invalid {label} path: {source_path!r}")
    source_dir_real = os.path.realpath(os.path.dirname(os.path.abspath(source_path)))
    source_name = os.path.basename(source_path)
    candidate = os.path.realpath(os.path.join(source_dir_real, source_name))
    prefix = source_dir_real if source_dir_real.endswith(os.sep) else source_dir_real + os.sep
    if not candidate.startswith(prefix):
        raise ValueError(f"{label} path escapes source directory: {source_path!r}")
    try:
        return safe_source_file(source_dir_real, source_name)
    except MissingSourceFile as exc:
        raise FileNotFoundError(str(exc)) from exc
    except UnsafePathError as exc:
        raise ValueError(f"unsafe {label} path: {exc}") from exc


def read_brenton_vpl(vpl_path):
    """Parse eng-Brenton VPL into {book: {(chapter, verse): text}} plus stats."""
    code_to_name = dict(BRENTON_1851_BOOKS)
    verses = {name: {} for _, name in BRENTON_1851_BOOKS}
    unknown_codes = set()
    stats = {"lettered_verses_merged": 0, "empty_verses_skipped": 0, "neh_duplicate_verses_dropped": 0}
    with open(vpl_path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.rstrip("\n").lstrip("\ufeff")
            if not line.strip():
                continue
            match = BRENTON_VPL_LINE.match(line)
            if not match:
                raise ValueError(f"unrecognised Brenton VPL line: {line[:60]!r}")
            code, chap, verse, letter, text = match.groups()
            if code in BRENTON_SKIPPED_CODES:
                stats["neh_duplicate_verses_dropped"] += 1
                continue
            name = code_to_name.get(code)
            if not name:
                unknown_codes.add(code)
                continue
            text = text.strip()
            key = (int(chap), int(verse))
            fixed = BRENTON_VERSE_FIXES.get((code, key[0], key[1], letter))
            if fixed:
                key, letter = fixed, ""
                stats["verse_numbers_restored"] = stats.get("verse_numbers_restored", 0) + 1
            if code == "EZR" and key[0] > BRENTON_EZRA_LAST_CHAPTER:
                name = code_to_name["EZR+"]
                key = (key[0] - BRENTON_EZRA_LAST_CHAPTER, key[1])
            book = verses[name]
            if letter:
                if key not in book:
                    raise ValueError(f"lettered verse without its base verse: {line[:40]!r}")
                if text:
                    book[key] = f"{book[key]} {text}".strip()
                stats["lettered_verses_merged"] += 1
                continue
            if key in book:
                raise ValueError(f"duplicate Brenton verse: {code} {chap}:{verse}")
            if not text:
                stats["empty_verses_skipped"] += 1
                continue
            book[key] = text
    if unknown_codes:
        raise ValueError(f"Unknown Brenton book codes: {sorted(unknown_codes)}")
    return verses, stats


def package_brenton_1851(vpl_path, db_path):
    """Packages Brenton's English Septuagint (1851) from eBible eng-Brenton VPL."""
    vpl_path = confined_source_file(vpl_path, "Brenton VPL")
    verses, stats = read_brenton_vpl(vpl_path)
    metadata = {
        'edition_id': 'brenton',
        'edition_name': "Brenton English Septuagint (1851)",
        'language': 'en',
        'reference_prefix': 'brenton',
        'reference_format': 'prefix:Book:Chapter:Verse',
        'has_headings': 'false',
        'versification': 'Septuagint (Brenton): LXX Psalm numbering; lettered verses merged',
        'source': 'eBible.org eng-Brenton (https://ebible.org/eng-Brenton/), public domain',
        'lettered_verses_merged': str(stats["lettered_verses_merged"]),
    }
    conn = init_target_db(db_path, metadata)
    bible_entries = []
    fts_entries = []
    for _, book_name in BRENTON_1851_BOOKS:
        for (chap, verse) in sorted(verses[book_name]):
            text = verses[book_name][(chap, verse)]
            ref = f"brenton:{book_name}:{chap}:{verse}"
            bible_entries.append((ref, text))
            fts_entries.append((ref, clean_text(text)))
    conn.executemany("INSERT INTO bible (reference, text) VALUES (?, ?)", bible_entries)
    conn.executemany("INSERT INTO bible_fts (reference, text) VALUES (?, ?)", fts_entries)
    finish_bible_database(conn)
    conn.close()
    print(f"Packaged Brenton English Septuagint into {db_path} ({len(bible_entries)} verses; {stats})")
    return stats

if __name__ == "__main__":
    if len(sys.argv) < 4:
        print("Usage: python package_bible.py <type> <source_path> <target_db>")
        sys.exit(1)
    
    b_type = sys.argv[1]
    source = sys.argv[2]
    target = sys.argv[3]
    
    if b_type == "kjv_modern":
        package_kjv_modern(source, target)
    elif b_type == "kjv_1611":
        package_kjv_1611(source, target)
    elif b_type == "nasb95":
        package_nasb_1995(source, target)
    elif b_type == "gen1587":
        package_geneva_1587(source, target)
    elif b_type == "lxx":
        package_lxx(source, target)
    elif b_type == "vulg":
        package_vulgate(source, target)
    elif b_type == "dra1899":
        package_dra_1899(source, target)
    elif b_type == "brenton1851":
        package_brenton_1851(source, target)
    else:
        print(f"Unknown type: {b_type}")
