# Lex Architecture

This document describes the high-level design of Lex, its components, data flow, and trust boundaries.

## Overview

Lex is an offline-first Bible study CLI written in Python (`lex.py`), distributed with an optional thin Node.js launcher (`@n8te_/lex-cli` in `npm/lex-cli/`) and pre-built SQLite databases (`runtime-data/`).

```
User Terminal / Script / AI Tool
        │
        ▼
  npm launcher (optional, npm/lex-cli/bin/lex.js)
   ├─ resolves & downloads pinned release tarball (SHA-256 verified)
   ├─ checks Python 3.12+ venv & installs pinned runtime deps
   └─ execs python3 lex.py <argv>
        │
        ▼
  Lex CLI (lex.py)
   ├─ argv normalization & command dispatch (argparse + friendly errors)
   ├─ reference parser & book-scope resolver
   ├─ query layer (read-only SQLite via sqlite3, parameterized queries)
   ├─ presentation layer (Rich terminal output, --plain, or --json)
   ├─ exporters (DOCX, PDF, PPTX, PNG via python-docx, reportlab, python-pptx, Pillow)
   └─ updater (checks manifest.json over HTTPS, verifies SHA-256, atomic replace)
        │
        ▼
  Local Read-Only Data Stores (runtime-data/)
   ├─ bibles/*.db          (KJV, ASV, WEB, Geneva, Douay-Rheims, Brenton, LXX, Vulgate, etc.)
   ├─ commentaries/*.db    (Matthew Henry, Calvin, Poole, Gill)
   ├─ interlinear / Strong's / STEPBible / Nave's / TSK / encyclopedia / creeds SQLite DBs
   └─ manifest.json        (per-asset SHA-256 checksums and sizes)
```

## Core components

1. **CLI application (`lex.py`):**
   - Entry point `main()` normalizes command-line flags, detects `--json` / `--plain` / `NO_COLOR`, and dispatches to read, search, word study, interlinear, commentary, creeds, topic, export, or update handlers.
   - Uses `sqlite3` with parameterized SQL queries against local data files. No network access occurs during normal Bible reading, searching, study, or export.
   - Stores lightweight user state (bookmarks, reading history, theme preference) in local JSON config files confined to the user's Lex config directory.

2. **npm launcher (`npm/lex-cli/`):**
   - `bin/lex.js`, `lib/launcher.js`, and `lib/self-update.js` provide a zero-dependency Node.js wrapper for `npm install -g @n8te_/lex-cli`.
   - Downloads the release tarball matching its pinned version from GitHub Releases over HTTPS, verifies the SHA-256 digest against the release `.sha256` file, guards archive extraction against path traversal (`archive-guard`), and runs `lex.py` in an isolated Python virtual environment.

3. **Data build and verification scripts (`scripts/`, `indexer.py`):**
   - Offline scripts that transform public-domain source texts into SQLite databases (`package_bible.py`, `build_commentary_mybible.py`, `import_lxxmorph.py`, `indexer.py`).
   - `scripts/safe_paths.py` provides path-containment helpers preventing directory traversal.
   - `scripts/generate_manifest.py` computes SHA-256 checksums for `manifest.json`.
   - `scripts/osv_gate.py`, `scripts/bandit_gate.py`, and `scripts/gitleaks_gate.py` enforce CI and release security gates.
   - `scripts/build_docs.py` compiles the task-based Markdown pages in `docs/` into `docs/lex-docs.md` and `docs/lex-docs.html`.

4. **Testing and fuzzing (`tests/`, `fuzz/`):**
   - Python `unittest` suite (`python3 -m unittest discover -s tests`) covering CLI behavior, JSON schema, path boundaries, update paths, release gates, and edition integrity.
   - Node.js built-in test runner (`npm test` in `npm/lex-cli`) covering launcher installation, archive path-traversal guards, and self-update.
   - Atheris (libFuzzer for Python) harnesses in `fuzz/` exercising argv normalization and path-boundary helpers.

## Trust boundaries

- **Untrusted CLI arguments and user-supplied file paths** cross into `lex.py` and export/path helpers; all paths are confined via allowlisted base directories (`scripts/safe_paths.py`), and all SQL queries are parameterized.
- **Remote release artifacts and data updates** cross from GitHub over HTTPS (TLS 1.2+ with certificate verification) into the local filesystem only when the user explicitly installs or runs `lex --update`; every downloaded archive or database is verified against its expected SHA-256 digest before atomic replacement.
- **Bundled SQLite databases** are treated as read-only reference data; Lex never executes code stored in databases.
