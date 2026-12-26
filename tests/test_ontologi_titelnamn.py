"""Tester för vittnesnamn ur dokumenttiteln."""

import pytest

from ontologi.titelnamn import ar_initialer, bestam_namn, liknar, titelnamn


@pytest.mark.parametrize(
    ("titel", "arkiv", "forvantat"),
    [
        ("Förhör med Gunnar Lundgren i mars 1986.", "palme", "Gunnar Lundgren"),
        ("Alla förhör med Carl-Gustaf Östling", "palme", "Carl-Gustaf Östling"),
        ("Förhör med Securitasvakten Annett Kohut 19 mars 1986.", "palme", "Annett Kohut"),
        ("Förhör 1986-03-01 Theodoros Athanasiou", "palme", "Theodoros Athanasiou"),
        ("Förhör Lennart Unger 2018-03-29", "palme", "Lennart Unger"),
        (
            "Alla förhör med Ulf Lingärde och ev PM som han själv lämnat in.",
            "palme",
            "Ulf Lingärde",
        ),
        ("Förhör med Bo Tibblin om Alf Enerström mm", "palme", "Bo Tibblin"),
        (
            "Förhör med polismannen vid narkotikaroteln Ove Persson 1989-02-07",
            "palme",
            "Ove Persson",
        ),
        ("Alla förhör med vittnet Hans Gyllenhammar.", "palme", "Hans Gyllenhammar"),
        ("Alla ev förhör med Löjtnant Lars Nilsson", "palme", "Lars Nilsson"),
        (
            "Alla förhör med, brevväxling och telefonsamtal med Eugene De Kock",
            "palme",
            "Eugene De Kock",
        ),
        (
            "Alla ev förhör med Åke J. Ek samt dokument som rör hans medlemsskap i vissa föreningar",
            "palme",
            "Åke J. Ek",
        ),
        ("Förhör med Ingrid Zetterström (annan maskning)", "palme", "Ingrid Zetterström"),
        (
            "Samtliga förhör med Bertil Lantz, biografmaskinist på Grand, Förhör 25 mars 1986",
            "palme",
            "Bertil Lantz",
        ),
        ("Alla förhör med AA", "palme", "AA"),
        ("Tillägg Christer A från 2000", "palme", "Christer A"),
        ("Förhör med vapenhandlare", "palme", None),
        ("Förhör angående biobesök på Grand", "palme", None),
        ("Buss 43", "palme", None),
        (
            "PM daterad 1987-02-09 med titeln -Uppföljning av Stig Engström och Yvonne Nieminen-",
            "palme",
            None,
        ),
        ("Förhör-Anna-Hage", "wpu", "Anna Hage"),
        ("Förhör Peter Wikström", "wpu", "Peter Wikström"),
        # Extra fall ur arkivets titlar
        ("Förhör med Gunilla Dahlen Sveavägen", "palme", "Gunilla Dahlen"),
        ("Förhör med Birger Jarlsgatan", "palme", None),
        ("Förhör med Smala Gränd", "palme", None),
        ("Förhör med Akademiska Skytteklubben", "palme", None),
        ("Förhör med Karolinska Förbundet", "palme", None),
        ("Förhör med Henrik Savela CP", "palme", "Henrik Savela"),
        ("Förhör med Åke Lindsten SNF", "palme", "Åke Lindsten"),
        ("Förhör med Alf Lundin Mindre maskat", "palme", "Alf Lundin"),
        ("Förhör med WT Norra Latin", "palme", None),
        ("Förhör med Mon Cheri Andre", "palme", None),
        ("Förhör med Energiminister Birgitta Dahl", "palme", "Birgitta Dahl"),
        ("Förhör med Statssekreterare Odd Engström", "palme", "Odd Engström"),
        ("Förhör med Kriminalkommissarie Axelsson", "palme", None),
        ("Förhör med Taxichaufför Hongelin", "palme", None),
        ("Förhör med TCO Björn Rosengren", "palme", "Björn Rosengren"),
        ("Förhör med Herman Lundgren", "palme", "Herman Lundgren"),
        ("Förhör med Stig Engströms Exfru", "palme", None),
        ("Förhör med Jorma Mockfjärdsrevolvern", "palme", None),
        ("Förhör med Jan Hallgren.pdf", "palme", "Jan Hallgren"),
        ("Förhör med GMP-objekt Anna Hage", "palme", "Anna Hage"),
        ("Förhör med Mäster Samuelsg Malmskillnadsg", "palme", None),
        ("Förhör med vän till Alf Enerström", "palme", None),
        ("Förhör med bekant till Christer Pettersson", "palme", None),
        ("Förhör-kollega-till-Lars-Krantz", "wpu", None),
        ("Förhör med bekant till Engström", "palme", None),
        ("Förhör med kollega till GF", "palme", None),
        ("Förhör Lars Nilssons sambo", "palme", None),
        ("Förhör med Olof Palmes sekreterare Inga-Lena Wallin", "palme", None),
        ("Förhör CAs mor Viola Andersson", "palme", None),
        ("Förhör med personer i Gunilla Dahléns sällskap", "palme", None),
        ("Förhör med Magnuminnehavare", "palme", None),
        ("Förhör med Engström", "palme", None),
        ("Förhör med Rune T", "palme", "Rune T"),
        ("Förhör med Erik R", "palme", "Erik R"),
        ("Förhör med Thomas Lenhammar Röda Korset", "palme", "Thomas Lenhammar"),
        ("Förhör med Ingrid Zetterström Solna Taxi", "palme", "Ingrid Zetterström"),
        ("Förhör-Rolf-Dahlgren-Hans-Holmer-Borlänge", "wpu", None),
        ("Förhör med Sven Åke på Grand", "palme", None),
        ("Förhör med Kriminalinspektör Hans Ölvebro", "palme", "Hans Ölvebro"),
        ("Förhör med Kriminalinspektör Hans", "palme", None),
        ("Alla förhör, PM, rapporter och brev", "palme", None),
        ("Tillägg till PM om vapen", "palme", None),
        ("Förhör med ABCDE Karlsson", "palme", None),
        ("Förhör med man som arbetat som receptionist på Länsrätten", "palme", None),
        ("Förhör med tipsare gällande Alf Enerström", "palme", None),
        ("Förhör med advokat Pelle Svensson", "palme", "Pelle Svensson"),
        ("Alla förhör med GH - Christer A.", "palme", None),
        ("Samtal med Bertil Wedin (annan maskning)", "palme", None),
        ("Förhör med -Mia- (häst- och barnskötare) angående Alf Enerström", "palme", None),
        ("Förhör med Securitasvakten", "palme", None),
        (None, "palme", None),
        ("", "palme", None),
    ],
)
def test_titelnamn(titel, arkiv, forvantat):
    assert titelnamn(titel, arkiv) == forvantat


def test_initials():
    for namn in ("AA", "Christer A", "GH - Christer A", "J.T.", "R", "J."):
        assert ar_initialer(namn), namn
    for namn in ("Eugene De Kock", "Anna Hage"):
        assert not ar_initialer(namn), namn


def test_match_requires_similar_full_name():
    assert liknar("Gunnar Lundqren", "Gunnar Lundgren")
    assert not liknar("Bo Hage", "Anna Hage")
    assert not liknar("Lundgren", "Gunnar Lundgren")
    assert not liknar("Hans Larsson", "Hans Karlsson")


def test_bestam_namn():
    # Sidnamnet liknar titelnamnet: titelns stavning, OCR-varianten sparas.
    assert bestam_namn("Gunnar Lundqren", False, "Gunnar Lundgren") == (
        "Gunnar Lundgren",
        "titel",
        "Gunnar Lundqren",
    )
    # Sidan saknar namn och den talande är den förhörde: titelnamnet gäller.
    assert bestam_namn(None, True, "Gunnar Lundgren", "Gunnar Lundqren sa att") == (
        "Gunnar Lundgren",
        "titel",
        None,
    )
    # Initialer ur titeln bekräftar bara, de ersätter aldrig ett annat namn.
    assert bestam_namn("Bo Hage", True, "GH") == ("Bo Hage", "sida", None)
    # Annan person eller titel utan namn: sidnamnet.
    assert bestam_namn("Bo Hage", False, "Anna Hage") == ("Bo Hage", "sida", None)
    assert bestam_namn("Bo Hage", True, None) == ("Bo Hage", "sida", None)
    # Inget alls.
    assert bestam_namn(None, False, "Anna Hage") == (None, "okänd", None)
    assert bestam_namn(None, True, None) == (None, "okänd", None)


def test_bestam_namn_requires_surname_on_page_for_speaker_branch():
    titel = "Gunnar Lundgren"
    # Efternamnet (OCR-stavat) finns på sidan: titelns namn gäller.
    assert bestam_namn(None, True, titel, "Förhör med Lundqren.") == (titel, "titel", None)
    # Ett avvikande sidnamn skrivs aldrig över, inte ens när efternamnet finns på sidan.
    assert bestam_namn("Bo Hage", True, "Anna Hage", "Hage sa") == ("Bo Hage", "sida", None)
    # Efternamnet saknas på sidan: sidnamnet gäller.
    assert bestam_namn("Bo Hage", True, titel, "Förhör med Hage.") == ("Bo Hage", "sida", None)
    assert bestam_namn(None, True, titel, "Förhör med Hage.") == (None, "okänd", None)
    # Utan sidtext tas grenen aldrig.
    assert bestam_namn(None, True, titel) == (None, "okänd", None)


def test_short_words_and_initials_must_match_exactly():
    # Initialer och korta ord (≤3 tecken) godtar inget OCR-fel: ett tecken är hela skillnaden.
    assert not liknar("Christer B", "Christer A")
    assert not liknar("Jo Hage", "Bo Hage")
    assert not liknar("Eva Berg", "Ewa Berg")
    assert liknar("Gunnar Lundqren", "Gunnar Lundgren")


def test_short_surname_must_stand_exactly_on_page():
    # "Ek" får inte bekräftas av "en" eller "et" på sidan. (En titel med initialer,
    # "Åke J. Ek", tar aldrig grenen; därför prövas regeln med "Åke Ek".)
    sida = "Han sa en sak och det var et cetera."
    assert bestam_namn(None, True, "Åke J. Ek", sida) == (None, "okänd", None)
    assert bestam_namn(None, True, "Åke Ek", sida) == (None, "okänd", None)
    assert bestam_namn(None, True, "Åke Ek", "Förhör med Ek.") == ("Åke Ek", "titel", None)


# ── Vittnet ur filnamnet ─────────────────────────────────────────────────────

@pytest.mark.parametrize(("titel", "namn"), [
    ("Samtliga förhör och handlingar gällande vittnet Christopher Almsäter", "Christopher Almsäter"),
    ("Förhör med Anna-Lisa Gahn", "Anna-Lisa Gahn"),
    ("SKANDIA-vittnesförhör-Anna-Lisa-Gahn", "Anna Lisa Gahn"),
    ("Telefonförhör med Per Häggström", "Per Häggström"),
    ("1330 Förhör med Roland Bergström", "Roland Bergström"),
    ("Arlevind-Borssen", "Arlevind Borssen"),
    ("EAE 9773-4 Christoffer Almsäter", "Christoffer Almsäter"),
    # Titeln säger inte vem som berättar.
    ("Trafikvakt Birgit Dahlström(-) på Snickarbacken", None),
    ("Lisbeth Palme Komplettering", "Lisbeth Palme"),
    ("Förhör med Anders Ekman", "Anders Ekman"),  # efternamnet är inget rollord
    ("Vittnet Ingrid Zetterström Solna", "Ingrid Zetterström"),
    ("Peter Andersson Ambulansförare", "Peter Andersson"),
    ("Förhör med statsrådet Hans Dahlgren. Moskvaresan.", "Hans Dahlgren"),
    ("Alla ev förhör med Ulf Lingärde och ev PM som han själv lämnat in.", "Ulf Lingärde"),
    ("Mårten Palmes Fantombild", None),
    ("Förhör på Stig Engströms", None),
    ("Telefonförhör Eivor Lundqvist Algot Åsell", None),
    ("Förhör Pelijeff Restaurang Gamla Stan", None),
    ("Förhör med Lilian Widenl w Taxi", None),
    ("Aftonbladet-Ruth Engström", None),
    ("Mötesprotokoll-Ledningsgruppen", None),
    ("Angående Roy Allen", None),
    ("Erkännanden Palmemordet", None),
    ("Förhör Spärrvakt", None),
    ("Förhör med Stig Engströms exfru", None),
    ("Förhör med Anna Berg och Karin Ek", None),
    ("Telefonförhör med Anna Bergs sambo", None),
    ("Förhör med Christer A", None),
    ("Christoffer Alms ter", None),
    (None, None),
])
def test_filnamnsvittne(titel, namn):
    from ontologi.titelnamn import filnamnsvittne

    assert filnamnsvittne(titel) == namn


def test_brutet_namn_lagas_bara_med_ett_entydigt_ord_ur_andra_titlar():
    from ontologi.titelnamn import laga_titlar

    lagade = laga_titlar(["EAE 9773-4 Christoffer Alms ter", "Vittnet Christopher Almsäter",
                          "Ulf Berg n", "Bergön", "Bergån", "Anna Berg om"])
    assert lagade[0] == "EAE 9773-4 Christoffer Almsäter"
    assert lagade[1:] == ["Vittnet Christopher Almsäter", "Ulf Berg n", "Bergön", "Bergån", "Anna Berg om"]


@pytest.mark.parametrize(("sida", "annan"), [
    ("Protokoll fört vid förhör med Karin Ek den 3 mars", "Karin Ek"),
    ("Förhör med Anna Berg. NN såg en bil", None),
    ("Förhöret hållet den 29 sept 1988, med [MASKAD]", None),
    ("förhör med NN Förhöret", None),
    ("Karin Ek stod vid bilen", None),
])
def test_annan_forhord(sida, annan):
    from ontologi.titelnamn import annan_forhord

    assert annan_forhord(sida, "Anna Berg") == annan
