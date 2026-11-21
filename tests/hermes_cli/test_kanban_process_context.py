"""ATLAS process concepts become executable through Kanban worker context."""
from __future__ import annotations

from pathlib import Path

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc


@pytest.fixture
def process_board(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    repo = tmp_path / "PAI"
    atlas = repo / "atlas"
    atlas.mkdir(parents=True)
    (repo / "spec.md").write_text(
        "# Specification\n\n## Capture\n\nCapture foundation-neutral input.\n\n"
        "## Other\n\nDo not inject this section.\n",
        encoding="utf-8",
    )
    concepts_path = atlas / "concepts.yml"
    concepts_path.write_text(
        "concepts:\n"
        "- id: process.capture\n"
        "  label: Capture\n"
        "  references: [doc:spec.md#capture]\n"
        "- id: process.rca\n"
        "  label: Root cause analysis\n"
        "  references: [skill:kanban-run-triage#procedure]\n",
        encoding="utf-8",
    )
    (home / "config.yaml").write_text(
        f"kanban:\n  process_concepts_path: {concepts_path}\n",
        encoding="utf-8",
    )
    skill = home / "skills" / "devops" / "kanban-run-triage"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: kanban-run-triage\n---\n\n# Kanban run triage\n\n"
        "## Procedure\n\nInspect the existing run before retrying.\n\n"
        "## Pitfalls\n\nDo not inject this skill section.\n",
        encoding="utf-8",
    )
    kb.init_db()
    return home


def test_worker_context_injects_referenced_process_doc_section(process_board):
    with kbc.connect_closing() as conn:
        task_id = kb.create_task(
            conn,
            title="Capture dogfood",
            body="Process: process.capture\n\nExercise the capture lifecycle.",
        )
        context = kb.build_worker_context(conn, task_id)

    assert "## ATLAS process spec — process.capture" in context
    assert "Capture foundation-neutral input." in context
    assert "Do not inject this section." not in context
    assert "doc:spec.md#capture" in context


def test_unknown_process_is_intake_warning_not_creation_failure(process_board):
    with kbc.connect_closing() as conn:
        task_id = kb.create_task(
            conn,
            title="Unknown process",
            body="Process: process.does-not-exist",
            assignee="default",
        )
        task = kb.get_task(conn, task_id)
        events = kb.list_events(conn, task_id)
        context = kb.build_worker_context(conn, task_id)

    assert task.status == "ready"
    warning_events = [event for event in events if event.kind == "process_warning"]
    assert len(warning_events) == 1
    assert "unknown ATLAS process id: process.does-not-exist" in warning_events[0].payload["warnings"]
    assert "## ATLAS process warnings" in context
    assert "unknown ATLAS process id: process.does-not-exist" in context


def test_worker_context_resolves_skill_reference_through_skill_catalog(process_board):
    with kbc.connect_closing() as conn:
        task_id = kb.create_task(
            conn,
            title="RCA dogfood",
            body="Process: process.rca",
        )
        context = kb.build_worker_context(conn, task_id)

    assert "## ATLAS process spec — process.rca" in context
    assert "Inspect the existing run before retrying." in context
    assert "Do not inject this skill section." not in context
    assert "skill:kanban-run-triage#procedure" in context


def test_create_tool_returns_process_warnings(process_board):
    import json
    from tools.kanban_tools import _handle_create

    result = json.loads(_handle_create({
        "title": "Unknown process via tool",
        "body": "Process: process.does-not-exist",
        "assignee": "default",
    }))

    assert result["ok"] is True
    assert result["process_warnings"] == ["unknown ATLAS process id: process.does-not-exist"]


def test_card_without_process_bypasses_atlas_resolution(process_board, monkeypatch):
    from hermes_cli import kanban_process_context

    def fail_if_configured_path_is_read():
        raise AssertionError("ATLAS config must not be read for a card without Process:")

    monkeypatch.setattr(kanban_process_context, "_configured_concepts_path", fail_if_configured_path_is_read)
    with kbc.connect_closing() as conn:
        task_id = kb.create_task(conn, title="Plain card", body="No process field here.")
        context = kb.build_worker_context(conn, task_id)
        events = kb.list_events(conn, task_id)

    assert "No process field here." in context
    assert "ATLAS process" not in context
    assert not [event for event in events if event.kind == "process_warning"]


def test_process_convention_documentation_is_not_a_card_field(process_board):
    with kbc.connect_closing() as conn:
        task_id = kb.create_task(
            conn,
            title="Document the convention",
            body=(
                "Add an optional `Process: process.<id>` convention to card bodies.\n\n"
                "```text\nProcess: not-metadata-inside-a-fence\n```"
            ),
        )
        context = kb.build_worker_context(conn, task_id)
        events = kb.list_events(conn, task_id)

    assert "ATLAS process warnings" not in context
    assert not [event for event in events if event.kind == "process_warning"]
