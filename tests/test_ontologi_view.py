"""Rena vyfunktioner skyddar maskning, källor och statusgränser."""

from datetime import datetime


def rad(oid="a", **values):
    """En observation enligt läsmodulens kontrakt."""
    return {
        "id": oid, "status": "ogranskad", "tid_fran": "23:21", "tid_till": None,
        "handelse": {"id": "skotten", "namn": "Skotten", "ordning": 2},
        "vittne": {"typ": "maskad", "namn": "Får inte visas", "kategori": "vittne",
                   "roll": "på plats"},
        "plats": {"id": "plats", "namn": "Mordplatsen", "lat": 59.337, "lon": 18.063},
        "plats_ra": "Mordplatsen", "stem": "A", "sida": 3, "nr": "E1",
        "utdrag": "Hörde skott", "observerade": [], **values,
    }


def test_timeline_hides_masked_names_and_uses_real_datetimes():
    from ontologi.view import timeline_frame

    rows = timeline_frame([rad(), rad("b", tid_fran=None), rad("c", status="avvisad"),
                           rad("d", status="inaktuell")])
    assert len(rows) == 1
    assert rows[0]["start"] == rows[0]["slut"] == datetime(1986, 2, 28, 23, 21)
    assert rows[0]["vittne_text"].startswith("maskat vittne")
    assert "Får inte visas" not in str(rows)


def test_geojson_omits_missing_coordinates_time_and_inactive_rows():
    from ontologi.view import geojson_features

    data = geojson_features([rad(), rad("b", plats=None), rad("c", tid_fran=None),
                             rad("d", status="inaktuell")])
    points = [f for f in data["features"] if f["geometry"]["type"] == "Point"]
    assert len(points) == 1
    assert points[0]["geometry"]["coordinates"] == [18.063, 59.337]
    assert "Skotten" in points[0]["properties"]["popup"]
    assert "E1" in points[0]["properties"]["popup"]
    assert "3" in points[0]["properties"]["popup"]
    assert "Får inte visas" not in str(data)


def test_contradiction_cards_keep_both_sources_and_skip_stale_pairs():
    from ontologi.view import contradiction_cards

    rows = {"a": rad(), "b": rad("b", stem="B", sida=7, status="rättad"),
            "c": rad("c", status="inaktuell")}
    pairs = [{"a": "a", "b": b, "slag": "tid", "skal": "Olika tider"}
             for b in ("b", "c", "saknas")]
    cards = contradiction_cards(pairs, rows)
    assert len(cards) == 1
    assert cards[0]["a"]["stem"] == "A"
    assert cards[0]["b"]["sida"] == 7
    assert cards[0]["b"]["status"] == "rättad"
    assert cards[0]["a"]["utdrag"] == "Hörde skott"


def test_witness_groups_separates_name_only_and_merges_approved_links():
    from ontologi.view import witness_groups

    witnesses = [
        {"id": "v1", "namn": "Anna Andersson", "observation_ids": ["a"],
         "links": [{"id": "v3", "namn": "A Andersson", "status": "godkänd"}]},
        {"id": "v2", "namn": " anna  ANDERSSON ", "observation_ids": ["b"], "links": []},
        {"id": "v3", "namn": "A Andersson", "observation_ids": ["c"],
         "links": [{"id": "v4", "namn": "Bo", "status": "ogranskad"}]},
        {"id": "v4", "namn": "Bo", "observation_ids": ["d"], "links": []},
    ]
    groups = witness_groups(witnesses)
    assert sorted(g["observation_ids"] for g in groups) == [["a", "c"], ["b"], ["d"]]
    assert len({g["label"] for g in groups}) == len(groups)


def test_map_time_window_includes_overlapping_intervals_and_drops_timeless():
    from ontologi.view import time_window_rows

    rows = [rad(), rad("b", tid_fran="23:20", tid_till="23:24"),
            rad("c", tid_fran="23:25"), rad("d", tid_fran=None)]
    assert [r["id"] for r in time_window_rows(rows, "23:21", "23:22")] == ["a", "b"]
