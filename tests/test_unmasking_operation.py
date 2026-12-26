"""Tester för operationen unmask-redactions: register, Admin, flöde och skript."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import admin_ui
import workflows
from operations import adapters
from operations.context import OperationContext, TerminalSink
from operations.exceptions import OperationFailed
from operations.registry import get_registry

ROOT = Path(__file__).resolve().parents[1]


def test_unmask_operation_is_registered_with_expected_defaults_and_adapter():
    definition = get_registry().get("unmask-redactions")
    assert definition.label == "Härled maskeringar"
    assert definition.group == "Extraktion och graf"
    assert definition.admin_visible is True
    assert definition.mutating is True
    assert definition.confirmation and "kostnad" in definition.confirmation.lower()
    params = {p.name: p for p in definition.parameters}
    assert set(params) == {
        "profile", "limit", "pdf_stem", "dry_run", "force", "web_search",
        "web_search_profile", "max_web_searches", "max_turns", "text_dir",
    }
    expected_defaults = {
        "profile": "", "limit": 25, "pdf_stem": "", "dry_run": False, "force": False,
        "web_search": False, "web_search_profile": "", "max_web_searches": 2,
        "max_turns": 6,
    }
    for name, value in expected_defaults.items():
        assert params[name].default == value
    assert params["text_dir"].kind == "path"
    assert params["text_dir"].default == ROOT / "generated" / "text"
    assert params["web_search"].flags == ("--web-search",)
    assert params["max_web_searches"].flags == ("--max-web-searches",)
    assert params["max_turns"].flags == ("--max-turns",)
    assert params["pdf_stem"].flags == ("--pdf-stem",)


def test_unmask_admin_metadata_and_workflow_are_complete():
    definition = get_registry().get("unmask-redactions")
    help_text = admin_ui.operation_help("unmask-redactions")
    assert help_text.text
    visible = [p.name for p in definition.parameters if p.kind != "path"]
    explained = dict(help_text.options)
    assert sorted(explained) == sorted(visible)
    assert all(str(value).strip() for value in explained.values())
    assert "unmask-redactions" in admin_ui.FORM_LAYOUT
    assert "unmask-redactions" in admin_ui.MAIN_FIELDS
    labels = admin_ui.FORM_LAYOUT["unmask-redactions"].get("labels", {})
    assert labels.get("profile") == "LLM-profil"
    assert labels.get("web_search") == "Tillåt webbsök"

    flow = next(flow for flow in workflows.FLOWS if flow.id == "omaskning")
    assert "unmask-redactions" in flow.operations
    assert any(step.page == "sidor/12_Omaskning.py" for step in flow.steps)
    assert any(step.operation == "unmask-redactions" for step in flow.steps)


def test_unmask_adapter_passes_all_parameters(monkeypatch):
    calls: dict = {}

    def fake_run_unmask(**kwargs):
        calls.update(kwargs)
        return 0

    monkeypatch.setattr("unmasking.run.run_unmask", fake_run_unmask)
    context = OperationContext(sink=TerminalSink(), cancel_requested=lambda: False)
    params = {
        "profile": "P", "limit": 5, "pdf_stem": "A", "dry_run": True, "force": True,
        "web_search": True, "web_search_profile": "S", "max_web_searches": 3,
        "max_turns": 4, "text_dir": Path("/t"),
    }
    adapters.unmask_redactions_adapter(context, params)
    assert calls["profile"] == "P"
    assert calls["limit"] == 5
    assert calls["pdf_stem"] == "A"
    assert calls["dry_run"] is True
    assert calls["force"] is True
    assert calls["web_search"] is True
    assert calls["web_search_profile"] == "S"
    assert calls["max_web_searches"] == 3
    assert calls["max_turns"] == 4
    assert calls["text_dir"] == Path("/t")
    assert calls["context"] is context

    monkeypatch.setattr("unmasking.run.run_unmask", lambda **kwargs: 1)
    with pytest.raises(OperationFailed):
        adapters.unmask_redactions_adapter(context, params)


def test_unmask_scripts_and_shell_shortcut_are_wired():
    script = ROOT / "scripts" / "unmask_redactions.py"
    shell = ROOT / "unmask_redactions.sh"
    assert script.is_file()
    assert 'run("unmask-redactions")' in script.read_text(encoding="utf-8")
    assert shell.is_file()
    assert os.access(shell, os.X_OK)
    body = shell.read_text(encoding="utf-8")
    assert "scripts/unmask_redactions.py" in body
    assert '"$@"' in body
    assert body.count("exec ") == 1
    assert "case " not in body and "--help" not in body