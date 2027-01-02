# Lex Architecture

This document describes the high-level design of Lex, its components, data flow, and trust boundaries.

## Overview

Lex is an offline-first Bible study CLI written in Python (`lex.py`), distributed with an optional thin Node.js launcher (`@n8te_/lex-cli` in `npm/lex-cli/`) and pre-built SQLite databases (`runtime-data/`).

```
User Terminal / Script / AI Tool
        │
        ▼
  npm launcher (optional, npm/lex-cli/bin/lex.js)
   ├─ downloads latest release, or pinned fallback (SHA-256 verified)
   ├─ checks Python 3.12+ venv & installs dependencies from requirements.txt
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
   ├─ bible_versions/*.db          (KJV, ASV, WEB, Geneva, Douay-Rheims, Brenton, LXX, Vulgate, etc.)
   ├─ commentaries/*.db    (Matthew Henry, Calvin, Poole, Gill)
   ├─ interlinear / Strong's / STEPBible / Nave's / TSK / encyclopedia / creeds SQLite DBs
   └─ manifest.json        (per-asset SHA-256 checksums and sizes)
```

## Core components

1. **CLI application (`lex.py`):**
   - Entry point `main()` normalizes command-line flags, detects `--json` / `--plain` / `NO_COLOR`, and dispatches to read, search, word study, interlinear, commentary, creeds, topic, export, or update handlers.
   - Uses `sqlite3` with parameterized SQL queries against local data files. The Python CLI makes no network requests during normal Bible reading, searching, study, or export; manuscript data is fetched only if the requested asset is neither bundled nor cached.
   - Stores lightweight user state (theme preferences and reading history) in local files in the user's home directory, such as `~/.lex_config.json` and `~/.lex_history`.

2. **npm launcher (`npm/lex-cli/`):**
   - `bin/lex.js`, `lib/launcher.js`, and `lib/self-update.js` provide a zero-dependency Node.js wrapper for `npm install -g @n8te_/lex-cli`.
   - On each run (unless `LEX_CLI_HOME` or `LEX_CLI_RELEASE_TAG` is set), looks up the latest GitHub release. For the initial install, downloads that release's tarball from GitHub Releases over HTTPS (falling back to its pinned version if the lookup fails), verifies the SHA-256 digest against the release `.sha256` file, guards archive extraction against path traversal (`archive-guard`), and runs `lex.py` in an isolated Python virtual environment.

3. **Data build and verification scripts (`scripts/`, `indexer.py`):**
   - Offline scripts that transform public-domain source texts into SQLite databases (`package_bible.py`, `build_commentary_mybible.py`, `import_lxxmorph.py`, `indexer.py`).
   - `scripts/safe_paths.py` provides path-containment helpers preventing directory traversal.
   - `scripts/generate_manifest.py` computes SHA-256 checksums for `manifest.json`.
   - `scripts/osv_gate.py`, `scripts/bandit_gate.py`, and `scripts/gitleaks_gate.py` fail CI checks on findings and gate releases; holding back a merge with a failing CI check is maintainer policy, not a requirement of the branch ruleset.
   - `scripts/build_docs.py` compiles the task-based Markdown pages in `docs/` into `docs/lex-docs.md` and `docs/lex-docs.html`.

4. **Testing and fuzzing (`tests/`, `fuzz/`):**
   - Python `unittest` suite (`python3 -m unittest discover -s tests`) covering CLI behavior, JSON schema, path boundaries, update paths, release gates, and edition integrity.
   - Node.js built-in test runner (`npm test` in `npm/lex-cli`) covering launcher installation, archive path-traversal guards, and self-update.
   - Atheris (libFuzzer for Python) harnesses in `fuzz/` exercising argv normalization and path-boundary helpers.

## Trust boundaries

- **Untrusted CLI arguments and user-supplied file paths** cross into `lex.py` and export/path helpers; paths derived from downloaded or updated data are confined via allowlisted base directories (`confine_path` and `safe_join` in `lex.py`, and `scripts/safe_paths.py`), as are export files that Lex opens for the user, and SQL queries are parameterized.
- **Remote release artifacts and data updates** cross from GitHub over HTTPS (TLS 1.2+ with certificate verification) into the local filesystem when the user installs or runs `lex --update`; every downloaded release archive or database is verified against its expected SHA-256 digest before atomic replacement. Missing manuscript assets are fetched as JSON over HTTPS from Lex's web data host and cached locally.
- **Bundled SQLite databases** are treated as read-only reference data; Lex never executes code stored in databases.
