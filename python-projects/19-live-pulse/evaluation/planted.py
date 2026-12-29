"""Plants made-up spikes and asks the real detector, minute by minute, when it first sees each.

Uses the test database (emptied first). The planted word is two words long, so the check that reads posts,
which needs real posts, does not apply to it. Times assume one check a minute and nothing running behind.
"""
from datetime import datetime, timezone

from psycopg2.extras import execute_values

from src.store import Store
from src.topics import MIN_PEOPLE

TERM = "planted comet"
T = 1_800_000_000           # when the spike starts, a whole minute
HISTORY = 120               # minutes listened to before it


def put(cur, minute: int, people: int) -> None:
    stamp = datetime.fromtimestamp(minute, tz=timezone.utc)
    cur.execute("INSERT INTO coverage VALUES ('bluesky', %s, 60)", (stamp,))
    cur.execute("INSERT INTO topic_minutes VALUES ('bluesky', %s)", (stamp,))
    if people >= MIN_PEOPLE["bluesky"]:          # as when recording: a lone mention is not saved
        execute_values(cur, "INSERT INTO topic_counts VALUES %s", [("bluesky", stamp, TERM, people, 0, 0.0, 0, 0)])


def minutes_to_alert(store: Store, usual: int, rate: int, give_up: int = 15) -> int | None:
    with store.db, store.db.cursor() as cur:
        cur.execute("TRUNCATE minute_counts, coverage, positions, minute_mood, topic_counts, topic_minutes, alerts, watches")
        for ago in range(HISTORY, 0, -1):
            put(cur, T - ago * 60, usual)
    for n in range(1, give_up + 1):
        with store.db, store.db.cursor() as cur:
            put(cur, T + (n - 1) * 60, rate)
        if any(c.kind == "spike" for c in store.candidates(T + n * 60)):
            return n
    return None


def main() -> None:
    store = Store("dbname=live_pulse_test")
    rates = [3, 4, 5, 8, 16, 32, 64]
    print("Minutes from the start of a spike to its alert. Mentions are different people a minute.")
    print("usual \\ new  " + "".join(f"{r:>7}" for r in rates))
    for usual in (0, 2, 4, 8):
        got = [minutes_to_alert(store, usual, rate) for rate in rates]
        print(f"{usual:>11}  " + "".join(f"{'never' if g is None else g:>7}" for g in got))
    store.close()


if __name__ == "__main__":
    main()
