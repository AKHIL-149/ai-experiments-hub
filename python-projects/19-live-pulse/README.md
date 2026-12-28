# Live Pulse (project 19)

What is spiking online right now, from real live feeds. **Steps 1 to 7 of 8 are built:** four live sources, the pipeline, sentiment and topic trends, anomaly detection and alerts, matching one subject across sources, forecasting (not yet shown to work on real data), and a live dashboard with replay.

## Run it

Needs Python 3.12, Redis and PostgreSQL running on this computer, and an internet connection.

```bash
pip install -r requirements.txt
createdb live_pulse
python -m src                 # reads the live sources until Ctrl+C
python -m src status          # the last 10 minutes, per source
python -m src trends          # what is being mentioned more than usual
python -m src topic lisbon    # one word or name, minute by minute
python -m src alerts          # alerts from the last 24 hours
python -m src stories         # subjects seen in more than one source, with headlines
python -m src forecast        # how busy each feed will be in 15 minutes, only if that can be backed up
python -m src watch lisbon --at 10    # alert at 10 mentions in 10 minutes (--remove to stop)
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

## Alerts

Checked once a minute while the program runs, on finished minutes only. The bar is far above the trends list.

| Alert | When |
|---|---|
| **Spike** | in 5 minutes, at least 4 times usual and well beyond chance, at least 20 mentions on Bluesky (4 Wikipedia edits, 3 headlines or own events), and lasting: 3 of the minutes on Bluesky, 2 on Wikipedia with two editors in one of them |
| **Mood turn** | the average feeling about a topic moved by 0.4 or more, with 20 opinions now and 60 before |
| **Volume** | all of Bluesky or Wikipedia is at least half as busy again, or half as busy, and far outside its usual variation |
| **Watch** | your word reached your number |

No spike, mood or volume alert appears until there are 30 minutes of history. A **single word seen only on Bluesky** must also be about something: at least a quarter of its recent posts need another unusual word in common ("bombed" shared "cuba" in almost half; "among" shared nothing in more than one in ten). This was added because mood alerts on filler words were common. The cut-off was set from 13 real cases and its effect on accuracy is not yet measured. A word inside a spiking phrase ("eve" in "christmas eve") joins that alert. An alert ends after 10 minutes without its condition, and the same one does not reopen for an hour. Bluesky posts with more than 6 hashtags, or with an unmistakably adult word, are left out of topics and alerts and are never shown to the model. This was added because adult recruitment spam from many accounts, mostly in Korean, filled the first live run with dozens of false alerts. It is a short blunt list: new spam will get past it, and it also drops the occasional innocent post.

**The model's line.** For each new alert except volume, your local Ollama model (`llama3.1:8b`; set `LIVE_PULSE_MODEL` to change it or to nothing to turn it off) is shown up to 15 recent messages and asked what they are about. It is labelled as a guess: it can be wrong, and the messages are strangers' words that could try to steer it, so its answer is only displayed, never acted on. Apart from single topic words, these one-line summaries are the only thing derived from posts that is stored in PostgreSQL.

**Limits.** Spam from many accounts with differing wording and few hashtags still looks like real interest. One day of history is at most one "usual", so daily rhythms and holidays can raise alerts. How often alerts are false has **not been measured yet**; that is step 8.

## Stories: one subject in several sources

Also checked once a minute. A subject is a **story** when it is in at least two sources at once:

| Source | Counts when |
|---|---|
| News | a headline named it in the last 3 hours |
| Wikipedia | an article with that title got 3 or more edits in the last 30 minutes |
| Bluesky | at least 15 people in the last 30 minutes, and twice as many as usual |
| Your events | one mention in the last 30 minutes |

A shared word alone means little, so a **single** word needs Bluesky at 3 times usual, or two headlines and a Wikipedia article. Names that share a headline, or contain one another, are one story. Stories appear among the alerts, open and end like them, and keep up to 3 headlines.

**Limits.** Matching is by the words themselves: a headline saying "the president" is not matched with a name, and Wikipedia titles in other languages are not matched with English talk. It says these sources mention the same thing at the same time, **not** that one caused another or that they mean the same event. A first replay over about 70 recorded minutes gave three stories: one clear match, one true but unsurprising ("christmas eve" on Christmas Eve), and one that looked like noise ("coast"). That is far too little to say how often it is wrong.

## Forecasts

`python -m src forecast` looks 15 minutes ahead at how busy Bluesky and Wikipedia will be. Guessing "the same as just now" is hard to beat, so a forecast has to earn its place each time:

1. Go back through up to 7 days of recorded minutes, forecasting each quarter hour from only what came before it.
2. Use the earlier half of those tests to pick a method: drifting back to the hour's average, carrying on the recent trend, or a small linear model refitted each time.
3. Use the later half, which played no part in the choice, to judge it. It is shown only if it is at least 5% closer than the better plain guess, over at least 12 separate quarter hours.

That needs about 7½ hours of recording. A shown forecast comes with the range that held 8 times in 10, and how much better it was. Otherwise the command says why there is none. **Whether anything beats the plain guess on these real feeds is not yet known.** Only made-up series in the tests have been used so far. Single topics are not forecast: most are too thin.

**The computer has to stay awake while recording.** A first 9-hour attempt was spoiled by a closed lid: the program woke now and then and caught up on missed posts, but minutes not heard live are marked incomplete and are not used for forecasts, alerts or trends. That run also saved about 10% fewer entries than the feeds delivered, probably because catch-up bursts overran the 200,000-entry Redis Stream before they could be counted; this has not been confirmed or fixed.

## Dashboard

With the recorder (`python -m src`) running in one terminal, start this in another and open http://127.0.0.1:8020:

```
python -m src web
```

It only reads what the recorder saved, so starting or stopping it loses nothing. It shows each feed minute by minute (a break in a line is time that was not recorded), stories, alerts, trends, a topic lookup and the forecasts, and updates every 5 seconds. **Replay** steps through any recorded stretch of 10 minutes or more; alerts and stories show their latest numbers, and forecasts are not replayed. It answers only this computer.

The built page is included. To change it: `cd web && npm ci && npm run build`, and `npm test` for its tests.

## Your own events

While the program runs:

```bash
curl -X POST http://127.0.0.1:8019/hook -H "Content-Type: application/json" -d '{"text": "deploy finished", "label": "build server"}'
```

It listens only on this computer. It insists on a JSON content type and a local host name, so that a web page open in your browser cannot post to it. Set `LIVE_PULSE_WEBHOOK_TOKEN` to also require an `X-Token` header.

## How it works

feeds -> Redis Stream -> counts per minute in PostgreSQL

- **Names are dropped on arrival.** No Wikipedia user name or Bluesky account id gets past the parser. To count different people, each is turned into a scrambled code with a key that changes at every start; the codes stay in the Redis Stream and in memory and never reach PostgreSQL.
- **Text is short-lived.** Titles and post text stay only in the Redis Stream on this computer, capped at 200,000 entries (about half an hour). Apart from the model's one-line summaries of alerts and the headlines kept with stories, PostgreSQL holds numbers and topic words only: counts per source, minute and language, mood totals, and for 7 days how many mentioned each topic word. Posts their authors labelled as adult or graphic are skipped.
- **A dropped connection** is retried (after 1, 2, 4 ... 30 seconds) from the last position seen.
- **Silence is not zero.** Each minute records how many seconds each feed was actually delivering, so a lost connection is not later mistaken for a quiet world. A minute filled partly by catching up after a drop shows fewer seconds than it really has.
- **Counted once.** The read position is saved in the same transaction as the counts, so stopping the program does not double count. If it stays stopped or the database stays down long enough for the stream to fill, the oldest entries are lost.

## Tests

```bash
createdb live_pulse_test
python -m pytest              # 244 tests, no internet needed (Redis and PostgreSQL tests are skipped if absent)
python -m pytest -m live      # 3 tests against the real sources
```

Test messages are made up in the real sources' shapes, so that no real person's words are stored in this repository.
