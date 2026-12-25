"""Rätta vittnesnamn och byta vittne; grafen bara via testfixturen."""
from __future__ import annotations

import json

import pytest

from ontologi import backup, titelnamn, vittnen
from ontologi.load_graph import (
    _MARKERA_INAKTUELLA_CYPHER,
    _STADA_VITTNEN_CYPHER,
    _TA_BORT_OGRANSKADE_CYPHER,
    _VITTNE_CYPHER,
)
from ontologi.status import OMEXTRAHERBARA, lista

ALMSATER = "426 — Samtliga förhör och handlingar gällande vittnet Christopher Almsäter"


@pytest.mark.parametrize("titel,person", [
    ("Samtliga förhör och handlingar gällande vittnet Christopher Almsäter", "Christopher Almsäter"),
    ("EAE 9773-4 Christoffer Alms ter", "Christoffer Alms"),
    ("1330 Förhör med Roland Bergström", "Roland Bergström"),
    ("SKANDIA-vittnesförhör-Anna-Lisa-Gahn", "Anna Lisa Gahn"),
    ("Vittnet Wiklund (Tunnelgatan) Fotokonfrontation", "Wiklund"),
    ("Trafikvakt Birgit Dahlström(-) på Snickarbacken", "Birgit Dahlström"),
    ("Klas Gedda (880826)", "Klas Gedda"),
    ("Per_Vallin", "Per Vallin"),
    ("Buss 43", None),
    ("PM Per Häggström Skandia EA 9982-B och EA 9982-D", None),
    ("walkie-talkie-observation-Sveavägen-Adolf-Fredrik-kyrkogård", None),
    ("Två män på mordplatsen", None),
    ("", None),
    (None, None),
])
def test_titelperson(titel, person):
    assert titelnamn.titelperson(titel) == person


@pytest.mark.parametrize("namn,titel,avviker", [
    ("Anders Elan", "Samtliga förhör och handlingar gällande vittnet Christopher Almsäter", True),
    ("Anders Elan", "EAE 9773-4 Christoffer Alms ter", True),
    ("Stig", "1330 Förhör med Roland Bergström", True),
    ("Anders", "EAE 9773-5 Anders Ekman", False),
    ("Gehn, Anna Lisa", "SKANDIA-vittnesförhör-Anna-Lisa-Gahn", False),
    ("Samsson, Gerhard", "Vittnet Samson (Regeringsgatan)", False),
    ("Viklund", "Vittnet Wiklund (Tunnelgatan)", False),
    ("Jeppsson", "Alla förhör med Lars Jeppson 86-03-04", False),
    ("Peter", "Buss 43", False),
])
def test_avviker_fran_titeln(namn, titel, avviker):
    assert titelnamn.avviker_fran_titeln(namn, titel) is avviker


@pytest.mark.parametrize("namn", ["", "  ", "[MASKAD]", "NN", "okänd", "Bo[MASKAD]", "123", "x" * 101, None])
def test_ogiltigt_namn_nar_aldrig_databasen(namn):
    with pytest.raises(ValueError):
        vittnen.rename_witness(None, "v", namn)
    if namn is not None:
        with pytest.raises(ValueError):
            vittnen.change_witness(None, ["o"], namn=namn)


@pytest.fixture
def graf(neo4j_session):
    neo4j_session.run("""
        CREATE (s:Sida {id:$stem+'#2', stem:$stem, sida:2})
        CREATE (v:Vittne {id:$stem+'#anders elan', namn:'Anders Elan', namn_norm:'anders elan',
                          stem:$stem, namn_kalla:'sida', initialer:false})
        CREATE (m:MaskadUppgift {id:'om#m', stem:$stem})
        WITH s, v, m
        UNWIND ['o1','o2','om','gammal'] AS i
        CREATE (o:Observation {id:i, stem:$stem, sida:2, extraktion_hash:'h1', utdrag:'u',
                               status: CASE i WHEN 'gammal' THEN 'inaktuell' ELSE 'ogranskad' END})
        CREATE (o)-[:KÄLLA]->(s)
        FOREACH (_ IN CASE WHEN i='om' THEN [1] ELSE [] END | CREATE (o)-[:LÄMNAD_AV]->(m))
        FOREACH (_ IN CASE WHEN i<>'om' THEN [1] ELSE [] END | CREATE (o)-[:LÄMNAD_AV]->(v))
    """, stem=ALMSATER).consume()
    return neo4j_session


def _vittne(s, oid):
    return s.run("""MATCH (o:Observation {id:$id})-[:LÄMNAD_AV]->(v)
                    RETURN labels(v)[0] AS typ, properties(v) AS v, o.status AS status""",
                 id=oid).single()


@pytest.mark.neo4j
def test_rattat_namn_behaller_originalet_och_overlever_ny_extraktion(graf):
    vid = f"{ALMSATER}#anders elan"
    vittnen.rename_witness(graf, vid, "Anders Elman")
    vittnen.rename_witness(graf, vid, " Anders  Ekman ")
    v = _vittne(graf, "o1")["v"]
    assert (v["namn"], v["namn_norm"], v["original_namn"]) == (
        "Anders Ekman", "anders ekman", "Anders Elan")
    assert _vittne(graf, "o1")["status"] == "ogranskad"
    graf.run(_VITTNE_CYPHER, rows=[{
        "obs_id": "o1", "id": vid, "namn": "Anders Elan", "namn_norm": "anders elan",
        "stem": ALMSATER, "namn_kalla": "sida", "namn_ocr": None, "initialer": False}]).consume()
    assert _vittne(graf, "o1")["v"]["namn"] == "Anders Ekman"
    assert _vittne(graf, "o1")["v"]["namn_norm"] == "anders ekman"
    graf.run("MATCH (o:Observation) DETACH DELETE o").consume()
    graf.run(_STADA_VITTNEN_CYPHER, stem=ALMSATER).consume()
    assert graf.run("MATCH (v:Vittne) RETURN count(v) AS n").single()["n"] == 1


@pytest.mark.neo4j
def test_byt_vittne_flyttar_observationer_och_gar_att_angra(graf):
    vittnen.change_witness(graf, ["o1"], namn="Christoffer Almsäter")
    assert _vittne(graf, "o1")["v"]["namn"] == "Christoffer Almsäter"
    assert _vittne(graf, "o1")["v"]["namn_kalla"] == "granskning"
    assert _vittne(graf, "o1")["status"] == "ogranskad"
    assert _vittne(graf, "o2")["v"]["namn"] == "Anders Elan"
    # Samma namn igen ger samma post, även efter en namnrättning.
    vittnen.rename_witness(graf, _vittne(graf, "o1")["v"]["id"], "Christopher Almsäter")
    vittnen.change_witness(graf, ["o2"], namn="christopher almsäter")
    assert _vittne(graf, "o1")["v"]["id"] == _vittne(graf, "o2")["v"]["id"]
    vittnen.change_witness(graf, ["o2"], namn=None)
    assert _vittne(graf, "o2")["typ"] == "MaskadUppgift"
    andrade = vittnen.changed_observations(graf)
    assert {(r["id"], r["fran"], r["till"]) for r in andrade} == {
        ("o1", "Anders Elan", "Christopher Almsäter"), ("o2", "Anders Elan", None)}
    vittnen.restore_witness(graf, ["o1", "o2"])
    assert {_vittne(graf, i)["v"]["namn"] for i in ("o1", "o2")} == {"Anders Elan"}
    assert vittnen.changed_observations(graf) == []
    assert graf.run("MATCH (m:MaskadUppgift) RETURN count(m) AS n").single()["n"] == 1


@pytest.mark.neo4j
def test_overgiven_vittnespost_stadas_och_kan_aterskapas(graf):
    graf.run("MATCH (o:Observation {id:'gammal'}) DETACH DELETE o").consume()
    vittnen.change_witness(graf, ["o1", "o2"], namn="Christoffer Almsäter")
    assert graf.run("MATCH (v:Vittne) RETURN collect(v.namn) AS n").single()["n"] == [
        "Christoffer Almsäter"]
    vittnen.restore_witness(graf, ["o1", "o2"])
    assert graf.run("MATCH (v:Vittne) RETURN collect(v.namn) AS n").single()["n"] == ["Anders Elan"]


@pytest.mark.neo4j
@pytest.mark.parametrize("ids", [["om"], ["gammal"], ["saknas"], ["o1", "om"], []])
def test_maskad_inaktuell_eller_saknad_observation_byter_aldrig_vittne(graf, ids):
    with pytest.raises(ValueError):
        vittnen.change_witness(graf, ids, namn="Christoffer Almsäter")
    assert _vittne(graf, "o1")["v"]["namn"] == "Anders Elan"


@pytest.mark.neo4j
def test_vittnesbyte_blir_inaktuellt_i_stallet_for_att_tas_bort(graf):
    vittnen.change_witness(graf, ["o1"], namn="Christoffer Almsäter")
    params = {"sid": f"{ALMSATER}#2", "hash": "h2", "omextraherbara": lista(OMEXTRAHERBARA)}
    graf.run(_TA_BORT_OGRANSKADE_CYPHER, **params).consume()
    graf.run(_MARKERA_INAKTUELLA_CYPHER, **params).consume()
    assert graf.run("MATCH (o:Observation) RETURN collect(o.id+':'+o.status) AS s").single()["s"].count(
        "o1:inaktuell") == 1
    assert graf.run("MATCH (o:Observation {id:'o2'}) RETURN count(o) AS n").single()["n"] == 0


@pytest.mark.neo4j
def test_sakerhetskopian_aterstaller_namn_byten_och_identiteter(graf):
    vittnen.change_witness(graf, ["o1"], namn="Christoffer Almsäter")
    vittnen.change_witness(graf, ["o2"], namn=None)
    graf.run("MATCH (o:Observation {id:'o3'}) RETURN o").consume()
    nytt = _vittne(graf, "o1")["v"]["id"]
    vittnen.rename_witness(graf, nytt, "Christopher Almsäter")
    vittnen.rename_witness(graf, f"{ALMSATER}#anders elan", "Anders Ekman")
    data = json.loads(json.dumps(backup.export_review(graf)))
    assert len(data["vittnesbyten"]) == 2 and len(data["vittnesnamn"]) == 2

    # Ny inläsning: allt mänskligt borta, observationerna tillbaka på det lästa vittnet.
    vittnen.restore_witness(graf, ["o1", "o2"])
    graf.run("MATCH (v:Vittne) SET v.namn='Anders Elan', v.namn_norm='anders elan' "
             "REMOVE v.original_namn, v.namn_rattat_at").consume()
    counts = backup.restore_review(graf, data)
    assert (counts["vittnesbyten"], counts["vittnesnamn"], counts["saknas"]) == (2, 2, 0)
    assert _vittne(graf, "o1")["v"]["namn"] == "Christopher Almsäter"
    assert _vittne(graf, "o2")["typ"] == "MaskadUppgift"
    assert backup.export_review(graf) | {"exporterad": None} == data | {"exporterad": None}


def test_kopia_med_ogiltigt_vittnesnamn_avvisas():
    tom = {"version": 2, "exporterad": "2026-12-25T12:00:00+00:00"}
    for grupp, rad in (("vittnesnamn", {"id": "v", "namn": "[MASKAD]", "original_namn": "A"}),
                       ("vittnesbyten", {"id": "o", "vittne_id": "v", "vittne_namn": 3})):
        with pytest.raises(ValueError):
            backup.restore_review(None, tom | {grupp: [rad]})
