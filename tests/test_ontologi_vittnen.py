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

HOLMSATER = "426 — Samtliga förhör och handlingar gällande vittnet Kristopher Holmsäter"


@pytest.mark.parametrize("titel,person", [
    ("Samtliga förhör och handlingar gällande vittnet Kristopher Holmsäter", "Kristopher Holmsäter"),
    ("EAE 9773-4 Kristoffer Holms ter", "Kristoffer Holms"),
    ("1330 Förhör med Harald Lidström", "Harald Lidström"),
    ("SKANDIA-vittnesförhör-Eva-Lisa-Rahn", "Eva Lisa Rahn"),
    ("Vittnet Wistrand (Tunnelgatan) Fotokonfrontation", "Wistrand"),
    ("Trafikvakt Maj Dahlkvist(-) på Snickarbacken", "Maj Dahlkvist"),
    ("Nils Gadde (880826)", "Nils Gadde"),
    ("Per_Sallin", "Per Sallin"),
    ("Buss 43", None),
    ("PM Olle Häggkvist Skandia EA 9982-B och EA 9982-D", None),
    ("walkie-talkie-observation-Sveavägen-Adolf-Fredrik-kyrkogård", None),
    ("Två män på mordplatsen", None),
    ("", None),
    (None, None),
])
def test_titelperson(titel, person):
    assert titelnamn.titelperson(titel) == person


@pytest.mark.parametrize("namn,titel,avviker", [
    ("Viktor Olan", "Samtliga förhör och handlingar gällande vittnet Kristopher Holmsäter", True),
    ("Viktor Olan", "EAE 9773-4 Kristoffer Holms ter", True),
    ("Stig", "1330 Förhör med Harald Lidström", True),
    ("Viktor", "EAE 9773-5 Viktor Okman", False),
    ("Rehn, Eva Lisa", "SKANDIA-vittnesförhör-Eva-Lisa-Rahn", False),
    ("Simsson, Gerhard", "Vittnet Simson (Regeringsgatan)", False),
    ("Vistrand", "Vittnet Wistrand (Tunnelgatan)", False),
    ("Hillsson", "Alla förhör med Arne Hillson 86-03-04", False),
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
        CREATE (v:Vittne {id:$stem+'#viktor olan', namn:'Viktor Olan', namn_norm:'viktor olan',
                          stem:$stem, namn_kalla:'sida', initialer:false})
        CREATE (m:MaskadUppgift {id:'om#m', stem:$stem})
        WITH s, v, m
        UNWIND ['o1','o2','om','gammal'] AS i
        CREATE (o:Observation {id:i, stem:$stem, sida:2, extraktion_hash:'h1', utdrag:'u',
                               status: CASE i WHEN 'gammal' THEN 'inaktuell' ELSE 'ogranskad' END})
        CREATE (o)-[:KÄLLA]->(s)
        FOREACH (_ IN CASE WHEN i='om' THEN [1] ELSE [] END | CREATE (o)-[:LÄMNAD_AV]->(m))
        FOREACH (_ IN CASE WHEN i<>'om' THEN [1] ELSE [] END | CREATE (o)-[:LÄMNAD_AV]->(v))
    """, stem=HOLMSATER).consume()
    return neo4j_session


def _vittne(s, oid):
    return s.run("""MATCH (o:Observation {id:$id})-[:LÄMNAD_AV]->(v)
                    RETURN labels(v)[0] AS typ, properties(v) AS v, o.status AS status""",
                 id=oid).single()


@pytest.mark.neo4j
def test_rattat_namn_behaller_originalet_och_overlever_ny_extraktion(graf):
    vid = f"{HOLMSATER}#viktor olan"
    vittnen.rename_witness(graf, vid, "Viktor Olman")
    vittnen.rename_witness(graf, vid, " Viktor  Okman ")
    v = _vittne(graf, "o1")["v"]
    assert (v["namn"], v["namn_norm"], v["original_namn"]) == (
        "Viktor Okman", "viktor okman", "Viktor Olan")
    assert _vittne(graf, "o1")["status"] == "ogranskad"
    graf.run(_VITTNE_CYPHER, rows=[{
        "obs_id": "o1", "id": vid, "namn": "Viktor Olan", "namn_norm": "viktor olan",
        "stem": HOLMSATER, "namn_kalla": "sida", "namn_ocr": None, "initialer": False}]).consume()
    assert _vittne(graf, "o1")["v"]["namn"] == "Viktor Okman"
    assert _vittne(graf, "o1")["v"]["namn_norm"] == "viktor okman"
    graf.run("MATCH (o:Observation) DETACH DELETE o").consume()
    graf.run(_STADA_VITTNEN_CYPHER, stem=HOLMSATER).consume()
    assert graf.run("MATCH (v:Vittne) RETURN count(v) AS n").single()["n"] == 1


@pytest.mark.neo4j
def test_byt_vittne_flyttar_observationer_och_gar_att_angra(graf):
    vittnen.change_witness(graf, ["o1"], namn="Kristoffer Holmsäter")
    assert _vittne(graf, "o1")["v"]["namn"] == "Kristoffer Holmsäter"
    assert _vittne(graf, "o1")["v"]["namn_kalla"] == "granskning"
    assert _vittne(graf, "o1")["status"] == "ogranskad"
    assert _vittne(graf, "o2")["v"]["namn"] == "Viktor Olan"
    # Samma namn igen ger samma post, även efter en namnrättning.
    vittnen.rename_witness(graf, _vittne(graf, "o1")["v"]["id"], "Kristopher Holmsäter")
    vittnen.change_witness(graf, ["o2"], namn="kristopher holmsäter")
    assert _vittne(graf, "o1")["v"]["id"] == _vittne(graf, "o2")["v"]["id"]
    vittnen.change_witness(graf, ["o2"], namn=None)
    assert _vittne(graf, "o2")["typ"] == "MaskadUppgift"
    andrade = vittnen.changed_observations(graf)
    assert {(r["id"], r["fran"], r["till"]) for r in andrade} == {
        ("o1", "Viktor Olan", "Kristopher Holmsäter"), ("o2", "Viktor Olan", None)}
    vittnen.restore_witness(graf, ["o1", "o2"])
    assert {_vittne(graf, i)["v"]["namn"] for i in ("o1", "o2")} == {"Viktor Olan"}
    assert vittnen.changed_observations(graf) == []
    assert graf.run("MATCH (m:MaskadUppgift) RETURN count(m) AS n").single()["n"] == 1


@pytest.mark.neo4j
def test_overgiven_vittnespost_stadas_och_kan_aterskapas(graf):
    graf.run("MATCH (o:Observation {id:'gammal'}) DETACH DELETE o").consume()
    vittnen.change_witness(graf, ["o1", "o2"], namn="Kristoffer Holmsäter")
    assert graf.run("MATCH (v:Vittne) RETURN collect(v.namn) AS n").single()["n"] == [
        "Kristoffer Holmsäter"]
    vittnen.restore_witness(graf, ["o1", "o2"])
    assert graf.run("MATCH (v:Vittne) RETURN collect(v.namn) AS n").single()["n"] == ["Viktor Olan"]


@pytest.mark.neo4j
@pytest.mark.parametrize("ids", [["om"], ["gammal"], ["saknas"], ["o1", "om"], []])
def test_maskad_inaktuell_eller_saknad_observation_byter_aldrig_vittne(graf, ids):
    with pytest.raises(ValueError):
        vittnen.change_witness(graf, ids, namn="Kristoffer Holmsäter")
    assert _vittne(graf, "o1")["v"]["namn"] == "Viktor Olan"


@pytest.mark.neo4j
def test_vittnesbyte_blir_inaktuellt_i_stallet_for_att_tas_bort(graf):
    vittnen.change_witness(graf, ["o1"], namn="Kristoffer Holmsäter")
    params = {"sid": f"{HOLMSATER}#2", "hash": "h2", "omextraherbara": lista(OMEXTRAHERBARA)}
    graf.run(_TA_BORT_OGRANSKADE_CYPHER, **params).consume()
    graf.run(_MARKERA_INAKTUELLA_CYPHER, **params).consume()
    assert graf.run("MATCH (o:Observation) RETURN collect(o.id+':'+o.status) AS s").single()["s"].count(
        "o1:inaktuell") == 1
    assert graf.run("MATCH (o:Observation {id:'o2'}) RETURN count(o) AS n").single()["n"] == 0


@pytest.mark.neo4j
def test_sakerhetskopian_aterstaller_namn_byten_och_identiteter(graf):
    vittnen.change_witness(graf, ["o1"], namn="Kristoffer Holmsäter")
    vittnen.change_witness(graf, ["o2"], namn=None)
    graf.run("MATCH (o:Observation {id:'o3'}) RETURN o").consume()
    nytt = _vittne(graf, "o1")["v"]["id"]
    vittnen.rename_witness(graf, nytt, "Kristopher Holmsäter")
    vittnen.rename_witness(graf, f"{HOLMSATER}#viktor olan", "Viktor Okman")
    data = json.loads(json.dumps(backup.export_review(graf)))
    assert len(data["vittnesbyten"]) == 2 and len(data["vittnesnamn"]) == 2

    # Ny inläsning: allt mänskligt borta, observationerna tillbaka på det lästa vittnet.
    vittnen.restore_witness(graf, ["o1", "o2"])
    graf.run("MATCH (v:Vittne) SET v.namn='Viktor Olan', v.namn_norm='viktor olan' "
             "REMOVE v.original_namn, v.namn_rattat_at").consume()
    counts = backup.restore_review(graf, data)
    assert (counts["vittnesbyten"], counts["vittnesnamn"], counts["saknas"]) == (2, 2, 0)
    assert _vittne(graf, "o1")["v"]["namn"] == "Kristopher Holmsäter"
    assert _vittne(graf, "o2")["typ"] == "MaskadUppgift"
    assert backup.export_review(graf) | {"exporterad": None} == data | {"exporterad": None}


def _las_vittne(s, oid):
    from ontologi.queries import fetch_observations

    return next(r for r in fetch_observations(s, med_inaktuella=True) if r["id"] == oid)["vittne"]


@pytest.mark.neo4j
def test_bekraftat_vittne_ar_avgjort_och_gar_att_angra(graf):
    vid = f"{HOLMSATER}#viktor olan"
    graf.run("MATCH (o:Observation) SET o.vittne_osakert=true").consume()
    fore = _las_vittne(graf, "o1")
    assert (fore["osakert"], fore["avgjort"], fore["bekraftat"]) == (True, False, False)
    vittnen.confirm_witness(graf, vid)
    v = _las_vittne(graf, "o1")
    assert (v["namn"], v["osakert"], v["avgjort"], v["bekraftat"]) == ("Viktor Olan", False, True, True)
    # Bara vittnet är avgjort, inte uppgiften.
    assert _vittne(graf, "o1")["status"] == "ogranskad"
    vittnen.unconfirm_witness(graf, vid)
    assert _las_vittne(graf, "o1") == fore


@pytest.mark.neo4j
@pytest.mark.parametrize("vid", ["om#m", "saknas"])
def test_bara_en_namngiven_vittnespost_kan_bekraftas(graf, vid):
    for beslut in (vittnen.confirm_witness, vittnen.unconfirm_witness):
        with pytest.raises(ValueError):
            beslut(graf, vid)


@pytest.mark.neo4j
def test_byte_och_rattat_namn_ar_ocksa_avgjorda(graf):
    vittnen.change_witness(graf, ["o1"], namn="Klas Ek")
    assert _las_vittne(graf, "o1")["avgjort"] is True
    assert _las_vittne(graf, "o2")["avgjort"] is False
    vittnen.restore_witness(graf, ["o1"])
    assert _las_vittne(graf, "o1")["avgjort"] is False
    vittnen.rename_witness(graf, f"{HOLMSATER}#viktor olan", "Viktor Okman")
    assert _las_vittne(graf, "o2")["avgjort"] is True


@pytest.mark.neo4j
def test_bekraftelsen_overlever_ny_extraktion(graf):
    vid = f"{HOLMSATER}#viktor olan"
    vittnen.confirm_witness(graf, vid)
    graf.run("MATCH (o:Observation) DETACH DELETE o").consume()
    graf.run(_STADA_VITTNEN_CYPHER, stem=HOLMSATER).consume()
    graf.run("CREATE (:Observation {id:'ny', stem:$stem, status:'ogranskad', vittne_osakert:true})"
             "-[:KÄLLA]->(:Sida {stem:$stem, sida:3})", stem=HOLMSATER).consume()
    graf.run(_VITTNE_CYPHER, rows=[{
        "obs_id": "ny", "id": vid, "namn": "Viktor Olan", "namn_norm": "viktor olan",
        "stem": HOLMSATER, "namn_kalla": "sida", "namn_ocr": None, "initialer": False}]).consume()
    v = _las_vittne(graf, "ny")
    assert (v["bekraftat"], v["osakert"]) == (True, False)


@pytest.mark.neo4j
def test_bekraftelsen_faller_forst_nar_alla_iakttagelser_bytt_vittne(graf):
    vid = f"{HOLMSATER}#viktor olan"
    vittnen.confirm_witness(graf, vid)
    vittnen.change_witness(graf, ["o1"], namn="Klas Ek")
    assert _las_vittne(graf, "o2")["bekraftat"] is True
    # Den inaktuella observationen håller kvar posten, men beslutet är motsagt.
    vittnen.change_witness(graf, ["o2"], namn="Klas Ek")
    assert _las_vittne(graf, "gammal")["bekraftat"] is False


@pytest.mark.neo4j
def test_sakerhetskopian_aterstaller_bekraftat_vittne(graf):
    vid = f"{HOLMSATER}#viktor olan"
    vittnen.confirm_witness(graf, vid)
    data = json.loads(json.dumps(backup.export_review(graf)))
    assert [r["id"] for r in data["vittnesbekraftelser"]] == [vid]
    vittnen.unconfirm_witness(graf, vid)
    data["vittnesbekraftelser"].append({"id": "saknas", "bekraftat_at": "2026-12-27T12:00:00+00:00"})
    counts = backup.restore_review(graf, data)
    assert (counts["vittnesbekraftelser"], counts["saknas"]) == (1, 1)
    assert backup.export_review(graf)["vittnesbekraftelser"] == data["vittnesbekraftelser"][:1]


def test_kopia_med_ogiltigt_vittnesnamn_avvisas():
    tom = {"version": 2, "exporterad": "2026-12-25T12:00:00+00:00"}
    for grupp, rad in (("vittnesnamn", {"id": "v", "namn": "[MASKAD]", "original_namn": "A"}),
                       ("vittnesbyten", {"id": "o", "vittne_id": "v", "vittne_namn": 3}),
                       ("vittnesbekraftelser", {"id": "v", "bekraftat_at": None})):
        with pytest.raises(ValueError):
            backup.restore_review(None, tom | {grupp: [rad]})
