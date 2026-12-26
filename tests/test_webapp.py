"""Menyn i ``src/webapp.py``: sju synliga sidor, resten nås från sitt sammanhang."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def test_menu_has_eight_entries_and_starts_with_search():
    import webapp

    assert [p.title for p in webapp.MENU] == ["Sök", "Omaskning", "Fråga", "Mordnatten",
                                                "Graf", "Pärm", "Flöden", "Admin"]


def test_every_page_file_is_registered_once():
    import webapp

    files = [p.path for p in (*webapp.MENU, *webapp.LINKED)]
    on_disk = {f"sidor/{p.name}" for p in (SRC / "sidor").glob("*.py")} | {"Utredning.py"}
    assert len(files) == len(set(files))
    assert set(files) == on_disk


def test_streamlit_never_builds_its_own_menu():
    """En mapp ``pages/`` bredvid startfilen ger Streamlits egen sidlista när en
    länk eller ett bokmärke öppnas som första sida efter en omstart."""
    assert not (SRC / "pages").exists()


def test_retired_pages_are_gone():
    names = {p.name for p in (SRC / "sidor").glob("*.py")}
    assert not names & {"1_Källor.py", "4_Sökverkstad.py", "5_Maskeringar.py", "6_Jämförelse.py"}


def test_reader_address_matches_the_citation_links():
    """Citaten länkar till en fast adress; menyn får inte byta namn på den."""
    from urllib.parse import unquote

    import webapp
    from citations import READER_PATH

    reader = next(p for p in webapp.LINKED if p.path == "sidor/10_Läs.py")
    assert f"/{reader.url_path}" == unquote(READER_PATH)


def test_web_starts_the_menu():
    assert '"webapp.py"' in (ROOT / "scripts" / "web.py").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "page",
    ["sidor/8_Admin.py", "sidor/10_Läs.py", "sidor/11_Flöden.py", "sidor/12_Omaskning.py"],
)
def test_pages_with_links_run_inside_the_menu(page, tmp_path, monkeypatch):
    """Riktiga ``st.page_link`` mot den riktiga menyn: en oregistrerad sida ger fel."""
    from streamlit.testing.v1 import AppTest

    import db

    monkeypatch.setattr("page_review.PROJECT_ROOT", tmp_path)
    monkeypatch.setattr("config.CONFIG_FILE", tmp_path / "llm_config.json")
    text = tmp_path / "generated" / "text"
    text.mkdir(parents=True)
    (text / "1 — X.txt").write_text("text", encoding="utf-8")
    conn = db.connect()
    db.init_schema(conn)
    db.upsert_pdf_file(conn, pdf_stem="1 — X", source="palme", pdf_path="x.pdf")
    conn.close()
    at = AppTest.from_file(str(SRC / "webapp.py"), default_timeout=60).run()
    at.switch_page(page)
    at.query_params["doc"] = "1 — X"
    at.run()
    assert not at.exception, at.exception
