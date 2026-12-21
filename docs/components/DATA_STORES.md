# Component: Runtime Data Stores

Lex depends on local SQLite and JSON files. Most features are data-driven, so missing or stale data usually appears as missing search results, missing interlinear rows, or empty definition panels.

## SQLite Databases

### `lexicon.db`

Path:

```text
runtime-data/lexicon.db
```

Used for:

- Source/fallback store for legacy combined data.

Lex now prefers domain-specific DBs below and falls back to `lexicon.db` when a split DB is missing.

### `cross_refs.db`

Path:

```text
runtime-data/cross_refs.db
```

Used for Treasury of Scripture Knowledge cross-references.

Important tables:

- `cross_refs`

### `strongs.db`

Path:

```text
runtime-data/strongs.db
```

Used for Strong's Hebrew/Greek lookup and study-mode lexicon fallback.

Important tables:

- `strongs`
- `strongs_fts`

### `dictionary.db`

Path:

```text
runtime-data/dictionary.db
```

Used for Easton's dictionary results in `lex define <term>`.

Important tables:

- `dictionary`
- `dictionary_fts`

### `creeds.db`

Path:

```text
runtime-data/creeds.db
```

Used for creed/confession browsing and section rendering.

Important tables:

- `creeds`

### `creeds-aligned.json`

Path:

```text
runtime-data/creeds-aligned.json
```

Numbered, line-aligned original-language and English text for the four
bilingual creeds (Apostles' and Athanasian in Latin, Nicene and Chalcedonian in
Greek). Shape: `{"schema": 1, "documents": {topic: {"language", "sections":
{title: [{"n", "orig", "eng"}]}}}}`, with `n` continuous through each document.
Joined with spaces, a section's `eng` lines equal its English text in
`creeds.db`. The CLI loads it into `CREED_ORIGINALS`, preferring a copy in the
active data folder (from `lex update`) over the bundled one, and falls back to
English-only if neither parses. Lex Web can read the same
file. It ships in the release archive and is listed in `manifest.json`.

### `places.db`

Path:

```text
runtime-data/places.db
```

Prepared for future place lookup support.

Important tables:

- `places`

### `bible_versions/esv.db`

Path:

```text
runtime-data/bible_versions/esv.db
```

Used for:

- Read mode
- Chapter rendering
- Scripture search
- Cross-reference previews

Important tables:

- `bible`
- `bible_fts`
- `books`: edition-specific stored book names and source order, built with the Bible database.
- `vocabulary`: surface-word frequencies used by spelling correction, built from this edition's verse text.

Reference format:

```text
esv:Book:Chapter:Verse
```

Example:

```text
esv:John:3:16
```

Other shipped editions use the same schema under `runtime-data/bible_versions/`. The Douay-Rheims 1899 edition is `dra.db` with prefix `dra`. Brenton's English Septuagint (1851) is `brenton.db` with prefix `brenton` (OT plus Apocrypha, Septuagint versification; see `docs/editions/BRENTON.md`).

New database builds populate `books` and `vocabulary` after verse import. Book order follows the edition's row order; names remain edition-specific so alternate canons and identifiers are preserved. Older installed databases without these tables remain readable through the legacy reference scan and runtime vocabulary builder. To add the tables to the checked-in Bible databases, run:

```bash
python3 scripts/migrate_bible_metadata.py
python3 scripts/generate_manifest.py
```

### `encyclopedia.db`

Path:

```text
runtime-data/encyclopedia.db
```

Used for:

- Encyclopedia entries in `lex define <term>`

Important tables:

- `encyclopedia`
- `encyclopedia_fts`

Current limitation: only ISBE Volume II is imported.

### `commentaries/*.db`

Paths:

```text
runtime-data/commentaries/matthew_henry.db
runtime-data/commentaries/john_calvin.db
runtime-data/commentaries/matthew_poole.db
runtime-data/commentaries/john_gill.db
```

Used for `lex commentary <reference>` and `lex --json commentary`. Each
database has a `commentary` table (`book`, `chapter`, `verse_start`,
`verse_end`, `section_order`, `section_title`, `markdown`, `source`) and a
`metadata` table with source and license notes. A section with NULL verse
bounds is a chapter (or book) introduction: it shows for a chapter lookup but
not for a single verse. A missing database is skipped. Sources, build steps,
and checksums for Poole and Gill: `docs/components/COMMENTARIES.md`.

## JSON Data

### ESV Interlinear

Clone path:

```text
runtime-data/esv-data/data/esv/esv-interlinear.json
```

Developer checkout fallback:

```text
~/bible-lexicon-data/esv-data/data/esv/esv-interlinear.json
```

Used for:

- Study mode token alignment
- Original-language display

### Interlinear Strong's

Clone path:

```text
runtime-data/esv-data/data/interlinear/strongs.json
```

Developer checkout fallback:

```text
~/bible-lexicon-data/esv-data/data/interlinear/strongs.json
```

Used for:

- Strong's-backed English gloss lookup
- Study-mode lexicon fallback

### STEPBible Lexicons

Clone paths:

```text
runtime-data/theolog-ai/data/biblical-languages/stepbible-lexicons/tbesg-greek.json
runtime-data/theolog-ai/data/biblical-languages/stepbible-lexicons/tbesh-hebrew.json
```

Developer checkout fallbacks:

```text
~/bible-lexicon-data/theolog-ai/data/biblical-languages/stepbible-lexicons/tbesg-greek.json
~/bible-lexicon-data/theolog-ai/data/biblical-languages/stepbible-lexicons/tbesh-hebrew.json
```

Used for:

- Greek/Hebrew lexicon details in study mode

### Historical Documents

Clone path:

```text
runtime-data/theolog-ai/data/historical-documents
```

Developer checkout fallback:

```text
~/bible-lexicon-data/theolog-ai/data/historical-documents
```

Used for:

- JSON fallback for creeds, confessions, and catechisms

## Data Health Checks

Check database tables:

```bash
sqlite3 runtime-data/lexicon.db ".tables"
sqlite3 runtime-data/bible_versions/esv.db ".tables"
sqlite3 runtime-data/encyclopedia.db ".tables"
sqlite3 runtime-data/cross_refs.db ".tables"
sqlite3 runtime-data/strongs.db ".tables"
sqlite3 runtime-data/dictionary.db ".tables"
sqlite3 runtime-data/creeds.db ".tables"
sqlite3 runtime-data/places.db ".tables"
```

Check encyclopedia row count:

```bash
sqlite3 runtime-data/encyclopedia.db "SELECT count(*) FROM encyclopedia;"
```

Check Bible row count:

```bash
sqlite3 runtime-data/bible_versions/esv.db "SELECT count(*) FROM bible;"
```

Rebuild split DBs from `lexicon.db`:

```bash
python3 ~/bible-lexicon-data/scripts/split_lexicon_db.py
```

## Licensing Reminder

Generated databases combine multiple data sources. Do not label generated DB files as MIT. See [Licensing Notes](../LICENSING.md).
