"""Felandel och spärr (``ontologi.verify_quality``)."""
from ontologi import status
from ontologi import verify_quality as q


def _drag(n: int, modell: str = "m", version: int = 1) -> list[dict]:
    return [{"observation_id": f"o{i}", "seed": "s", "model": modell,
             "verify_version": version} for i in range(n)]


def test_error_rate_counts_only_drawn_and_judged():
    statusar = {"o0": status.GODKAND, "o1": status.RATTAD, "o2": status.MASKINKONTROLLERAD,
                "o3": status.MASKINKONTROLLERAD, "o4": status.MASKINKONTROLLERAD,
                "annan": status.AVVISAD}
    rates = q.error_rates(_drag(5), statusar)
    assert rates == {("m", 1): {"bedomda": 2, "fel": 1, "andel": 0.5}}


def test_rejected_counts_as_error_and_duplicates_once():
    draws = _drag(2) + _drag(1)
    rates = q.error_rates(draws, {"o0": status.AVVISAD, "o1": status.GODKAND})
    assert rates[("m", 1)]["bedomda"] == 2
    assert rates[("m", 1)]["fel"] == 1


def test_blocked_needs_min_judged():
    assert q.blocked({("m", 1): {"bedomda": 19, "fel": 10, "andel": 0.5}}) == set()
    assert q.blocked({("m", 1): {"bedomda": 20, "fel": 1, "andel": 0.05}}) == {("m", 1)}
    assert q.blocked({("m", 1): {"bedomda": 20, "fel": 0, "andel": 0.0}}) == set()


def test_fetch_statuses_empty_makes_no_query():
    class Boom:
        def run(self, *a, **k):
            raise AssertionError("ingen fråga väntad")

    assert q.fetch_statuses(Boom(), []) == {}
