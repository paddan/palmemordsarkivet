"""Tester för målidentifiering, fingeravtryck och urval i omaskningen."""

from __future__ import annotations

from unmasking.targets import (
    CONTEXT_CHARS,
    discover_targets,
    page_hash,
    select_targets,
    target_fingerprint,
)


def test_discover_targets_orders_pages_and_extracts_context(tmp_path):
    (tmp_path / "B.txt").write_text(
        "första [MASKAD] andra\fandra [MASKAD]", encoding="utf-8"
    )
    (tmp_path / "A.txt").write_text(
        "A-början [MASKAD] mitt [MASKAD] slut", encoding="utf-8"
    )

    targets = discover_targets(tmp_path)

    assert [(t["pdf_stem"], t["page_num"], t["mask_index"]) for t in targets] == [
        ("A", 1, 0), ("A", 1, 1), ("B", 1, 0), ("B", 2, 0),
    ]
    first = targets[0]
    assert first["context_before"] == "A-början "
    assert first["context_after"] == " mitt [MASKAD] slut"
    second = targets[1]
    assert second["context_before"] == "A-början [MASKAD] mitt "
    assert second["context_after"] == " slut"
    assert first["page_hash"] == second["page_hash"] == page_hash(
        "A-början [MASKAD] mitt [MASKAD] slut"
    )
    assert targets[2]["page_hash"] != targets[3]["page_hash"]
    assert len(first["page_hash"]) == 64


def test_discover_targets_handles_no_text_and_only_final_pagebreak(tmp_path):
    assert discover_targets(tmp_path) == []
    (tmp_path / "utan.txt").write_text("ingen maskering\falls", encoding="utf-8")
    assert discover_targets(tmp_path) == []
    (tmp_path / "sista.txt").write_text("sida ett\fsida två [MASKAD]\f", encoding="utf-8")
    targets = discover_targets(tmp_path)
    assert [(t["page_num"], t["mask_index"]) for t in targets] == [(2, 0)]
    (tmp_path / "lang.txt").write_text("x" * 500 + "[MASKAD]" + "y" * 500, encoding="utf-8")
    lang = discover_targets(tmp_path)[0]
    assert len(lang["context_before"]) == CONTEXT_CHARS
    assert len(lang["context_after"]) == CONTEXT_CHARS


def _target(tid: int, stem: str = "A", page: int = 1) -> dict:
    return {"id": tid, "pdf_stem": stem, "page_num": page, "mask_index": tid,
            "page_hash": f"h{tid}", "context_before": "", "context_after": ""}


def test_select_targets_skips_processed_and_repeated_errors_but_force_includes():
    targets = [_target(1), _target(2), _target(3), _target(4), _target(5, stem="B")]
    fingerprints = {t["id"]: f"fp{t['id']}" for t in targets}
    latest = {
        1: {"fingerprint": "fp1", "status": "forslag"},
        2: {"fingerprint": "fp2", "status": "inga_forslag"},
        3: {"fingerprint": "fp3", "status": "fel"},
        4: {"fingerprint": "annat", "status": "forslag"},
    }
    errors = {3: 2}
    selected, skipped = select_targets(
        targets, fingerprints=fingerprints, latest_results=latest,
        error_counts=errors, limit=0,
    )
    assert [t["id"] for t in selected] == [4, 5]
    assert skipped == {"dokumentfilter": 0, "redan_behandlade": 2, "upprepade_fel": 1}

    errors = {3: 1}
    selected, skipped = select_targets(
        targets, fingerprints=fingerprints, latest_results=latest,
        error_counts=errors, limit=0, pdf_stem="A",
    )
    assert [t["id"] for t in selected] == [3, 4]
    assert skipped["redan_behandlade"] == 2
    assert skipped["dokumentfilter"] == 1

    selected, _ = select_targets(
        targets, fingerprints=fingerprints, latest_results=latest,
        error_counts=errors, limit=2, force=True,
    )
    assert [t["id"] for t in selected] == [1, 2]
    selected, _ = select_targets(
        targets, fingerprints=fingerprints, latest_results=latest,
        error_counts={}, limit=1, pdf_stem="A",
    )
    assert [t["id"] for t in selected] == [3]


def test_target_fingerprint_changes_with_profile_model_prompt_and_page_hash():
    target = {"page_hash": "h1"}
    base = target_fingerprint(target, profile="P", model="M", prompt_version=1)
    assert base != target_fingerprint({"page_hash": "h2"}, profile="P", model="M",
                                      prompt_version=1)
    assert base != target_fingerprint(target, profile="Q", model="M", prompt_version=1)
    assert base != target_fingerprint(target, profile="P", model="N", prompt_version=1)
    assert base != target_fingerprint(target, profile="P", model="M", prompt_version=2)
    assert base == target_fingerprint(target, profile="P", model="M", prompt_version=1)
    assert len(base) == 64