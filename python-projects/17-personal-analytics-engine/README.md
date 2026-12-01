# 17 - Personal Data Analytics & Insights Engine

Reads your own digital traces (browser history, git commits, calendar, notes, email) from exports and folders on your own
computer, and turns them into time-use insights, trends and answers. Everything runs locally: no cloud upload, no account.

**Status: steps 1 and 2 of 8 are built (the sources and a synthetic test person; then the privacy tools). There are no insights, queries or screens yet.**

| Step | What | State |
|---|---|---|
| 1 | Schema, five connectors, synthetic persona with an answer key | done |
| 2 | Privacy layer (network guard, forget for real, optional encrypted database, owner-only files) | done |
| 3 | Time-use model (sessions, focus blocks) | not started |
| 4 | Insights: trends, weekly rhythms, anomalies, each with its evidence rows and a significance test | not started |
| 5 | Natural-language questions (the model writes a query plan, code runs it) | not started |
| 6 | Reports and dashboards (plotly) | not started |
| 7 | Forecasts and suggestions, kept only if they beat a plain baseline | not started |
| 8 | Web app (React + plotly.js), evaluation, final docs, export | not started |

## Principles this is built on

- **Code computes every number; the model only talks.** A local 8B model is poor at arithmetic. It will turn a question into a
  structured query and explain a result, never produce a figure itself. (Steps 5 onward.)
- **Every insight shows its evidence**: the rows behind it, the size of the effect, and a test against chance with a correction for
  looking at many patterns at once. (Step 4.)
- **Privacy is decided where the data is read.** Each connector drops the private parts before anything reaches the database (table
  below), and a test scans the database file for markers planted in every place a real life holds something private.
- **A made-up person, not a real one.** The repository, tests and any demo use a generated person whose patterns are planted and
  recorded, so detectors can be scored on finding them *and* on not inventing others.

## Try it

```bash
cd python-projects/17-personal-analytics-engine
pip install -r requirements.txt
python3 -m src.cli synth data/synth          # a made-up person: 20 weeks of files in the real formats
python3 -m src.cli import chrome data/synth/chrome/History
python3 -m src.cli import git data/synth/repo --author maya@example.org
python3 -m src.cli import ics data/synth/calendar.ics
python3 -m src.cli import notes data/synth/notes
python3 -m src.cli import mbox data/synth/mail.mbox --me maya@example.org
python3 -m src.cli sources
python3 -m src.cli privacy                  # what is stored, per source
python3 -m src.cli forget 2                 # says what would go; add --yes to do it (or --all --yes for everything)
PA_PASS='a long passphrase' python3 -m src.cli --passphrase-env PA_PASS encrypt     # seal the database file
PA_PASS='a long passphrase' python3 -m src.cli --passphrase-env PA_PASS sources     # every command then needs the passphrase
python3 -m pytest
```

The database is `data/analytics.db` (git-ignored). `PA_DB_PATH`, `PA_DATA_DIR` and `PA_TZ` override the location and the time zone
that "local time" means (default: this computer's). Importing the same source twice changes nothing; a read that fails half way
leaves the database exactly as it was.

## Privacy tools (step 2)

- **Nothing may reach another computer.** Every command runs inside a guard that raises `NetworkBlocked` if anything tries to connect,
  send a datagram or look up a name for anything except this computer (loopback and Unix sockets stay open, because a local model
  server lives there). Three independent checks back it: a test reads all of `src/` and fails on any network or process-starting import
  that is not on a short allow-list; tests that try to break out of the guard (other threads, nested blocks, HTTP libraries, datagrams,
  name lookups) and that it puts everything back afterwards; and, on macOS, a test that runs the **whole tool** (generate, import all five
  sources including `git`, report, forget, encrypt, read) under the operating system's own sandbox with all network access denied, after
  first checking that sandbox really does stop a connection.
- **Forgetting is real.** `forget` removes a source and everything read from it, then rewrites the database file without the freed space.
  Deleted text is overwritten with zeros (`secure_delete`), not just unlinked. A test imports with titles on, finds the marker text in the
  file, forgets the source, and finds it gone, while another source's text is untouched; a control run with the safety off shows the
  marker would otherwise stay.
- **An optional encrypted database.** `encrypt` seals the file under a passphrase: AES-256-GCM, key from scrypt, a fresh random nonce
  per save, header authenticated, a save is written to a new file and renamed so a crash leaves the old one whole. A wrong passphrase, a
  flipped byte anywhere, a truncated file, or a file demanding absurd key-stretching work are all refused before any data is used. Nothing
  readable is ever written to disk: the database lives in memory while the program runs. The passphrase comes from an environment
  variable or a prompt, never from the command line.
- **Owner-only files.** A database file is created 0600 (and a folder made for it 0700), including SQLite's side files.
- **`privacy`** prints, per source, how many events are stored, the period, how many have a title or subject, and which extra fields exist.

## What each source keeps and drops

| Source | Read from | Kept | Dropped |
|---|---|---|---|
| Chrome (any Chromium browser) | a copy of the `History` file (Chrome locks the original) | time, how long, **domain only** | path, query string, page title (unless `--keep-titles`), internal pages |
| Git | `git log` of one repository | author time, lines added + deleted, files touched, merge or not, repository name, subject (unless `--no-subjects`) | the diff itself, author names and addresses (`--author` filters but is not stored) |
| Calendar (`.ics`) | an export file | start, end, attendee **count**, calendar name, title (unless `--no-titles`), whether it repeats | location, description, attendee names and addresses, reminders |
| Notes | a folder of Markdown files | last-edit time, word count, first heading (unless `--no-titles`), top-level folder, wiki-link count | the text, hidden folders (`.obsidian`, `.trash`) |
| Email (`.mbox`) | an export file | time, sent or received, number of people it went to, the other side's **domain**, subject (unless `--no-subjects`), reply and bulk flags, opaque thread hashes | bodies (never loaded), attachments, every address (`--me` addresses are only used to tell sent from received) |

Everything is stored as UTC seconds plus the local offset at that moment (so a daylight-saving change does not move a 09:30 meeting).

## The synthetic person

`src/synth/persona.py` writes five real-format sources for "Maya": a Chrome `History` database in Chrome's real table layout, a real
git repository, an `.ics` calendar with repeating, moved, excluded, all-day, UTC and New York events, a notes folder, and an `.mbox`.
It also writes `truth.json`: the patterns it planted, the counts each connector should find (computed from the generator's own plan, not
by running a connector), and numbers measured from the plan.

Planted: commits cluster on Tuesday and Thursday mornings; commit volume rises; late-night browsing starts on a known day; one week at
about 20% activity; one Friday of hundreds of leisure-site visits and no commits; Wednesdays carry extra meetings. Planted as **no
pattern at all**: how long replies take, and how long journal notes are.

The same seed gives byte-identical files. A different seed gives a different person.

## Verification

- **292 tests**: every connector against hand-built fixtures (exact times, daylight-saving changes, repeat rules, edge cases), the database
  and import rules (repeatable, all-or-nothing), the command line, the synthetic person (reproducible; reads back to exactly the planned
  counts; every planted pattern is measurably in the imported data; the no-pattern streams measurably have none), and the privacy tools
  (network guard, operating-system sandbox run, forgetting, the encrypted file, permissions, the report).
- **Privacy canaries**: the synthetic files carry markers in URL query strings, page titles, email bodies, note text, calendar locations
  and descriptions, and addresses. After a default import none can be found in the database file, and a control run with titles switched on
  shows the scan would notice a leak.
- **Break-testing**: 85 deliberate bugs, one at a time, across the connectors, the import service, the schema and the generator. First round:
  80 caught, 5 survived. Four were gaps in my tests (an address with no host, my own address in mixed case, a random draw that hid a
  planted rule, a reproducibility check that depended on the clock) and are now covered. One is an equivalent change that cannot alter
  behaviour (a second lower-casing of an address already lower-cased). After the fixes: all four re-run and caught.
- **Break-testing the privacy tools**: 54 more deliberate bugs (the guard, forgetting, the encrypted file, permissions, the commands).
  First round: 49 caught, 5 survived, all gaps in my tests (a guard that failed to clean up after itself would have gone unnoticed, because
  my check compared against whatever an earlier test had left behind; nested guards; a connection left open; stale write-ahead files). All
  5 are now covered and re-run caught.
- **Real defects found by the new tests, now fixed**: a passphrase was silently cut at its first NUL character (so `pw` and `pw\0x` opened
  the same file; the passphrase is now hashed to plain text first); a failed `encrypt` had already switched the original database's journal
  mode, so "nothing was changed" was not true (it now reads a snapshot and leaves the original alone); and sealing an image taken from a
  database in write-ahead-log mode failed (found by running the whole tool under the sandbox).

## Known limits

- **Only the made-up person has been read end to end.** On this computer I looked at the table layout of the real Chrome `History` file
  (and the row count) to confirm the generator uses the real layout; no real browsing, mail, calendar or notes were read or imported.
  Other browsers' files, Apple Mail or Google Takeout mbox quirks, and calendars from other tools are untested.
- **Repeat rules:** daily, weekly (with weekdays), monthly (day of the month, or "the 2nd Tuesday") and yearly, with interval, count, until,
  excluded days and moved instances. Anything else (`BYSETPOS`, week numbers, ...) keeps only the first day and prints a warning. Repeats
  are written out only up to now. Windows-style time-zone names are not understood: they warn and fall back to your own zone.
- **Notes have one time each** (the last edit); a note edited ten times is one event, so writing *activity* cannot be seen from notes yet.
- **A source that shrinks keeps its old rows.** If Chrome trims its history, importing again does not delete what was already read.
- **Chrome and notes use the time zone you set now**, not where you were on the day; email and git carry their own offsets, calendars their own zones.
- **Not here yet:** any insight, query, chart, forecast or screen.
- **Encryption limits:** the passphrase is the only protection and there is no recovery; the whole database is held in memory; the key and
  the readable database are in this program's memory while it runs; and `encrypt` replaces the old readable file but a disk (an SSD, or
  APFS which does not overwrite in place) may keep its old bytes in freed space, so turn on full-disk encryption (FileVault) if that matters.
  Without `--passphrase-env` or `--ask-passphrase` the database is a normal readable SQLite file.
- **Network guard limits:** it is Python-level, so a program started with `subprocess` is its own process (the only one used is `git log`,
  and the sandbox run covers it on macOS), and a program that deliberately undoes the patch is not stopped. The sandbox test only runs on
  macOS (it is skipped elsewhere).
- **`forget` removes what was read, it does not block the file**: importing the same export again brings the data back.
- The synthetic person's patterns were put there by me, so tests of detectors will show they find what I planted, not that they would find
  something in a real life. Real data comes later, locally and never in the repository.

## Layout

```
src/
  core/        settings, the SQLite schema, time-zone helpers; privacy.py (network guard, forget, report); vault.py (encrypted file)
  connectors/  chrome.py git.py ics.py notes.py mbox.py (+ base.py: what a connector yields)
  services/    ingest.py  (read one source into the database, repeatably and all or nothing)
  synth/       persona.py (the made-up person and its answer key)
  cli.py       synth / import / sources / privacy / forget / encrypt
tests/         292 tests
```
