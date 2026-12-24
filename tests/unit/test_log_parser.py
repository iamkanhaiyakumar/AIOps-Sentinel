import time

import pytest

from services.log_parser import MAX_TOKENS, Pattern, PatternSet, tokenize


def templates(messages, level="info"):
    found = PatternSet()
    for message in messages:
        found.assign("Users", level, message, 1)
    return {pattern.template: pattern.count for pattern in found.changed()}


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("took 1820ms for 12.5%", "took <num>ms for <num>%"),
        ("iar 00544988 dear 0245a7e0", "iar <hex> dear <hex>"),
        ("order 12345678 of 0123456789", "order <num> of <num>"),
        ("block blk_-695229586 from /10.250.19.102:54106", "block blk_<num> from /<ip>"),
        (
            "id 550e8400-e29b-41d4-a716-446655440000 at 2026-12-24T10:00:01.123Z",
            "id <id> at <time>",
        ),
        ('mail a.b@example.com said "hello there"', "mail <email> said <text>"),
        ("commit deadbeef01 at 0xFF", "commit <hex> at <hex>"),
        ("  spaces\tand\nlines ", "spaces and lines"),
        ("a facade of words", "a facade of words"),
    ],
)
def test_values_are_masked(message, expected):
    assert " ".join(tokenize(message)) == expected


def test_similar_messages_share_a_pattern():
    names = ("alice", "bob", "carol")
    assert templates(f"user {name} logged in" for name in names) == {"user <*> logged in": 3}


def test_different_outcomes_stay_apart():
    # Merging these would hide the failure.
    assert templates(["job started", "job failed", "job 7 failed", "job 8 failed"]) == {
        "job started": 1,
        "job failed": 1,
        "job <num> failed": 2,
    }


def test_patterns_do_not_widen_without_limit():
    messages = [f"a b c d e f g {x} {y} {z}" for x in "pq" for y in "rs" for z in "tu"]
    found = templates([*messages, "z y x w v u t s r q"])
    assert found == {"a b c d e f g <*> <*> <*>": 8, "z y x w v u t s r q": 1}


def test_service_and_level_separate_patterns():
    found = PatternSet()
    first = found.assign("Users", "info", "work done", 5)
    assert found.assign("Payments", "info", "work done", 5) is not first
    assert found.assign("Users", "error", "work done", 5) is not first
    assert found.assign("Users", "info", "work done", 3) is first
    assert (first.count, first.first, first.last) == (2, 3, 5)


def test_a_saved_pattern_continues():
    saved = Pattern("Users", "info", "user <*> logged in".split(), 3, 1, 1, id=9)
    found = PatternSet([saved])
    assert found.assign("Users", "info", "user dave logged in", 2).id == 9
    assert saved.count == 4


def test_long_and_hostile_messages_are_bounded():
    assert len(tokenize("word " * 400)) == MAX_TOKENS
    hostile = (
        "a@" * 1000,
        "1" * 2000,
        "a.b-" * 500,
        '"' + "x" * 1999,
        "abcdef" * 333,
        "1.1." * 500,
    )
    for message in hostile:
        started = time.perf_counter()
        tokenize(message)
        assert time.perf_counter() - started < 0.25
