# AGENTS.md

**palmemordsarkivet** gör ~11 000 PDF:er från palmemordsarkivet.se och wpu.nu
sökbara: download → OCR (Tesseract, Surya) → maskeringsdetektering → normalisering
→ kvalitet → LanceDB → RAG/MCP med vald LLM → Streamlit-UI. Kod, kommentarer,
docstrings och dokumentation skrivs på svenska.

## Arbetssätt

- Inga git-worktrees: vanlig branch i huvudcheckouten (`git switch -c <typ>/<namn>`).
- Kör aldrig `git commit`/`git push` eller `/cap` själv — användaren gör det.
- Använd relevanta Superpowers-skills före kodändringar.
- Uppdatera i samma ändring den dokumentation som påverkas: `README.md`,
  `docs/kom-igang.md`, `docs/teknisk-referens.md`, `docs/designbeslut.md` och
  denna fil. Pilotrapporterna (`docs/*-pilot.md`) är historik.
- **Läs `docs/designbeslut.md` för området du ändrar** — där står invarianterna
  som inte syns i koden (Utredning/MCP/webbsök, LLM-profiler, Mordnatten/ontologi,
  grafgranskning, OCR/Surya, omskanning, ingest, Admin/jobb).

## Kommandon

```bash
.venv/bin/python scripts/test.py            # pytest
.venv/bin/python scripts/test.py --static   # + ruff/mypy (som CI)
.venv/bin/python scripts/install.py --dev   # installera (alltid via install.py)
.venv/bin/python scripts/run_pipeline.py    # hela pipelinen
./web.sh                                    # Streamlit
```

Varje `scripts/X.py` har en genväg `./X.sh`; övriga kommandon står i
`docs/teknisk-referens.md`.

## Hårda regler (bevakas av tester)

- **Ny operation** = post i `src/operations/registry.py` + `scripts/X.py` som kör
  `run("<id>")` + `./X.sh` (bara `exec … "$@"`). Admin och CLI genereras ur
  registret; lägg aldrig flaggor på bara ena sidan. Varje fält i Admin behöver en
  punkt i `OPERATION_HELP`, layout bor i `FORM_LAYOUT` och `MAIN_FIELDS`
  (`src/admin_ui.py`). Lägg operationen i ett flöde eller i `ADMIN_OPERATIONS`
  (`src/workflows.py`).
- **Ny sida** läggs i `src/sidor/` (aldrig `src/pages/`) och registreras i
  `src/webapp.py`.
- **Ny toppnivåmodul i `src/`** → `py-modules` i `pyproject.toml`.
- **All SQLite-SQL** bor i `src/db/` och re-exporteras i `src/db/__init__.py`.
- Hårdkoda inte CPU-standarder; använd `cpu_jobs()` i registret.

## Loggning

Logga *varför* (fil/sida/id, jämfört värde, skäl att hoppa över), utan spam i
heta loopar och aldrig hemligheter eller hela dokumenttexter.
Pipeline/jobb: `ctx.log(..., level="debug"|"warning"|"error")` plus
`errors_log.log_error` för riktiga fel. Streamlit-sidor:
`web_log.get_logger("<namn>")`, aldrig `logging.getLogger`.

## Fallgropar

- Pinnade beroenden (`transformers<5`, `sentence-transformers<5`, `mcp<2`,
  `pyarrow<27`) — höj inte utan att läsa `docs/designbeslut.md`.
- Streamlit läser inte om importerade moduler vid rerun: starta om `./web.sh`.
- Neo4j-tester bara mot tom testdatabas (`NEO4J_TEST_URI`, lokalt port 17687) —
  aldrig `bolt://localhost:7687`, det är den riktiga grafen.
