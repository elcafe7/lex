# Lex User Guide

This guide assumes no technical background. Lex is a Bible study tool that runs in your terminal. You type a command, and Lex shows Scripture, study notes, search results, definitions, or historical Christian documents.

## Starting Lex

Run:

```bash
lex
```

This opens the main help screen with common commands, data credits, and the current version.

## Read Scripture

Read one verse with context:

```bash
lex read John 3:16
lex jn 1:1
lex 2 jn 1:2
```

You can also type the reference directly:

```bash
lex John 3:16
```

Read a full chapter:

```bash
lex read John 1
lex John 1
```

Move from the last passage you opened:

```bash
lex --next
lex --prev
```

## View Command History

Lex keeps a small local history of recent commands so you can see what you have
been studying or searching:

```bash
lex history
lex history --limit 10
```

History is stored at `~/.lex_query_history`. It is separate from
`~/.lex_history`, which only stores the last opened reference for `--next` and
`--prev`.

Clear command history with either form:

```bash
lex history --clear
lex history clear
```

## Study A Verse

Study mode shows the selected-version verse in context, then source-language data, an interlinear table, lexicon notes, topical associations, and Treasury of Scripture Knowledge cross-references.

```bash
lex study John 1:1
lex study rev 1:2
lex study Genesis 1:1
lex study James 1:1
```

You can also use quick study mode:

```bash
lex John 3:16 -i
```

English-version Old Testament study is Masoretic-oriented through the local ESV
Hebrew/Aramaic interlinear packet. Septuagint and Vulgate study modes are still
in progress and should remain separate selected-version paths (`-B lxx` and
`-B vulg`) as their data layers mature. Lex should not auto-populate LXX or
Vulgate study data when you are studying an English Bible:

```bash
lex -B lxx Genesis 1:1      # Reads the Septuagint
lex -B lxx Genesis 1:1 -i   # LXX study path, in progress
lex -B kjv Genesis 1:1 -i   # Reads KJV context, then reports that KJV interlinear is unavailable
lex -B vulg John 1:1 -i     # Vulgate study path, in progress
lex -B dra John 3:16        # Reads Douay-Rheims 1899, including the deuterocanon
lex -B brenton Genesis 1:1  # Reads Brenton's English Septuagint (1851)
```

In an interactive terminal, study sections can appear with a subtle pause between them. Turn this off or force it with:

```bash
lex study Romans 1:1 --no-animate
lex study Romans 1:1 --animate
```

In an interactive terminal, study mode ends with a compact action bar:

```text
n / p  next or previous verse
r      read context
w      verse web
e      export
q      done
```

The export menu can save a DOCX/PDF study packet or a PPTX verse slide under:

```text
~/Documents/lex_exports/studies
```

Lex tries to open exported files automatically after saving. If your desktop blocks that, it still prints the saved path.

## View A Verse Web

Verse web mode prints a verse as the visual center, then shows its strongest local cross-reference connections with short previews:

```bash
lex web John 3:16
lex web Romans 1:1 --limit 8
```

Use it when you want a quick map of the major passages connected to one verse.

## Search Scripture

Search for a word or phrase:

```bash
lex search israel
lex search "kingdom of god"
```

Lex searches verse text only. Exact phrases rank first, followed by verses that
contain all search words. Likely typos are corrected and displayed in the result
footer. To search within a book, add a scope such as `-john`.

For common terms with many results, use pages:

```bash
lex search israel --page 2
lex search israel --page 3 --limit 25
```

Limit a search to a book, a book range, or a section of the canon:

```bash
lex search covenant -jeremiah
lex search beast -daniel-revelation
lex search covenant -major
lex search resurrection -nt
```

Supported group scopes include:

- `-ot` / `-old-testament`
- `-nt` / `-new-testament`
- `-law` / `-pentateuch` / `-torah`
- `-history`
- `-wisdom` / `-poetry`
- `-major` / `-major-prophets`
- `-minor` / `-minor-prophets`
- `-prophets`
- `-gospels`
- `-epistles` / `-letters`
- `-pauline`
- `-general-epistles`
- `-apocrypha` / `-deuterocanon` (books outside the 66 that the edition has)

Scopes use the active edition's own book names, so `-psalms` finds the ESV's
"Psalm" and Geneva's "Ps". Deuterocanonical books such as `-tobit`,
`-sirach` and `-1-maccabees` work in editions that include them (KJV 1611,
Douay-Rheims, Vulgate, Geneva, Greek LXX), and any book an edition stores
works by its own name (`-laodiceans`, `-joshua-a`, `-psalms-of-solomon`).
`-wisdom` is the wisdom-literature group; use `-wisdom-of-solomon` or `-wis`
for the book. LXX names such as `-3-kingdoms` also work. If the edition
doesn't have the book, Lex says so, and a scope flag Lex doesn't recognise
(`-foobar`) is reported rather than searched as a word.

In an interactive terminal, search uses a compact action bar:

```text
1-10   study result
r #    read result
n / p  page
e      export
q      quit
```

The export menu can save the current result page as DOCX, PDF, or PPTX under:

```text
~/Documents/lex_exports
```

The explicit `--page` commands still work for scripts, copied commands, and non-interactive output.

## Map Manuscripts

Use a verse reference to compare available readings and witnesses, or a semantic
manuscript name / Gregory-Aland number to inspect its profile:

```bash
lex manuscript John 1:1
lex manuscript Isaiah 53:11
lex manuscript P66
lex manuscript 1Qisaa
```

Use `--limit 25` for more rows. Manuscript shards are local-cache-first; missing
assets are fetched from Lex Web and retained in `~/.cache/lex/manuscripts/`.

## Look Up Strong's Numbers

Look up a Strong's number:

```bash
lex G3056
lex H7225
lex strongs G3056
```

Number lookups show the lexicon entry and, when available, reverse verse usage
from the bundled ESV interlinear index. Use pages or larger result limits when
there are many verses:

```bash
lex strongs G3056 --page 2
lex strongs G3056 --page 3 --limit 25
lex strongs G3056 --all
```

Search Strong's by English gloss:

```bash
lex strongs love
lex strongs servant
```

Open the Strong's help page with:

```bash
lex strongs
```

## Define A Term

Define uses local dictionary entries and the separate encyclopedia database when available:

```bash
lex define grace
lex define covenant
lex define heliodorus
```

Dictionary entries usually come from Easton's Bible Dictionary. Encyclopedia entries currently come from the local ISBE import, which is only partially complete.

## Read Commentaries

```bash
lex commentary John 3:16
lex commentary Romans 1
lex --json commentary Psalm 23:1
```

Notes come from four public-domain commentaries, each in its own colour:
Matthew Henry (blue), John Calvin (magenta), Matthew Poole's *English
Annotations* (green), and John Gill's *Exposition of the Entire Bible*
(yellow). Poole and Gill cover all 66 books. A verse shows the notes that
cover it; a chapter also shows chapter and book introductions. Calvin did not
write on every book, so his panel is missing for some references.

## Browse Creeds And Confessions

Open the creed navigator:

```bash
lex creed
```

The navigator groups documents by tradition, then year:

- Ecumenical Creeds
- Lutheran
- Reformed
- Anglican
- Baptist
- Roman Catholic
- Eastern Orthodox

Open a specific document:

```bash
lex creed nicene
lex creed baltimore
lex creed westminster confession
```

The Apostles' Creed and Athanasian Creed (Latin) and the Nicene Creed and
Chalcedonian Definition (Greek) show the original beside the English as
numbered lines: line 7 of the Latin or Greek is the same clause as line 7 of
the English, and the number is printed on both sides. On a narrow terminal
each numbered original line is printed with its numbered English directly
underneath.

When reading a long creed or confession:

- `n` moves to the next section.
- `p` moves to the previous section.
- `m` returns to the section menu.
- `q` quits.

## Bible Versions

Lex supports multiple Bible editions. You can use any of these three ways to switch versions:

To print the Lex application version for scripts or package checks:

```bash
lex --version
```

### 1. See The Versions
To see what `-v` does and list all versions, with your current default marked:

```bash
lex -v
```

Running `lex -B` on its own works the same way for one-time selection. Any
command or flag that needs an argument, such as `lex study` or `lex --page`,
prints a short explainer when you run it without one.

### 2. Direct Switch (Permanent)
To change your default version instantly:

```bash
lex version kjv  # Sets KJV as default
lex -v nasb      # Sets NASB as default
```

### 3. Quick Select (One-time)
To use a different version for just one command without changing your default:

```bash
lex -B lxx Genesis 1:1  # Read the Septuagint once
lex -B dra Tobit 1:1    # Read Douay-Rheims 1899 once
lex -B dra Tobias 1:1   # The same verse, using the Douay book name
lex -B brenton Tobit 1:1  # Brenton's English Septuagint, Apocrypha included
```

`-B` never changes your saved default. `lex -B kjv` with nothing after it just
explains `-B` and leaves your default alone.

By default, Lex uses the **ESV (English Standard Version)**.

The Douay-Rheims 1899 American Edition (`dra`) is a public-domain Challoner
text from eBible.org `engDRA`. It includes the 73-book Catholic canon. Book
names are stored to match the other English editions (1 Samuel, 1 Kings,
Revelation), and Douay names such as Tobias, Ecclesiasticus, 3 Kings, 4 Kings,
Isaias, and Apocalypse also resolve. Psalm numbers follow traditional
DRA/Vulgate numbering: `lex -B dra Psalm 22` is "The Lord ruleth me" (the
shepherd psalm), not the Protestant Psalm 22.

Brenton's English Septuagint (`brenton`, 1851, public domain) is the
Septuagint in English: the Old Testament plus the Apocrypha (Tobit, Judith,
Wisdom, Sirach, Baruch, Letter of Jeremiah, Susanna, Bel, 1–4 Maccabees,
1 Esdras, Prayer of Manasseh), with no New Testament. It is separate from the
Greek `lxx` edition and uses the same Septuagint numbering, so
`lex -B brenton Psalm 22` is the shepherd psalm. Brenton's square brackets
mark words he supplied for English sense. Details:
[docs/editions/BRENTON.md](editions/BRENTON.md).

## Keeping Lex Updated


One command updates both the Lex program and its data, for every kind of
install (git clone, npm launcher, or release download):

```bash
lex update      # same as: lex --update   and   lex -update
```

It prints one summary with the old and new version of each:

```text
Lex CLI:  2.6.9 → 3.0.0 (updated)
Lex data: 2.6.9 → 3.0.0 (updated)
```

- **Git clone:** `lex update` fast-forwards the clone (like `git pull --ff-only`),
  runs `./setup.sh`, then refreshes the data. If you edited Lex's own files it
  stops before changing anything and lists them. Files that would block the
  pull are moved to `~/.lex_backups/` first.
- **npm launcher** (`npm install -g @n8te_/lex-cli`): upgrades the CLI package
  when a newer version is published, then refreshes the data. If it can't
  upgrade the CLI (for example, no write permission), it prints the exact
  `npm install -g ...` command to run.
- **Release download:** downloads the newest release, verifies its published
  SHA-256, and unpacks it over the folder, keeping your own files. This is a
  checksum check only, not a signature or attestation check; see
  `docs/RELEASE_VERIFICATION.md` to verify where a release came from.

Data files are verified with hashes from `manifest.json`; only changed files
are downloaded.

Code and data update separately. New code reaches you through a release (a GitHub
release plus the matching npm launcher). New data comes from `manifest.json` on the
`main` branch, so a data change merged there reaches you the next time you run
`lex update`, even if your program is still an older version.

## Credits And Licenses

Show full data credits:

```bash
lex --credits
```

Short version: Lex code is intended to be MIT licensed, but the data comes from multiple sources and remains under each source's own license or terms.

## Terminal Themes

Lex tries to match your terminal background automatically. It checks common
theme environment variables, `COLORFGBG`, Apple Terminal and iTerm profiles on
macOS, GNOME/KDE appearance settings on Linux, and then platform appearance.

Use these commands when the automatic choice is wrong:

```bash
lex -light
lex -dark
lex -auto
```

`lex -light` and `lex -dark` are sticky. They save the choice in
`~/.lex_config.json` and future launches keep using it. `lex -auto` clears that
saved setting and returns to automatic detection.

For one command only, use `LEX_THEME`:

```bash
LEX_THEME=light lex John 3:16
LEX_THEME=dark lex search covenant
```

Use `LEX_NO_COLOR=1` when you intentionally want plain output with no Lex
colors.

## Common Problems

If `lex` shows no result for a reference, try spelling the book name fully:

```bash
lex 1 Corinthians 13
lex Song of Solomon 2:1
```

Common abbreviations also work for references:

```bash
lex jn 1:1
lex rom 8:1
lex study rev 1:2
lex 2 jn 1:2
```

If an encyclopedia term is missing, the local encyclopedia is incomplete. The current ISBE import only covers Volume II, `Clement-Heresh`.

If a study verse has no source-language data, Lex can still read the verse. English/Masoretic study depends on the local ESV interlinear JSON dataset; LXX and Vulgate study datasets are still being built out separately.
