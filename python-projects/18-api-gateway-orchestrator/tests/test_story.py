import asyncio

import pytest

from src.gateway.story import tell


@pytest.fixture(scope="module")
def lines():
    out = []
    asyncio.run(tell(out.append, rest_s=0.2))
    return [part for chunk in out for part in chunk.split("\n")]


def index(lines, start):
    return next(i for i, l in enumerate(lines) if l.startswith(start))


def test_the_story_tells_what_happened(lines):
    text = "\n".join(lines)
    assert "1. Everything healthy" in text and "answer from StayWell: cheapest" in text
    assert "answer from RoomFinder after StayWell failed" in text
    assert "StayWell: skipped, being left alone after repeated failures" in text
    assert "no answer: every service for 'hotel.search' failed" in text
    assert text.rstrip().endswith("or with the reason there was none.")


def test_the_breaker_opens_only_after_two_failed_questions(lines):
    skipped = [i for i, l in enumerate(lines) if "skipped" in l]
    assert len(skipped) == 1
    second, third = index(lines, "3. Asked again"), index(lines, "4. Asked a third time")
    assert third < skipped[0] < index(lines, "5. StayWell is fixed")
    assert not any("skipped" in l for l in lines[second:third])


def test_after_the_fix_and_a_rest_the_first_company_answers_again(lines):
    fixed, both = index(lines, "5. StayWell is fixed"), index(lines, "6. Both")
    assert any("StayWell: answered" in l for l in lines[fixed:both])
