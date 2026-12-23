# Live Pulse (project 19)

What is spiking online right now, from real live feeds. **Step 1 of 8 is built:** the two live feeds, the pipeline and the counts. There are no trends, alerts or web page yet.

## Run it

Needs Python 3.12, Redis and PostgreSQL running on this computer, and an internet connection.

```bash
pip install -r requirements.txt
createdb live_pulse
python -m src                 # reads the live feeds until Ctrl+C
python -m src status          # the last 10 minutes, per source
```

## What it reads

| Source | What is kept | Left out |
|---|---|---|
| Wikipedia live changes | human edits to articles on any language Wikipedia (the title) | bots, talk and user pages, other Wikimedia projects, test events |
| Bluesky Jetstream | new posts with text | deletions, edits, likes, picture-only posts |

No account is needed for either, and nothing about you is sent: the program only identifies itself as `live-pulse`. There is **no made-up data** in the program.

## How it works

feeds -> Redis Stream -> counts per minute in PostgreSQL

- **Names are dropped on arrival.** No user name or account id gets past the parser.
- **Text is short-lived.** Titles and post text stay only in the Redis Stream on this computer, capped at 200,000 entries (about half an hour). PostgreSQL holds counts per source, minute and language, and no text.
- **A dropped connection** is retried (after 1, 2, 4 ... 30 seconds) from the last position seen.
- **Silence is not zero.** Each minute records how many seconds each feed was actually delivering, so a lost connection is not later mistaken for a quiet world. A minute filled partly by catching up after a drop shows fewer seconds than it really has.
- **Counted once.** The read position is saved in the same transaction as the counts, so stopping the program does not double count. If it stays stopped or the database stays down long enough for the stream to fill, the oldest entries are lost.

## Tests

```bash
createdb live_pulse_test
python -m pytest              # 50 tests, no internet needed (Redis and PostgreSQL tests are skipped if absent)
python -m pytest -m live      # 2 tests against the real feeds
```

Test messages are made up in the feeds' real shape, so that no real person's words are stored in this repository.
