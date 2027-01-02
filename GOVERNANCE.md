# Governance

Lex (`elcafe7/lex`) is an open-source, MIT-licensed Bible terminal application maintained by [Jesus People SF](https://jesuspeoplesf.com) and [Apocalypse Press](https://apocalypse.press).

## Decision-making model

Lex currently uses a **single-maintainer** (BDFL) governance model:

- All changes to `main` land through pull requests. Direct pushes, force pushes, and branch deletion on `main` are blocked by a GitHub branch ruleset.
- Proposals (bug fixes, enhancements, new editions, and documentation updates) are discussed in GitHub Issues and Pull Requests.
- Automated CI checks on pull requests include Python unit tests with coverage, npm launcher tests, Ruff lint, Bandit static analysis, CodeQL, Gitleaks secret scanning, zizmor workflow audit, and Atheris fuzzing when touching fuzzed code. Project policy is that the maintainer merges only when all applicable CI checks pass. The ruleset does not yet enforce required status checks.
- After checking CI results, automated review feedback, and security findings, the maintainer reviews and merges accepted pull requests.
- Releases are tagged (`v*`) exclusively by the repository owner (enforced by a GitHub tag ruleset) and published only after the release workflow's verification gates (OSV-Scanner, Bandit, Gitleaks, SHA256SUMS, Sigstore provenance/SBOM attestations, and VirusTotal (enabled for this repository)) pass cleanly. A "malicious" verdict from VirusTotal blocks the release.

## Roles and responsibilities

| Role | Current holder | Responsibilities |
|---|---|---|
| **Maintainer & Release Manager** | `elcafe7` (Nate) | Sets project direction and roadmap, triages issues, reviews and merges pull requests, tags and publishes releases (`v*` on GitHub and `@n8te_/lex-cli` on npm), maintains repository rulesets and CI secrets. |
| **Security Contact** | `elcafe7` (Nate) | Monitors GitHub Private Vulnerability Reporting, Dependabot alerts, CodeQL, and OpenSSF Scorecard; coordinates fixes, advisories, and reporter credit per [SECURITY.md](SECURITY.md). |
| **Contributors** | Community | Open issues, submit pull requests with tests and documentation, and participate in issue discussions under the [Code of Conduct](CODE_OF_CONDUCT.md) and [Contributing Guide](CONTRIBUTING.md). |

Because Lex is currently maintained by one person, pull requests cannot receive a second human maintainer's approval. This limitation is documented in [SECURITY.md](SECURITY.md) and [docs/SCORECARD.md](docs/SCORECARD.md), with compensating automated controls.

## Adding maintainers

If a regular contributor demonstrates sustained, high-quality contributions and alignment with the project's goals, the maintainer may invite them to become a co-maintainer with write access after verifying that cryptographic two-factor authentication (passkey, hardware security key, or TOTP authenticator app; never SMS-only) is enabled on their GitHub account.

## Continuity and access recovery

Lex is licensed under the [MIT License](LICENSE), so anyone can fork the repository, data build scripts, and npm launcher at any time without permission.

Project assets that require administrative access for seamless continuity:

1. **Source repository:** `github.com/elcafe7/lex`
2. **npm package:** `@n8te_/lex-cli` on npmjs.com
3. **Documentation site:** `apocalypse.press/lex/docs/`

Operational continuity procedure:

- Release artifacts, checksums, Sigstore provenance bundles, and SBOMs are published publicly on GitHub Releases, and all runtime Bible/lexicon build scripts are checked into `scripts/` with documented upstream public-domain sources.
- Administrative recovery credentials and legal continuity for Jesus People SF / Apocalypse Press domains and publishing accounts are managed outside the repository by the project owner. Until a second active co-maintainer is appointed, the project's bus factor remains 1.
