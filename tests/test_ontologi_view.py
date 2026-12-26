"""Rena vyfunktioner skyddar maskning, källor och statusgränser."""

from datetime import datetime


def rad(oid="a", **values):
    """En observation enligt läsmodulens kontrakt, med effektiv tid som efter
    ``queries.with_effective_times``."""
    start = values.get("tid_fran", "23:21")
    eff = {"tid_typ": "klockslag" if start else "saknas", "relation": None,
           "tid_eff_fran": start, "tid_eff_till": values.get("tid_till") or start,
           "tid_harledd": False, "harledning": None}
    return {
        "id": oid, "status": "ogranskad", "tid_fran": "23:21", "tid_till": None, **eff,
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


def test_contradictions_are_grouped_by_what_they_are_about():
    from ontologi.view import contradiction_groups

    def tid(oid, start, **kw):
        return {**rad(oid, stem=oid, **kw), "tid_fran": start, "tid_till": start}

    rows = {"a": tid("a", "23:30"), "b": tid("b", "23:21"), "c": tid("c", "23:25"),
            "gammal": tid("gammal", "23:40", status="inaktuell")}
    pairs = [{"a": a, "b": b, "slag": "tid", "skal": "Olika tider"}
             for a, b in (("a", "b"), ("b", "c"), ("a", "gammal"), ("a", "saknas"))]
    pairs.append({"a": "a", "b": "b", "slag": "plats", "skal": "214 meter"})

    time, place = contradiction_groups(pairs, rows)

    assert [r["id"] for r in time["rader"]] == ["b", "c", "a"]
    assert time["rubrik"] == "Skotten: 3 uppgifter om tiden, 23:21–23:30"
    assert place["rubrik"].startswith("Skotten: ") and place["skal"] == "214 meter"
    assert [r["id"] for r in place["rader"]] == ["a", "b"]


def test_contradiction_span_ends_with_the_latest_time():
    from ontologi.view import contradiction_groups

    def grupp(*tider):
        rows = {str(i): {**rad(str(i), stem=str(i)), "tid_fran": f, "tid_till": t}
                for i, (f, t) in enumerate(tider)}
        return contradiction_groups([{"a": "0", "b": "1", "slag": "tid", "skal": ""}], rows)[0]

    assert grupp(("23:10", "23:50"), ("23:20", "23:25"))["rubrik"].endswith("23:10–23:50")
    # Efter midnatt är senare än före.
    assert grupp(("23:10", "00:10"), ("23:20", "23:25"))["rubrik"].endswith("23:10–00:10")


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


def test_old_views_handle_relative_rows():
    from ontologi.config import load_config
    from ontologi.queries import with_effective_times
    from ontologi.view import geojson_features, time_window_rows, timeline_frame

    relativ = rad("r", tid_typ="relativ", tid_fran=None, tid_till=None,
                  relation={"riktning": "efter", "narhet": "strax", "ankare": "grand-slut"})
    utan = rad("u", tid_typ="relativ", tid_fran=None, tid_till=None, relation=None)
    rows = with_effective_times([relativ, utan], load_config())
    frame = timeline_frame(rows)
    assert [r["id"] for r in frame] == ["r"]
    assert frame[0]["start"] == datetime(1986, 2, 28, 23, 12)
    assert frame[0]["slut"] == datetime(1986, 2, 28, 23, 22)
    assert frame[0]["harledd"] is True
    assert frame[0]["tid_text"] == "23:12–23:22 (härledd)"
    assert [r["id"] for r in time_window_rows(rows, "23:20", "23:30")] == ["r"]
    assert time_window_rows(rows, "23:30", "23:40") == []
    points = [f for f in geojson_features(rows)["features"]
              if f["geometry"]["type"] == "Point"]
    assert len(points) == 1


def test_map_time_window_includes_overlapping_intervals_and_drops_timeless():
    from ontologi.view import time_window_rows

    rows = [rad(), rad("b", tid_fran="23:20", tid_till="23:24"),
            rad("c", tid_fran="23:25"), rad("d", tid_fran=None)]
    assert [r["id"] for r in time_window_rows(rows, "23:21", "23:22")] == ["a", "b"]


def test_witness_text_shows_name_source():
    from ontologi.view import witness_text

    def vittne(**v):
        return rad(vittne={"typ": "vittne", **v})

    assert witness_text(vittne(namn="Sixten Vallgren", namn_kalla="titel",
                               namn_ocr="Sixten Vallqren")) == (
        "Sixten Vallgren (ur titeln; OCR: Sixten Vallqren)")
    # Samma stavning på sidan eller ingen OCR-variant: ingen tilläggstext.
    assert witness_text(vittne(namn="Sixten Vallgren", namn_kalla="titel",
                               namn_ocr="Sixten Vallgren")) == "Sixten Vallgren"
    assert witness_text(vittne(namn="Sixten Vallgren", namn_kalla="titel",
                               namn_ocr=None)) == "Sixten Vallgren"
    assert witness_text(vittne(namn="Bo Hake", namn_kalla="sida")) == (
        "Bo Hake (namn ur OCR-text, ej bekräftat av titeln)")
    assert witness_text(vittne(namn=None, namn_kalla="okänd")) == "okänt vittne"
    # Maskerade vittnen är oförändrade.
    assert witness_text(rad(vittne={"typ": "maskad", "namn": "X", "namn_kalla": "sida",
                                    "kategori": "vittne"})) == "maskat vittne · vittne"


def test_timeline_marks_machine_checked_distinctly():
    from ontologi.view import timeline_frame

    rows = timeline_frame([rad("a"), rad("b", status="maskinkontrollerad"),
                           rad("c", status="godkänd"), rad("d", status="rättad")])
    markering = {r["id"]: r["markering"] for r in rows}
    assert markering["b"] == "maskinkontrollerad"
    assert markering["a"] == "ogranskad"
    assert markering["c"] == markering["d"] == "godkänd"
    assert len(set(markering.values())) == 3


def test_markering_never_marks_unexpected_status_as_human_approved():
    from ontologi.view import markering

    assert markering("avvisad") == markering("konstig") == markering("") == "ogranskad"
    assert markering("godkänd") == markering("rättad") == "godkänd"


def test_witness_text_shows_corrected_name_with_the_name_that_was_read():
    from ontologi.view import witness_text

    row = {"vittne": {"typ": "vittne", "namn": "Viktor Okman", "namn_kalla": "sida",
                      "namn_original": "Viktor Olan"}}
    assert witness_text(row) == "Viktor Okman (rättat; läst som: Viktor Olan)"


def test_witness_text_marks_uncertain_witness():
    from ontologi.view import witness_text

    row = {"vittne": {"typ": "vittne", "namn": "Viktor Olan", "namn_kalla": "sida", "osakert": True}}
    assert witness_text(row) == "Viktor Olan (osäkert vittne: titeln nämner någon annan)"
