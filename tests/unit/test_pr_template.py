"""Unit tests for PR template discovery, security checks, issue extraction, and offline render."""

from __future__ import annotations

from pathlib import Path

import pytest

from quill.core.pr_template import (
    MAX_TEMPLATE_BYTES,
    PRTemplate,
    discover_pr_templates,
    extract_issue_numbers,
    render_template_offline,
    resolve_pr_template,
)
from quill.domain.errors import ConfigError
from quill.domain.models import PRDescription, ProposalSource


def test_discover_pr_templates_respects_github_precedence(tmp_path: Path) -> None:
    (tmp_path / "pull_request_template.md").write_text("## Root\n", encoding="utf-8")
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "PULL_REQUEST_TEMPLATE.md").write_text("## Docs\n", encoding="utf-8")
    gh_multi = tmp_path / ".github" / "PULL_REQUEST_TEMPLATE"
    gh_multi.mkdir(parents=True)
    (gh_multi / "bugfix.md").write_text("## Bugfix\n", encoding="utf-8")
    (gh_multi / "feature.md").write_text("## Feature\n", encoding="utf-8")
    (tmp_path / ".github" / "pull_request_template.md").write_text(
        "## Primary\n",
        encoding="utf-8",
    )

    templates = discover_pr_templates(tmp_path)
    assert [item.path for item in templates] == [
        ".github/pull_request_template.md",
        ".github/PULL_REQUEST_TEMPLATE/bugfix.md",
        ".github/PULL_REQUEST_TEMPLATE/feature.md",
        "docs/PULL_REQUEST_TEMPLATE.md",
        "pull_request_template.md",
    ]


def test_resolve_pr_template_by_name_stem_and_missing(tmp_path: Path) -> None:
    multi = tmp_path / ".github" / "PULL_REQUEST_TEMPLATE"
    multi.mkdir(parents=True)
    (multi / "feature.md").write_text("## Feature\n", encoding="utf-8")
    (multi / "hotfix.md").write_text("## Hotfix\n", encoding="utf-8")

    assert resolve_pr_template(tmp_path) is not None
    assert resolve_pr_template(tmp_path, template_name="hotfix") is not None
    resolved = resolve_pr_template(tmp_path, template_name="HOTFIX.MD")
    assert resolved is not None and resolved.path.endswith("hotfix.md")

    with pytest.raises(ConfigError, match="not found"):
        resolve_pr_template(tmp_path, template_name="missing.md")

    with pytest.raises(ConfigError, match="Invalid PR template name"):
        resolve_pr_template(tmp_path, template_name="../secret.md")


def test_template_rejects_symlinks_and_oversized_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gh_dir = tmp_path / ".github"
    gh_dir.mkdir()
    tpl = gh_dir / "pull_request_template.md"
    tpl.write_text("x" * (MAX_TEMPLATE_BYTES + 1), encoding="utf-8")

    with pytest.raises(ConfigError, match="exceeds"):
        discover_pr_templates(tmp_path)

    tpl.write_text("## Summary\n", encoding="utf-8")
    original_is_symlink = Path.is_symlink

    def fake_symlink(self: Path) -> bool:
        if self == tpl:
            return True
        return original_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", fake_symlink)
    with pytest.raises(ConfigError, match="symlink"):
        discover_pr_templates(tmp_path)


def test_template_strips_ansi_and_bidi_sequences(tmp_path: Path) -> None:
    gh_dir = tmp_path / ".github"
    gh_dir.mkdir()
    tpl = gh_dir / "pull_request_template.md"
    tpl.write_text("## Summary\n\x1b[31mred\x1b[0m \u202ehidden\n", encoding="utf-8")

    loaded = resolve_pr_template(tmp_path)
    assert loaded is not None
    assert "\x1b" not in loaded.content
    assert "\u202e" not in loaded.content
    assert "red hidden" in loaded.content


def test_extract_issue_numbers_from_branch_and_commits() -> None:
    numbers = extract_issue_numbers(
        "feat/issue-42-pr-templates",
        (
            "feat(pr): support templates (#42)",
            "fix: handle missing template closes #7",
            "docs: note #108 in guide",
        ),
    )
    assert numbers == (7, 42, 108)
    assert extract_issue_numbers("feat/no-ticket", ("chore: cleanup",)) == ()


def test_render_template_offline_preserves_sections_checkboxes_and_issues() -> None:
    template = PRTemplate(
        path=".github/pull_request_template.md",
        name="pull_request_template.md",
        content=(
            "## Summary\n"
            "<!-- Describe your changes -->\n"
            "\n"
            "## Type of change\n"
            "- [ ] Bug fix\n"
            "- [ ] New feature\n"
            "- [ ] Documentation update\n"
            "\n"
            "## Changes\n"
            "- TODO\n"
            "\n"
            "## How to test\n"
            "- TODO\n"
            "\n"
            "## Related issues\n"
            "- #\n"
            "\n"
            "## Checklist\n"
            "- [ ] Ready for review\n"
        ),
    )
    pr = PRDescription(
        title="feat(pr): add template support",
        summary="Detects and fills repository PR templates.",
        changes=("Add pr_template module", "Wire --template flag"),
        type_of_change=("feat",),
        testing=("Run uv run pytest",),
        base_branch="main",
        head_branch="feat/issue-42",
        source=ProposalSource.OFFLINE_FALLBACK,
    )

    rendered = render_template_offline(template, pr, issue_numbers=(42,))
    assert "<!-- Describe your changes -->" in rendered
    assert "Detects and fills repository PR templates." in rendered
    assert "- [ ] Bug fix" in rendered
    assert "- [x] New feature" in rendered
    assert "- [ ] Documentation update" in rendered
    assert "- Add pr_template module" in rendered
    assert "- Run uv run pytest" in rendered
    assert "- Closes #42" in rendered
    assert "## Checklist" in rendered
    assert "- [ ] Ready for review" in rendered
