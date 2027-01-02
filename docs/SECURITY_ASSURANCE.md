# Security Requirements and Assurance Case

This document defines what users can and cannot expect from Lex in terms of security (security requirements), presents the project's assurance case (threat model, trust boundaries, secure design, and weakness mitigations), and records the project's security review history.

## Security requirements (what users can and cannot expect)

### What users CAN expect

- **Offline-by-default operation:** The Python CLI makes no network requests for normal reading, searching, word study, commentary, creeds, and local exports, and Lex collects zero telemetry. Manuscript data is fetched over HTTPS only when the requested manuscript asset is neither bundled nor cached. The npm launcher looks up the latest GitHub release when it runs (unless `LEX_CLI_HOME` or `LEX_CLI_RELEASE_TAG` is set).
- **Integrity-checked downloads:** When installing via `@n8te_/lex-cli` or updating via `lex --update`, downloaded release archives and data databases use HTTPS with TLS certificate verification enabled and are verified against SHA-256 checksums before replacing local files. When `lex --update` upgrades the npm launcher itself, npm installs the newer package from the npm registry.
- **Safe file handling:** Archive extraction in the npm launcher and the path-containment helpers in Python reject path traversal (`..`), absolute path escapes, and symlink escapes outside intended directories.
- **No arbitrary code execution from data:** All SQLite lookups use parameterized queries; XML parsing in document/data tooling uses `defusedxml`.
- **Signed, scanned releases:** Every tagged release is gated by Bandit, Gitleaks, OSV-Scanner, and VirusTotal (enabled for this repository; a "malicious" verdict blocks the release), and ships with `SHA256SUMS`, a CycloneDX SBOM, and Sigstore provenance/SBOM attestations (`.intoto.jsonl`, `.sbom.sigstore.json`). See [docs/RELEASE_VERIFICATION.md](RELEASE_VERIFICATION.md).

### What users CANNOT expect

- **No encryption at rest for user data:** Bookmarks, history, and exported documents (DOCX/PDF/PPTX/PNG) are stored as ordinary local files readable by the user's OS account.
- **No multi-user privilege separation:** Lex runs with the invoking user's local OS permissions and is not a hardened multi-tenant service.
- **Solo maintainer review limit:** Pull requests are reviewed by automated tooling and a single human maintainer (`elcafe7`), not a two-person maintainer team.

## Threat model and trust boundaries

| Asset / Surface | Threat | Trust boundary | Mitigation |
|---|---|---|---|
| **CLI arguments & search queries** | SQL injection, command injection, or crash on malformed input | User/caller argv -> `lex.py` | Parameterized `sqlite3` queries; no `shell=True` with untrusted input; argv normalization fuzzed by Atheris (`fuzz/fuzz_argv.py`) for 60 seconds per target on pull requests that touch fuzzed code and on pushes to `main`, and for 10 minutes weekly (Mondays 10:17 UTC) or on manual runs ([fuzz.yml](../.github/workflows/fuzz.yml)). |
| **File paths & export targets** | Directory traversal or overwriting files outside target directories | User/manifest paths -> filesystem | Allowlist-based path confinement (`scripts/safe_paths.py`), tested in `tests/test_path_boundaries.py` and fuzzed by `fuzz/fuzz_safe_paths.py`. |
| **Release & data downloads** | MITM tampering, corrupted files, malicious tarballs (Zip Slip) | GitHub HTTPS -> local install/data dir | HTTPS with default TLS 1.2+ certificate verification; SHA-256 verification before atomic `os.replace`; archive member validation (`npm/lex-cli/test/archive-guard.test.js`). |
| **Third-party dependencies** | Known CVEs in Python packages or GitHub Actions | Upstream PyPI/Actions -> Lex runtime/CI | Pinned hashes for CI installs in `.github/requirements/*.txt` (`pip --require-hashes`), SHA-pinned GitHub Actions, Dependabot alerts & updates, OSV-Scanner release gate, `Pillow>=13.1` floor. |
| **Source repository & releases** | Unauthorized push to `main`, leaked secrets, spoofed release tags | Contributors / CI -> GitHub Releases | Branch ruleset on `main` (PR-only, no force push/delete), owner-only `v*` tag ruleset, secret scanning + push protection, Gitleaks scanning (new commits on pull requests; full history on pushes to `main`, weekly runs, and releases), Sigstore attestations. |

## Secure design principles applied

- **Least privilege:** GitHub Actions workflows default to `permissions: contents: read` and `persist-credentials: false`; elevated permissions are scoped to individual jobs, such as publishing releases, uploading security scan results, reviewing pull requests, and opening issues or pull requests for security reports.
- **Defense in depth:** Static analysis (Bandit, CodeQL, Ruff, zizmor), secret scanning (GitHub + Gitleaks), dependency scanning (Dependabot + OSV-Scanner), dynamic fuzzing (Atheris), and cryptographic release attestations (Sigstore) all operate independently.
- **Fail safe / atomic updates:** Failed checksum checks abort before modifying installed data; updates stage to temporary files and swap via atomic replace.
- **Economy of mechanism:** Zero runtime npm dependencies in `@n8te_/lex-cli` (standard Node.js library only); minimal Python runtime dependencies declared in `pyproject.toml`.

## Countering common implementation weaknesses

- **Injection (CWE-89, CWE-78):** Parameterized SQLite queries everywhere; subprocess invocations pass argument lists rather than shell strings.
- **Path traversal (CWE-22):** Explicit containment checks in `scripts/safe_paths.py` and `npm/lex-cli/lib/launcher.js`, verified by unit tests and Atheris fuzzing.
- **XXE / XML bombs (CWE-611):** `defusedxml` is required in `pyproject.toml` for XML parsing.
- **Insecure transport (CWE-295, CWE-319):** All network calls (Python `urllib` / Node `https`) use HTTPS with default OS/runtime TLS 1.2+ certificate verification enabled; no private credentials are sent over unverified connections.
- **Hardcoded secrets (CWE-798):** GitHub push protection blocks supported secret types when they are pushed. Findings fail the Gitleaks workflow and block releases; since CI is not a required status check, holding back a merge depends on maintainer policy.
- **Memory safety (CWE-119/787):** Lex is written in memory-safe languages (Python 3.12+ and JavaScript/Node.js). Native image/PDF/SQLite libraries are kept updated via dependency monitoring and OSV-Scanner.

## Hardening mechanisms

- **Memory-safe runtime:** Python and Node.js eliminate direct manual memory management in Lex's own code.
- **Read-only SQLite access:** Reference databases are queried read-only without executing database-supplied code.
- **Hash-pinned CI and Actions:** Every GitHub Action is pinned to a full 40-character commit SHA (audited by zizmor). CI tool installs (tests, Ruff, Bandit, zizmor, fuzzing) use `--require-hashes`; the release build resolves runtime dependencies the way users do and records them in the SBOM and OSV scan.
- **Release signing and verification:** Releases are signed via GitHub Actions OIDC + Sigstore (`actions/attest-build-provenance` and SBOM attestation); no long-lived signing private key is stored on any distribution host. Users verify downloads with `gh attestation verify` and `sha256sum -c SHA256SUMS` as documented in [docs/RELEASE_VERIFICATION.md](RELEASE_VERIFICATION.md).

## Security review history

- **November 2026 (Security baseline & CodeQL/Bandit/Gitleaks/OSV rollout):** Full repository security review addressing CodeQL path-injection alerts, adding Bandit/Gitleaks/OSV/zizmor/Atheris gates, tightening workflow permissions, and establishing release verification. Recorded in [docs/SECURITY_ROADMAP.md](SECURITY_ROADMAP.md) and [docs/SECURITY_REMEDIATION_LOG.md](SECURITY_REMEDIATION_LOG.md).
- **December 2026 (Pre-3.0 codebase and dependency review):** Comprehensive review of `lex.py`, `npm/lex-cli`, release gates, and dependency advisories against Lex's security boundaries and OpenSSF Scorecard criteria.
- **Ongoing:** CI runs Ruff, Bandit, CodeQL, Gitleaks, and zizmor on pull requests, plus Atheris on pull requests that touch fuzzed code. Project policy is that the maintainer merges only when all applicable CI checks pass. The ruleset does not yet enforce required status checks.
