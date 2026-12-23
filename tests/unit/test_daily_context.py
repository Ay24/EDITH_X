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


def test_explicit_scope_cannot_escape_workspace(tmp_path: Path):
    with pytest.raises(ValueError, match="inside the workspace"):
        build_context(tmp_path, "refund", scope="..")
