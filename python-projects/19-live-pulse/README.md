# Live Pulse (project 19)

What is spiking online right now, from real live feeds. **Steps 1 to 3 of 8 are built:** four live sources, the pipeline, sentiment and topic trends. There are no alerts or web page yet.

## Run it

Needs Python 3.12, Redis and PostgreSQL running on this computer, and an internet connection.

```bash
pip install -r requirements.txt
createdb live_pulse
python -m src                 # reads the live sources until Ctrl+C
python -m src status          # the last 10 minutes, per source
python -m src trends          # what is being mentioned more than usual
python -m src topic lisbon    # one word or name, minute by minute
```

## What it reads

| Source | What is kept | Left out |
|---|---|---|
| Wikipedia live changes | human edits to articles on any language Wikipedia (the title) | bots, talk and user pages, other Wikimedia projects, test events |
| Bluesky Jetstream | new posts with text | deletions, edits, likes, picture-only posts |
| News RSS: BBC, NPR, Al Jazeera, the Guardian, France 24 | headlines, asked for once a minute | article text |
| Webhooks | whatever you post to it | anything from another computer or a web page |

No account is needed for any of them, and nothing about you is sent: the program only identifies itself as `live-pulse`. There is **no made-up data** in the program.

## News

A story is counted once however often a feed repeats it, also across restarts. When the program starts it takes only stories published in the last hour; after that a story counts **when it first appears in the feed**, because several outlets list stories long after their published time. One outlet failing is reported and the others carry on.

## Topics, trends and mood

- **A topic** is a whole Wikipedia article title, or in posts, headlines and your own events: a hashtag, a capitalised name ("New York") or a word that is not everyday filler. Words and names are read from English only; other languages give their hashtags and Wikipedia titles.
- **People, not messages.** A topic's size is how many different accounts (or outlets) mentioned it, and never more than the number of different wordings, so one busy account or a text pasted by many does not make a trend.
- **Compared with usual.** The last 10 minutes against the 24 hours before, allowing for time not listened. Until there are 30 minutes of history it says it is still learning and shows only what is mentioned most.
- **Mood** comes from [VADER](https://github.com/cjhutto/vaderSentiment), a word-list scorer made for social posts: English only, fast, and often wrong about sarcasm. One opinion per account per topic.
- **What this cannot tell you:** words said by only one person in a minute on Bluesky are not stored, so a very thin topic reads lower than it was; this applies to the usual level and the present one alike. "Usual" is one day at most, so a daily rhythm (morning, night) can look like a trend.

## Your own events

While the program runs:

```bash
curl -X POST http://127.0.0.1:8019/hook -H "Content-Type: application/json" -d '{"text": "deploy finished", "label": "build server"}'
```

It listens only on this computer. It insists on a JSON content type and a local host name, so that a web page open in your browser cannot post to it. Set `LIVE_PULSE_WEBHOOK_TOKEN` to also require an `X-Token` header.

## How it works

feeds -> Redis Stream -> counts per minute in PostgreSQL

- **Names are dropped on arrival.** No Wikipedia user name or Bluesky account id gets past the parser. To count different people, each is turned into a scrambled code with a key that changes at every start; the codes stay in the Redis Stream and in memory and never reach PostgreSQL.
- **Text is short-lived.** Titles and post text stay only in the Redis Stream on this computer, capped at 200,000 entries (about half an hour). PostgreSQL holds numbers only: counts per source, minute and language, mood totals, and for 7 days how many mentioned each topic word. Posts their authors labelled as adult or graphic are skipped.
- **A dropped connection** is retried (after 1, 2, 4 ... 30 seconds) from the last position seen.
- **Silence is not zero.** Each minute records how many seconds each feed was actually delivering, so a lost connection is not later mistaken for a quiet world. A minute filled partly by catching up after a drop shows fewer seconds than it really has.
- **Counted once.** The read position is saved in the same transaction as the counts, so stopping the program does not double count. If it stays stopped or the database stays down long enough for the stream to fill, the oldest entries are lost.

## Tests

```bash
createdb live_pulse_test
python -m pytest              # 135 tests, no internet needed (Redis and PostgreSQL tests are skipped if absent)
python -m pytest -m live      # 3 tests against the real sources
```

Test messages are made up in the real sources' shapes, so that no real person's words are stored in this repository.
