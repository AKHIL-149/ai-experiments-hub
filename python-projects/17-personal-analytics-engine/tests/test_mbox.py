import mailbox
from email.message import EmailMessage

import pytest

from src.connectors.base import ConnectorError
from src.connectors.mbox import MailArchive

ME = "me@example.org"


def msg(frm, to, subject="Hello", date="Mon, 02 Mar 2026 10:00:00 +0100", mid="a1@x", cc=None, refs=None, in_reply=None, extra=None, body="BODY-CANARY"):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, to, subject
    if date:
        m["Date"] = date
    if mid:
        m["Message-ID"] = f"<{mid}>"
    if cc:
        m["Cc"] = cc
    if in_reply:
        m["In-Reply-To"] = f"<{in_reply}>"
    if refs:
        m["References"] = " ".join(f"<{r}>" for r in refs)
    for k, v in (extra or {}).items():
        m[k] = v
    m.set_content(body)
    return m


def read(tmp_path, *messages, me=(ME,), **kw):
    p = tmp_path / "m.mbox"
    if p.exists():
        p.unlink()
    box = mailbox.mbox(str(p))
    for m in messages:
        box.add(m)
    box.flush()
    box.close()
    c = MailArchive(p, me=list(me), **kw)
    return list(c.read()), c


def test_received_message(tmp_path):
    (e,), _ = read(tmp_path, msg("Lena <lena@Acme.Example.com>", ME, "Report"))
    assert (e.kind, e.title, e.category, e.value) == ("email_received", "Report", "acme.example.com", 1.0)
    assert e.start_ts == 1772442000 and e.tz_offset_min == 60          # 10:00 +0100 = 09:00 UTC


def test_sent_message_counts_everyone_it_went_to(tmp_path):
    (e,), _ = read(tmp_path, msg(ME, "a@one.org, b@two.org", cc="c@three.org"))
    assert e.kind == "email_sent" and e.value == 3.0 and e.category == "one.org"


def test_my_address_is_matched_in_any_case_and_among_several(tmp_path):
    (a,), _ = read(tmp_path, msg("Me <ME@Example.ORG>", "x@y.org"))
    (b,), _ = read(tmp_path, msg("Me <old@oldjob.org>", "x@y.org"), me=[ME, "old@oldjob.org"])
    assert a.kind == b.kind == "email_sent"


def test_my_address_may_be_given_in_any_case(tmp_path):
    (e,), _ = read(tmp_path, msg("me@example.org", "x@y.org"), me=["Me@Example.ORG"])
    assert e.kind == "email_sent"


def test_no_address_is_stored_anywhere(tmp_path):
    (e,), _ = read(tmp_path, msg("Lena <lena@acme.example.com>", ME, cc="boss@acme.example.com", subject="Hi"))
    assert "@" not in repr(e).replace("@x", "")        # only the domain survives; the opaque ids contain no addresses


def test_subjects_can_be_left_out(tmp_path):
    (e,), _ = read(tmp_path, msg("a@b.org", ME, "Diagnosis results"), keep_subjects=False)
    assert e.title is None


def test_reply_and_thread_ids_link_a_conversation(tmp_path):
    root = msg("a@b.org", ME, "Plan", mid="root@x")
    r1 = msg(ME, "a@b.org", "Re: Plan", mid="r1@x", in_reply="root@x", refs=["root@x"], date="Mon, 02 Mar 2026 11:00:00 +0100")
    r2 = msg("a@b.org", ME, "Re: Plan", mid="r2@x", in_reply="r1@x", refs=["root@x", "r1@x"], date="Mon, 02 Mar 2026 12:00:00 +0100")
    other = msg("c@d.org", ME, "Different", mid="other@x")
    evs, _ = read(tmp_path, root, r1, r2, other)
    by = {e.title + e.kind: e for e in evs}
    threads = {e.meta["thread"] for e in evs if e.title != "Different"}
    assert len(threads) == 1 and by["Differentemail_received"].meta["thread"] not in threads
    assert [e.meta["reply"] for e in evs] == [False, True, True, False]


def test_a_re_subject_without_headers_still_counts_as_a_reply(tmp_path):
    (e,), _ = read(tmp_path, msg("a@b.org", ME, "RE: lunch", mid=None))
    assert e.meta["reply"] is True


def test_newsletters_are_marked_bulk(tmp_path):
    a, _ = read(tmp_path, msg("n@shop.com", ME, extra={"List-Unsubscribe": "<mailto:u@shop.com>"}))
    b, _ = read(tmp_path, msg("n@shop.com", ME, extra={"Precedence": "bulk"}))
    c, _ = read(tmp_path, msg("friend@x.org", ME))
    assert a[0].meta["bulk"] and b[0].meta["bulk"] and not c[0].meta["bulk"]


def test_time_zone_comes_from_the_date_header(tmp_path):
    (e,), _ = read(tmp_path, msg("a@b.org", ME, date="Mon, 02 Mar 2026 10:00:00 +0530"))
    assert e.tz_offset_min == 330 and e.start_ts == 1772425800      # 10:00 +0530 = 04:30 UTC


def test_missing_or_garbled_dates_are_skipped_and_counted(tmp_path):
    evs, c = read(tmp_path, msg("a@b.org", ME, date=None), msg("a@b.org", ME, date="not a date", mid="b@x"), msg("a@b.org", ME, mid="c@x"))
    assert len(evs) == 1 and c.skip_reasons["no readable Date header"] == 2


def test_ids_are_stable_and_hide_the_message_id(tmp_path):
    a, _ = read(tmp_path, msg("a@b.org", ME, mid="abc123@mail.example"))
    b, _ = read(tmp_path, msg("a@b.org", ME, mid="abc123@mail.example"))
    assert a[0].ext_id == b[0].ext_id and "abc123" not in a[0].ext_id


def test_message_without_an_id_gets_a_deterministic_one(tmp_path):
    a, _ = read(tmp_path, msg("a@b.org", ME, mid=None))
    b, _ = read(tmp_path, msg("a@b.org", ME, mid=None))
    assert a[0].ext_id == b[0].ext_id


def test_bodies_are_never_read(tmp_path):
    huge = "BODY-CANARY " * 200000
    (e,), _ = read(tmp_path, msg("a@b.org", ME, body=huge))
    assert "BODY-CANARY" not in repr(e)


def test_you_must_say_which_addresses_are_yours(tmp_path):
    with pytest.raises(ConnectorError, match="your own addresses"):
        MailArchive(tmp_path / "x", me=[])
    with pytest.raises(ConnectorError, match="your own addresses"):
        MailArchive(tmp_path / "x", me=["  "])


def test_missing_file_and_empty_mailbox(tmp_path):
    with pytest.raises(ConnectorError, match="no such file"):
        list(MailArchive(tmp_path / "nope", me=[ME]).read())
    empty = tmp_path / "e.mbox"
    empty.write_text("")
    assert list(MailArchive(empty, me=[ME]).read()) == []
