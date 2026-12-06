"""Gemensamma inställningar för alla Neo4j-drivrutiner i projektet."""
from __future__ import annotations

# Servern skickar en notis (klassen UNRECOGNIZED, t.ex. GQL 01N52 "property key does
# not exist") för varje fråga som läser en egenskap, etikett eller relationstyp som
# ännu inte finns i grafen. Läsfrågorna gör det medvetet — originalfälten för en
# rättad tid finns först när något rättats — och Neo4j 6-drivrutinen skriver då hela
# frågan som varning till stderr vid varje sidkörning. Övriga notisklasser (t.ex.
# prestanda och föråldrad syntax) lämnas på.
DRIVER_OPTIONS: dict[str, object] = {"notifications_disabled_classifications": ["UNRECOGNIZED"]}
