# Coding Standards

Lex follows clear, lightweight coding standards for both primary languages in the repository.

## Python (`lex.py`, `indexer.py`, `scripts/`, `tests/`, `fuzz/`)

- **Style guide:** Follow [PEP 8](https://peps.python.org/pep-0008/) and Python 3.12+ idioms.
- **Automated enforcement:** [Ruff](https://docs.astral.sh/ruff/) is configured in [pyproject.toml](../pyproject.toml) (`[tool.ruff.lint]`, selecting `E4`, `E7`, `E9`, and `F` — pycodestyle import/statement/syntax errors and Pyflakes checks) and runs automatically on every pull request and push to `main` via [`.github/workflows/lint.yml`](../.github/workflows/lint.yml). Any Ruff finding fails CI.
- **Security linting:** [Bandit](https://bandit.readthedocs.io/) runs on every pull request, push to `main`, and release via [`.github/workflows/bandit.yml`](../.github/workflows/bandit.yml) and `scripts/bandit_gate.py`.
- **SQL & paths:** Always use parameterized `sqlite3` queries and `scripts/safe_paths.py` containment helpers for user-influenced file paths.
- **Exceptions:** Proven false positives require an inline `# noqa: CODE  # reason: ...` or `# nosec` comment explaining why, reviewed in the pull request.

## JavaScript / Node.js (`npm/lex-cli/`)

- **Style guide:** Standard modern Node.js (Node 18+ / 22 LTS), `"use strict"`, zero external runtime dependencies, and explicit error handling for filesystem, process, and HTTPS operations.
- **Testing:** Under project policy, changes in `npm/lex-cli/` must pass `npm test` (Node's built-in `node --test` runner) with coverage reporting in CI.

## GitHub Actions workflows (`.github/workflows/`)

- Pin every third-party action to a full 40-character commit SHA with a version comment.
- Default to `permissions: contents: read` and `persist-credentials: false`.
- Automatically audited on every pull request by [zizmor](https://woodruffw.github.io/zizmor/) via [`.github/workflows/zizmor.yml`](../.github/workflows/zizmor.yml).
