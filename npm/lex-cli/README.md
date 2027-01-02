# `@n8te_/lex-cli`

`@n8te_/lex-cli` is the npm launcher for [Lex](https://github.com/elcafe7/lex), the
local-first Bible study terminal.

```sh
npm install --global @n8te_/lex-cli
```

The first invocation downloads the latest Lex GitHub release archive, verifies
its SHA-256 sidecar, creates an isolated Python 3.12+ environment, and installs
Lex's Python dependencies. The npm package deliberately does not bundle Lex's
large offline runtime data.

## Verify

```sh
lex --version
lex -version          # same; long options accept one dash or two
lex --help            # also -help, -h, and --h
lex help
```

## Output flags

```sh
lex --json John 3:16
lex -json John 3:16
lex --plain study John 1:1
NO_COLOR=1 lex John 3:16
```

`--json` prints one JSON document and keeps the launcher quiet (no "latest
release" or "downloading" lines). `--plain` prints undecorated text. `--help`,
`-help`, `-h`, and `--h` all show the same full help. Long options also accept
one dash (`-json`, `-plain`, `-update`, `-npm-version`) and single-letter flags
also accept two (`--h`, `--B kjv`). Attached short values (`-Bkjv`), negative
numbers, and search scopes (`-nt`) are left alone. `-v` sets the default Bible;
`--version` prints the Lex version.

`lex update`, `lex --update` and `lex -update` are the same command: it upgrades
this npm package when a newer one is published, then refreshes the data, and
prints the old and new version of each.

## Try It

```sh
lex John 3:16
lex study John 1:1
lex search "kingdom of god"
lex strongs G3056
```

## Search

```sh
lex search covenant
lex search covenant --page 2
lex search covenant --page 3 --limit 20
lex search covenant -jeremiah
lex search resurrection -nt
```

Search runs against verse text. Use explicit scopes such as `-jeremiah`,
`-john`, `-nt`, `-major`, or `-pauline` when you want to narrow results.

## Strong's

```sh
lex strongs G3056
lex strongs G3056 --page 2 --limit 25
lex strongs G3056 --all
lex strongs love
lex strongs
```

Number lookups show the lexicon entry and, when available, reverse verse usage
from the bundled ESV interlinear index. The result footer prints commands for
the next page, more results per page, and all matches.

## Launcher Notes

Many systems already have `/usr/bin/lex`, the flex lexer. If `lex --version`
prints something like `lex 2.6.4` instead of a Lex version, flex is earlier in
`PATH` than npm's global `bin` folder. Run `type -a lex` to see the order, then
put `$(npm prefix -g)/bin` ahead of `/usr/bin` in your shell's startup file.

For development, `LEX_CLI_HOME` may point to an existing valid Lex checkout.
Use `lex --npm-version` to report the launcher version without downloading the
release archive.

The launcher resolves the current GitHub release on first install and falls
back to its pinned release tag if that lookup is unavailable. Override it for
testing with:

```sh
LEX_CLI_RELEASE_TAG=v2.6.8 lex --version
LEX_CLI_RELEASE_BASE_URL=https://example.invalid/releases lex --version
```

## Security and trust

Lex releases are built and checked by GitHub Actions, and nothing is published
if a check fails:

- **VirusTotal:** the release archive (`lex-v<VERSION>.tar.gz`, the file this
  launcher downloads) is scanned on VirusTotal before publishing. The latest
  report is [security/reports/virustotal-latest.md](https://github.com/elcafe7/lex/blob/main/security/reports/virustotal-latest.md).
- **OpenSSF Scorecard:** <a href="https://scorecard.dev/viewer/?uri=github.com/elcafe7/lex"><img alt="OpenSSF Scorecard" src="https://api.scorecard.dev/projects/github.com/elcafe7/lex/badge"></a>
- **Dependency and code checks:** OSV-Scanner (dependencies), Bandit (Python
  static analysis), Gitleaks (secrets), CodeQL (GitHub code scanning), zizmor
  (workflow audit) and Atheris fuzzing. GitHub secret scanning and push
  protection are on for the repository.
- **Downloads:** the launcher checks the release archive against its published
  SHA-256 file. To verify where a release came from, see
  [Release verification](https://github.com/elcafe7/lex/blob/main/docs/RELEASE_VERIFICATION.md).

Per-release reports: [security/README.md](https://github.com/elcafe7/lex/blob/main/security/README.md).
Report a security problem privately through the [security policy](https://github.com/elcafe7/lex/security/policy).

## Updating to a new version

`lex update` upgrades this launcher when a newer `@n8te_/lex-cli` is published on
npm, then refreshes the data. New program code ships as a GitHub release (a
`v*` tag) plus the matching npm version, which is published by hand after the
GitHub release. New data comes from `manifest.json` on the `main` branch, so data
changes can arrive through `lex update` before the next release. You can also
upgrade the launcher yourself:

```sh
npm install -g @n8te_/lex-cli@latest
```
