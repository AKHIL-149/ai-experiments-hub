from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from src.connectors.base import ConnectorError
from src.connectors.ics import IcsCalendar

UTC = timezone.utc
FAR = int(datetime(2100, 1, 1, tzinfo=UTC).timestamp())


def ev(uid, *lines):
    return "\r\n".join(["BEGIN:VEVENT", f"UID:{uid}", *lines, "END:VEVENT"]) + "\r\n"


def cal(*events, header=""):
    return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + header + "".join(events) + "END:VCALENDAR\r\n"


def read(tmp_path, text, horizon=FAR, tz="UTC", **kw):
    p = tmp_path / "c.ics"
    p.write_text(text, encoding="utf-8")
    c = IcsCalendar(p, tz=tz, horizon=horizon, **kw)
    return list(c.read()), c


def ts(y, m, d, h=0, mi=0, tz=UTC):
    return int(datetime(y, m, d, h, mi, tzinfo=tz).timestamp())


def days(events, tz="UTC"):
    z = ZoneInfo(tz)
    return [datetime.fromtimestamp(e.start_ts, z).strftime("%Y-%m-%d %H:%M") for e in sorted(events, key=lambda e: e.start_ts)]


# ---------------------------------------------------------------- single events

def test_a_single_meeting(tmp_path):
    evs, c = read(tmp_path, cal(ev("u1", "SUMMARY:Design review", "DTSTART:20260302T100000Z", "DTEND:20260302T110000Z",
                                   "ATTENDEE:mailto:a@x.org", "ATTENDEE:mailto:b@x.org", "LOCATION:Room 4", "DESCRIPTION:agenda"),
                                header="X-WR-CALNAME:Work\r\n"))
    (e,) = evs
    assert (e.kind, e.ext_id, e.title, e.category, e.value) == ("meeting", "u1", "Design review", "Work", 2.0)
    assert e.start_ts == ts(2026, 3, 2, 10) and e.end_ts == ts(2026, 3, 2, 11)
    assert e.meta == {"attendees": 2, "recurring": False, "busy": True}


def test_calendar_name_falls_back_to_the_file_name(tmp_path):
    evs, _ = read(tmp_path, cal(ev("u1", "SUMMARY:x", "DTSTART:20260302T100000Z")))
    assert evs[0].category == "c"


def test_all_day_event_spans_midnight_to_midnight_in_local_time(tmp_path):
    evs, _ = read(tmp_path, cal(ev("h", "SUMMARY:Holiday", "DTSTART;VALUE=DATE:20260501", "DTEND;VALUE=DATE:20260502")), tz="Europe/Berlin")
    (e,) = evs
    berlin = ZoneInfo("Europe/Berlin")
    assert e.kind == "allday" and e.start_ts == ts(2026, 5, 1, tz=berlin) and e.end_ts == ts(2026, 5, 2, tz=berlin)


def test_all_day_without_end_lasts_one_day(tmp_path):
    (e,), _ = read(tmp_path, cal(ev("h", "SUMMARY:x", "DTSTART;VALUE=DATE:20260501")))
    assert e.end_ts - e.start_ts == 86400


@pytest.mark.parametrize("line,expected", [
    ("DTSTART;TZID=Europe/Berlin:20260115T090000", ts(2026, 1, 15, 8)),     # winter: UTC+1
    ("DTSTART;TZID=Europe/Berlin:20260715T090000", ts(2026, 7, 15, 7)),     # summer: UTC+2
    ("DTSTART;TZID=America/New_York:20260203T090000", ts(2026, 2, 3, 14)),  # UTC-5
    ("DTSTART:20260115T090000Z", ts(2026, 1, 15, 9)),
    ("DTSTART:20260115T090000", ts(2026, 1, 15, 8)),                        # floating: read in the calendar owner's zone (Berlin here)
])
def test_time_zones(tmp_path, line, expected):
    (e,), _ = read(tmp_path, cal(ev("u", "SUMMARY:x", line)), tz="Europe/Berlin")
    assert e.start_ts == expected


def test_unknown_time_zone_name_warns_and_uses_the_owners_zone(tmp_path):
    (e,), c = read(tmp_path, cal(ev("u", "SUMMARY:x", "DTSTART;TZID=Mars/Olympus:20260115T090000")), tz="Europe/Berlin")
    assert e.start_ts == ts(2026, 1, 15, 8)
    assert any("Mars/Olympus" in w for w in c.warnings)


def test_local_offset_is_recorded(tmp_path):
    evs, _ = read(tmp_path, cal(ev("a", "SUMMARY:x", "DTSTART:20260115T090000Z"), ev("b", "SUMMARY:x", "DTSTART:20260715T090000Z")), tz="Europe/Berlin")
    assert sorted(e.tz_offset_min for e in evs) == [60, 120]


@pytest.mark.parametrize("dur,seconds", [("PT45M", 2700), ("PT1H30M", 5400), ("P1D", 86400), ("P1W", 604800), ("PT30S", 30)])
def test_duration_instead_of_end(tmp_path, dur, seconds):
    (e,), _ = read(tmp_path, cal(ev("u", "SUMMARY:x", "DTSTART:20260302T100000Z", f"DURATION:{dur}")))
    assert e.end_ts - e.start_ts == seconds


def test_an_unreadable_end_keeps_the_meeting_without_an_end_time(tmp_path):
    (e,), _ = read(tmp_path, cal(ev("u", "SUMMARY:x", "DTSTART:20260302T100000Z", "DTEND:garbage")))
    assert e.start_ts == ts(2026, 3, 2, 10) and e.end_ts is None


def test_no_end_means_no_end_time_and_end_before_start_is_dropped(tmp_path):
    a, _ = read(tmp_path, cal(ev("u", "SUMMARY:x", "DTSTART:20260302T100000Z")))
    assert a[0].end_ts is None
    b, _ = read(tmp_path, cal(ev("u", "SUMMARY:x", "DTSTART:20260302T100000Z", "DTEND:20260302T090000Z")))
    assert b[0].end_ts is None


def test_long_lines_are_unfolded_and_escapes_undone(tmp_path):
    text = "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:u\r\nSUMMARY:Budget\\, plan\\; part\r\n  one of two\r\nDTSTART:20260302T100000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    (e,), _ = read(tmp_path, text)
    assert e.title == "Budget, plan; part one of two"


def test_reminders_inside_an_event_do_not_leak_into_it(tmp_path):
    text = cal(ev("u", "SUMMARY:Real title", "DTSTART:20260302T100000Z", "BEGIN:VALARM", "DESCRIPTION:ALARM-TEXT", "SUMMARY:alarm summary", "END:VALARM"))
    (e,), _ = read(tmp_path, text)
    assert e.title == "Real title"


def test_people_listed_in_a_reminder_are_not_attendees(tmp_path):
    text = cal(ev("u", "SUMMARY:x", "DTSTART:20260302T100000Z", "ATTENDEE:mailto:real@x.org", "BEGIN:VALARM", "ATTENDEE:mailto:alarm@x.org", "END:VALARM"))
    (e,), _ = read(tmp_path, text)
    assert e.value == 1.0


def test_cancelled_events_are_skipped(tmp_path):
    evs, c = read(tmp_path, cal(ev("u", "SUMMARY:x", "DTSTART:20260302T100000Z", "STATUS:CANCELLED")))
    assert evs == [] and c.skip_reasons["cancelled"] == 1


def test_free_time_is_marked_not_busy(tmp_path):
    (e,), _ = read(tmp_path, cal(ev("u", "SUMMARY:x", "DTSTART:20260302T100000Z", "TRANSP:TRANSPARENT")))
    assert e.meta["busy"] is False


def test_titles_can_be_left_out(tmp_path):
    (e,), _ = read(tmp_path, cal(ev("u", "SUMMARY:Therapy", "DTSTART:20260302T100000Z")), keep_titles=False)
    assert e.title is None


def test_event_without_a_start_or_with_a_garbled_one_is_skipped(tmp_path):
    evs, c = read(tmp_path, cal(ev("a", "SUMMARY:x"), ev("b", "SUMMARY:x", "DTSTART:garbage")))
    assert evs == [] and c.skip_reasons["event without a readable start"] == 2


def test_event_without_uid_still_gets_a_stable_id(tmp_path):
    text = cal("BEGIN:VEVENT\r\nSUMMARY:x\r\nDTSTART:20260302T100000Z\r\nEND:VEVENT\r\n")
    a, _ = read(tmp_path, text)
    b, _ = read(tmp_path, text)
    assert a[0].ext_id == b[0].ext_id and a[0].ext_id.startswith("noid-")


def test_two_events_with_the_same_uid_keep_the_first(tmp_path):
    evs, c = read(tmp_path, cal(ev("u", "SUMMARY:first", "DTSTART:20260302T100000Z"), ev("u", "SUMMARY:second", "DTSTART:20260303T100000Z")))
    assert [e.title for e in evs] == ["first"] and c.skip_reasons["duplicate event id"] == 1


# ---------------------------------------------------------------- repeating events

def rule(tmp_path, rrule, start="20260302T090000Z", horizon=FAR, extra=(), tz="UTC", dtstart=None):
    line = dtstart or f"DTSTART:{start}"
    evs, c = read(tmp_path, cal(ev("r", "SUMMARY:x", line, f"DTEND:{start[:8]}T093000Z" if not dtstart else "DURATION:PT30M", f"RRULE:{rrule}", *extra)), horizon=horizon, tz=tz)
    return days(evs, tz), c


def test_daily_count(tmp_path):
    got, _ = rule(tmp_path, "FREQ=DAILY;COUNT=3")
    assert got == ["2026-03-02 09:00", "2026-03-03 09:00", "2026-03-04 09:00"]


def test_daily_interval_until(tmp_path):
    got, _ = rule(tmp_path, "FREQ=DAILY;INTERVAL=2;UNTIL=20260308T235959Z")
    assert got == ["2026-03-02 09:00", "2026-03-04 09:00", "2026-03-06 09:00", "2026-03-08 09:00"]


def test_until_as_a_plain_date_includes_that_day(tmp_path):
    got, _ = rule(tmp_path, "FREQ=DAILY;UNTIL=20260304")
    assert got[-1] == "2026-03-04 09:00" and len(got) == 3


def test_weekly_by_day_starting_on_a_monday(tmp_path):
    got, _ = rule(tmp_path, "FREQ=WEEKLY;BYDAY=MO,WE,FR;COUNT=5")
    assert got == ["2026-03-02 09:00", "2026-03-04 09:00", "2026-03-06 09:00", "2026-03-09 09:00", "2026-03-11 09:00"]


def test_weekly_by_day_never_includes_days_before_the_start(tmp_path):
    got, _ = rule(tmp_path, "FREQ=WEEKLY;BYDAY=MO,WE,FR;COUNT=3", start="20260303T090000Z")      # starts on a Tuesday
    assert got == ["2026-03-04 09:00", "2026-03-06 09:00", "2026-03-09 09:00"]


def test_weekly_without_by_day_uses_the_start_weekday_and_interval(tmp_path):
    got, _ = rule(tmp_path, "FREQ=WEEKLY;INTERVAL=2;COUNT=3")
    assert got == ["2026-03-02 09:00", "2026-03-16 09:00", "2026-03-30 09:00"]


def test_monthly_on_the_31st_skips_short_months(tmp_path):
    got, _ = rule(tmp_path, "FREQ=MONTHLY;COUNT=4", start="20260131T090000Z")
    assert got == ["2026-01-31 09:00", "2026-03-31 09:00", "2026-05-31 09:00", "2026-07-31 09:00"]


def test_monthly_second_tuesday(tmp_path):
    got, _ = rule(tmp_path, "FREQ=MONTHLY;BYDAY=2TU;COUNT=3", start="20260113T090000Z")
    assert got == ["2026-01-13 09:00", "2026-02-10 09:00", "2026-03-10 09:00"]


def test_monthly_last_friday(tmp_path):
    got, _ = rule(tmp_path, "FREQ=MONTHLY;BYDAY=-1FR;COUNT=3", start="20260130T090000Z")
    assert got == ["2026-01-30 09:00", "2026-02-27 09:00", "2026-03-27 09:00"]


def test_monthly_by_month_day_list_including_a_negative_one(tmp_path):
    got, _ = rule(tmp_path, "FREQ=MONTHLY;BYMONTHDAY=1,-1;COUNT=4", start="20260101T090000Z")
    assert got == ["2026-01-01 09:00", "2026-01-31 09:00", "2026-02-01 09:00", "2026-02-28 09:00"]


def test_yearly(tmp_path):
    got, _ = rule(tmp_path, "FREQ=YEARLY;COUNT=3", start="20240229T090000Z")        # leap day: only leap years
    assert got == ["2024-02-29 09:00", "2028-02-29 09:00", "2032-02-29 09:00"]


def test_repeats_stop_at_the_horizon(tmp_path):
    got, _ = rule(tmp_path, "FREQ=DAILY", horizon=ts(2026, 3, 5, 12))
    assert got[-1] == "2026-03-05 09:00" and len(got) == 4


def test_count_includes_the_excluded_days(tmp_path):
    got, c = rule(tmp_path, "FREQ=DAILY;COUNT=4", extra=["EXDATE:20260303T090000Z"])
    assert got == ["2026-03-02 09:00", "2026-03-04 09:00", "2026-03-05 09:00"]
    assert c.skip_reasons["excluded repeat (EXDATE)"] == 1


def test_exdate_by_whole_day_and_several_values(tmp_path):
    got, _ = rule(tmp_path, "FREQ=DAILY;COUNT=5", extra=["EXDATE;VALUE=DATE:20260303", "EXDATE:20260305T090000Z,20260306T090000Z"])
    assert got == ["2026-03-02 09:00", "2026-03-04 09:00"]


def test_a_moved_instance_replaces_the_original_and_keeps_its_identity(tmp_path):
    master = ev("s", "SUMMARY:Standup", "DTSTART:20260302T090000Z", "DTEND:20260302T091500Z", "RRULE:FREQ=DAILY;COUNT=3")
    moved = ev("s", "SUMMARY:Standup", "RECURRENCE-ID:20260303T090000Z", "DTSTART:20260303T140000Z", "DTEND:20260303T141500Z")
    evs, _ = read(tmp_path, cal(master, moved))
    assert days(evs) == ["2026-03-02 09:00", "2026-03-03 14:00", "2026-03-04 09:00"]
    assert sorted(e.ext_id for e in evs)[1] == f"s|{ts(2026, 3, 3, 9)}"


def test_a_cancelled_override_removes_just_that_day(tmp_path):
    master = ev("s", "SUMMARY:S", "DTSTART:20260302T090000Z", "DTEND:20260302T091500Z", "RRULE:FREQ=DAILY;COUNT=3")
    gone = ev("s", "SUMMARY:S", "RECURRENCE-ID:20260303T090000Z", "DTSTART:20260303T090000Z", "STATUS:CANCELLED")
    evs, _ = read(tmp_path, cal(master, gone))
    assert days(evs) == ["2026-03-02 09:00", "2026-03-04 09:00"]


def test_an_override_whose_series_is_missing_is_kept_as_a_single_event(tmp_path):
    only = ev("s", "SUMMARY:S", "RECURRENCE-ID:20260303T090000Z", "DTSTART:20260303T140000Z", "DTEND:20260303T141500Z")
    evs, _ = read(tmp_path, cal(only))
    assert days(evs) == ["2026-03-03 14:00"]


def test_repeats_keep_the_wall_clock_time_across_the_clock_change(tmp_path):
    # Europe/Berlin moves to summer time on 2026-03-29: 09:00 stays 09:00 locally, so UTC moves from 08:00 to 07:00
    evs, _ = read(tmp_path, cal(ev("d", "SUMMARY:x", "DTSTART;TZID=Europe/Berlin:20260323T090000", "DTEND;TZID=Europe/Berlin:20260323T093000",
                                   "RRULE:FREQ=WEEKLY;COUNT=3")), tz="Europe/Berlin")
    assert sorted(e.start_ts for e in evs) == [ts(2026, 3, 23, 8), ts(2026, 3, 30, 7), ts(2026, 4, 6, 7)]
    assert sorted(e.tz_offset_min for e in evs) == [60, 120, 120]


def test_length_of_a_repeating_event_is_kept(tmp_path):
    evs, _ = read(tmp_path, cal(ev("r", "SUMMARY:x", "DTSTART:20260302T090000Z", "DTEND:20260302T103000Z", "RRULE:FREQ=DAILY;COUNT=2")))
    assert {e.end_ts - e.start_ts for e in evs} == {5400}


def test_rules_that_are_not_understood_keep_one_day_and_say_so(tmp_path):
    got, c = rule(tmp_path, "FREQ=MONTHLY;BYDAY=MO,TU;BYSETPOS=-1")
    assert got == ["2026-03-02 09:00"]
    assert any("BYSETPOS" in w and "only its first day" in w for w in c.warnings)


def test_unlimited_repeats_are_cut_with_a_warning(tmp_path):
    got, c = rule(tmp_path, "FREQ=DAILY")
    assert len(got) == 20000 and any("cut after 20000" in w for w in c.warnings)


def test_a_series_starting_after_the_horizon_is_kept_as_its_first_day(tmp_path):
    got, _ = rule(tmp_path, "FREQ=DAILY;COUNT=5", horizon=ts(2026, 1, 1))
    assert got == ["2026-03-02 09:00"]


def test_recurring_instances_are_flagged_and_have_distinct_ids(tmp_path):
    evs, _ = read(tmp_path, cal(ev("r", "SUMMARY:x", "DTSTART:20260302T090000Z", "RRULE:FREQ=DAILY;COUNT=3")))
    assert all(e.meta["recurring"] for e in evs) and len({e.ext_id for e in evs}) == 3


# ---------------------------------------------------------------- bad input

def test_not_a_calendar_and_missing_file(tmp_path):
    p = tmp_path / "x.ics"
    p.write_text("hello")
    with pytest.raises(ConnectorError, match="not a calendar"):
        list(IcsCalendar(p).read())
    with pytest.raises(ConnectorError, match="no such file"):
        list(IcsCalendar(tmp_path / "nope.ics").read())
