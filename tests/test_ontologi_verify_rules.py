from ontologi.verify_rules import check_rules, rules_pass

PAGE = "Vid kl 23.21 såg vittnet en man på Sveav. nära tunneln. Granne Karin Ek ringde."


def _row(**kw):
    row = {"id": "o1", "utdrag": "såg vittnet en man på Sveav.", "tid_fran": None, "tid_till": None,
           "osakerhet": None, "plats": None, "vittne": {"typ": "vittne", "roll": None}}
    row.update(kw)
    return row


def _res(row, page=PAGE, mot=(), platser=()):
    return {r.regel: r for r in check_rules(row, page, list(mot), list(platser))}


def test_all_pass():
    r = check_rules(_row(), PAGE, [], [])
    assert [x.regel for x in r] == ["utdrag", "motsagelse", "osakerhet", "tid", "plats", "maskad_roll"]
    assert rules_pass(r)


def test_utdrag_must_be_on_page():
    assert not _res(_row(utdrag="en helt annan mening"))["utdrag"].ok
    assert _res(_row(utdrag="såg  vittnet\nen man på Sveav."))["utdrag"].ok


def test_contradiction_fails():
    assert not _res(_row(), mot=[{"slag": "x", "a": "o1", "b": "o2", "skal": "s"}])["motsagelse"].ok
    assert not _res(_row(), mot=[{"slag": "x", "a": "o0", "b": "o1", "skal": "s"}])["motsagelse"].ok
    assert _res(_row(), mot=[{"slag": "x", "a": "o8", "b": "o9", "skal": "s"}])["motsagelse"].ok


def test_uncertainty_fails():
    assert not _res(_row(osakerhet="tid ungefärlig"))["osakerhet"].ok


def test_time_forms():
    for u in ("kl. 23.21", "23:21", "kl 2321", "23.21.30"):
        assert _res(_row(utdrag=u, tid_fran="23:21"), page=u)["tid"].ok, u
    assert not _res(_row(utdrag="kvart över elva", tid_fran="23:21"), page="kvart över elva")["tid"].ok
    assert _res(_row())["tid"].ok


def test_time_false_positives_fail():
    assert not _res(_row(utdrag="den 1986.02.28 hände det", tid_fran="02:28"))["tid"].ok
    assert not _res(_row(utdrag="sida 23 21 i pärmen", tid_fran="23:21"))["tid"].ok
    assert not _res(_row(utdrag="klockan 11 00", tid_fran="11:00"))["tid"].ok


def test_time_only_on_page_fails():
    # Tiden står på sidan (PAGE) men inte i utdraget.
    assert not _res(_row(tid_fran="23:21"))["tid"].ok


def test_place_name_or_alias_in_excerpt():
    platser = [{"name": "Sveavägen", "alias": ["Sveav."]}]
    plats = {"id": "p", "namn": "Sveavägen"}
    assert _res(_row(plats=plats), platser=platser)["plats"].ok
    assert not _res(_row(plats=plats, utdrag="nära tunneln"), platser=platser)["plats"].ok


def test_masked_role_not_on_page_fails():
    v = {"typ": "maskad", "roll": "granne Karin Ek"}
    assert not _res(_row(vittne=v), page="Någon ringde.")["maskad_roll"].ok
    assert _res(_row(vittne={"typ": "maskad", "roll": "Granne"}))["maskad_roll"].ok
    assert _res(_row(vittne={"typ": "vittne", "roll": "saknas"}))["maskad_roll"].ok


def test_uncertain_witness_fails_and_is_only_reported_when_marked():
    assert not _res(_row(vittne={"typ": "vittne", "osakert": True}))["osakert_vittne"].ok
    assert "osakert_vittne" not in _res(_row())


def test_place_part_inside_other_word_fails():
    platser = [{"name": "Tunnelgatan / Sven"}]
    plats = {"id": "p", "namn": "Tunnelgatan / Sven"}
    assert not _res(_row(plats=plats, utdrag="Svensson gick förbi"), platser=platser)["plats"].ok
    assert _res(_row(plats=plats, utdrag="mötte Sven där"), platser=platser)["plats"].ok
