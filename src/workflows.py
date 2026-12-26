"""Arbetsflödena på sidan Flöden: vilka steg som hör ihop och i vilken ordning.

Admin är till för driften (jobb, logg, databas, inställningar); allt som bearbetar
eller granskar materialet hör till ett flöde här. En ny admin-synlig operation måste
få en plats i ``FLOWS`` eller ``ADMIN_OPERATIONS``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    """Ett steg: antingen en operation med formulär eller en länk till en granskningsvy."""

    title: str
    operation: str = ""
    page: str = ""
    params: tuple[tuple[str, str], ...] = ()
    text: str = ""
    link: str = ""


@dataclass(frozen=True)
class Flow:
    """Ett flöde: numrerade steg och de delsteg som sällan körs för sig."""

    id: str
    title: str
    intro: str
    steps: tuple[Step, ...]
    extra: tuple[str, ...] = ()
    needs_graph: bool = False

    @property
    def operations(self) -> tuple[str, ...]:
        return (*(s.operation for s in self.steps if s.operation), *self.extra)


FLOWS: tuple[Flow, ...] = (
    Flow(
        "nya", "Nya dokument",
        "Hämta nya PDF:er och gör dem sökbara. Ett enda steg räcker normalt.",
        (Step("Hämta och läs in allt nytt", "run-pipeline"),),
        extra=("ocr", "ocr-tesseract", "ocr-pages", "merge-pages", "merge-wpu", "ingest"),
    ),
    Flow(
        "granska", "Granska och skanna om",
        "Hitta sidor som lästs dåligt, jämför dem med PDF:en och läs om dem.",
        (
            Step("Poängsätt sidorna", "quality"),
            Step("Granska en sida", page="sidor/9_Sidgranskning.py",
                 text="Jämför PDF-sidan med texten. Därifrån kan du skanna om sidan eller "
                      "återställa en tidigare läsning.",
                 link="Öppna Sidgranskning"),
            Step("Skanna om många sidor", "rescan-pages"),
        ),
        extra=("rescan-page",),
    ),
    Flow(
        "text", "Förbättra texten",
        "Städa och rätta texten som redan är inläst. Avsluta med att uppdatera sökindexet.",
        (
            Step("Städa texten", "normalize"),
            Step("Rätta med AI", "llm-correct"),
            Step("Märk maskeringar", "detect-redactions"),
            Step("Översätt till svenska", "translate"),
            Step("Uppdatera sökindexet", "ingest"),
        ),
        extra=("build-user-words",),
    ),
    Flow(
        "graf", "Kunskapsgraf",
        "Hitta personer, platser och relationer, granska dem och uppdatera grafen.",
        (
            Step("Hitta personer och relationer", "extract-entities"),
            Step("Granska och uppdatera", page="sidor/3_Graf.py", params=(("vy", "granska"),),
                 text="Guiden analyserar underlaget, visar ett förslag i taget och uppdaterar "
                      "sedan grafen.",
                 link="Öppna granskningen"),
            Step("Utforska grafen", page="sidor/3_Graf.py",
                 text="Sök en person, en plats eller ett dokument och se vad det hänger ihop med.",
                 link="Öppna grafen"),
        ),
        extra=("graph-review", "graph-review-llm", "graph-sync", "load-graph", "load-documents"),
        needs_graph=True,
    ),
    Flow(
        "mordnatten", "Mordnatten",
        "Plocka ut iakttagelser från mordkvällen, kontrollera dem och granska resultatet.",
        (
            Step("Plocka ut iakttagelser", "extract-mordnatten"),
            Step("Kontrollera mot källan", "verify-mordnatten"),
            Step("Granska iakttagelserna", page="sidor/7_Mordnatten.py",
                 params=(("vy", "Granskning"),),
                 text="Godkänn, rätta eller avvisa de iakttagelser som kontrollen lämnat till dig.",
                 link="Öppna granskningen"),
        ),
        needs_graph=True,
    ),
    Flow(
        "omaskning", "Omaskning",
        "Låt en LLM försöka härleda vad som döljs bakom maskeringar med hjälp av andra dokument och valfri webbsök, och granska förslagen. Källtexten ändras aldrig.",
        (
            Step("Härled maskeringar", "unmask-redactions"),
            Step("Granska förslag", page="sidor/12_Omaskning.py",
                 text="Läs varje maskering i sitt sammanhang, kontrollera beläggen och "
                      "godkänn eller avvisa förslagen.",
                 link="Öppna granskningen"),
        ),
    ),
)

# Driften av grafdatabasen, i den ordning korten visas i Admin → Databas.
ADMIN_OPERATIONS: tuple[str, ...] = (
    "neo4j-start", "neo4j-stop", "neo4j-status",
    "neo4j-backup", "neo4j-restore", "reset-mordnatten",
)


def flow_by_id(flow_id: str | None) -> Flow:
    """Flödet med det namnet; okänt eller tomt namn ger det första."""
    return next((f for f in FLOWS if f.id == flow_id), FLOWS[0])
