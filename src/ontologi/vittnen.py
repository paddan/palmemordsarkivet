"""Rätta ett vittnes namn, eller byt vittne på observationer som hör till någon annan.

Det är två olika fel. Ett **felläst namn** ("Anders Elan" för Anders Ekman) rättas på
vittnesposten: ``namn`` blir det rättade, ``original_namn`` det lästa. Ett **fel vittne**
uppstår när den förhörda är maskerad eller står som NN på sidan och modellen i stället tar
det enda utskrivna namnet; då flyttas observationerna till rätt post och
``original_vittne_id``/``original_vittne_namn`` sparas på observationen.

Är vittnet rätt fast titeln nämner någon annan bekräftas posten (``bekraftat_at``), så att
varningen försvinner.

Allt detta är mänskliga beslut och kontrolleras aldrig mot sidans text. De ändrar inte
observationens granskningsstatus: namnet är rättat, inte uppgiften bekräftad. En ny
extraktion skriver inte över ett rättat namn, behåller en bekräftelse och gör en flyttad
observation inaktuell i stället för att ta bort den (``load_graph``). Ett vittne som var
maskerat från början kan aldrig få ett namn här.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from ontologi.extraction import PLATSHALLARE_RE, normalize_text
from ontologi.identity_review import lock_witnesses
from ontologi.status import INAKTUELL, cypher
from ontologi.titelnamn import ar_initialer
from web_log import get_logger

_LOG = get_logger("mordnatten")
MAX_NAMN = 100

# ── Beslut ───────────────────────────────────────────────────────────────────

def kontrollera_namn(namn: object) -> str:
    """Namnet med hopvikta blanksteg; ``ValueError`` för tomt, platshållare eller maskering."""
    rent = " ".join(namn.split()) if isinstance(namn, str) else ""
    if not any(c.isalpha() for c in rent):
        raise ValueError("Ange ett namn med bokstäver.")
    if len(rent) > MAX_NAMN:
        raise ValueError(f"Namnet får vara högst {MAX_NAMN} tecken.")
    if PLATSHALLARE_RE.match(rent) or "[" in rent or "]" in rent:
        raise ValueError("En maskering eller platshållare är inget namn.")
    return rent


def _nu() -> str:
    return datetime.now(UTC).isoformat()


def _satt_namn(tx, witness_id: str, namn: str, at: str) -> str | None:
    """Sätt det rättade namnet och bevara det först lästa; ger det tidigare namnet."""
    row = tx.run("MATCH (v:Vittne {id:$id}) RETURN v.namn AS namn", id=witness_id).single()
    if row is None:
        raise ValueError("Vittnesposten saknas.")
    tx.run("""MATCH (v:Vittne {id:$id})
              SET v.original_namn = coalesce(v.original_namn, v.namn, $namn),
                  v.namn_rattat_at = $at, v.namn = $namn, v.namn_norm = $norm,
                  v.initialer = $initialer""",
           id=witness_id, namn=namn, norm=normalize_text(namn), at=at,
           initialer=ar_initialer(namn)).consume()
    tidigare: str | None = row["namn"]
    return tidigare


def rename_witness(session, witness_id: str, namn: str) -> None:
    """Rätta ett felläst namn på en vittnespost och bevara det lästa som original."""
    rent = kontrollera_namn(namn)

    def skriv(tx):
        lock_witnesses(tx)
        tidigare = _satt_namn(tx, witness_id, rent, _nu())
        _LOG.debug("Vittne %s: namn %r -> %r", witness_id, tidigare, rent)

    session.execute_write(skriv)


def confirm_witness(session, witness_id: str) -> None:
    """Spara att postens vittne är rätt trots att titeln nämner någon annan."""
    _satt_bekraftelse(session, witness_id, _nu())


def unconfirm_witness(session, witness_id: str) -> None:
    """Ångra bekräftelsen; varningen räknas då ut på nytt."""
    _satt_bekraftelse(session, witness_id, None)


def _satt_bekraftelse(session, witness_id: str, at: str | None) -> None:
    def skriv(tx):
        lock_witnesses(tx)
        if not _bekrafta(tx, witness_id, at):
            raise ValueError("Vittnesposten saknas.")
        _LOG.debug("Vittne %s: %s", witness_id, "bekräftat" if at else "bekräftelsen ångrad")

    session.execute_write(skriv)


def _bekrafta(tx, witness_id: str, at: str | None) -> bool:
    """Sätt eller ta bort (``None``) bekräftelsen; ``False`` om posten saknas."""
    return tx.run("MATCH (v:Vittne {id:$id}) SET v.bekraftat_at=$at RETURN v.id AS id",
                  id=witness_id, at=at).single() is not None


_AGARE_CYPHER = """
MATCH (o:Observation) WHERE o.id IN $ids
OPTIONAL MATCH (o)-[:LÄMNAD_AV]->(v)
RETURN o.id AS id, o.stem AS stem, o.status AS status, o.vittne_rattat_at AS rattat,
       v.id AS vittne_id, v.namn AS namn, coalesce(v:MaskadUppgift, false) AS maskad
"""

# En post som ingen längre pekar på städas, men aldrig en med rättat namn.
_STADA_CYPHER = """
MATCH (v) WHERE v.id IN $ids AND (v:Vittne OR v:MaskadUppgift) AND v.namn_rattat_at IS NULL
  AND NOT (v)--()
DELETE v
"""

# Bekräftelsen är motsagd när alla aktiva iakttagelser har flyttats från posten. Inaktuella
# kan hålla kvar den, och en ny inläsning skulle annars ärva beslutet.
_SLAPP_BEKRAFTELSE_CYPHER = cypher("""
MATCH (v:Vittne) WHERE v.id IN $ids AND v.bekraftat_at IS NOT NULL
  AND NOT EXISTS { MATCH (o:Observation)-[:LÄMNAD_AV]->(v) WHERE o.status <> @INAKTUELL }
REMOVE v.bekraftat_at
""")


def _agare(tx, observation_ids: Sequence[str]) -> list[dict]:
    ids = sorted(set(observation_ids))
    rows: list[dict] = tx.run(_AGARE_CYPHER, ids=ids).data()
    if not ids or len(rows) != len(ids):
        raise ValueError("Minst en observation saknas.")
    if any(r["status"] == INAKTUELL for r in rows):
        raise ValueError("En inaktuell observation kan inte ändras.")
    return rows


def _malpost(tx, stem: str, namn: str) -> str:
    """Dokumentets vittnespost med namnet; skapas om den saknas."""
    norm = normalize_text(namn)
    row = tx.run("""MATCH (v:Vittne {stem:$stem, namn_norm:$norm})
                    RETURN v.id AS id ORDER BY id LIMIT 1""", stem=stem, norm=norm).single()
    if row is not None:
        return str(row["id"])
    vid = f"{stem}#{norm}"
    if tx.run("MATCH (v:Vittne {id:$id}) RETURN v.id AS id", id=vid).single() is not None:
        # Posten lästes med det här namnet men har rättats till ett annat.
        vid += "#granskning"
    tx.run("""MERGE (v:Vittne {id:$id})
              ON CREATE SET v.namn=$namn, v.namn_norm=$norm, v.stem=$stem,
                            v.namn_kalla='granskning', v.initialer=$initialer""",
           id=vid, namn=namn, norm=norm, stem=stem, initialer=ar_initialer(namn)).consume()
    return vid


def _koppla(tx, oid: str, vittne_id: str | None, stem: str | None) -> None:
    """Ersätt observationens vittne; ``None`` ger en egen maskerad uppgift."""
    tx.run("MATCH (:Observation {id:$id})-[r:LÄMNAD_AV]->() DELETE r", id=oid).consume()
    if vittne_id is not None:
        tx.run("""MATCH (o:Observation {id:$id}), (v:Vittne {id:$vid})
                  MERGE (o)-[:LÄMNAD_AV]->(v)""", id=oid, vid=vittne_id).consume()
        return
    tx.run("""MATCH (o:Observation {id:$id})
              MERGE (m:MaskadUppgift {id:$mid})
              SET m.stem=$stem, m.kategori='okänd', m.lokalt_id=$id
              MERGE (o)-[:LÄMNAD_AV]->(m)""", id=oid, mid=f"{oid}#m", stem=stem).consume()


def change_witness(session, observation_ids: Sequence[str], *, namn: str | None) -> None:
    """Flytta observationer i ett dokument till ett annat vittne.

    ``namn=None`` betyder att vittnet är okänt eller maskerat. Första vittnet sparas på
    observationen så att bytet kan ångras.
    """
    rent = None if namn is None else kontrollera_namn(namn)

    def skriv(tx):
        lock_witnesses(tx)
        rows = _agare(tx, observation_ids)
        if any(r["maskad"] and r["rattat"] is None for r in rows):
            raise ValueError("Ett maskerat vittne kan inte få ett namn.")
        if len({r["stem"] for r in rows}) != 1:
            raise ValueError("Observationerna måste komma ur samma dokument.")
        stem = rows[0]["stem"]
        mal = None if rent is None else _malpost(tx, stem, rent)
        at = _nu()
        for r in rows:
            if r["vittne_id"] == mal and mal is not None:
                continue
            tx.run("""MATCH (o:Observation {id:$id}) WHERE o.vittne_rattat_at IS NULL
                      SET o.original_vittne_id=$vid, o.original_vittne_namn=$namn""",
                   id=r["id"], vid=r["vittne_id"], namn=r["namn"]).consume()
            tx.run("MATCH (o:Observation {id:$id}) SET o.vittne_rattat_at=$at",
                   id=r["id"], at=at).consume()
            _koppla(tx, r["id"], mal, stem)
            _LOG.debug("Observation %s: vittne %s -> %s", r["id"], r["vittne_id"], mal or "okänt")
        tx.run(_SLAPP_BEKRAFTELSE_CYPHER, ids=[r["vittne_id"] for r in rows]).consume()
        tx.run(_STADA_CYPHER, ids=[r["vittne_id"] for r in rows]).consume()

    session.execute_write(skriv)


def restore_witness(session, observation_ids: Sequence[str]) -> None:
    """Ångra vittnesbyten: tillbaka till det vittne som extraktionen angav."""
    def skriv(tx):
        lock_witnesses(tx)
        rows = _agare(tx, observation_ids)
        if any(r["rattat"] is None for r in rows):
            raise ValueError("Vittnet har inte ändrats.")
        for r in rows:
            orig = tx.run("""MATCH (o:Observation {id:$id})
                             RETURN o.original_vittne_id AS id, o.original_vittne_namn AS namn""",
                          id=r["id"]).single()
            if orig["id"] is not None:
                namn = orig["namn"] or ""
                tx.run("""MERGE (v:Vittne {id:$vid})
                          ON CREATE SET v.namn=$namn, v.namn_norm=$norm, v.stem=$stem,
                                        v.namn_kalla='sida', v.initialer=$initialer""",
                       vid=orig["id"], namn=namn, norm=normalize_text(namn), stem=r["stem"],
                       initialer=ar_initialer(namn)).consume()
                _koppla(tx, r["id"], orig["id"], r["stem"])
            tx.run("""MATCH (o:Observation {id:$id})
                      REMOVE o.original_vittne_id, o.original_vittne_namn, o.vittne_rattat_at""",
                   id=r["id"]).consume()
            _LOG.debug("Observation %s: vittnesbytet ångrat (%s -> %s)", r["id"],
                       r["vittne_id"], orig["id"])
        tx.run(_STADA_CYPHER, ids=[r["vittne_id"] for r in rows]).consume()

    session.execute_write(skriv)


_ANDRADE_CYPHER = cypher("""
MATCH (o:Observation) WHERE o.vittne_rattat_at IS NOT NULL AND o.status <> @INAKTUELL
OPTIONAL MATCH (o)-[:LÄMNAD_AV]->(v)
RETURN o.id AS id, o.stem AS stem, o.sida AS sida, o.original_vittne_namn AS fran, v.namn AS till
ORDER BY o.stem, o.sida, o.id
""")


def changed_observations(session) -> list[dict]:
    """Aktiva observationer vars vittne en människa har bytt."""
    rows: list[dict] = session.run(_ANDRADE_CYPHER).data()
    return rows


# ── Säkerhetskopia (anropas av ``ontologi.backup`` i dess transaktioner) ─────

_EXPORT_NAMN = """
MATCH (v:Vittne) WHERE v.namn_rattat_at IS NOT NULL
RETURN v.id AS id, v.namn AS namn, v.original_namn AS original_namn,
       v.namn_rattat_at AS namn_rattat_at ORDER BY v.id
"""
_EXPORT_BEKRAFTELSER = """
MATCH (v:Vittne) WHERE v.bekraftat_at IS NOT NULL
RETURN v.id AS id, v.bekraftat_at AS bekraftat_at ORDER BY v.id
"""
_EXPORT_BYTEN = cypher("""
MATCH (o:Observation) WHERE o.vittne_rattat_at IS NOT NULL AND o.status <> @INAKTUELL
OPTIONAL MATCH (o)-[:LÄMNAD_AV]->(v:Vittne)
RETURN o.id AS id, v.id AS vittne_id, v.namn AS vittne_namn,
       o.original_vittne_id AS original_vittne_id,
       o.original_vittne_namn AS original_vittne_namn,
       o.vittne_rattat_at AS vittne_rattat_at ORDER BY o.id
""")


def export_beslut(tx) -> dict[str, list[dict]]:
    return {"vittnesbyten": tx.run(_EXPORT_BYTEN).data(), "vittnesnamn": tx.run(_EXPORT_NAMN).data(),
            "vittnesbekraftelser": tx.run(_EXPORT_BEKRAFTELSER).data()}


def validera_beslut(data: dict) -> None:
    """Fälten i en kopia: id:n som text och namn som får vara vittnesnamn."""
    for row in data.get("vittnesnamn", []):
        kontrollera_namn(row.get("namn"))
        if not isinstance(row.get("original_namn"), str):
            raise ValueError("Det lästa namnet saknas i vittnesnamn.")
    for row in data.get("vittnesbekraftelser", []):
        if not isinstance(row.get("bekraftat_at"), str) or not row["bekraftat_at"]:
            raise ValueError("Tidpunkten saknas i vittnesbekraftelser.")
    for row in data.get("vittnesbyten", []):
        for key in ("vittne_id", "vittne_namn", "original_vittne_id", "original_vittne_namn"):
            if row.get(key) is not None and not isinstance(row[key], str):
                raise ValueError(f"Ogiltig egenskap {key} i vittnesbyten.")
        if row.get("vittne_id") is not None:
            kontrollera_namn(row.get("vittne_namn"))


def aterstall_byte(tx, row: dict) -> bool:
    """Återställ ett vittnesbyte; ``False`` om observationen saknas eller är inaktuell."""
    obs = tx.run("MATCH (o:Observation {id:$id}) RETURN o.stem AS stem, o.status AS status",
                 id=row["id"]).single()
    if obs is None or obs["status"] == INAKTUELL:
        return False
    vid, namn = row.get("vittne_id"), row.get("vittne_namn")
    if vid is not None:
        tx.run("""MERGE (v:Vittne {id:$id})
                  ON CREATE SET v.namn=$namn, v.namn_norm=$norm, v.stem=$stem,
                                v.namn_kalla='granskning', v.initialer=$initialer""",
               id=vid, namn=namn, norm=normalize_text(namn), stem=obs["stem"],
               initialer=ar_initialer(namn)).consume()
    _koppla(tx, row["id"], vid, obs["stem"])
    tx.run("""MATCH (o:Observation {id:$id})
              SET o.original_vittne_id=$ovid, o.original_vittne_namn=$onamn, o.vittne_rattat_at=$at""",
           id=row["id"], ovid=row.get("original_vittne_id"), onamn=row.get("original_vittne_namn"),
           at=row.get("vittne_rattat_at") or _nu()).consume()
    return True


def aterstall_namn(tx, row: dict) -> bool:
    """Återställ ett rättat namn; ``False`` om posten saknas."""
    if tx.run("MATCH (v:Vittne {id:$id}) RETURN v.id AS id", id=row["id"]).single() is None:
        return False
    _satt_namn(tx, row["id"], kontrollera_namn(row["namn"]), row.get("namn_rattat_at") or _nu())
    tx.run("MATCH (v:Vittne {id:$id}) SET v.original_namn=$namn",
           id=row["id"], namn=row["original_namn"]).consume()
    return True


def aterstall_bekraftelse(tx, row: dict) -> bool:
    """Återställ en bekräftelse; ``False`` om posten saknas."""
    return _bekrafta(tx, row["id"], row["bekraftat_at"])
