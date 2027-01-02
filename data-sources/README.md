# STEP source data

Lex's `runtime-data/step-source.db` is built from the six TAHOT and TAGNT
source files pinned in [`tagging-sources.lock.json`](tagging-sources.lock.json).
The lock records the STEPBible-Data commit, source URLs, license, and SHA-256
for every input. `scripts/build_open_interlinear.py` verifies each checksum
before parsing any data.

TAHOT supplies Hebrew Old Testament forms. TAGNT supplies Greek New Testament
forms and is filtered to rows explicitly marked `TR` or `TR»<number>`. No ESV
text is used as a Greek source. The generated SQLite database preserves STEP
surface spelling, Unicode marks, transliteration, Strong's number, morphology,
and source order. Verse payloads are zlib-compressed JSON for compact offline
storage.

Rebuild from an offline checkout of the pinned source commit:

```sh
python3 scripts/build_open_interlinear.py \
  --source-root /path/to/STEPBible-Data \
  --out /tmp/lex-step-build \
  --lock data-sources/tagging-sources.lock.json
cp /tmp/lex-step-build/interlinear.db runtime-data/step-source.db
python3 scripts/generate_manifest.py
```

The source files are not redistributed here. STEP Bible data is licensed
CC BY 4.0. Attribution: STEP Bible (Tyndale House Cambridge),
[STEPBible.org](https://www.stepbible.org/), CC BY 4.0; data converted and
re-keyed for Lex. English Strong's tags displayed with these forms are
projected from CrossWire KJV tagging and are not an exact translation or word
order alignment for Geneva, KJV 1611, or KJV 1769.
