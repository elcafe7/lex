# Testing Policy

This document states Lex's formal automated testing policy for all code changes.

## Policy for new functionality and bug fixes

1. **Major new functionality:** Whenever major new functionality is added to Lex (new CLI commands, options, Bible editions, commentary sources, exporters, JSON output fields, or launcher capabilities), automated tests covering the new behavior **MUST** be added to the test suite in the same pull request.
2. **Bug fixes:** Whenever a bug is fixed, a regression test reproducing the bug **MUST** be added unless the bug cannot be reproduced in an automated test (in which case the pull request must explain why).
3. **Offline & hermetic tests:** Automated tests must not depend on live external network services. Network calls, terminals, and filesystems must be mocked or isolated in temporary directories.
4. **Docs drift check:** Any change to the task-based pages in `docs/` must regenerate `docs/lex-docs.md` and `docs/lex-docs.html` with `python3 scripts/build_docs.py`; `tests/test_docs_build.py` fails CI if they drift.

## How to run the test suites

- **Python unit tests:**
  ```bash
  python3 -m unittest discover -s tests
  ```
- **Python tests with branch coverage:**
  ```bash
  python3 -m coverage run -m unittest discover -s tests
  python3 -m coverage combine
  python3 -m coverage report --show-missing
  ```
- **npm launcher tests (with coverage):**
  ```bash
  cd npm/lex-cli && npm test -- --experimental-test-coverage
  ```

## Continuous integration

[`.github/workflows/tests.yml`](../.github/workflows/tests.yml) runs both the Python unit test suite (with branch coverage) and the npm launcher test suite on every pull request and every push to `main`. Project policy is that the maintainer merges only when all applicable CI checks pass. The ruleset does not yet enforce required status checks. A failing test fails the CI job. CI enforces a minimum of 80% combined coverage (statements and branches) for the Python unit tests via .coveragerc fail_under=80.
