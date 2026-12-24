from pathlib import Path

import pytest

from edith_x.interfaces.mcp.daily_context import build_context


def test_context_is_bounded_and_ignores_excluded_files(tmp_path: Path):
    (tmp_path / "rules.py").write_text(
        "# " + ("Unrelated detail\n" * 30) + "\n"
        "def route_refund_limit():\n"
        "    APP_API_KEY = 'example-fixture'\n"
        "    return 'finance_approvals'\n",
        encoding="utf-8",
    )
    (tmp_path / "credentials.txt").write_text("route_refund_limit hidden file", encoding="utf-8")
    (tmp_path / "notes.md").write_text("Tuesday meetings", encoding="utf-8")
    result = build_context(tmp_path, "Where is route_refund_limit?", max_chars=500)
    assert [item["path"] for item in result["files"]] == ["rules.py"]
    assert "def route_refund_limit" in result["context"]
    assert "example-fixture" not in result["context"]
    assert 0 < result["context_chars"] <= 500
    assert result["context_chars"] < result["full_file_chars"]
    command = result["verification_command"]
    assert command.startswith("rg -n -C 3 -U -i -m 6 --max-columns 240 ")
    assert "route_refund_limit" in command
    assert "rules.py" in command and "credentials.txt" not in command


def test_explicit_scope_cannot_escape_workspace(tmp_path: Path):
    with pytest.raises(ValueError, match="inside the workspace"):
        build_context(tmp_path, "refund", scope="..")


def test_named_component_beats_a_generic_design_document(tmp_path: Path):
    component = tmp_path / "apprentice"
    component.mkdir()
    (component / "server.py").write_text(
        "def save_state():\n    ...\n", encoding="utf-8"
    )
    (tmp_path / "design.md").write_text(
        "State persistence and restart implementation. State restart failures.\n",
        encoding="utf-8",
    )
    result = build_context(tmp_path, "Apprentice state persistence restart implementation.")
    assert result["files"][0]["path"] == "apprentice/server.py"
    assert "apprentice/server.py" in result["verification_command"]


def test_location_query_surfaces_configured_path_and_default(tmp_path: Path):
    (tmp_path / "server.py").write_text(
        "# Learn and restore saved state.\n"
        + "# unrelated\n" * 80
        + 'state_dir = os.getenv("WORKFLOW_STATE_DIR", "storage/workflow")\n',
        encoding="utf-8",
    )
    result = build_context(tmp_path, "Where is learning state stored?", max_chars=500)
    assert 'WORKFLOW_STATE_DIR", "storage/workflow' in result["context"]
    assert "WORKFLOW_STATE_DIR" in result["verification_command"]


def test_verified_excerpt_keeps_uppercase_python_function_body(tmp_path: Path):
    path = tmp_path / "ROUTING.PY"
    path.write_text("def reconcile_invoice():\n" + "    pass\n" * 8
                    + "    return 'approved'\n", encoding="utf-8")
    result = build_context(tmp_path, "reconcile_invoice", max_chars=500, verify=True)
    assert result["verified"]
    assert "10:     return 'approved'" in result["context"]


def test_verified_context_never_returns_a_credential_in_rg_context(tmp_path: Path):
    (tmp_path / "ledger.py").write_text(
        "def ledger():\n    token = 'dummy-secret'\n    return 1\n", encoding="utf-8")
    result = build_context(tmp_path, "ledger", max_chars=500, verify=True)
    assert result["verified"] and "dummy-secret" not in result["context"]
