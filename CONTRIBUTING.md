# Contributing to Lex

Thanks for helping. This covers the Lex CLI (`lex.py`), its scripts, and the
npm launcher in `npm/lex-cli`.

## Questions, bugs and ideas

Use the [GitHub issue tracker](https://github.com/elcafe7/lex/issues):

- **Bug:** [open an issue](https://github.com/elcafe7/lex/issues/new) and say
  what you did, what you expected, and what happened instead. Include your OS
  and the Lex version (`lex --version`).
- **Enhancement:** open an issue describing what you'd like and why.
- **Question:** open an issue and add the `question` label; please search
  [existing issues](https://github.com/elcafe7/lex/issues?q=is%3Aissue) first.
  There's no separate forum.

**Security problems:** do not open a public issue. Report them privately by
following [SECURITY.md](SECURITY.md).

## Good first issues

New to Lex? Start with an [open good first issue](https://github.com/elcafe7/lex/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22).
These are small tasks for new and casual contributors, each with a description
of where to look and how to test. Comment on the issue to say you'd like to
work on it, and ask questions there whenever you need help.

## Making a change

1. For anything bigger than a small fix, open an issue first so we can agree
   on the approach.
2. Fork the repository (or use a branch) from `main`.
3. Make your change, and add tests for new functionality.
4. Run the checks below.
5. Open a [pull request](https://github.com/elcafe7/lex/pulls) against `main`.
   Describe what changed and why, and link the issue it addresses. Draft pull
   requests are welcome.

`main` is protected and is pull-request only. Every change, including the
maintainer's, goes in through a pull request. Project policy is that the maintainer merges only when all applicable CI checks pass. The ruleset does not yet enforce required status checks.
The maintainer reviews each pull request and may ask for changes before
merging.

## Setting up

```sh
./setup.sh
# or: python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
```

Python 3.12 or newer is required. For the npm launcher, Node.js 18 or newer.

## Checks to run before opening a pull request

```sh
python3 -m unittest discover -s tests
ruff check .                               # lint (rules in pyproject.toml)
python3 -m py_compile ./lex.py
python3 ./lex.py --version
python3 ./lex.py read John 3:16
```

If you changed the npm launcher in `npm/lex-cli`:

```sh
(cd npm/lex-cli && npm test)
```

[docs/DEVELOPER_GUIDE.md](docs/DEVELOPER_GUIDE.md) and the
[Safe Change Checklist](docs/components/LEX_CLI.md#safe-change-checklist)
have a longer local verification list.

## Continuous integration

Every pull request and every push to `main` runs these GitHub Actions
workflows. The maintainer checks their results before merging, as described
under [Code review](#code-review):

- **Lint (Ruff)** (Python code-quality lint):
  [`.github/workflows/lint.yml`](.github/workflows/lint.yml). Any finding
  fails the job. The rule set is in `pyproject.toml`. A proven false
  positive needs an inline `# noqa: XXXX  # reason: ...` comment, explained
  in the pull request.
- **Bandit** (Python security analysis):
  [`.github/workflows/bandit.yml`](.github/workflows/bandit.yml). Medium or
  high findings fail the job. Low findings are reported. A proven false
  positive needs an inline `# nosec BXXX  # reason: ...` comment, explained
  in the pull request.
- **Gitleaks** (secret scanning):
  [`.github/workflows/gitleaks.yml`](.github/workflows/gitleaks.yml). Any
  finding fails the job. Proven false positives belong in `.gitleaks.toml`
  with a reason, reviewed in the pull request.
- **zizmor** (audit of GitHub Actions workflows):
  [`.github/workflows/zizmor.yml`](.github/workflows/zizmor.yml). Findings
  are uploaded to the repository's code scanning tab; the workflow uses
  SARIF output, which does not fail the job on findings.
- **Fuzz** (Atheris harnesses in `fuzz/`):
  [`.github/workflows/fuzz.yml`](.github/workflows/fuzz.yml). Runs on pull
  requests that touch the fuzzed code, on every push to `main`, weekly, and
  on demand. A crash, uncaught exception, or broken invariant fails the job.

[GitHub CodeQL default setup](https://github.com/elcafe7/lex/security/code-scanning)
is enabled for Python and GitHub Actions (default query suite, weekly
schedule).

The full unit test suite (`python3 -m unittest discover -s tests`) and the
npm tests (`npm test` in `npm/lex-cli`) also run on every pull request and
every push to `main`, in
[`.github/workflows/tests.yml`](.github/workflows/tests.yml). A failing test
fails the job. The Python tests run under
[coverage.py](https://coverage.readthedocs.io/) with branch coverage
(settings in `.coveragerc`, hash-pinned install from
`.github/requirements/coverage-requirements.txt`), and the npm tests report
Node's built-in coverage. Both coverage reports are printed in the job log,
and the Python XML and HTML reports are uploaded as the `coverage-reports`
artifact. CI enforces a minimum of 80% combined coverage (statements and branches)
for the Python unit tests via .coveragerc fail_under=80. To see it locally:

```bash
pip install -r .github/requirements/coverage-requirements.txt
coverage run -m unittest discover -s tests
coverage combine && coverage report
```

A few gate unit tests also run inside the Bandit, Gitleaks, and release
workflows. The
[release workflow](.github/workflows/release.yml) also runs OSV-Scanner,
Bandit, Gitleaks, and (when configured) VirusTotal before a release is
published. [OpenSSF Scorecard](.github/workflows/scorecard.yml) runs on a
weekly schedule.

## Requirements for contributions

- Python 3.12 or newer. Follow the style of the code around your change.
- `ruff check .` must report nothing. If a finding is a false positive, add
  an inline `# noqa: XXXX  # reason: ...` comment and explain it in the
  pull request.
- The npm launcher's JavaScript files stay in `"use strict"` mode.
- Add or update automated tests for new features and bug fixes where
  practical. The Python suite is `python3 -m unittest discover -s tests`;
  the launcher suite is `npm test` in `npm/lex-cli`.
- Bandit must stay clean at medium and high severity. Do not add a `# nosec`
  comment without an explained reason.
- Do not commit credentials, API keys, or other secrets.
- Do not add runtime dependencies without discussing it in an issue first.
- Do not commit large databases or generated data that already has a
  published download path.
- Update the README or docs if you change how something is used. The docs
  pages in `docs/` are built into `docs/lex-docs.md` and `docs/lex-docs.html`
  by `python3 scripts/build_docs.py`; rebuild them after editing a page.
- `lex update`, `lex --update` and `lex -update` are one update path for git,
  npm and release installs. Keep it that way: change `run_update_command` and
  its tests in `tests/test_update_paths.py`, not a separate path per install.
- Keep each pull request to one topic.

## Code review

Every change lands through a pull request. The
["Protect main" ruleset](https://github.com/elcafe7/lex/rules/26891645) makes
`main` pull-request only: direct pushes and force-pushes are not allowed, and
nobody can bypass it.

Project policy is that the maintainer merges only when all applicable CI checks pass. The ruleset does not yet enforce required status checks. These checks include
[Python tests and npm launcher tests](.github/workflows/tests.yml),
[Ruff](.github/workflows/lint.yml), [Bandit](.github/workflows/bandit.yml),
[CodeQL](https://github.com/elcafe7/lex/security/code-scanning),
[Gitleaks](.github/workflows/gitleaks.yml),
[zizmor](.github/workflows/zizmor.yml), and
[fuzzing](.github/workflows/fuzz.yml) (on pull requests that touch the fuzzed
code). zizmor uploads its findings to code scanning, where they are reviewed.

The maintainer can start an AI review by adding the `review-this` label to a
non-draft pull request from a branch in this repository, which runs the
[Gemini PR review workflow](.github/workflows/gemini-pr-review.yml). The Gemini review workflow is advisory and is not part of the pass requirement. A security
review is done before merging code, workflow, data or dependency changes. Lex has one maintainer, who reviews each pull
request and merges it; see [SECURITY.md](SECURITY.md#known-limits).

Reviewers check that:

- The change is correct, and new or fixed behavior has tests.
- No credentials, API keys, or other secrets are committed.
- SQL queries use bound parameters, as with `LexDB.query()` in `lex.py`.
- Manifest and update paths are handled safely, using `safe_join()` or
  `confine_path()` in `lex.py` so files stay inside the intended directory.
- GitHub Actions are pinned to full commit SHAs, and workflow permissions are
  the minimum needed.
- Dependency changes have been checked with OSV-Scanner.
- Documentation and [CHANGELOG.md](CHANGELOG.md) are updated when needed.
- When databases change, checksums are regenerated with
  `python3 scripts/generate_manifest.py`, and the updated `manifest.json`
  is included.

A pull request is accepted when CI is green, review findings are resolved,
and the maintainer reviews and merges it.

### Release checks

Before a release is published, the
[release workflow](.github/workflows/release.yml) scans the build with
OSV-Scanner, Gitleaks and Bandit, and the release files with VirusTotal (enabled for this
repository). Any OSV-Scanner, Gitleaks, Bandit or VirusTotal finding blocks the release until a clean re-run. Scorecard results are reviewed by the maintainer before release. The
[Scorecard workflow](.github/workflows/scorecard.yml) runs weekly and on
demand.

## Two-factor authentication

Anyone with write or admin access to this repository, or access to private
vulnerability reports, must have GitHub two-factor authentication (2FA)
enabled with a cryptographic method: a passkey, a security key, or a TOTP
authenticator app. SMS-only 2FA is not allowed. This must be in place before
access is granted.

The repository currently has one collaborator, `elcafe7`, who has GitHub 2FA
enabled. Private vulnerability reporting is enabled; see
[SECURITY.md](SECURITY.md) to report a problem.

## Sign-off and license

No Developer Certificate of Origin (DCO) sign-off and no contributor license
agreement are required. By opening a pull request you agree that your
contribution is licensed under the project's [MIT License](LICENSE).
