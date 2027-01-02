# Lex Roadmap (2027–2028)

This roadmap outlines what Lex intends to build over the next 12+ months, along with explicit non-goals. Priorities may shift based on user feedback and maintainer capacity.

## Near-term (v3.0, Q1 2027)

- **Performance improvements:** Defer terminal theme detection until interactive output, reuse read-only SQLite connections across queries, and precompute Bible book catalogs and spelling vocabularies in the bundled SQLite databases.
- **Content & commentary completions:** Ship Brenton's English Septuagint (`-B brenton`), Matthew Poole and John Gill commentaries, complete Matthew Henry Psalms coverage, and improved Psalm/Psalms edition lookup.
- **Documentation & trust polish:** Refresh bundled CLI docs, npm README, and `apocalypse.press/lex/docs/` with updated release verification, VirusTotal, and OpenSSF Scorecard references.
- **Test coverage & OpenSSF Best Practices:** Raise Python and npm test coverage toward 90% statement / 80% branch coverage and enforce a CI coverage floor.

## Mid-term (v3.1–v3.x, Q2–Q4 2027)

- **Greek Septuagint (LXX) study mode** ([#51](https://github.com/elcafe7/lex/issues/51)): Full word-by-word morphological and lexical study for LXX passages.
- **Latin Vulgate study mode** ([#52](https://github.com/elcafe7/lex/issues/52)): Word-by-word study support for the Latin Vulgate.
- **Starter polish & UX fixes:** Address tracked `good first issue` items including creed navigator defaults ([#81](https://github.com/elcafe7/lex/issues/81)), helpful navigation hints ([#82](https://github.com/elcafe7/lex/issues/82)), clearer JSON flag errors ([#83](https://github.com/elcafe7/lex/issues/83)), and settings write error reporting ([#84](https://github.com/elcafe7/lex/issues/84)).
- **Downstream alignment:** Propagate v3.0 backend and data improvements to Lex Web and Lex NomadNet.

## Long-term (2028)

- **Unified offline data storage format** ([#48](https://github.com/elcafe7/lex/issues/48)): Explore a shared, compact data packaging format across Lex, Verse, Word, and Scroll to simplify updates and reduce download sizes.
- **Continued supply-chain hardening:** Maintain zero-vulnerability releases, pinned CI dependencies, signed provenance/SBOM attestations, and periodic dependency/security reviews.

## Non-goals (what Lex will NOT do)

- **No accounts, telemetry, or cloud lock-in:** Lex is offline-first and will never require sign-in, send usage telemetry, or depend on a remote API for reading or study.
- **No persistent background daemon:** Lex is a direct command-line tool; it will not install background services or local web servers to run CLI commands.
- **No proprietary/licensed Bible texts:** Bundled translations, lexicons, commentaries, and creeds remain public-domain or permissively licensed texts that can be freely redistributed offline.
