"""Webbgränssnittets meny (startas av ``scripts/web.py``).

Sju synliga sidor. Läsvyn och Sidgranskning står inte i menyn utan öppnas
från sitt sammanhang: en träff, ett dokument eller ett flöde. En ny sida i ``sidor/``
måste läggas till här, annars går den varken att länka till eller öppna. Mappen får
inte heta ``pages``: då visar Streamlit sin egen sidlista tills startsidan körts en gång.
"""

from __future__ import annotations

from dataclasses import dataclass

import streamlit as st


@dataclass(frozen=True)
class Entry:
    """En sida: fil relativt ``src/``, namn i menyn, ikon och adress."""

    path: str
    title: str
    icon: str
    url_path: str


MENU = (
    Entry("sidor/0_Sök.py", "Sök", ":material/search:", "Sök"),
    Entry("sidor/12_Omaskning.py", "Omaskning", ":material/lock_open:", "Omaskning"),
    Entry("Utredning.py", "Fråga", ":material/forum:", "Fråga"),
    Entry("sidor/7_Mordnatten.py", "Mordnatten", ":material/schedule:", "Mordnatten"),
    Entry("sidor/3_Graf.py", "Graf", ":material/hub:", "Graf"),
    Entry("sidor/2_Utredningspärm.py", "Pärm", ":material/bookmarks:", "Pärm"),
    Entry("sidor/11_Flöden.py", "Flöden", ":material/account_tree:", "Flöden"),
    Entry("sidor/8_Admin.py", "Admin", ":material/settings:", "Admin"),
)
LINKED = (
    Entry("sidor/10_Läs.py", "Läs", ":material/menu_book:", "Läs"),
    Entry("sidor/9_Sidgranskning.py", "Sidgranskning", ":material/fact_check:", "Sidgranskning"),
)


def main() -> None:
    pages = [
        st.Page(e.path, title=e.title, icon=e.icon, url_path=e.url_path, default=e is MENU[0],
                visibility="visible" if e in MENU else "hidden")
        for e in (*MENU, *LINKED)
    ]
    st.navigation(pages).run()


if __name__ == "__main__":
    main()
