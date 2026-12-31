# Live Pulse (project 19)

What is spiking online right now, from real live feeds. It has four live sources, the pipeline, sentiment and topic trends, anomaly detection and alerts, matching one subject across sources, forecasting, and a live dashboard with replay. **Measured on one afternoon, only about 4 in 10 alerts matched something that had happened** ([how good are the alerts](#how-good-are-the-alerts)).

## Video tour

https://github.com/user-attachments/assets/27d9dad0-baa4-4989-981b-b40b8270592c

A 99-second narrated tour ([`docs/live-pulse-tour.mp4`](docs/live-pulse-tour.mp4), 2.9 MB, 1280x720; the player above is the same file, uploaded through GitHub's editor so that it plays here; [poster image](docs/live-pulse-tour.jpg)). It does not show the later grouping of alerts or the copied-wording label. It was recorded in a scripted headless browser against the running page on 29 December 2026: the live view with a recording running, then a replay of that afternoon's recording, then the measured results as plain slides. The voice is Microsoft's online "Ava" voice (`en-US-AvaNeural`, through the `edge-tts` package), so the narration text was sent to that service when it was made.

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

**One happening, one entry.** A single basketball trade raised 14 alerts, one for each player and team. A new spike, mood or story alert now joins an earlier one (still open, or seen in the last hour) when the posts of the last 15 minutes behind the two words overlap: at least 5 shared posts, at least 15% of the rarer word's posts, and 5 times more than chance. Stories told by exactly the same headlines are also one entry, up to a day apart, whatever their posts say. One headline in common is not enough: tried on 153 past stories, that would have joined a Queensland union story to the strikes on Cuba. The dashboard and `alerts` show one entry and fold the others under it, so a wrong join can be seen; nothing is deleted. **The joining by posts was measured once**, on a three hour recording on 30 December 2026: 73 alerts became 44 entries. Of the 29 alerts joined to an earlier one, 28 belonged there and 1 was doubtful; 15 were about something that had happened and 13 were routine weather bulletins, adverts or hashtags, which grouping tidies but does not remove. It also missed: 8 entries should have been part of another, so about 36 entries would have been right. Four of those came more than an hour after the earlier entry ended, three were stories with the same headline that shared too few posts, and one was an advertiser whose posts share nothing. These verdicts are the AI assistant's that helped build it, not independent raters', and are [listed for checking](evaluation/grouping_2026-12-30.csv). The computer restarted after the recording and the saved posts were lost, so single alerts before about 12:10 could not be checked against posts, and more may have been missed. The headline rule was added after that measurement. Replayed on the same recording it joins five more stories, covering 5 of the 8 misses (two Snapchat, Kyiv, the Meta apology, the Villa match), so about 39 entries; it was designed from those misses, so that is not an independent test. Other alerts whose words are never in the same posts stay separate, and Wikipedia edits on their own cannot be joined.

**Second recording, the same evening.** Three hours, 179 of 181 minutes full, 116 alerts in 38 entries. **The headline rule was not tested:** 12 stories, none with the same headlines, so it joined nothing. Joining by posts did worse than the first time, on a busy evening of football. Of 82 joined alerts, 61 belonged (15 of them routine or adverts), 4 were doubtful, 5 were wrong (an advertiser chained to weather reports through the word "depth") and 12 sat in one entry that chained **several different matches** through "premier league". An entry grows through any one of its members, so it can drift a long way from where it began. At least 10 alerts or entries repeated something already shown, mostly one football match split between several. 21 alerts joined an entry whose first alert had ended over an hour earlier, the case that used to crash, and none failed. [Every verdict](evaluation/grouping_2026-12-30_evening.csv), judged by the same assistant from samples of the posts.

**The model's line.** For each new alert except volume, your local Ollama model (`llama3.1:8b`; set `LIVE_PULSE_MODEL` to change it or to nothing to turn it off) is shown up to 15 recent messages and asked what they are about. It is labelled as a guess: it can be wrong, and the messages are strangers' words that could try to steer it, so its answer is only displayed, never acted on. Apart from single topic words, these one-line summaries are the only thing derived from posts that is stored in PostgreSQL.

**Mostly the same wording.** Weather bulletins and advertisers raise alerts as readily as news does, and counting authors does not tell them apart (one advertiser posted from dozens of accounts). A spike or mood alert on Bluesky is now labelled `[mostly the same wording]` when at least half of its posts are copies of two or more others, links and numbers aside. Nothing is dropped: the dashboard lists entries made only of such alerts after the others. **The one-half line was set on 27 alerts from one hour**, where it labelled the 10 bulletin and advert alerts and none of the other 17; it has not been tried on posts it was not chosen from. Many people sharing one headline, or accounts that reword one story, may be labelled wrongly.

**Limits.** Spam from many accounts with differing wording and few hashtags still looks like real interest. One day of history is at most one "usual", so daily rhythms and holidays can raise alerts. See [how good are the alerts](#how-good-are-the-alerts).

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

That needs about 12 hours of recorded minutes within the 7 days (in practice over more than one sitting, since each break costs some). A shown forecast comes with the range that held 8 times in 10, and how much better it was. Otherwise the command says why there is none. Single topics are not forecast: most are too thin.

**On the real feeds**, scored twice, each time at the end of a recording:

| Feed | 29 December, 13 held-out quarter hours | 30 December, 19 and 20 held-out quarter hours |
|---|---|---|
| Bluesky | 29%, drifting back to the hour's average | 29%, the small linear model |
| Wikipedia | 31%, the small linear model | 17%, drifting back to the hour's average |

The figures are how much closer it came than the better plain guess. All clear the 5% bar, still on little testing, and the two days share most of their history, so the second is not an independent test. Which method wins changes from one scoring to the next, and Wikipedia's margin has been anything from 17% to 31% (18% half an hour before the first scoring). Take it that both beat the plain guess, not by how much. Nothing is known about weekends.

**The computer has to stay awake while recording.** A first 9-hour attempt was spoiled by a closed lid: the program woke now and then and caught up on missed posts, but minutes not heard live are marked incomplete and are not used for forecasts, alerts or trends. That run also saved about 10% fewer entries than the feeds delivered, probably because catch-up bursts overran the 200,000-entry Redis Stream before they could be counted; this has not been confirmed or fixed.

## How good are the alerts

**What happened afterwards, not what was missed.** All 61 alerts of one three-hour recording (29 December 2026, about 11:20 to 14:20 local time) were judged one by one. The judge was the AI assistant that helped build this, once, with no second opinion. [Every verdict is listed](evaluation/alerts_2026-12-29.csv), so you can disagree.

| Verdict | Alerts | |
|---|---|---|
| Something had happened | 24 | 39% |
| True but expected: weather bots, weekly shows, the calendar | 11 | 18% |
| Noise: an ordinary word | 16 | 26% |
| Could not tell | 10 | 16% |

- **One happening raises many alerts.** The 24 good ones came from only 5 happenings; a single basketball trade raised 14. Joining a word to the phrase that contains it is not enough; alerts are now also [joined by the posts they share](#alerts), which was built after these figures and is not reflected in them ([measured separately](#alerts)).
- By kind: spikes 20 of 50, stories 4 of 8, mood turns 0 of 3.
- Post text is kept only briefly, so alerts before 13:17 were judged from the word and the alerts around it, which is weaker.
- It is one weekday afternoon with a trade and two football matches in it. A quiet day would likely score worse. **What the detector missed was not measured.**

**Planted spikes** (made up, run through the real detector on the test database). Minutes from the start of a spike to its alert:

| Usual, people a minute | 3 new | 4 | 5 | 8 | 16 | 32 | 64 |
|---|---|---|---|---|---|---|---|
| 0 | never | 6 | 5 | 4 | 4 | 4 | 4 |
| 2 | never | never | never | 6 | 4 | 2 | 2 |
| 4 | never | never | never | never | 6 | 4 | 2 |
| 8 | never | never | never | never | never | 6 | 4 |

So a topic nobody was discussing is noticed from 4 people a minute, in 4 to 6 minutes, and a busy one only when it grows to 4 times its usual level. Add up to a minute for when the check happens to run. This confirms the rules do what they say through the real storage; it says nothing about whether the rules are the right ones, and it skips the check that reads the posts.

```bash
PYTHONPATH=. python evaluation/label.py     # recounts the verdicts (needs that recording in your database)
PYTHONPATH=. python evaluation/planted.py   # planted spikes; empties the test database
```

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
python -m pytest              # 283 tests, no internet needed (Redis and PostgreSQL tests are skipped if absent)
python -m pytest -m live      # 3 tests against the real sources
```

Test messages are made up in the real sources' shapes, so that no real person's words are stored in this repository.
