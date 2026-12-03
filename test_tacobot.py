import datetime as dt
import itertools
from collections import Counter

from tacobot import Config, Member, allocate, build_messages, message_cost


def ids(n):
    return [f"U{i:04d}" for i in range(n)]


def test_never_self_and_spends_budget():
    for n in range(2, 12):
        for budget in range(0, 9):
            for g in ids(n):
                a = allocate(ids(n), g, dt.date(2026, 12, 3), budget, 5)
                assert g not in a
                assert sum(a.values()) == budget


def test_everyone_receives_what_they_give():
    for n in range(2, 15):
        for day_off in range(10):
            day = dt.date(2026, 12, 1) + dt.timedelta(days=day_off)
            got = Counter()
            for g in ids(n):
                got.update(allocate(ids(n), g, day, 5, 5))
            assert all(got[i] == 5 for i in ids(n)), (n, day, got)


def test_pairs_even_out_over_n_minus_1_days():
    n = 7
    pair = Counter()
    for d in range(n - 1):
        day = dt.date(2026, 1, 1) + dt.timedelta(days=d)
        for g in ids(n):
            for r, c in allocate(ids(n), g, day, 5, 5).items():
                pair[(g, r)] += c
    vals = {pair[(a, b)] for a, b in itertools.permutations(ids(n), 2)}
    assert vals == {5}, vals


def test_messages_cost_exactly_the_allocation():
    cfg = Config("C1", "taco", 5, tuple(Member(i, i, "UTC", 5) for i in ids(3)), ("ty",))
    for budget in range(1, 9):
        a = allocate(ids(3), "U0000", dt.date(2026, 12, 3), budget, 5)
        msgs = build_messages(cfg, "U0000", a, dt.date(2026, 12, 3))
        assert sum(message_cost(m, "U0000", "taco") for m in msgs) == budget


def test_message_cost_rules():
    assert message_cost("<@UA> <@UB> great job :taco: :taco:", "UME", "taco") == 4
    assert message_cost("<@UA|alice> :taco:", "UME", "taco") == 1
    assert message_cost("no mention :taco:", "UME", "taco") == 0
    assert message_cost("<@UME> self :taco:", "UME", "taco") == 0
    assert message_cost("<@UA> no taco", "UME", "taco") == 0
