# 17 - Personal Data Analytics & Insights Engine

Reads your own digital traces (browser history, git commits, calendar, notes, email) from exports and folders on your own
computer, and turns them into time-use insights, trends and answers. Everything runs locally: no cloud upload, no account.

**Status: all 8 steps are built.** The sources and a synthetic test person; the privacy tools; the time-use model; insights with evidence and significance tests; questions in plain words, turned into a query plan that code runs; a report with charts as one offline HTML file; forecasts and suggestions, each kept only if it beats a plain baseline on held-out weeks; a local web app and an export of everything. A final evaluation on five people never used while building it is below.

| Step | What | State |
|---|---|---|
| 1 | Schema, five connectors, synthetic persona with an answer key | done |
| 2 | Privacy layer (network guard, forget for real, optional encrypted database, owner-only files) | done |
| 3 | Time-use model (who owned each minute, sessions, focus blocks, days) | done |
| 4 | Insights: trends, weekly rhythms, changes, unusual days and weeks, each with its evidence rows, size and a significance test | done |
| 5 | Questions in plain words: a parser (keyword rules, or a local model) writes a query plan, code checks and runs it | done |
| 6 | Reports: one period's numbers, charts and findings as a single offline HTML file (plotly), and as JSON | done |
| 7 | Forecasts and suggestions, kept only if they beat a plain baseline on held-out weeks | done |
| 8 | Web app (React + plotly.js) on this computer only, export of everything, final evaluation on new people | done |

## Video tour

[![Click to watch the video tour: the Overview screen of the web app](docs/personal-analytics-tour.jpg)](docs/personal-analytics-tour.mp4)

A 3-minute-35-second narrated walkthrough of the web app (the picture above opens [`docs/personal-analytics-tour.mp4`](docs/personal-analytics-tour.mp4) in GitHub's player; 7.9 MB, 1280x720). It was recorded in a
scripted headless browser against the running app (`serve`) on the synthetic person (140 days, 5 sources), with a drawn cursor added so the clicks can be followed:

1. Overview: the six numbers against the 28 days before, the day-by-day chart with its table view, and the period set to all the data.
2. Insights: 48 findings from 255 tests, and the evidence page of one (Wednesdays have 5.3x the meeting time of other weekdays).
3. Ask: "Which weekday do I have the most meetings?", "How many commits did I make last week?" with its plan and rows, and a question outside the data ("How much money did I spend last month?"), which is refused.
4. Forecast: how a method is kept, and the active-time forecast with its 80% range.
5. Suggestions (none passed for this person, and the page says why), Export, and the dark colours.

What it is not: the voice is Microsoft's online "Ava" voice (`en-US-AvaNeural`, through the `edge-tts` package), so the narration text was sent to that service when
it was made; no data was (the text only describes the screens). The video shows one run of the app and nothing in it is a test: the numbers on screen are the ones
this synthetic person gives, and the video will go out of date if the screens change. It leaves out the command line (`import`, `report`, `forget`, `encrypt`) and the
weaker results in [The final evaluation](#the-final-evaluation-five-people-never-used-while-building) and [Known limits](#known-limits); the closing words name two of them.

## Principles this is built on

- **Code computes every number; the model only reads the question.** A local 8B model is poor at arithmetic and dates. In step 5
  it turns a question into a structured query plan and nothing else: it never sees the data and never writes a figure. (Step 5.)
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
python3 -m src.cli setup                    # your own data instead: finds what can be connected, shows the paths, asks which
python3 -m src.cli refresh                  # reads every connected source (and the inbox folder) again; only new events are added
python3 -m src.cli sources
python3 -m src.cli privacy                  # what is stored, per source
python3 -m src.cli forget 2                 # says what would go; add --yes to do it (or --all --yes for everything)
PA_PASS='a long passphrase' python3 -m src.cli --passphrase-env PA_PASS encrypt     # seal the database file
PA_PASS='a long passphrase' python3 -m src.cli --passphrase-env PA_PASS sources     # every command then needs the passphrase
python3 -m src.cli timeuse                  # time per day: work, comms, leisure, other, meetings, focus (latest 14 days)
python3 -m src.cli timeuse --day 2026-02-20 # one day's sessions and focus blocks
python3 -m src.cli timeuse --day-start 4    # count 01:00 as part of the night before
python3 -m src.cli classes                  # which domains count as what, and the most visited unclassified ones
python3 -m src.cli insights                 # patterns, each with its size and how unlikely it is by chance
python3 -m src.cli insights --evidence day:visits:2026-02-20   # the rows behind one finding
python3 -m src.cli insights --truth data/synth/truth.json      # which planted patterns were found
python3 -m src.cli ask "Which weekday do I have the most meetings?"   # a question in plain words
python3 -m src.cli report                   # the last 28 days as one HTML file with charts (data/reports/, readable by you only)
python3 -m src.cli forecast                 # the next 7 days, from methods kept only if they beat plain baselines
python3 -m src.cli suggest                  # comparisons written in advance, shown only if they hold on later weeks
python3 -m src.cli serve                    # the web app at http://127.0.0.1:8017 (this computer only, read-only)
python3 -m src.cli export                   # everything as one zip of CSV and JSON (data/exports/, readable by you only)
python3 -m pytest                            # add -m ollama for the two tests that need a running local model
```

The database is `data/analytics.db` (git-ignored). `PA_DB_PATH`, `PA_DATA_DIR` and `PA_TZ` override the location and the time zone
that "local time" means (default: this computer's). Importing the same source twice changes nothing; a read that fails half way
leaves the database exactly as it was.

## Connecting your data: setup and refresh

`import` needs one command per source and the exact path. For your own data there is a shorter way:

- **`setup`** looks in the usual places and shows the exact paths it found: Chrome and Chromium profiles (`History`), `.ics` and `.mbox` files in
  `~/Downloads`, and git repositories under any folder you name (it suggests folders such as `~/code` or `~/Documents/GitHub`; it does not enter hidden
  folders, installed packages or links, goes three levels down and stops at 200). It asks per group: Enter connects all, `n` none, or numbers like `1,3`.
  It also asks for your email address (git's own `user.email` is offered), which picks out your own commits and tells sent mail from received, and
  whether to keep titles and subjects. Looking only lists file names; nothing is read until you say yes. Without a terminal, `--yes` answers every
  question with its default and `--git-root`, `--notes`, `--me`, `--downloads` and `--no-titles` give the answers; `--show` lists what is connected and
  `--remove N` disconnects one (what was already read stays until `forget`).
- **`refresh`** reads every connected source again and adds what is new, then does the same for the inbox folder (`data/inbox`, or `PA_INBOX`): drop a
  `.ics` or `.mbox` file or a folder named `notes` there and it is read without any setup. One source that cannot be read (a moved file, a
  deleted repository) is reported and does not stop the others; the exit code is then 1. `--only chrome|git|ics|notes|mbox` reads one kind.

What is saved is `sources.json` in the data folder (or `PA_SOURCES`): paths, labels, your address and two choices, readable by you only, written whole or not at
all. No event, title or address from the data ever goes into it, and a test checks that. Page titles are never kept unless you edit the file to say so.
It is the same machinery as `import` (the same source read by either is one source, never doubled), and nothing runs in the background: a source is
read when you run `refresh`, from the path you approved, and never changed.

What it does not do: it looks for Chrome only in the home folder of whoever runs it, so for another person's History file use `import chrome`; with
several addresses, "only my commits" uses the first; and the Downloads files are connected by path, so a file you move or delete is reported by `refresh`
as missing until you disconnect it.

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

## Time-use model (step 3)

Turns events into where the time went. Nothing is stored: it is worked out from the events each time, so `forget` cannot leave a
derived copy behind (a test checks the database is untouched after it runs). It reads kinds, times, offsets and domains, never a title.

- **What counts as activity:** a page visit, a commit, a note edit, a *sent* email. A received email is something that happened to you
  (mail arrives at 3 a.m. while you sleep), so it counts for nothing; nor do all-day entries. A meeting is scheduled time and is counted as
  attended, because the calendar cannot say otherwise.
- **Who owns a minute** (the one rule the rest follows): an event owns the time from its start until the next event starts, or until
  3 minutes after it ends, whichever is first. A visit ends when Chrome says it did (capped at 30 minutes); a commit, note or email is a
  moment. Time past that is idle and belongs to nobody. A meeting owns all of its scheduled time and wins over anything inside it;
  overlapping meetings count once.
- **Sessions:** events (meetings too) at most 15 minutes apart.
- **Focus blocks:** at least 25 minutes of work-only time with no idle stretch over 10 minutes, no meeting, and no other activity, except
  a *glance*: a non-work page Chrome says was open under a minute. A glance is counted, and only counts if work follows it. A non-work
  page with no recorded length always breaks a block (it could have been long).
- **Kinds of activity:** commits and notes are work (notes in `journal`, `diary`, `personal` are other), sent email is comms, a visit
  goes by its domain from short default lists (github.com is work, youtube.com leisure, mail.google.com comms; anything unlisted is
  `other`, never guessed). `classes` shows the most visited unlisted domains; a JSON rules file (`--classes FILE`, or `data/classes.json`)
  adds to or changes the lists: `{"work": ["intranet.example.com"], "leisure": ["news.example.net"]}`.
- **Days:** time is split at local midnight by each event's own offset (`--day-start 4` moves the line to 04:00). Every day in the span is
  a row, so a quiet day shows as zero rather than missing. Columns: minutes of work, comms, leisure, other and meetings, sessions, focus
  blocks and minutes, the longest block, counts per kind, first and last activity.

Every setting is a field of `Params` and is echoed with the result; `timeuse` takes `--session-gap`, `--focus-min` and `--day-start`.

On the synthetic person this reads back as planted: every event counted on its day (337 commits, 6,295 visits, 204 meetings...);
Wednesdays carry the most meeting time; the leisure binge Friday has 6 h 4 min of leisure (the next highest day under 2 hours), no
commits and no focus; the quiet week has 294 active minutes against a median week of 1,045; after the late-night change the last
weekday activity moves from about 21:00 to about 23:40.

## Insights (step 4)

Finds patterns in the time-use days and says each one in a sentence, with the rows it rests on, the size of the effect, and how
unlikely it is by chance. Every number is computed by code (pandas, numpy, scipy); nothing is generated by a model. Like time-use,
nothing is stored and no title is read.

```bash
python3 -m src.cli insights                                  # the findings, grouped by kind
python3 -m src.cli insights --all                            # also everything tested and not found
python3 -m src.cli insights --evidence weekday:meeting_min:Wed   # one finding in full: method, numbers, the rows behind it
python3 -m src.cli insights --truth data/synth/truth.json    # score against the synthetic person's answer key
```

**What is looked at:** one row per day (the day runs 04:00 to 04:00 here, so working past midnight stays on the same day) with 15
measures: minutes of work, comms, leisure, other sites, meetings, focus and all activity; counts of commits, page visits, notes and sent
emails; first and last activity; how long received mail waited for a reply (counted on the day it arrived); note length. And, for
commits, visits and sent mail, how many fell in each 3-hour block of each day.

| Kind | Question | Test (all permutation tests) |
|---|---|---|
| Trend | Did it rise or fall over the weeks? | Kendall's S of weekly totals (full weeks only) or weekly medians against time, shuffling the order of weeks; size from a Theil-Sen line |
| Weekday | Is one weekday different from the other weekdays, or weekends from weekdays? | difference of means, shuffling which days are in the group |
| Time of week | Does a weekday hold more of its events in some 3-hour block than other days do? | difference of shares, shuffling which weekday each whole day was |
| Change | Did the level move, once, and stay? | each day minus its weekday's median, ranked; the best single split with at least 14 days each side, shuffling the days |
| Unusual week / day | Is one week (or day) far from the weeks (or the same weekday) around it? | robust z (median and MAD) of at least 3.5 |

- **Chance:** p = (b + 1) / (n + 1) over 999 shuffles, so never 0. All p-values of one run (about 250 tests on the synthetic person)
  are corrected together with Benjamini-Hochberg. A finding is reported if q ≤ 0.05 **and** it is big enough to matter: 20% of the
  usual level, 1 hour for a time of day, 10 percentage points for a time-of-week share. Each test has its own seeded random stream, so a
  run gives the same answer every time (`--seed`, `--perms` change it).
- **Unusual days and weeks** have no p-value; they need z ≥ 3.5 and at least twice or at most half the usual amount (measured against
  the larger of the usual and the typical level, so 1 commit becoming 2 is not news). They are looked for only in amounts (not in reply
  waits or note lengths, where a median of two items swings by chance, nor in times of day, which swing by hours); unusual *days* are
  reported only for active time, visits, commits and sent mail (splits such as meeting minutes are lumpy, 0 or 2 hours). A day is only
  compared with days on its own side of a significant change.
- **One event, told once.** A jump in level also looks like a rising trend: where both are significant, the weeks are fitted as a line
  and as a step, and if the step cuts the error by at least a quarter the change is reported and the trend set aside. One wild day makes
  its week look unusual: if one or two reported days account for an unusual week, the days are reported; a week that is low throughout
  is reported as the week, with its days as part of it.

**On the synthetic person, scored against the key** (`--truth`; same rules on five generated people, seeds 7 and 1-4):

| | seed 7 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| Planted patterns found (of 6) | 5 | 5 | 5 | 5 | 5 |
| Findings in the no-pattern streams | 0 | 0 | 0 | 0 | 1 |
| The two days off found | both | both | Tuesday only | Tuesday only | both |
| Findings in all | 48 | 56 | 46 | 51 | 50 |

- Found every time: the Tuesday and Thursday 09-12 commit peak; the late-night change, dated to 2026-03-16 (the planted day, in last
  activity, visits and active time); the quiet week; the leisure binge Friday; the Wednesday meetings.
- **Missed every time: the rising commit count.** Commits go from about 3 to 5 a day on full days, but a week holds only about 15 ± 4
  commits, with a holiday and the quiet week in between; over 20 weeks the trend test gets p = 0.02-0.18 before the correction (q = 0.11-0.52 after) (seed 7:
  p = 0.18, q = 0.52). The scorecard prints the measured trend next to the miss. I tried a daily version of the test (whole weeks
  shuffled) and leaving unusual weeks out; neither found it reliably, and I did not want to tune the method until it did.
- **The one finding in a no-pattern stream** (seed 4): mail arriving on Mondays waited longer for a reply (3 h 13 min on average against
  1 h 51 min), driven by a few long waits. At a 5% false discovery rate about 2 or 3 of some 50 findings may be false; this is one.
- **Everything shuffled, nothing found:** shuffling whole days (all measures together) keeps every day intact but removes every weekly,
  trend and change pattern. In 40 such runs no test reached q ≤ 0.05, and 4.1% of the raw p-values were ≤ 0.05 (5% expected).
- The other 40-odd findings per person are not in the key: mostly the generator's weekly rhythm (Fridays at half intensity, quiet
  weekends, afternoon browsing at weekends), which is real in the data but not listed as a pattern. The scorecard counts them as neither
  right nor wrong.

## Questions in plain words (step 5)

```bash
python3 -m src.cli ask "How many commits did I make last week?"
python3 -m src.cli ask "Which weekday do I have the most meetings?" --plan --evidence   # also the plan and the rows behind it
python3 -m src.cli ask "Compare my work time in March and April"
python3 -m src.cli ask "Any unusual weeks?"
python3 -m src.cli ask "How long do I usually take to answer email?" --parser model     # a local model reads the question
python3 -m src.cli ask "How many commits did I make last week?" --today 2026-03-15      # choose what 'today' means
```

```
Understood as: Total time in meetings, by weekday, 2026-01-05 to 2026-05-24 (all the data; 140 days), most first
Most: Wednesday, with 57 h 00 min; next Tuesday, with 14 h 15 min.
```

- **A question becomes a query plan**: a small JSON object in a closed vocabulary. It names one of 18 measures (minutes of work, comms,
  leisure, other sites, meetings, focus and all activity; counts of commits, visits, notes, sent emails, meetings, sessions and focus
  blocks; first and last activity; reply time; note length), a statistic (total, average, median, highest or lowest day), a period
  (`last_week`, `last_days` 10, `month` 2026-03, a day, a range...), which days count (weekdays, weekends, Mondays...), an optional
  grouping (by day, weekday, week, month, site or 3-hour block) with an order and a limit, and an optional second period to compare
  with. Or it asks for the step-4 insights of some kinds, or says the question is `unsupported`, with the reason.
- **Code checks the plan and does the rest.** It refuses plans that cannot be computed, with a reason (a total of start times, a
  site split of commits, a comparison that is also grouped...). It turns the period into dates: the parser writes `last_week`, never
  a date it worked out. Then it computes the answer with pandas from the same day table the insights use. The output starts with
  an "Understood as" line built from the plan, so a misread question shows. Then come the answer sentence, the table and notes:
  'today' is the last day of data when the data ends earlier, and a period cut short at the edge of the data is said to be.
  `--evidence` prints the rows the answer was computed from. A sentence is never written by a model.
- **Two parsers.** The default is keyword rules: word lists and regular expressions. `--parser model` uses a local model through
  Ollama (`llama3.1:8b` unless `--model` or `PA_MODEL` says otherwise). The model sees the question, today's date, the span of the
  data and the vocabulary, with ten worked examples; it never sees the data. Ollama holds its answer to the plan's JSON schema
  (temperature 0, a fixed seed, no hidden reasoning). A plan the checks refuse goes back once, with the reason. If no model is
  running, the rules answer and the output says so.
- **Local only.** The model client refuses any address that is not this computer (`PA_OLLAMA_URL` included). The network guard is a
  second lock, and under the no-network sandbox `ask --parser model` falls back to the rules rather than reaching anything.

**Scored on questions with known answers.** I wrote 70 questions about the synthetic person, each with the plans that answer it.
30 are for development: the examples, the prompt and the rules were tuned on them. 40 are held out: written before any prompt or rule
existed, frozen by hash (`eval/run_ask_eval.py` refuses to score a changed file), never looked at while tuning, and run once per
parser after tuning stopped (the results are in `eval/results/`). A plan passes if running it gives the same answer as an accepted
plan: the same number; the same two numbers for a comparison, in either order; the same top row; the same rows; the same set of
findings; or "unsupported" when that is right. So two plans that mean the same thing both pass. The questions cover every kind of
answer, and 11 of the 70 (5 + 6) should be refused (texts, people, money, the future, received mail).

| Parser | Development (30) | Held out (40) | Time per question |
|---|---|---|---|
| Keyword rules (the default) | 30 | **35 (88%)** | under 1 ms |
| qwen3:14b | 28 | **35 (88%)** | 1.9 s |
| qwen3:8b | 22 | 33 (82%) | 1.1 s |
| llama3.1:8b | 20 | 31 (78%) | 1.0 s |

- **No model beat the rules on the held-out questions; the best one tied.** We agreed a model has to beat the plain baseline to be
  used by default, so the rules stay the default and the model is opt-in. The two fail on different questions. The rules read "top 5
  work sites by time" as visits, "the last two weeks" as a split by week, "time on email" as unsupported, "least active weekday"
  without the weekday split, and "more on leisure sites in April than in March" as a split by site. qwen3:14b used last month for
  "this month", split a 30-day total by day, read "commits on Tuesdays" as by weekday, and picked the wrong kinds of insight twice.
  Combining the two might beat both, but measuring that would need new held-out questions, because these 40 have now been seen.
- **llama3.1:8b**, the model we chose for this project, did worst. Mostly it called answerable questions unsupported (the start
  of the day, pages visited on a date, emails by time of day, meetings on a date), sometimes giving a reason copied from an
  example. Prompt changes on the development set moved it between 19 and 21 of 30 without a clear direction.
- **Changes made while tuning on the development questions** (and so in place for the held-out run):
  - The examples show the fields in the schema's order. Ollama makes the model write fields in that order, and examples with
    the period last made all three models leave the period out.
  - The default statistic depends on the measure: total for amounts, average for times and per-item measures.
  - Two slips are mended before checking: a "highest" with a grouping becomes an order, and a comparison with a grouping is
    dropped.
  - The grader was made to accept a comparison in either order, and a grouping into a single group as a single value.
  - A development question ("more meetings this month than last") now also accepts a count of meetings, not only their minutes.
- **Read these numbers with care.** I wrote both question sets and the rules, so the rules' 88% is for questions phrased the way I
  phrase them. A real person's wording will probably hurt the rules more than the model; that has not been measured. 40 questions
  give a wide margin: 35 of 40 is roughly 74% to 95% at 95% confidence (Wilson interval).

## Reports (step 6)

```bash
python3 -m src.cli report                                  # the last 28 days (counted back from the last day of data)
python3 -m src.cli report --period month:2026-03 --json march.json      # a month, and every number in it as JSON
python3 -m src.cli report --period last_week --no-insights --out week.html   # faster: no significance tests
```

`report` writes one HTML file, a dashboard for one period. Open it in any browser; nothing needs installing or running.

- **What is in it**:
  - Six numbers: active time, work, meetings and focus per day; commits and emails sent. Each is set against the same number of
    days just before, when those days are all in the data.
  - Where the time went each day: a stacked column per day, with work, email and chat, leisure, other sites and meetings.
  - When things happen: events a day in each weekday and 3-hour block.
  - The sites that took the most time, coloured by the kind of activity they count as.
  - Active time per week over all the data, with the report's weeks in colour and the rest in grey.
  - The step-4 findings dated inside the period, and those about the whole span.
  - The same numbers with `--json`, for other programs (and for the web app in step 8).
- **Every number comes from code** (`src/report/build.py`), from the same day table `ask` and `insights` read. The charts are
  drawn from those tables and nothing else. March's commits in the report (81) are the same as `ask "commits in March"`.
- **Offline, and checked as such.** plotly.js (about 4.5 MB) is inside the file, so no web address is involved: no script,
  style, font or image comes from anywhere else. A Content-Security-Policy in the page also tells the browser to refuse every
  connection, so a later change that slipped one in would be blocked, not just unwanted. Opened in a browser, the report made one
  request: the file itself. Site names and finding statements are escaped, including inside the chart data, so a strange
  domain name cannot add anything to the page. The file holds your activity and is written readable by you only (0600, also
  when it replaces an older file).
- **Charts follow the dataviz rules.**
  - Each kind of activity keeps one colour in every chart, whatever else is shown. The five colours passed a colour-blindness
    and contrast check in both light and dark mode.
  - Four of the light colours are under 3:1 contrast against white, so every chart has a legend (when it has more than one
    series) and a table view under it.
  - Bars are at most 24 px wide, with hairline grids and one y-axis per chart.
  - Hovering shows the values, and the stacked days show every kind in one tooltip.
  - Dark mode has its own colours, following the system or a switch in the page.
- **A static file, not a live dashboard.** There are no filters in the page: a different period is a different report. The
  web app (step 8) is where the period becomes a control.

## Forecasts and suggestions (step 7)

```bash
python3 -m src.cli forecast                                # the 7 days after the data ends, every metric
python3 -m src.cli forecast --metric last_hour --detail    # each day's 80% range and every backtest week's errors
python3 -m src.cli forecast --json forecast.json           # every number, for other programs
python3 -m src.cli suggest                                 # comparisons written in advance, shown only if they hold later
python3 -m src.cli suggest --evidence late_night_next_focus     # the days behind one
```

**A forecast method is only used if it beats a plain baseline on weeks it was not chosen on.** The rule was written into
`src/forecast/backtest.py` before the first run, and the run below is that first run:

- Every Monday with four weeks of data before it is a starting point. From each one, every method forecasts the next Monday to
  Sunday using only the days before it (a test changes the last week to nonsense and checks that no earlier week's forecast moves).
- The two **baselines** are the same weekday last week and the mean of the last 28 days. The two **candidates** are the median of
  that weekday over the last 4 weeks, and the mean of that weekday since the level last changed (the step-4 change test, after the
  weekly rhythm is taken out, at p < 0.05).
- The earlier weeks (10 of 16 on 20 weeks of data) pick one candidate per metric. The last third (6 weeks) only judge it. The
  candidate is kept if its error there is **at least 5% below the better of the two baselines** (the better one on those same
  weeks, which is the harder bar). If it is not, the forecast is the baseline the earlier weeks preferred, and the output says so.
- The 80% range is the 10th to 90th percentile of the method's past errors, with weekdays and weekends kept apart. Its coverage
  is checked on the held-out weeks, using a range built from the earlier weeks only.
- How many held-out weeks the candidate won, and a paired sign-flip p-value, are printed as information. Six weeks cannot prove
  much either way, so the decision does not rest on them.

**Results on five synthetic people** (seeds 7, 1, 2, 3, 4), from `PYTHONPATH=. python3 eval/run_forecast_eval.py`, saved in
`eval/results/forecast.json`:

| Metric | Kept | Held-out error below the better baseline | Held-out weeks won | 80% range held |
|---|---|---|---|---|
| active time | 5 of 5 | 38-55% | 3-5 of 6 | 88-98% |
| work | 5 of 5 | 17-43% | 2-6 | 74-81% |
| meetings | 5 of 5 | 31-49% | 4-5 | 83-95% |
| focus | 5 of 5 | 6-34% | 3-6 | 74-88% |
| commits | 5 of 5 | 19-23% | 3-5 | 67-81% |
| page visits | 5 of 5 | 39-58% | 3-6 | 88-93% |
| emails sent | 5 of 5 | 25-44% | 3-6 | 64-90% |
| first activity | 4 of 5 | 4-40% (4% on seed 2: dropped) | 3-4 | 71-83% |
| last activity | 5 of 5 | 25-40% | 3-6 | 86-93% |

- **The weekday methods win because this person has a strong weekly rhythm**, and the generator put it there. The 28-day mean
  ignores weekdays, so the real competitor is "the same weekday last week". The candidates beat it by averaging a few weeks
  instead of trusting one. A real life with a looser week would give smaller gains, and the rule would then drop more methods.
- **A big average gain can rest on a few weeks.** On seed 7, active time is 45% better overall but better in only 3 of 6 weeks.
  None of the sign-flip p-values reach 0.05 except where all 6 weeks were won. That is why the rule judges the error, set before
  the run, and not a significance test on six numbers.
- **The ranges are only roughly 80%**: a median of 83% of held-out days, but from 64% (emails sent, seed 3) to 98% (active
  time, seed 7). Treat them as "usually between", not as calibrated probabilities.

**Controls, each with its expected result written down before the run:**

| Control | Expected | Result |
|---|---|---|
| Reply time and note length, generated with no structure | no candidate kept | 0 of 10 kept (gains from -19% to +4%) |
| Last activity moves later from 2026-03-16 (planted) | change point within a week | 5 of 5 (found 03-12 to 03-16) |
| The three suggestion comparisons, nothing like them planted | none shown | 0 of 15 shown |
| Two effects written into the day table (half the focus, and a start 1.5 h later, on the weekday after a late night) | both shown | 9 of 10 shown |

The one injected effect missed is seed 3's focus. Its earlier weeks have 19 late nights. Focus on the days after them is 20 minutes lower, but
the test there gives q = 0.054, just over the 0.05 cut. That is a power limit, not a broken rule.

**Suggestions** are three comparisons written in `src/forecast/suggest.py` before looking at any data:

- Is there less focus time on weekdays with meetings?
- Does the next weekday start later after a late night (activity at or after 23:00)?
- Is there less focus time on the weekday after a late night?

Their plain baseline is "no difference". A comparison is shown only if all four hold:

- On the weeks before the forecasts' held-out weeks, its permutation test passes after a Benjamini-Hochberg correction over the
  three comparisons.
- Its size is big enough to matter (the same sizes the insights use).
- On the held-out weeks the difference points the same way and is at least half as large.
- Each side has at least 5 days in both parts.

A shown one is worded as a pattern in your own days and comes with "not proof of a cause". Its advice appears only when the
difference goes the way the advice could act on.

On the five people nothing is shown, which is right, because none of these links was planted. The meetings comparison can never be
tested on them: they have a meeting on nearly every weekday, and the 6 weekdays without one are the days off and the quiet week,
which have no focus time at all. Before the held-out check, that would have read as "meetings come with *more* focus" (q ≤ 0.03 on
three of the five people). The held-out weeks have no weekday without a meeting, so it is refused for having too few days.

## The web app and the export (step 8)

```bash
python3 -m src.cli serve                     # http://127.0.0.1:8017; Ctrl+C stops it
python3 -m src.cli serve --port 8018         # another port; --host takes only loopback addresses (127.0.0.1, ::1, localhost)
python3 -m src.cli export                    # data/exports/export-<date>.zip, readable by you only
python3 -m src.cli export --out mine.zip
```

The app has six screens, and the address after `#` names the screen, so the back button and bookmarks work:

- **Overview:** a period (presets, a month, or any range of days) with its numbers against the same number of days before. It has
  the four report charts, each with a table of the same numbers underneath, and the period's findings, each linking to its evidence.
- **Insights:** every finding by kind, each opening on its method, p and q (or z), size and the rows it rests on.
- **Ask:** a question in plain words, read by the keyword rules or by the local model. It shows the "understood as" line, the
  plan, and the rows behind the answer.
- **Forecast:** the keep rule in words, a table of every metric (kept or baseline, error against the better baseline on
  held-out weeks, weeks won, how often the 80% range held), and per metric the last 4 weeks, the next 7 days with their range,
  and every backtest week's errors.
- **Suggestions:** what was shown and why each other comparison was not.
- **Export:** the same zip as the command.

Colours follow the system's light or dark setting, or a choice that is remembered. Both palettes are step 6's, checked for colour
vision. Each trace carries its role, and the app paints it from the theme, so "meetings" keeps its colour whatever else is
shown.

**What keeps it private, in the order a request meets it:**

- `serve` refuses any `--host` that is not a loopback address, because the app has your activity and no sign-in.
- Requests addressed to any other name get 403, even on 127.0.0.1. That stops a web page elsewhere from pointing a name of its own
  at your computer and reading the API through it (DNS rebinding).
- Only GET and HEAD are allowed; anything else gets 405. Every route only reads. The data is read once at start and the database is
  closed (an encrypted one sealed again) before the first request, so importing, forgetting and encrypting stay in the command
  line. Restart `serve` to see a new import.
- Every page carries a Content-Security-Policy: scripts, styles, images and connections only from this server, no framing, no
  forms. API answers are sent with `Cache-Control: no-store`.
- plotly.js is served from the Python package already installed (`/vendor/plotly.min.js`). The React app is built into `web/dist`,
  which is committed, so running the app needs no Node and nothing is fetched from a CDN. A test checks that the built page names no
  outside address and that only `web/src/api.js` calls `fetch`.

The analyses are worked out on first use and kept for as long as the server runs. On the synthetic person (140 days, on this
Mac), reading the data at start takes 0.7 s. The first Overview takes 0.8 s, because it runs the insights' 285 tests with 999
shuffles each. The first Forecast takes 0.1 s and the export zip 0.1 s. After that answers take 10-50 ms.

**The export** is one zip, documented by its own `README.txt`:

| File | What |
|---|---|
| `events.csv` | every event as stored, with start and end in the local time they happened in |
| `sources.csv` | what was imported and when (file paths are never stored) |
| `days.csv` | the day table the insights read: minutes by kind, focus, counts, first and last activity |
| `insights.json` | the findings that passed, each with its rows |
| `report.json` | a report over all the data |
| `forecast.json`, `suggest.json` | as `forecast --json` and `suggest --json` |

Text a spreadsheet would run as a formula (starting with `=`, `+`, `-`, `@`, a tab or a carriage return), such as a page title or
a meeting name, gets an apostrophe in front, so opening `events.csv` cannot run anything. Every entry has the same date and is
marked owner-only, so the same data gives the same bytes. From the command line the file is written 0600.

**Working on the app** (only needed to change it; this downloads packages, about 100 MB in `web/node_modules`):

```bash
cd web
npm install
npm test                                     # 61 tests (Vitest, jsdom), with real API answers saved in web/tests/fixtures
npm run dev                                  # http://127.0.0.1:5173 with hot reload, forwarding /api to `serve` on :8017
npm run build                                # writes web/dist, which `serve` sends
```

## The final evaluation: five people never used while building

The detectors, forecasts and suggestions were tuned while looking at seeds 7 and 1-4. Seeds 11-15 were generated only after
every rule was fixed, and they run the checks written in steps 4 and 7, unchanged. `PYTHONPATH=. python3 eval/run_final_eval.py`
writes `eval/results/final.json`; this table is its first run.

| Check | Expected | Development (seeds 7, 1-4) | New (seeds 11-15) |
|---|---|---|---|
| Planted patterns found by the insights | 6 of 6 each | 25 of 30 | 25 of 30 |
| Findings about the two no-structure streams | about none | 1 | 1 |
| The two days off found | both | 8 of 10 days | 10 of 10 days |
| Shuffled days: runs with any finding | none | 0 of 40 | 0 of 10 |
| Forecast methods kept (9 metrics a person) | most | 44 of 45 | 41 of 45 |
| Median error below the better baseline, when kept | | 35% | 33% |
| Held-out days inside the 80% range | about 80% | median 83% (64-98%) | median 86% (62-98%) |
| No-structure streams with a method kept | none | 0 of 10 | **3 of 10** |
| Planted change found within a week | 5 of 5 | 5 of 5 | 5 of 5 |
| Suggestions shown when nothing is planted | none | 0 of 15 | 0 of 15 |
| Injected effects shown | 10 of 10 | 9 of 10 | **5 of 10** |
| Export holds every event and every day | all | (tests) | 5 of 5 |

The rules were not changed after seeing this, because a held-out set that is tuned on stops being held out. What the new people
show:

- **The commit trend is still the weak spot.** It was found once (seed 12, where commits rose from about 8 to 26 a week) and missed
  four times (q = 0.16-0.76), as on the development people. The Tuesday and Thursday commit peak was found on 4 of 5; on seed 11
  only Thursday's passed.
- **The keep rule let chance through on no-structure streams 3 times in 10** (reply time on seeds 12 and 13, note length on seed
  13; 0 of 10 before). All three were the "mean since a change" method, 8-18% below the baseline and better in 4-5 of 6 held-out
  weeks, but with sign-flip p = 0.13-0.28. Six judging weeks are few: a 5% bar on six weeks is not strict enough to rule out luck,
  and the printed weeks-won and p are the place to see that. Requiring p < 0.05 would not fix it, since six weeks can only reach
  p = 0.03 by winning all six, and that would also drop most real gains.
- **Four real metrics fell back to the baseline** (seed 14: work, focus, commits; seed 15: commits), at gains from -3% to +4%.
  That is the rule doing its job.
- **The injected start effect was shown 5 of 5 times; the injected focus effect 0 of 5.** Halving focus after a late night gave
  differences of 11-25 minutes, but on only 18-21 late-night days in the earlier weeks, so p = 0.08-0.25 on four people. On the
  fifth it passed earlier (q = 0.005) and then did not hold. After the planted late-night shift, nearly every weekday follows a late
  night, so the later weeks had only 6 days to compare with. A real effect that size needs more weeks than this to be shown.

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
pattern at all**: how long replies take, and how long journal notes are. Also listed, as a known event rather than a pattern: two days
off (a Monday and Tuesday in week 5).

The same seed gives byte-identical files. A different seed gives a different person.

## Verification

- **1,380 Python tests** (292 from steps 1-2, 526 for step 3, 142 for step 4, 141 for step 5, 49 for step 6, 66 for step 7, 73 for step 8, 91 for setup and refresh; many are the same check over different seeds), plus 2 that need a running local model (`pytest -m ollama`), and **61 tests of the React app** (`npm test` in `web/`): every connector against hand-built fixtures (exact times, daylight-saving changes, repeat rules, edge cases), the database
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
- **The time-use model, four ways**: hand-built cases with every number worked out by hand (each boundary on both sides: a gap of
  exactly 15 minutes joins, 15 minutes and 1 second does not); scripted episodes (`src/synth/episodes.py`: focus, glances, scattered
  attention, a sent email or an idle gap splitting a block, a meeting between two short stretches, overlapping and open-ended meetings,
  work across midnight) where 108 seeded scenarios under five different settings must give exactly the planned sessions, focus blocks
  and seconds of each kind; a slow second-by-second version of the rules written separately, compared on 300 messy random cases
  (overlaps, ties, missing ends, meetings cutting a page view in two); and the synthetic person (every event counted on its day, each
  day's meeting time equal to a separate minute grid of the calendar, the planted patterns visible as time, no title read, nothing stored).
  Tests also check that these checks have something to check: the first random cases never produced a counted glance or a page view cut by a
  meeting, so the comparison was blind there until I added them.
- **Break-testing the time-use model**: 54 deliberate bugs in the model, the activity rules and the two commands. First round: 52 caught,
  2 survived, both gaps in my tests (a session just after local midnight dated by UTC; `timeuse --day` listing every session instead of
  that day's). Both are covered now and re-run caught. Writing the tests also found two bugs in my own scenario generator (a run meant to
  be too short for a focus block could overshoot into one) and one in the model's design before any test ran (a glance at the end of a
  block stretched the block past the last work).
- **The insights, four ways**: each statistic against a slow written-out version of itself (Benjamini-Hochberg against its definition
  and the step-up rule, Kendall's S against the pairwise count, the change statistic split by split, a permutation p-value against all
  56 possible groupings) and calibrated on noise (over 300 draws with nothing in them, each test must give p ≤ 0.05 between 2% and 9% of the time); each detector on days built by hand
  where the answer is known (a heavy Wednesday, a peak block, a step on day 84, one wild day, a low week, a step that must not also be
  called a trend, a steady rise that must not be called a step); the synthetic person (the table above, every finding rebuilt from its
  own evidence rows, the same answer every run, nothing stored, identical results with page titles imported or not); and shuffled days,
  where nothing may be found.
- **Break-testing the insights**: 71 deliberate bugs in the statistics, the day table, the detectors, the scorecard and the command.
  First round: 60 caught, 11 survived. One cannot change behaviour (counting each value against itself in Kendall's S adds sign(0) = 0).
  Ten were gaps in my tests: the size rules for weekdays and for time-of-week blocks below their share, the minimum group size, shuffles
  that leave a weekday with no events, the change date when days are missing, the minimum number of neighbours for an unusual day,
  the order that lets a reported day explain a week, and three rules of the scorecard. All ten are covered now and re-run caught.
  Looking at the results before the tests also found three mistakes in my own design: reply waits dated by the reply made weekend
  replies look slow (a reply sent on Saturday answers mail that waited since Friday), so they are dated by when the mail arrived;
  leaving the below-share blocks out of the correction made it too lenient (6.5% of null p-values ≤ 0.05; 4.1% now); and a change
  split on plain means was dragged a month late by the quiet week, so it is found on ranks.
- **`ask`, three ways**: each period type resolved by hand around month and year ends, and on a Sunday, a Wednesday and a Monday;
  every refusal of the plan checks; the executor on a hand-built month where every answer is worked out on paper (totals, averages,
  medians, the highest day and its date, day filters, comparisons and their notes, each grouping, unique visits per site, minutes by
  kind of site, 3-hour blocks, insights filtered by kind, measure and date, and when the 'today' note appears); the parser with a
  stand-in model (the retry message, the fallback, the cleaning) and the client with a stand-in server (every failure becomes a plain
  error; only this computer's addresses are accepted); and the command, including on the synthetic person, under the no-network
  sandbox, and with every accepted plan in both question sets checked to give an answer. A test fails if the rules' scores stop
  matching this README.
- **Break-testing `ask`**: 83 deliberate bugs in the plan, its checks and periods, the executor, the grader, the rules, the prompt
  and retry, the local-only client and the command. First round: 73 caught, 10 survived. Three cannot change behaviour (the second
  period's rows were built from a copy of the plan that differs only in a field that step ignores; the first and the last row of a
  one-row table; a guard against `False` where `False` cannot occur). Seven were gaps in my tests, all now covered and re-run caught:
  data that runs past the real today; a split into several weeks graded as a single value because its first row happened to match;
  "the last 2 weeks" counted as 2 days; received mail refused for the wrong reason; a retry that dropped the examples; "lowest" with a
  grouping turned into "most first"; and a one-number answer printing a table it does not need.
- **Reports**: the numbers on the hand-built month (each figure, the change against the period before or the reason there is
  none, the rhythm averaged per weekday, each visit counted once per site, weeks marked as in the report or not, findings split by
  date, the JSON); each chart against its table (fixed colours per kind, also when a kind is missing; bars no wider than 24 px for
  any number of days; one axis; a legend only for two or more series); the page (nothing in it points outside the file, the
  Content-Security-Policy refuses every connection, a domain name built to break out of the page stays text, the file is 0600 even
  when it replaces a wider one); the command on the synthetic person; and a report written under the no-network sandbox. Opened
  in a browser, light and dark, with no console errors and no request but the file itself.
- **Break-testing reports**: 58 deliberate bugs in the numbers, the charts, the page and the command. First round: 52 caught, 6
  survived. Two were gaps in my tests: the test month had no page visits or sent emails by hour, so leaving them out of the
  rhythm went unnoticed, and the JSON's "in this report" flag was only checked on a report covering every week. Both are now
  covered and caught. One survivor showed dead code: an "include every dated finding for `all`" branch that cannot change
  anything, because `all` already spans every date. It is removed. Three cannot change behaviour: a range without `..` fails
  date validation anyway; the file's 0600 is also set by `fchmod` straight after opening; and plotly's JSON writer already
  escapes `<`, `>` and `/` in all chart data, so my own escaping of the embedded data is a second layer, kept for anything
  added outside the charts.
- **Forecasts and suggestions**: each model on histories worked out by hand (the last same weekday, skipping a day with no
  value; the median of exactly the last four; a change point found after the weekly rhythm is taken out, and not invented by
  weekends that only have values later); the backtest (which Mondays are starting points, the split, the keep rule at exactly
  5% and just under, every forecast seeing only the days before its Monday, the error checked against a version worked out
  separately, wins against the better baseline of each week, a tie not counted as a win, ranges with weekdays and weekends
  apart, coverage from the earlier weeks only); the suggestions (a real difference shown with its advice, no difference, one
  too small, one that fades or turns round later, exactly half the effect later, too few days, the correction over the three);
  the commands on the synthetic person; and both commands under the no-network sandbox (its person is now 12 weeks, the least
  a forecast is checked on). The evaluation run twice gives byte-identical results.
- **Break-testing forecasts and suggestions**: 73 deliberate bugs in the models, the backtest, the suggestions and the commands.
  First round: 55 caught, 18 survived. Seventeen were gaps in my tests, all now covered and re-run caught. Among them: a forecast
  that also saw the first day it was forecasting; squared errors where absolute ones were meant; no correction over the three
  comparisons; a later difference pointing the other way still counted as holding; and a median test whose four values had the
  same mean as their median. One survivor showed a line that could never matter (clipping a forecast at zero, when every model
  averages values that are never negative). It is removed.
- **The web app and the export**: the server, through its test client. Requests addressed to this computer by any of its names
  are answered and any other name gets 403. POST, PUT, DELETE and PATCH get 405, and every route is a GET. The headers on pages and
  answers are checked, and each answer matches the command line on the same data (the same 81 commits in March, the same findings). Bad periods, questions, parsers and dates are refused with a reason. Every example button on the Ask screen must be answered, and one about time must measure time; an answer's notes must be the command line's, each once. The model parser falls back to the rules
  when nothing answers, and a model address on another computer is refused. With no data, every screen says to import first. The
  answers are strict JSON. Asset paths cannot climb out of the built app's folder. `serve` refuses a non-loopback host before
  listening, and hands uvicorn only the address it checked. The built page names no outside address, and only `web/src/api.js`
  fetches. The export: values made plain for JSON, formula cells, local times, every event and day in the zip, owner-only entries,
  the same data giving the same bytes, and the command writing 0600. The React app (Vitest, with API answers saved from the
  synthetic person): the number formats, the theme repainting of charts, the forecast chart, the address of each screen, each
  screen with real answers, errors in the server's own words, the colour setting kept, an old request that is cancelled not shown
  as an error, and text from the data never becoming markup. In the desktop app's browser: every screen, light and dark, no console
  errors, and no request but to this server. The export also ran under the no-network sandbox.
- **Break-testing the web app and the export**: 84 deliberate bugs in the server, `serve`, the command, the export and the React
  app (53 in Python, 31 in JavaScript). First round: 73 caught, 11 survived, all gaps in my tests, now covered and re-run caught.
  `serve` itself was untested, so it could have listened on every address or trusted proxy headers unnoticed. A finding's page
  worked only for reported findings and called every one "reported". The app could have used 99 shuffles where the command line
  uses 999. The export's `extra` column was never read back. In the app, changing the period could flash "aborted" as an error and
  blank the old numbers while the new ones loaded. A blank question submitted directly would have been sent, and charts were never
  cleaned up.
- **Setup and refresh**: what is offered (Chrome and Chromium profiles on macOS, Linux and Windows layouts and which profile folders count;
  repositories below a folder, with the depth limit, the cap, submodules, junk folders, hidden folders and links); the answers (Enter, `n`,
  numbers and ranges, an unclear answer asked again, what is already connected not offered twice, one folder under two names counted once);
  that every path is on screen before the question about it and nothing is read before the end; the saved file (only paths and choices,
  written whole or not at all, owner-only, a damaged or foreign file refused with the reason); and `refresh` (the same data as `import`
  by hand, the same source never doubled, a changed note counted as changed, the choices honoured including no page titles, only my commits
  as a real filter, the inbox, one broken source not stopping the others, the exit code, the files read left untouched). The commands ran
  on a fake home folder filled with the synthetic person, through a terminal answered by script, on an encrypted database, and under the
  no-network sandbox.
- **Break-testing setup and refresh**: 102 deliberate bugs in the new module, the two commands, the settings and the git helper. First
  round: 88 caught, 14 survived, all gaps in my tests, now covered and re-run caught. Among them: `setup --remove 0` would have removed the
  last source without a word; inbox mail kept its subjects after you chose to keep none; `refresh` would have printed no skipped lines and
  counted no changed events; `--only`, `--no-titles` and `import ... --no-titles` were never checked; Chromium on macOS was never looked
  for. (The run was cut off once, so the last 27 were run in a second pass.)
- **Real defects found while building them**: `import` crashed for every kind but Chrome after I moved connector construction into
  one function (it read an option that only Chrome's command has; found by the first run of the tests); the same folder spelled `code` and
  `Code` on a case-insensitive disk was offered twice (found by running `setup` on a fake home); and pressing Enter in the terminal returned
  an empty answer instead of the default shown (found on reading, now tested).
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
- **Not built:** a model-worded explanation of an answer (planned for step 5): every answer sentence is a template filled by
  code.
- **The web app trusts everything on this computer.** It has no sign-in, so while `serve` runs any program or other user account on
  this computer can read the API. Other computers cannot. Close it when you are done. A zip downloaded through the browser gets
  the browser's usual permissions; only `export` from the command line writes it owner-only. plotly.js needs `'unsafe-eval'` in
  the Content-Security-Policy (it builds some functions at run time). The app was checked by eye in one browser (the desktop
  app's built-in Chromium), light and dark, at about 1200 and 800 px wide, not on a phone. It shows the data as it was when
  `serve` started.
- **`ask` answers only what fits the plan's vocabulary.** It cannot answer two measures at once, ratios ("what share of my time is
  work"), hours of the day as a filter ("after 9 pm"), comparisons between sites or between weekdays, or anything about one
  meeting or one email. Those are refused or answered as the closest plan, and the "Understood as" line is how to tell which.
  Questions are English only. "Insights in April" can filter only dated findings (changes, unusual days and weeks); trends and weekly
  rhythms are about the whole span. A month named without a year is the most recent one not after 'today'.
- **Reports:** a report is 4.6 MB, almost all of it plotly.js, because nothing may be loaded from elsewhere. "Events" in the
  time-of-day chart count page visits, commits and sent emails alike, so browsing dominates them. The change against the period
  before is a plain difference, not a test; the findings section is where significance lives. The layout was checked by eye in
  one browser (the app's built-in Chromium), in light and dark mode and at about 800 px wide, not on a phone or in print.
- **The keyword rules are brittle in ways a test set of 40 does not show.** Word order matters ("did I receive mail" is refused as
  received mail; "mail did I receive" is read as time on email), "weeks" anywhere means a split by week, and a plural like "emails" is
  not the word "email". The "Understood as" line shows such misreadings; `--parser model` reads wording more loosely but makes other
  mistakes (above).
- **Insights are about this data, not about you.** A finding says a pattern is unlikely to be chance *in these weeks of traces*; it does
  not say why, and with 20 weeks a slow trend can be real and still missed (the planted commit rise is). The tests treat days (or
  weeks) as exchangeable, which real days are not quite (a busy week tends to follow a busy week), so p-values on real data will be
  somewhat optimistic. The sizes that count as "big enough" (20%, 1 hour, twice the usual) are choices, not measurements. The weekly
  rhythm is assumed to stay the same across the whole span, except where a change is found.
- **Forecasts are tested on one kind of person.** The five synthetic people share a generator, so they share a steady weekly
  rhythm. The candidates beat the baselines on 44 of 45 metric-person pairs (41 of 45 on the five new people), but that says the
  rule works on this kind of data, not that real weeks are this regular. On the new people it also kept a method on 3 of 10
  streams with no structure at all: with six judging weeks, a gain can be luck. The rule is what carries over: on a looser life it drops the methods that stop helping.
  Holidays, a new job or a move are not modelled, beyond the change point. Forecasts are per day, 7 days ahead, and nothing
  forecasts further. The 80% ranges are roughly calibrated at best (62-98% on held-out days).
- **Suggestions are three fixed questions**, not a search for whatever differs, because a search over many comparisons would find
  some by chance. A shown suggestion is an association in your own days: the late nights and the slow mornings may both come
  from something else. On the synthetic people none is shown and the meetings one cannot even be tested. The only evidence that
  they can show something real is the injected control, which is also my own construction. On the new people it showed the
  later start every time and the halved focus never: 20 weeks are too few for an effect that size.
- **Only one change per measure.** The change test finds the single best split; a level that moved twice is reported as one change.
- **A quiet Monday may not be unusual enough.** Mondays vary more on the synthetic person, so the first of the two days off is found on
  three of five seeds; the Tuesday always.
- **Time-use is an estimate from traces, not a measurement of attention.** Up to 3 minutes after each event is counted as yours, so
  someone who clicks every 3 minutes looks busy all day and someone reading one long page with Chrome reporting no length looks idle.
  Meetings are counted as attended. A focus block means *only work traces and nothing else for 25+ minutes*, not that you were focused;
  reading a paper on paper is invisible. The defaults (3, 15, 10, 25 minutes, a 1-minute glance) are reasonable choices, not measured
  ones, and every number moves with them; `timeuse` prints the settings it used.
- **Kinds of activity are decided by domain.** youtube.com is leisure even for a conference talk, github.com is work even for a hobby
  project. The default lists are short; the rules file is how to fix them, and `classes` shows what is unlisted.
- **The structure tests check the rules I wrote, against episodes I scripted.** The synthetic person has no planted sessions or focus
  (its visits are random moments), so the scripted episodes are the ground truth for structure, and they were written by the same
  author as the model. They show the code does what the rules say, not that the rules match how a real person works.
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
  services/    ingest.py  (read one source into the database, repeatably and all or nothing); connect.py (setup: what to offer and
               what is saved; refresh: read it all again; the inbox)
  model/       classes.py (which kind of activity an event is; the rules file); timeuse.py (owned time, sessions, focus blocks, days)
  synth/       persona.py (the made-up person and its answer key); episodes.py (scripted days with known sessions and focus blocks)
  insights/    metrics.py (the day table the insights read); stats.py (permutation tests, Benjamini-Hochberg, Kendall, change
               statistic, robust scale); detect.py (the five kinds of finding); evaluate.py (scoring against the answer key)
  ask/         plan.py (the query plan, its checks, periods to dates); execute.py (running a plan); rules.py (the keyword parser);
               llm.py (the local-only Ollama client); parse.py (the prompt, the retry and the fallback); grade.py (scoring a parser)
  report/      build.py (a period's numbers); charts.py (the plotly figures and the two palettes); page.py (the offline HTML file)
  forecast/    models.py (two baselines, two candidates); backtest.py (the rolling weekly backtest, the keep rule, the ranges);
               suggest.py (the three comparisons and their held-out check)
  web/         app.py (the read-only API, the guard, the headers, the built app); serve.py (loopback only, through uvicorn)
  export.py    the snapshot the app and the export read; the zip
  cli.py       synth / setup / refresh / import / sources / privacy / forget / encrypt / timeuse / classes / insights / ask / report /
               forecast / suggest / serve / export
web/           the React app: src/ (api.js is the only code that fetches; screens in components/), tests/ (Vitest, with saved
               API answers), dist/ (the built app, committed)
eval/          ask_dev.json, ask_test.json (the questions and accepted plans); run_ask_eval.py; run_forecast_eval.py;
               run_final_eval.py (seeds 11-15); results/ (the held-out runs)
docs/          personal-analytics-tour.mp4 (the narrated walkthrough of the web app) and its poster image
tests/         1,380 tests (+2 that need Ollama); the React app's 61 are in web/tests/
```
