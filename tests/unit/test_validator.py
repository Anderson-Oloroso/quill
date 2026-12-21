"""Unit tests for Conventional Commits validation, branch guards, and execution planner."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from quill.core.planner import (
    ExecutionMode,
    build_offline_commit_proposal,
    build_offline_pr_description,
    detect_mixed_contexts,
    group_files_for_atomic,
    resolve_execution_plan,
    suggest_branch_name,
)
from quill.core.validator import (
    clean_llm_output,
    parse_commit_proposal,
    should_retry_llm,
    validate_branch_name,
    validate_commit_header,
    validate_protected_branch,
)
from quill.domain.errors import ConfigError, ProtectedBranchError, QuillError
from quill.domain.models import (
    AppConfig,
    CommitType,
    DiffContext,
    ExitCode,
    FileChange,
    ProposalSource,
)


@pytest.mark.parametrize(
    "header",
    [
        "feat: add openrouter client",
        "fix(core): handle empty diff safely",
        "docs(readme): update install instructions",
        "feat(cli)!: switch entrypoint to quill",
        "chore: remove unused cache directory",
        "test(unit): cover sanitizer edge cases",
    ],
)
def test_validate_commit_header_accepts_valid_headers(header: str) -> None:
    assert validate_commit_header(header) == ()


@pytest.mark.parametrize(
    ("header", "expected_fragment"),
    [
        ("feature: add client", "Header must match"),
        ("feat: Add uppercase subject", "lowercase"),
        ("feat: add trailing period.", "period"),
        ("feat: added new endpoint", "imperative"),
        ("fix: fixing crash on windows", "imperative"),
        ("docs: updated readme", "imperative"),
        ("feat(BadScope): add item", "Header must match"),
        ("feat: " + ("a" * 73), "Header must match"),
        ("feat: first\nsecond", "single line"),
    ],
)
def test_validate_commit_header_rejects_invalid_headers(
    header: str,
    expected_fragment: str,
) -> None:
    errors = validate_commit_header(header)
    assert errors
    assert any(expected_fragment in msg for msg in errors)


def test_allowed_scopes_enforced() -> None:
    assert validate_commit_header("feat(core): add planner", allowed_scopes=("core", "cli")) == ()
    errors = validate_commit_header("feat(other): add item", allowed_scopes=("core", "cli"))
    assert any("allowed_scopes" in msg for msg in errors)


def test_clean_and_parse_commit_proposal_with_body_and_footer() -> None:
    raw = (
        "```text\n"
        "feat(api)!: change response schema\n\n"
        "- return typed domain errors\n"
        "- remove legacy string payload\n\n"
        "BREAKING CHANGE: callers must inspect exit_code\n"
        "```"
    )
    assert clean_llm_output(raw).startswith("feat(api)!:")
    proposal = parse_commit_proposal(raw, source=ProposalSource.LLM, attempt=1)
    assert proposal.commit_type is CommitType.FEAT
    assert proposal.scope == "api"
    assert proposal.breaking is True
    assert proposal.footer == "BREAKING CHANGE: callers must inspect exit_code"
    assert proposal.header == "feat(api)!: change response schema"
    assert "- return typed domain errors" in proposal.format_message()


@pytest.mark.parametrize(
    "valid_branch",
    ["feat/openrouter-client", "fix/issue-42", "docs/update_guide", "main"],
)
def test_validate_branch_name_accepts_safe_names(valid_branch: str) -> None:
    assert validate_branch_name(valid_branch) == valid_branch


@pytest.mark.parametrize(
    "bad_branch",
    ["", "-flag", "feat..bad", "feat//bad", "feat@{0}", "feat/", "feat.", "feat.lock", "bad name"],
)
def test_validate_branch_name_rejects_unsafe_names(bad_branch: str) -> None:
    with pytest.raises(ConfigError):
        validate_branch_name(bad_branch)


@pytest.mark.parametrize("branch", ["main", "master", "develop", "refs/heads/main"])
def test_protected_branch_guard(branch: str, sample_app_config: AppConfig) -> None:
    with pytest.raises(ProtectedBranchError) as exc_info:
        validate_protected_branch(branch, sample_app_config)
    assert exc_info.value.exit_code is ExitCode.PROTECTED_BRANCH

    validate_protected_branch(branch, sample_app_config, force_main=True)
    validate_protected_branch(branch, sample_app_config, target_new_branch="feat/new")


def test_should_retry_llm_caps_at_two_retries() -> None:
    assert should_retry_llm(1) is True
    assert should_retry_llm(2) is True
    assert should_retry_llm(3) is False


def test_planner_check_takes_precedence_over_auto() -> None:
    plan = resolve_execution_plan(check=True, auto=True, quiet=True)
    assert plan.mode is ExecutionMode.CHECK
    assert plan.dry_run is True
    assert plan.auto is False
    assert plan.quiet is True
    assert plan.warnings


@pytest.mark.parametrize(
    "kwargs",
    [
        {"open_pr": True},
        {"base": "develop"},
        {"template": "feature.md"},
        {"pr": True, "draft": True},
        {"pr": True, "labels": ("feat",)},
        {"pr": True, "reviewers": ("alice",)},
        {"pr": True, "open_pr": True, "labels": ("-bad",)},
        {"pr": True, "open_pr": True, "reviewers": ("-bad",)},
        {"undo": True, "amend": True},
        {"undo": True, "pr": True},
        {"amend": True, "atomic": True},
        {"pr": True, "branch": "feat/x"},
    ],
)
def test_planner_rejects_incompatible_flags(kwargs: dict[str, object]) -> None:
    with pytest.raises(QuillError) as exc_info:
        resolve_execution_plan(**kwargs)  # type: ignore[arg-type]
    assert exc_info.value.exit_code is ExitCode.USAGE_ERROR


def test_planner_accepts_full_pr_options() -> None:
    plan = resolve_execution_plan(
        pr=True,
        open_pr=True,
        base="develop",
        template="feature.md",
        draft=True,
        labels=("feat", "feat", "cli"),
        reviewers=("octocat",),
    )
    assert plan.template == "feature.md"
    assert plan.draft is True
    assert plan.labels == ("feat", "cli")
    assert plan.reviewers == ("octocat",)


def test_mixed_contexts_atomic_grouping_and_branch_suggestion(
    make_file_change: Callable[..., FileChange],
) -> None:
    files = (
        make_file_change("docs/README.md"),
        make_file_change("src/quill/core/config.py"),
        make_file_change("tests/unit/test_config.py"),
    )
    contexts = detect_mixed_contexts(files)
    assert contexts == ("core", "docs", "tests")

    groups = group_files_for_atomic(files)
    assert len(groups) == 3
    assert [group.context for group in groups] == ["core", "docs", "tests"]

    branch = suggest_branch_name(files)
    assert branch.startswith("feat/")
    assert validate_branch_name(branch) == branch


def test_offline_fallbacks_produce_valid_commit_and_pr(
    make_file_change: Callable[..., FileChange],
    make_diff_context: Callable[..., DiffContext],
) -> None:
    files = (make_file_change("src/quill/core/config.py"),)
    ctx = make_diff_context(
        files=files,
        recent_commits=("feat(core): add layered config loader",),
    )

    proposal = build_offline_commit_proposal(ctx, include_body=True)
    assert proposal.source is ProposalSource.OFFLINE_FALLBACK
    assert proposal.attempt == 0
    assert validate_commit_header(proposal.header) == ()
    assert proposal.body is not None

    pr = build_offline_pr_description(ctx, base_branch="main", head_branch="feat/core-config")
    markdown = pr.to_markdown()
    assert "## Summary" in markdown
    assert "## Changes" in markdown
    assert "## Type of change" in markdown
    assert "## How to test" in markdown
