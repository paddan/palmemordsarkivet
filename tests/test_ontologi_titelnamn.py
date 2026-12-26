"""Tester för vittnesnamn ur dokumenttiteln."""

import pytest

from ontologi.titelnamn import ar_initialer, bestam_namn, liknar, titelnamn


@pytest.mark.parametrize(
    ("titel", "arkiv", "forvantat"),
    [
        ("Förhör med Sixten Vallgren i mars 1986.", "palme", "Sixten Vallgren"),
        ("Alla förhör med Karl-Gustav Östman", "palme", "Karl-Gustav Östman"),
        ("Förhör med Securitasvakten Maud Kolat 19 mars 1986.", "palme", "Maud Kolat"),
        ("Förhör 1986-03-01 Nikolaos Papadakis", "palme", "Nikolaos Papadakis"),
        ("Förhör Folke Unell 2018-03-29", "palme", "Folke Unell"),
        (
            "Alla förhör med Tage Lingvall och ev PM som han själv lämnat in.",
            "palme",
            "Tage Lingvall",
        ),
        ("Förhör med Bo Tiblad om Alf Enerström mm", "palme", "Bo Tiblad"),
        (
            "Förhör med polismannen vid narkotikaroteln Ove Tranberg 1989-02-07",
            "palme",
            "Ove Tranberg",
        ),
        ("Alla förhör med vittnet Gösta Silverhammar.", "palme", "Gösta Silverhammar"),
        ("Alla ev förhör med Löjtnant Arne Nilsson", "palme", "Arne Nilsson"),
        (
            "Alla förhör med, brevväxling och telefonsamtal med Eugene De Kock",
            "palme",
            "Eugene De Kock",
        ),
        (
            "Alla ev förhör med Sune J. Ek samt dokument som rör hans medlemsskap i vissa föreningar",
            "palme",
            "Sune J. Ek",
        ),
        ("Förhör med Signe Zetterkvist (annan maskning)", "palme", "Signe Zetterkvist"),
        (
            "Samtliga förhör med Börje Frantz, biografmaskinist på Grand, Förhör 25 mars 1986",
            "palme",
            "Börje Frantz",
        ),
        ("Alla förhör med AA", "palme", "AA"),
        ("Tillägg Christer A från 2000", "palme", "Christer A"),
        ("Förhör med vapenhandlare", "palme", None),
        ("Förhör angående biobesök på Grand", "palme", None),
        ("Buss 43", "palme", None),
        (
            "PM daterad 1987-02-09 med titeln -Uppföljning av Stig Engström och Ritva Nurminen-",
            "palme",
            None,
        ),
        ("Förhör-Tora-Hake", "wpu", "Tora Hake"),
        ("Förhör Jonas Widmark", "wpu", "Jonas Widmark"),
        # Extra fall ur arkivets titlar
        ("Förhör med Gunvor Rylen Sveavägen", "palme", "Gunvor Rylen"),
        ("Förhör med Birger Jarlsgatan", "palme", None),
        ("Förhör med Smala Gränd", "palme", None),
        ("Förhör med Akademiska Skytteklubben", "palme", None),
        ("Förhör med Karolinska Förbundet", "palme", None),
        ("Förhör med Esko Salmela CP", "palme", "Esko Salmela"),
        ("Förhör med Arvid Grönsten SNF", "palme", "Arvid Grönsten"),
        ("Förhör med Rolf Lundell Mindre maskat", "palme", "Rolf Lundell"),
        ("Förhör med WT Norra Latin", "palme", None),
        ("Förhör med Mon Cheri Andre", "palme", None),
        ("Förhör med Energiminister Birgitta Dahl", "palme", "Birgitta Dahl"),
        ("Förhör med Statssekreterare Odd Engström", "palme", "Odd Engström"),
        ("Förhör med Kriminalkommissarie Axelsson", "palme", None),
        ("Förhör med Taxichaufför Hongvist", "palme", None),
        ("Förhör med TCO Björn Rosengren", "palme", "Björn Rosengren"),
        ("Förhör med Herman Vallgren", "palme", "Herman Vallgren"),
        ("Förhör med Stig Engströms Exfru", "palme", None),
        ("Förhör med Seppo Mockfjärdsrevolvern", "palme", None),
        ("Förhör med Erland Hallberg.pdf", "palme", "Erland Hallberg"),
        ("Förhör med GMP-objekt Tora Hake", "palme", "Tora Hake"),
        ("Förhör med Mäster Samuelsg Malmskillnadsg", "palme", None),
        ("Förhör med vän till Alf Enerström", "palme", None),
        ("Förhör med bekant till Christer Pettersson", "palme", None),
        ("Förhör-kollega-till-Arne-Brandt", "wpu", None),
        ("Förhör med bekant till Engström", "palme", None),
        ("Förhör med kollega till GF", "palme", None),
        ("Förhör Arne Nilssons sambo", "palme", None),
        ("Förhör med Olof Palmes sekreterare Siv-Lena Wahlén", "palme", None),
        ("Förhör CAs mor Vera Andersson", "palme", None),
        ("Förhör med personer i Gunvor Ryléns sällskap", "palme", None),
        ("Förhör med Magnuminnehavare", "palme", None),
        ("Förhör med Engström", "palme", None),
        ("Förhör med Rune T", "palme", "Rune T"),
        ("Förhör med Erik R", "palme", "Erik R"),
        ("Förhör med Tomas Lindhammar Röda Korset", "palme", "Tomas Lindhammar"),
        ("Förhör med Signe Zetterkvist Solna Taxi", "palme", "Signe Zetterkvist"),
        ("Förhör-Ragnar-Dahlberg-Hans-Holmer-Borlänge", "wpu", None),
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
    for namn in ("Eugene De Kock", "Tora Hake"):
        assert not ar_initialer(namn), namn


def test_match_requires_similar_full_name():
    assert liknar("Sixten Vallqren", "Sixten Vallgren")
    assert not liknar("Bo Hake", "Tora Hake")
    assert not liknar("Vallgren", "Sixten Vallgren")
    assert not liknar("Hans Larsson", "Hans Karlsson")


def test_bestam_namn():
    # Sidnamnet liknar titelnamnet: titelns stavning, OCR-varianten sparas.
    assert bestam_namn("Sixten Vallqren", False, "Sixten Vallgren") == (
        "Sixten Vallgren",
        "titel",
        "Sixten Vallqren",
    )
    # Sidan saknar namn och den talande är den förhörde: titelnamnet gäller.
    assert bestam_namn(None, True, "Sixten Vallgren", "Sixten Vallqren sa att") == (
        "Sixten Vallgren",
        "titel",
        None,
    )
    # Initialer ur titeln bekräftar bara, de ersätter aldrig ett annat namn.
    assert bestam_namn("Bo Hake", True, "GH") == ("Bo Hake", "sida", None)
    # Annan person eller titel utan namn: sidnamnet.
    assert bestam_namn("Bo Hake", False, "Tora Hake") == ("Bo Hake", "sida", None)
    assert bestam_namn("Bo Hake", True, None) == ("Bo Hake", "sida", None)
    # Inget alls.
    assert bestam_namn(None, False, "Tora Hake") == (None, "okänd", None)
    assert bestam_namn(None, True, None) == (None, "okänd", None)


def test_bestam_namn_requires_surname_on_page_for_speaker_branch():
    titel = "Sixten Vallgren"
    # Efternamnet (OCR-stavat) finns på sidan: titelns namn gäller.
    assert bestam_namn(None, True, titel, "Förhör med Vallqren.") == (titel, "titel", None)
    # Ett avvikande sidnamn skrivs aldrig över, inte ens när efternamnet finns på sidan.
    assert bestam_namn("Bo Hake", True, "Tora Hake", "Hake sa") == ("Bo Hake", "sida", None)
    # Efternamnet saknas på sidan: sidnamnet gäller.
    assert bestam_namn("Bo Hake", True, titel, "Förhör med Hake.") == ("Bo Hake", "sida", None)
    assert bestam_namn(None, True, titel, "Förhör med Hake.") == (None, "okänd", None)
    # Utan sidtext tas grenen aldrig.
    assert bestam_namn(None, True, titel) == (None, "okänd", None)


def test_short_words_and_initials_must_match_exactly():
    # Initialer och korta ord (≤3 tecken) godtar inget OCR-fel: ett tecken är hela skillnaden.
    assert not liknar("Christer B", "Christer A")
    assert not liknar("Jo Hake", "Bo Hake")
    assert not liknar("Eva Berg", "Ewa Berg")
    assert liknar("Sixten Vallqren", "Sixten Vallgren")


def test_short_surname_must_stand_exactly_on_page():
    # "Ek" får inte bekräftas av "en" eller "et" på sidan. (En titel med initialer,
    # "Sune J. Ek", tar aldrig grenen; därför prövas regeln med "Sune Ek".)
    sida = "Han sa en sak och det var et cetera."
    assert bestam_namn(None, True, "Sune J. Ek", sida) == (None, "okänd", None)
    assert bestam_namn(None, True, "Sune Ek", sida) == (None, "okänd", None)
    assert bestam_namn(None, True, "Sune Ek", "Förhör med Ek.") == ("Sune Ek", "titel", None)


# ── Vittnet ur filnamnet ─────────────────────────────────────────────────────

@pytest.mark.parametrize(("titel", "namn"), [
    ("Samtliga förhör och handlingar gällande vittnet Kristopher Holmsäter", "Kristopher Holmsäter"),
    ("Förhör med Eva-Lisa Rahn", "Eva-Lisa Rahn"),
    ("SKANDIA-vittnesförhör-Eva-Lisa-Rahn", "Eva Lisa Rahn"),
    ("Telefonförhör med Olle Häggkvist", "Olle Häggkvist"),
    ("1330 Förhör med Harald Lidström", "Harald Lidström"),
    ("Adelvin-Bohrsen", "Adelvin Bohrsen"),
    ("EAE 9773-4 Kristoffer Holmsäter", "Kristoffer Holmsäter"),
    # Titeln säger inte vem som berättar.
    ("Trafikvakt Maj Dahlkvist(-) på Snickarbacken", None),
    ("Lisbeth Palme Komplettering", "Lisbeth Palme"),
    ("Förhör med Viktor Okman", "Viktor Okman"),  # efternamnet är inget rollord
    ("Vittnet Signe Zetterkvist Solna", "Signe Zetterkvist"),
    ("Göte Andersson Ambulansförare", "Göte Andersson"),
    ("Förhör med statsrådet Hans Dahlgren. Moskvaresan.", "Hans Dahlgren"),
    ("Alla ev förhör med Tage Lingvall och ev PM som han själv lämnat in.", "Tage Lingvall"),
    ("Mårten Palmes Fantombild", None),
    ("Förhör på Stig Engströms", None),
    ("Telefonförhör Elvira Lundkvist Albin Ådell", None),
    ("Förhör Petroff Restaurang Gamla Stan", None),
    ("Förhör med Vivian Sidenl w Taxi", None),
    ("Aftonbladet-Rut Enkvist", None),
    ("Mötesprotokoll-Ledningsgruppen", None),
    ("Angående Ray Allard", None),
    ("Erkännanden Palmemordet", None),
    ("Förhör Spärrvakt", None),
    ("Förhör med Stig Engströms exfru", None),
    ("Förhör med Anna Berg och Karin Ek", None),
    ("Telefonförhör med Anna Bergs sambo", None),
    ("Förhör med Christer A", None),
    ("Kristoffer Holms ter", None),
    (None, None),
])
def test_filnamnsvittne(titel, namn):
    from ontologi.titelnamn import filnamnsvittne

    assert filnamnsvittne(titel) == namn


def test_brutet_namn_lagas_bara_med_ett_entydigt_ord_ur_andra_titlar():
    from ontologi.titelnamn import laga_titlar

    lagade = laga_titlar(["EAE 9773-4 Kristoffer Holms ter", "Vittnet Kristopher Holmsäter",
                          "Ulf Berg n", "Bergön", "Bergån", "Anna Berg om"])
    assert lagade[0] == "EAE 9773-4 Kristoffer Holmsäter"
    assert lagade[1:] == ["Vittnet Kristopher Holmsäter", "Ulf Berg n", "Bergön", "Bergån", "Anna Berg om"]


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


@pytest.mark.parametrize(("titel", "svar"), [
    ("Förhör med Eva-Lisa Rahn", True),
    ("SKANDIA-vittnesförhör-Eva-Lisa-Rahn", True),
    ("Vittnet Signe Zetterkvist Solna", True),
    ("Lisbeth Palme Komplettering", False),
    ("Adelvin-Bohrsen", False),
    (None, False),
])
def test_anger_vittne(titel, svar):
    from ontologi.titelnamn import anger_vittne

    assert anger_vittne(titel) is svar
