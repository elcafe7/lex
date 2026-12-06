# Publishing `@n8te_/lex-cli` to npm

`lex-cli` is intentionally a small Node launcher. The Lex application and its
offline runtime data are distributed as a GitHub release archive instead of an
npm tarball.

## Release order

**Preferred path:** push the `v<VERSION>` tag and let `release.yml` build,
scan (OSV, SBOM, Bandit, Gitleaks) and attest the release, then publish npm
with the `npm publish (lex-cli)` workflow ("CI publishing" below). The manual
steps below are kept for reference only. **Steps 2-3 (`gh release create`) and
the manual `npm publish` in step 4 bypass the release gate: no OSV/SBOM/
attestation checks run. Do not use them for a public release.**

1. Set the same semantic version in `pyproject.toml` and
   `npm/lex-cli/package.json`, commit it, and tag it `v<VERSION>`.
2. Build the release archive from that commit:

   ```sh
   ./scripts/build_npm_release.sh
   ```

3. Create the matching GitHub release before publishing npm:

   ```sh
   gh release create "v<VERSION>" \
     "dist/lex-v<VERSION>.tar.gz" \
     "dist/lex-v<VERSION>.tar.gz.sha256" \
     --title "Lex v<VERSION>"
   ```

4. Validate and publish the small npm package:

   ```sh
   cd npm/lex-cli
   npm test
   npm pack --dry-run
   npm publish
   ```

The launcher downloads the release archive and its SHA-256 sidecar on first
execution. Do not publish the npm package before the corresponding GitHub
release assets are available.

## Release resolution

The launcher asks the GitHub API for the **latest** release (`releases/latest`)
on each first-run install and builds the asset URLs from that tag, so users
always get the newest `lex-v<TAG>.tar.gz` + `.sha256` pair. The `releaseTag` /
`assetName` values in `package.json` are a fallback used when the API lookup
fails (offline, rate-limited, private network).

Override for testing:

```sh
LEX_CLI_RELEASE_TAG=v2.6.8 lex        # force a specific tag
LEX_CLI_RELEASE_BASE_URL=... lex      # force a mirror URL
```

A cached install at `~/.local/share/lex-cli/` is reused; delete it to force a
re-download of the latest release.

## Self-update (`lex update`)

`lex update` / `lex --update` / `lex -update` (the launcher rewrites `-update` to `--update`) asks `registry.npmjs.org` for the `latest`
`@n8te_/lex-cli`. When the running launcher is older and lives in a writable
global npm prefix, it runs `npm install -g --prefix <prefix>
@n8te_/lex-cli@<latest>` and re-runs the command with the new launcher. After
you publish to npm, existing installs pick up the new launcher the next time
someone runs `lex update`. For testing, set `LEX_CLI_REGISTRY_URL` to use a
different registry, or `LEX_CLI_SKIP_SELF_UPDATE=1` to skip the CLI check.

## CI publishing (`npm-publish.yml`)

The `npm publish (lex-cli)` workflow (Actions tab, run manually) runs the
launcher tests and publishes with npm provenance. There is no npm token in
the repo.

- **Dry run (default).** Anything other than the exact input `false` is a dry
  run. It checks that `pyproject.toml` and `package.json` versions agree, runs
  `npm test`, and runs `npm publish --dry-run`. It does not check the tag or
  the release.
- **Real publish** (start from the `v<VERSION>` tag, untick `dry_run`). Before
  publishing it requires all of:
  - the run is on a tag named `v<VERSION>`, matching both version files;
  - `github.sha` equals the commit that tag points to;
  - the GitHub release has `SHA256SUMS`, `verification.json` (clean scan),
    `lex-v<VERSION>.tar.gz` and `lex-v<VERSION>.intoto.jsonl`, i.e. it came
    from `release.yml` and passed its gate; `SHA256SUMS` must list the
    tarball and `verification.json` explicitly and both must match, the scan
    is clean, and `gh attestation verify` passes on the tarball pinned to
    `--signer-workflow elcafe7/lex/.github/workflows/release.yml` and
    `--source-digest` = the tag commit;
  - the owner approves the run (environment below).
- **Environment (owner, in repo settings; not done by any file):** the job
  uses `environment: npm-publish`. Settings -> Environments -> New environment
  `npm-publish` -> Required reviewers -> add the owner. Because the job is
  gated, every run, dry runs included, waits for that approval.
- **npm trusted publisher (owner, on npmjs.com):** package `@n8te_/lex-cli` ->
  Settings -> Trusted Publisher -> GitHub Actions -> repository `elcafe7/lex`,
  workflow `npm-publish.yml`, environment `npm-publish`. Until then a real
  publish fails safely and nothing is published.
