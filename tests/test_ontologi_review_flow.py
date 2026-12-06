"""Tester för det rena granskningsflödet."""

from ontologi.review_flow import Summary, next_entry, next_step, summarize


def _s(**kw) -> Summary:
    base = dict(ogranskade=0, okontrollerade=0, maskinkontrollerade=0, i_ko=0,
                ej_stickprovade=0, sparrade=[])
    return Summary(**{**base, **kw})


def test_next_step_priorities():
    assert next_step(_s(okontrollerade=1, i_ko=2, ej_stickprovade=3)) == "förbered"
    assert next_step(_s(i_ko=2, ej_stickprovade=3)) == "granska"
    assert next_step(_s(ej_stickprovade=3)) == "kvalitet"
    assert next_step(_s()) == "klart"


def test_next_entry_skips_skipped_and_wraps_to_none():
    q = [{"observation_id": i} for i in "abcd"]
    assert next_entry(q, None, set()) == "a"
    assert next_entry(q, "a", {"b"}) == "c"
    assert next_entry(q, "c", {"d"}) is None
    assert next_entry(q, "gone", {"a"}) == "b"
    assert next_entry([], None, set()) is None


def test_summarize_counts():
    rows = [{"id": "1", "status": "ogranskad"}, {"id": "2", "status": "ogranskad"},
            {"id": "3", "status": "maskinkontrollerad"},
            {"id": "4", "status": "maskinkontrollerad"}]
    s = summarize(rows, {"1": {}}, [{"observation_id": "1"}],
                  [{"observation_id": "3"}], {("m", 3)})
    assert (s.ogranskade, s.okontrollerade, s.maskinkontrollerade) == (2, 1, 2)
    assert (s.i_ko, s.ej_stickprovade, s.sparrade) == (1, 1, [("m", 3)])


def test_summarize_ignores_verifications_of_older_version():
    rows = [{"id": "1", "status": "ogranskad"}, {"id": "2", "status": "ogranskad"}]
    verifs = {"1": {"verify_version": 1}, "2": {"verify_version": 2}}
    s = summarize(rows, verifs, [], [], set(), verify_version=2)
    assert s.okontrollerade == 1
    assert summarize(rows, verifs, [], [], set()).okontrollerade == 0
