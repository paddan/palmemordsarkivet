"""Tester för omaskningslagret i state.db (migration 21)."""

from __future__ import annotations

from db import (
    SCHEMA_VERSION,
    connect,
    count_unmask_review_items,
    count_unmask_target_errors,
    create_unmask_run,
    finish_unmask_run,
    get_unmask_target_result,
    init_schema,
    list_accepted_unmask_suggestions,
    list_unmask_review_items,
    list_unmask_runs,
    list_unmask_target_stems,
    list_unmask_targets,
    record_unmask_result,
    save_unmask_suggestions,
    schema_version,
    set_unmask_suggestion_status,
    sync_unmask_targets,
    unmask_counts,
)


def _target(stem: str = "A", page: int = 1, index: int = 0, page_hash: str = "h1") -> dict:
    return {
        "pdf_stem": stem,
        "page_num": page,
        "mask_index": index,
        "page_hash": page_hash,
        "context_before": "före",
        "context_after": "efter",
    }


def _fresh(tmp_path):
    conn = connect(tmp_path / "state.db")
    init_schema(conn)
    return conn


def _suggestion(varde: str = "Per Lindqvist", *, web: bool = False) -> dict:
    evidence: list[dict] = [{
        "typ": "arkiv", "source": "281.txt", "page": 3, "citat": "ordagrant citat",
    }]
    if web:
        evidence.append({
            "typ": "webb", "url": "https://example.se/a", "titel": "Titel", "utdrag": "Utdrag",
        })
    return {
        "varde": varde,
        "kategori": "namn",
        "sakerhet": "medel",
        "motivering": "Framgår av annan sida.",
        "evidence": evidence,
    }


def test_migration_21_creates_tables_and_version(tmp_path):
    conn = _fresh(tmp_path)
    try:
        assert SCHEMA_VERSION == 21
        assert schema_version(conn) == 21
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert {
            "unmask_targets", "unmask_runs", "unmask_results",
            "unmask_suggestions", "unmask_evidence",
        } <= tables
    finally:
        conn.close()


def test_sync_unmask_targets_roundtrip_and_stale_marking(tmp_path):
    conn = _fresh(tmp_path)
    try:
        first = sync_unmask_targets(conn, [_target("A", 1, 0, "h1"), _target("B", 2, 0, "h2")])
        assert first == {"upserted": 2, "deactivated": 0}
        active = list_unmask_targets(conn)
        assert [(t["pdf_stem"], t["page_num"], t["page_hash"]) for t in active] == [
            ("A", 1, "h1"), ("B", 2, "h2"),
        ]

        second = sync_unmask_targets(conn, [_target("A", 1, 0, "h1"), _target("C", 1, 0, "h3")])
        assert second == {"upserted": 2, "deactivated": 1}
        assert [t["pdf_stem"] for t in list_unmask_targets(conn)] == ["A", "C"]
        stale = [t for t in list_unmask_targets(conn, active_only=False) if t["pdf_stem"] == "B"]
        assert stale and stale[0]["active"] == 0
        assert [t["pdf_stem"] for t in list_unmask_targets(conn, pdf_stem="C")] == ["C"]
    finally:
        conn.close()


def test_suggestions_evidence_supersede_and_status_changes(tmp_path):
    conn = _fresh(tmp_path)
    try:
        sync_unmask_targets(conn, [_target()])
        target_id = list_unmask_targets(conn)[0]["id"]
        run_id = create_unmask_run(
            conn, profile="Test", model="m", prompt_version=1, params={}, selected_targets=1,
        )
        ids = save_unmask_suggestions(
            conn, run_id=run_id, target_id=target_id,
            suggestions=[_suggestion("Anna", web=True), _suggestion("Bertil")],
        )
        assert len(ids) == 2
        items = list_unmask_review_items(conn)
        suggestions = items[0]["suggestions"]
        assert {s["varde"] for s in suggestions} == {"Anna", "Bertil"}
        anna = next(s for s in suggestions if s["varde"] == "Anna")
        assert [e["typ"] for e in anna["evidence"]] == ["arkiv", "webb"]
        assert anna["evidence"][1]["url"] == "https://example.se/a"

        assert set_unmask_suggestion_status(conn, ids[0], "accepted") is True
        assert set_unmask_suggestion_status(conn, ids[1], "pending") is True
        assert set_unmask_suggestion_status(conn, 999999, "accepted") is False
        for bad in ("superseded", "okänd"):
            try:
                set_unmask_suggestion_status(conn, ids[0], bad)
            except ValueError:
                pass
            else:
                raise AssertionError(f"status {bad!r} skulle avvisas")

        later_run = create_unmask_run(
            conn, profile="Test", model="m", prompt_version=1, params={}, selected_targets=1,
        )
        save_unmask_suggestions(
            conn, run_id=later_run, target_id=target_id,
            suggestions=[_suggestion("Cesar")],
        )
        by_value = {s["varde"]: s for s in list_unmask_review_items(conn)[0]["suggestions"]}
        assert by_value["Anna"]["status"] == "accepted"
        assert by_value["Bertil"]["status"] == "superseded"
        assert by_value["Cesar"]["status"] == "pending"
        anna = by_value["Anna"]
        assert anna["reviewed_at"] is not None
    finally:
        conn.close()


def test_review_filters_counts_runs_results_and_accepted_lookup(tmp_path):
    conn = _fresh(tmp_path)
    try:
        sync_unmask_targets(conn, [
            _target("A", 1, 0, "h1"), _target("A", 1, 1, "h1"),
            _target("B", 2, 0, "h2"), _target("C", 1, 0, "h3"),
        ])
        targets = {(t["pdf_stem"], t["mask_index"]): t["id"] for t in list_unmask_targets(conn)}
        run_id = create_unmask_run(
            conn, profile="Test", model="m", prompt_version=1, params={"limit": 1},
            selected_targets=4,
        )
        finish_unmask_run(
            conn, run_id, status="succeeded", processed_targets=4, suggestions=2,
            errors=1, cost_usd=0.5, web_searches=3, note="",
        )
        record_unmask_result(
            conn, run_id=run_id, target_id=targets[("A", 0)], fingerprint="fp1",
            status="forslag", reason="", web_searches=1, cost_usd=0.1,
        )
        record_unmask_result(
            conn, run_id=run_id, target_id=targets[("A", 1)], fingerprint="fp1",
            status="fel", reason="trasig JSON", web_searches=0, cost_usd=None,
        )
        record_unmask_result(
            conn, run_id=run_id, target_id=targets[("A", 1)], fingerprint="fp1",
            status="fel", reason="trasig JSON igen", web_searches=0, cost_usd=None,
        )
        record_unmask_result(
            conn, run_id=run_id, target_id=targets[("B", 0)], fingerprint="fp2",
            status="inga_forslag", reason="inget belägg", web_searches=0, cost_usd=0.2,
        )
        accepted_id = save_unmask_suggestions(
            conn, run_id=run_id, target_id=targets[("A", 0)],
            suggestions=[_suggestion("Per", web=True)],
        )[0]
        rejected_id = save_unmask_suggestions(
            conn, run_id=run_id, target_id=targets[("B", 0)],
            suggestions=[_suggestion("Fel namn")],
        )[0]
        set_unmask_suggestion_status(conn, accepted_id, "accepted")
        set_unmask_suggestion_status(conn, rejected_id, "rejected")

        assert get_unmask_target_result(conn, targets[("A", 1)], "annan")["status"] == "fel"
        assert count_unmask_target_errors(conn, targets[("A", 1)], "fp1") == 2
        assert count_unmask_target_errors(conn, targets[("A", 1)], "fp2") == 0

        assert unmask_counts(conn) == {
            "targets": 4, "pending": 0, "accepted": 1, "rejected": 1, "no_suggestion": 2,
        }
        assert [i["pdf_stem"] for i in list_unmask_review_items(conn, status="accepted")] == ["A"]
        assert [i["pdf_stem"] for i in list_unmask_review_items(conn, status="rejected")] == ["B"]
        assert len(list_unmask_review_items(conn, status="no_suggestion")) == 2
        assert len(list_unmask_review_items(conn, pdf_stem="A")) == 2
        assert len(list_unmask_review_items(conn, query="PER")) == 1
        assert list_unmask_review_items(conn, include_stale=False)[0]["active"] in (0, 1)

        accepted = list_accepted_unmask_suggestions(conn, "A", 1)
        assert [(s["varde"], s["status"]) for s in accepted] == [("Per", "accepted")]
        assert accepted[0]["evidence"][1]["typ"] == "webb"
        assert list_accepted_unmask_suggestions(conn, "A", 2) == []

        runs = list_unmask_runs(conn, limit=5)
        assert len(runs) == 1
        assert runs[0]["status"] == "succeeded"
        assert runs[0]["cost_usd"] == 0.5
        assert runs[0]["params_json"]
    finally:
        conn.close()


def test_review_items_are_paged_and_counted_with_the_same_filter(tmp_path):
    conn = _fresh(tmp_path)
    try:
        sync_unmask_targets(conn, [
            *[_target("A", n, 0, f"h{n}") for n in range(1, 6)],
            {**_target("Ö", 1, 0, "hö"), "context_before": "ÅKE Ängström"},
        ])
        sync_unmask_targets(conn, [
            *[_target("A", n, 0, f"h{n}") for n in range(1, 5)],
            {**_target("Ö", 1, 0, "hö"), "context_before": "ÅKE Ängström"},
        ])
        assert count_unmask_review_items(conn) == 5
        assert count_unmask_review_items(conn, include_stale=True) == 6
        page = list_unmask_review_items(conn, limit=2, offset=2)
        assert [i["page_num"] for i in page] == [3, 4]
        assert len(list_unmask_review_items(conn)) == 5
        assert count_unmask_review_items(conn, query="åke ä") == 1
        assert list_unmask_review_items(conn, query="åke ä")[0]["pdf_stem"] == "Ö"
        assert list_unmask_target_stems(conn) == ["A", "Ö"]
    finally:
        conn.close()
