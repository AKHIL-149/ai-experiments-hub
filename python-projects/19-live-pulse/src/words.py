"""What a piece of text is about, and whether it sounds positive or negative. No model, no network."""
from __future__ import annotations

import re

from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

_ANALYZER = SentimentIntensityAnalyzer()
POSITIVE, NEGATIVE = 0.05, -0.05          # VADER's own suggested cut-offs
MAX_TERMS = 15
MAX_HASHTAGS = 6       # more than this is a post fishing for attention: none of its words are counted
IN_NAMES = {"new", "old", "great", "little", "long", "best"}     # filler on their own, part of a name in "New York"

STOP = frozenset("""
a about above after again against all almost also am an and any anyone anything are aren't around as at away back be
because been before being below best better between big both but by came can can't cannot come comes could couldn't
day days did didn't do does doesn't doing don't done down during each else even ever every everyone everything feel
feels few find first for from further get gets getting give go goes going gone good got gotta great had hadn't happy
has hasn't have haven't having he he's her here here's hers herself him himself his how how's i i'd i'll i'm i've if
in into is isn't it it's its itself just keep know known knows last least less let let's life like liked likes little
live lol long look looking looks lot love loved made make makes making man many may maybe me mean might mine more most
much must my myself need needs never new news next nice no nobody none nor not nothing now of off often oh ok okay old
on once one only or other others ought our ours ourselves out over own part people person please post put quite rather
read really right said same saw say says see seem seems seen she she's should shouldn't show since so some someone
something sometimes soon still such sure take takes tell than thank thanks that that's the their theirs them themselves
then there there's these they they'd they'll they're they've thing things think this those though thought three through
time times to today together told tomorrow tonight too took try trying two under until up upon us use used using very
via video want wants was wasn't way we we'd we'll we're we've week well went were weren't what what's when when's where
where's whether which while who who's whom whose why why's will with without won't work world would wouldn't wow yeah
year years yes yesterday yet you you'd you'll you're you've your yours yourself yourselves
says watch live latest update updates report reports amid monday tuesday wednesday thursday friday saturday sunday
january february march april june july august september october november december morning night evening
absolutely actual actually agree ago ain't almost alone along already alright although always amazing another anyway
anymore awesome awful bad bro bruh care case change check comment cool course crazy cute damn dear definitely different
dude either else's enjoy enough entire especially exactly excited fact fair fan fans far fine finally follow forward
friend friends full fun funny glad goodness gonna gorgeous gotten guess guy guys haha half hand happen happened happens
hard hate head hear heard heart hell hello help hey hi hmm hold home honestly hope hopefully hour hours huge idea
important instead interesting kind kinda lady late later learn leave left lmao lucky mad main makes mean means meet
mind miss moment month months move nah near nearly needed nope perfect perhaps pic pics picture place play point
pretty probably problem question quick quite rather ready real reason remember rest run sad send sense set share short
side sit sleep small sometimes sorry sort special start started starting stay stop story stuff suppose sweet talk tbh
tell terrible thank there's thinking though tired top total totally true truly trust turn understand unless wait
waiting wanna watch watching way weird welcome whatever whole wife win wish wonder wonderful word words worse worst
wrong yall yay yep y'all
bit dec end jan feb apr jun jul aug sep sept oct nov
youtu youtube bluesky bsky gif lmfao omg imo idk thx pls
among amongst beyond simply largely taken felt telling starts plz
ass asshole bitch bullshit crap dick fuck fucked fucker fucking fucks motherfucker piss shit shitty wtf
""".split())

# links (with or without http), web addresses and @handles
_NOISE = re.compile(r"https?://\S+|www\.\S+|\b[\w\-]+(?:\.[\w\-]+)*\.[a-z]{2,6}/\S*|\b\S+\.(?:com|net|org|social|co|io|be|tv|uk|app|news)\b\S*|@[\w.\-]+", re.I)
_HASHTAG = re.compile(r"#(\w{2,40})")
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")
_NAME = re.compile(r"\b[A-Z][\w'’\-]+(?:\s+(?:of\s+|de\s+)?[A-Z][\w'’\-]+){1,3}")


# Unmistakably adult words, seen in recruitment spam sent from many accounts. A blunt list: new spam will get past it.
_ADULT = re.compile(r"\b(?:bdsm|nsfw|porn|porno|onlyfans|xxx|nude|nudes|horny|blowjob|milf|hentai|fetish|sex)\b"
                    r"|야방|펨섭|섹스|섹트|섹블|섹파|신생방|야단라|친목방|조건만남|변태", re.I)


def unwanted(source: str, text: str) -> bool:
    """A Bluesky post to leave out of topics: adult, or stuffed with hashtags. News is never dropped this way."""
    return source == "bluesky" and (len(_HASHTAG.findall(text)) > MAX_HASHTAGS or bool(_ADULT.search(text)))


def terms(source: str, lang: str, text: str) -> list[str]:
    """The topics a message mentions, each once, lower case.

    A Wikipedia title is one topic as it stands. Elsewhere: hashtags in any language, and for English also
    names written with capitals ("New York") and the words that are not everyday ones.
    """
    if source == "wikipedia":
        title = re.sub(r"\s*\([^)]*\)$", "", text).strip().lower()
        return [title] if len(title) >= 3 else []
    clean = _NOISE.sub(" ", text).replace("’", "'")
    if unwanted(source, text):
        return []
    tags = _HASHTAG.findall(clean)
    found = [t.lower() for t in tags if not t.isdigit()]
    if lang in ("en", "?"):
        clean = _HASHTAG.sub(" ", clean)
        for name in _NAME.findall(clean):
            words = name.split()
            while words and words[0].lower() in STOP - IN_NAMES:
                words.pop(0)
            while words and words[-1].lower() in STOP - IN_NAMES:
                words.pop()
            if len(words) > 1:
                found.append(" ".join(words).lower())
        for word in _WORD.findall(clean):
            w = word.lower()
            if w.endswith("'s"):
                w = w[:-2]
            if len(w) >= 3 and w not in STOP and len(w) <= 40:
                found.append(w)
    return list(dict.fromkeys(found))[:MAX_TERMS]


def mood(source: str, lang: str, text: str) -> float | None:
    """-1 (very negative) to 1 (very positive), or None where it cannot be judged: VADER only knows English,
    and a Wikipedia page title expresses no feeling."""
    if source == "wikipedia" or lang not in ("en", "?"):
        return None
    return _ANALYZER.polarity_scores(text)["compound"]
