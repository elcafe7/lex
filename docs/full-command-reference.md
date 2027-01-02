# Full command reference

Every command and option, in one place. Optional flags can usually appear before or after the reference. Most commands show their own help when run without an argument, for example `lex search` or `lex strongs`.

## Install and update

Lex needs Python 3.12 or newer. The recommended install is a full Git checkout because Lex depends on a large local runtime data bundle.

```sh
git clone https://github.com/elcafe7/lex.git
cd lex
./setup.sh
```

`setup.sh` creates a repo-local virtual environment, installs the Python dependencies, and writes a `lex` wrapper into `~/.local/bin`. That wrapper runs the checkout's `lex.py` directly.

### npm Launcher

For a one-line install, use the npm launcher (Node.js 18 or newer):

```sh
npm install -g @n8te_/lex-cli
lex --version
```

The npm package is a small launcher. On first run it downloads the latest Lex GitHub release, verifies its SHA-256 checksum, creates an isolated Python environment, installs the Python dependencies, and caches the full offline app under your user profile. Later runs reuse that cached install.

```sh
lex --npm-version   # Node launcher version
lex --version       # Lex application version
```

### Release Archive

To install from a GitHub release archive instead of `git clone`, check the archive against its checksum file before unpacking:

```sh
curl -LO https://github.com/elcafe7/lex/releases/download/v3.0.0/lex-v3.0.0.tar.gz
curl -LO https://github.com/elcafe7/lex/releases/download/v3.0.0/lex-v3.0.0.tar.gz.sha256
shasum -a 256 -c lex-v3.0.0.tar.gz.sha256
```

### Update Code

```sh
git pull
./setup.sh
```

### Update Lex (code and data together)

```sh
lex update      # same as: lex --update   and   lex -update
```

There is one update command for every kind of install. It updates the Lex program and its data together, then prints one summary with the old and new version of each:

```text
Lex CLI:  2.6.9 → 3.0.0 (updated)
Lex data: 2.6.9 → 3.0.0 (updated)
```

- **Git clone:** `lex update` fast-forwards the clone for you (the same as `git pull --ff-only`), runs `./setup.sh` to refresh dependencies, then refreshes the data with the new code. If you have local changes to Lex's own files it stops before changing anything and tells you which ones; commit or stash them and run it again. Files that would block the pull (an old downloaded copy of a data file, for example) are moved to `~/.lex_backups/` first.
- **npm install:** it upgrades `@n8te_/lex-cli` when a newer version is published, then refreshes the data. If it can't upgrade the CLI (for example, no write permission to the npm prefix), it prints the exact `npm install -g ...` command to run.
- **Release download (an unpacked `lex-vX.Y.Z.tar.gz`):** it downloads the newest release, checks its published SHA-256, and unpacks it over the folder (refusing an archive that is too large or whose `lex.py` version doesn't match the release tag). Your own files are left alone and replaced code files are kept in `~/.lex_backups/`. If anything fails part-way, your files are put back. This is a checksum check only: it confirms the download matches the SHA-256 published beside it on the same GitHub release, which catches corruption in transit, but it is not a signature or attestation check. To verify where a release came from, follow [Release verification](https://github.com/elcafe7/lex/blob/main/docs/RELEASE_VERIFICATION.md).

**Code and data update separately.**

- **Code** (the Lex program) reaches you through a release: a GitHub release
  such as `v3.0.0`, published when the maintainer pushes that tag, plus the
  matching `@n8te_/lex-cli` version on npm, which is published by hand after
  the GitHub release exists. Changes merged to `main` before that are not in
  any release yet.
- **Data** (Bible texts, commentaries and the other files under
  `runtime-data/`) comes from `manifest.json` on the `main` branch. `lex update`
  compares your files with that manifest and downloads only the ones that
  changed. A data change merged to `main` therefore reaches you the next time
  you run `lex update`, even if no new release has been published and your
  program is still an older version. Lex does not check for updates on its own
  while you read or search.

| Your install | Where `lex update` gets new code |
|---|---|
| Git clone | The branch your clone follows, normally `main` (so it can be ahead of the latest release). |
| npm (`@n8te_/lex-cli`) | npm. It upgrades the launcher when npm has a newer `@n8te_/lex-cli`; the new launcher then downloads the newest GitHub release into a fresh folder named after its own version. Until a newer launcher is on npm, the cached copy stays as it is. |
| Release download (an unpacked `lex-vX.Y.Z.tar.gz`) | The newest GitHub release. |

## Reference syntax

References are intentionally forgiving. Full names, common abbreviations, compact references, and chapter-only references are accepted.

### Single verse

```sh
lex John 3:16
lex jn 3:16
lex 2 jn 1:2
```

### Chapter

```sh
lex Romans 8
lex read John 1
lex Gen 1
```

### Verse range

```sh
lex Romans 8:28-39
lex John 3:16–18
lex John 3:16 - 18
```

### Compact and hyphenated

```sh
lex jn3:16
lex 1-chronicles 16:34
lex song-of-solomon 2:1
```

### Several references

```sh
lex John 3:16, Romans 5:8
lex study John 1:1, John 1:14
```

### One-time Bible selection

```sh
lex -B kjv John 3:16
lex -B gen Genesis 1:1
lex -B lxx Genesis 1:1
lex -B dra John 3:16
```

## Commands

### Start, Help, Credits

| Command | Purpose |
|---|---|
| `lex` | Open the main landing screen. |
| `lex help` | Show the full command map. |
| `lex --help` | Show every flag with a short description. `-help`, `-h` and `--h` do the same, also after a subcommand (`lex study --help`). |
| `lex --json <command>` | Print one JSON document for scripts and AI tools. See [Use Lex with AI tools](use-lex-with-ai-tools.md). |
| `lex --plain <command>` | Print the normal output as plain text: no colour, borders, prompts, or animation. |
| `lex --version` | Print the plain application version for scripts. |
| `lex --npm-version` | Print the npm launcher version (npm installs only). |
| `lex --credits` | Show data credits and source acknowledgements. |
| `lex update`, `lex --update` or `lex -update` | Update Lex and its data together (same command, three spellings). See [Update Lex](#update-lex-code-and-data-together). |

### Read Scripture

| Command | Purpose |
|---|---|
| `lex John 3:16` | Read a verse with nearby context. |
| `lex read John 3:16` | Explicit read command for a verse. |
| `lex Romans 8` | Read a full chapter. |
| `lex --next` | Move to the next verse or chapter from the saved history position. |
| `lex --prev` | Move to the previous verse or chapter from the saved history position. |
| `lex read all` | Read the top cross-references for the last verse you opened. |

### History

| Command | Purpose |
|---|---|
| `lex history` | Show recent Lex commands from the local query history. |
| `lex history --limit 10` | Show a smaller number of recent commands. |
| `lex history --clear` | Clear the local query history. |
| `lex history clear` | Alternate clear form. |

### Study

| Command | Purpose |
|---|---|
| `lex study John 1:1` | Show selected-version context, then source-language study tables, lexicon notes, topical associations, and TSK cross-references. |
| `lex John 3:16 -i` | Quick study mode using the interlinear flag. |
| `lex study Romans 1:1 --no-animate` | Disable pauses between study sections. |
| `lex study Romans 1:1 --animate` | Force pauses between study sections. |
| `lex -B lxx Genesis 1:1 -i` | Explicit LXX study path. This mode is in progress. |
| `lex -B vulg John 1:1 -i` | Explicit Vulgate study path. This mode is in progress. |

> **Note:** English-version Old Testament study is Masoretic-oriented through the local ESV Hebrew/Aramaic interlinear packet. LXX and Vulgate study data should not auto-populate while studying an English Bible.

### Search

| Command | Purpose |
|---|---|
| `lex search israel` | Search Scripture for a word. |
| `lex search "kingdom of god"` | Search for a phrase. Exact phrases rank first, then verses containing all terms. |
| `lex search israel --page 2` | Open a specific result page. |
| `lex search israel --limit 25` | Change result count per page. |
| `lex search covenant -jeremiah` | Scope search to one book. |
| `lex search beast -daniel-revelation` | Scope search to a book range. |
| `lex search resurrection -nt` | Scope search to a canon group. |
| `lex search wisdom -apocrypha -B dra` | Search the deuterocanonical books in an edition that has them. |

Search looks at verse text only, and likely misspellings are corrected and shown in the result footer. A bare book name in the query is searched as text, so use a scope such as `-john` to search within a book.

Supported group scopes include `-ot`, `-old-testament`, `-nt`, `-new-testament`, `-law`, `-pentateuch`, `-torah`, `-history`, `-wisdom`, `-poetry`, `-major`, `-major-prophets`, `-minor`, `-minor-prophets`, `-prophets`, `-gospels`, `-epistles`, `-letters`, `-pauline`, `-general-epistles`, and `-apocrypha` / `-deuterocanon`.

Scopes resolve to the active edition's own book names (ESV "Psalm", Geneva "Ps", Vulgate "I Samuel", LXX "1 Samuel (1 Kingdoms)"). Deuterocanonical scopes such as `-tobit`, `-sirach`, and `-1-maccabees` work in editions that include those books, and any stored book works by its own name (`-laodiceans`, `-joshua-a`). `-wisdom` is the group; use `-wisdom-of-solomon` or `-wis` for the book. A scope the edition lacks is reported rather than returning nothing.

### Verse Web

| Command | Purpose |
|---|---|
| `lex web John 3:16` | Show the verse plus ranked local cross-reference connections. |
| `lex web Romans 1:1 --limit 8` | Control the number of cross-reference rows. |

### Topics, Lexicons, Dictionary

| Command | Purpose |
|---|---|
| `lex naves grace` | Open a Nave's Topical Bible entry. |
| `lex topic grace` | Alias for Nave's topic lookup. |
| `lex naves John 3:16` | Find topical associations for a verse. |
| `lex G3056` | Look up a Strong's Greek number. |
| `lex H7225` | Look up a Strong's Hebrew number. |
| `lex strongs G3056` | Show the lexicon entry plus reverse verse usage from the ESV interlinear index. |
| `lex strongs G3056 --page 2 --limit 25` | Page through reverse verse usage. |
| `lex strongs G3056 --all` | Show all reverse verse usage results. |
| `lex strongs love` | Search Strong's entries by English gloss. |
| `lex strongs` | Open the Strong's help page. |
| `lex define covenant` | Show local dictionary and encyclopedia entries. |

### Commentary And Creeds

| Command | Purpose |
|---|---|
| `lex commentary John 3:16` | Show local commentary notes for a verse (Matthew Henry, John Calvin, Matthew Poole and John Gill). |
| `lex commentary Psalm 23` | Commentary on a Psalm. Editions that spell the book "Psalm" or "Ps" find the notes stored under "Psalms". |
| `lex commentary Romans 1` | Show local commentary notes for a chapter. |
| `lex creed` | Open the creed and confession navigator. The Apostles', Nicene, Athanasian and Chalcedonian creeds show as numbered lines, original language beside English. |
| `lex creed nicene` | Open a specific creed or confession by search term. |
| `lex creed westminster confession` | Open a longer historical document by name. |

### Export

| Command | Purpose |
|---|---|
| `lex export "John 3:16"` | Open an interactive export menu. |
| `lex export "Romans 8:28-39" --mode read --format pptx` | Export read-mode verses to PPTX. |
| `lex export "Romans 8:28-39" --mode read --format png` | Export read-mode verses to PNG images. |
| `lex export "John 1:1" --mode study --format pdf` | Export study packet as PDF. |
| `lex export "John 1:1" --mode study --format docx` | Export study packet as DOCX. |
| `lex export "John 3:16" --mode web --format pdf` | Export verse web data as PDF. |
| `lex export "John 3:16" --mode web --format docx` | Export verse web data as DOCX. |

## Manuscript map

Map a verse to the manuscript readings and witnesses Lex knows about, or open a manuscript profile by name or Gregory-Aland number.

| Command | Purpose |
|---|---|
| `lex manuscript John 1:1` | Show available readings and witnesses for a verse. |
| `lex manuscript Isaiah 53:11` | Old Testament readings work the same way. |
| `lex manuscript P66` | Open a manuscript profile. |
| `lex manuscript 1Qisaa` | Open a Dead Sea Scrolls profile. |
| `lex manuscript John 1:1 --limit 25` | Show more rows. |

Lex uses bundled or cached manuscript data first. Missing pieces are fetched one at a time from Lex Web and cached under `~/.cache/lex/manuscripts/` for offline reuse.

## Interactive keys

| Mode | Keys |
|---|---|
| Study | `n` next verse, `p` previous verse, `r` read context, `w` verse web, `e` export, `q` done. |
| Search | `1-10` study result, `r #` read result, `n`/`p` page, `e` export, `q` quit. |
| Creeds | `n` next section, `p` previous section, `m` menu, `q` quit. |
| Read | Verse and chapter reads expose export actions in interactive terminals. |

## Exports

Lex writes exports under `~/Documents/lex_exports`. Study packets go under `~/Documents/lex_exports/studies`. The app tries to open finished files automatically and prints the path if the desktop blocks that.

| Mode | Formats | Notes |
|---|---|---|
| Read | PNG, PPTX | Use `--ratio 16:9` or `--ratio 1:1` for PNG exports. |
| Study | DOCX, PDF | Interactive study export also offers a PPTX verse slide. |
| Search | DOCX, PDF, PPTX | Exports the current result page from interactive search. |
| Verse Web | DOCX, PDF | Exports verse plus cross-reference connection data. |

## Bible versions

Lex ships nine Bible editions. The default is the ESV.

| ID | Edition |
|---|---|
| `esv` | English Standard Version |
| `kjv` | King James Version (Oxford 1769) |
| `kj16` | King James Version (1611) |
| `nasb` | New American Standard Bible (1995) |
| `gen` | Geneva Bible (1599) |
| `dra` | Douay-Rheims (1899 American Edition) |
| `lxx` | Septuagint (Rahlfs 1935) |
| `brenton` | Brenton English Septuagint (1851): Old Testament and Apocrypha, no New Testament. Septuagint numbering, like `lxx`. See [editions/BRENTON.md](https://github.com/elcafe7/lex/blob/main/docs/editions/BRENTON.md). |
| `vulg` or `vulgate` | Clementine Vulgate |

`dra` includes the 73-book Catholic canon. Book names match the other English
editions; Douay names such as Tobias, Ecclesiasticus, 3 Kings, and Apocalypse
also work. Psalm numbers follow traditional DRA/Vulgate numbering (Psalm 22 is
"The Lord ruleth me"). The source is the public-domain eBible.org `engDRA` text.

| Command | Purpose |
|---|---|
| `lex -v nasb` | Set the default Bible version. It stays until you change it. |
| `lex version kjv` or `lex bible kjv` | Same as `-v`: set the default Bible version. |
| `lex -v gen John 3:16` | Set the default and read in one step. |
| `lex -B lxx Genesis 1:1` | Use a Bible version for one command only. Your default does not change. |

## Themes and output

Lex chooses a theme from explicit flags, environment variables, saved config, terminal hints, and platform appearance.

| Command | Purpose |
|---|---|
| `lex -light` | Persist Studio Light theme. |
| `lex -dark` | Persist Blueprint Technical theme. |
| `lex -auto` | Clear saved theme and return to automatic detection. |
| `LEX_THEME=dark lex John 3:16` | Override the theme for one command. |
| `NO_COLOR=1 lex John 3:16` | Turn colour off. `LEX_NO_COLOR=1` does the same. |
