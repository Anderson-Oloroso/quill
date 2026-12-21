"""Execution planning, precedence resolution, atomic grouping, and offline fallbacks."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from quill.core.pr_template import PRTemplate, render_template_offline
from quill.core.validator import validate_branch_name
from quill.domain.errors import QuillError
from quill.domain.models import (
    MAX_SUBJECT_CHARS,
    CommitProposal,
    CommitType,
    DiffContext,
    ExitCode,
    FileChange,
    PRDescription,
    ProposalSource,
)

_SLUG_CLEAN_RE: Final[re.Pattern[str]] = re.compile(r"[^a-z0-9]+")


class ExecutionMode(StrEnum):
    """Mutually exclusive primary workflow mode."""

    INTERACTIVE = "interactive"
    CHECK = "check"
    AUTO = "auto"
    PR = "pr"
    AMEND = "amend"
    UNDO = "undo"


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    """Resolved CLI execution plan honoring strict precedence rules."""

    mode: ExecutionMode
    dry_run: bool = False
    auto: bool = False
    create_branch: bool = False
    branch: str | None = None
    pr: bool = False
    open_pr: bool = False
    base: str | None = None
    template: str | None = None
    draft: bool = False
    labels: tuple[str, ...] = ()
    reviewers: tuple[str, ...] = ()
    atomic: bool = False
    body: bool = False
    amend: bool = False
    undo: bool = False
    force_main: bool = False
    quiet: bool = False
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AtomicGroup:
    """Cohesive group of changed files targeting a single atomic commit."""

    context: str
    files: tuple[FileChange, ...]


def _validate_gh_metadata(values: Sequence[str], flag_name: str) -> tuple[str, ...]:
    cleaned: list[str] = []
    for raw in values:
        item = raw.strip()
        if not item or "\n" in item or "\r" in item or any(ord(ch) < 32 for ch in item):
            raise QuillError(
                f"Invalid value for '{flag_name}': {raw!r}.",
                exit_code=ExitCode.USAGE_ERROR,
            )
        if item.startswith("-"):
            raise QuillError(
                f"Value for '{flag_name}' cannot start with '-': {raw!r}.",
                exit_code=ExitCode.USAGE_ERROR,
            )
        cleaned.append(item)
    return tuple(dict.fromkeys(cleaned))


def resolve_execution_plan(
    *,
    check: bool = False,
    auto: bool = False,
    branch: str | None = None,
    create_branch: bool = False,
    pr: bool = False,
    open_pr: bool = False,
    base: str | None = None,
    template: str | None = None,
    draft: bool = False,
    labels: Sequence[str] = (),
    reviewers: Sequence[str] = (),
    atomic: bool = False,
    body: bool = False,
    amend: bool = False,
    undo: bool = False,
    force_main: bool = False,
    quiet: bool = False,
) -> ExecutionPlan:
    """Validate flag combinations and enforce ``--check`` precedence over ``--auto``."""
    if open_pr and not pr:
        raise QuillError(
            "'--open' requires '--pr'.",
            exit_code=ExitCode.USAGE_ERROR,
            hint="Run 'quill --pr --open' or remove '--open'.",
        )
    if base is not None and not pr:
        raise QuillError(
            "'--base' requires '--pr'.",
            exit_code=ExitCode.USAGE_ERROR,
            hint="Run 'quill --pr --base <branch>'.",
        )
    if template is not None and not pr:
        raise QuillError(
            "'--template' requires '--pr'.",
            exit_code=ExitCode.USAGE_ERROR,
            hint="Run 'quill --pr --template <name>'.",
        )
    if (draft or labels or reviewers) and not (pr and open_pr):
        raise QuillError(
            "'--draft', '--label', and '--reviewer' require '--pr --open'.",
            exit_code=ExitCode.USAGE_ERROR,
            hint="Run 'quill --pr --open --draft' (or add --label / --reviewer).",
        )
    safe_labels = _validate_gh_metadata(labels, "--label")
    safe_reviewers = _validate_gh_metadata(reviewers, "--reviewer")
    if undo and (amend or atomic or pr or create_branch or branch is not None):
        raise QuillError(
            "'--undo' cannot be combined with '--amend', '--atomic', '--pr', or '-b'.",
            exit_code=ExitCode.USAGE_ERROR,
        )
    if amend and (atomic or pr):
        raise QuillError(
            "'--amend' cannot be combined with '--atomic' or '--pr'.",
            exit_code=ExitCode.USAGE_ERROR,
        )
    if pr and (atomic or create_branch or branch is not None):
        raise QuillError(
            "'--pr' cannot be combined with '--atomic' or '-b'.",
            exit_code=ExitCode.USAGE_ERROR,
        )

    warnings: list[str] = []
    effective_auto = auto
    dry_run = check
    if check and auto:
        effective_auto = False
        warnings.append(
            "'--check' takes absolute precedence over '--auto'; running read-only preview."
        )

    validated_branch: str | None = None
    if branch is not None:
        validated_branch = validate_branch_name(branch)
        create_branch = True

    if check:
        mode = ExecutionMode.CHECK
    elif undo:
        mode = ExecutionMode.UNDO
    elif pr:
        mode = ExecutionMode.PR
    elif amend:
        mode = ExecutionMode.AMEND
    elif effective_auto:
        mode = ExecutionMode.AUTO
    else:
        mode = ExecutionMode.INTERACTIVE

    return ExecutionPlan(
        mode=mode,
        dry_run=dry_run,
        auto=effective_auto,
        create_branch=create_branch,
        branch=validated_branch,
        pr=pr,
        open_pr=open_pr,
        base=base,
        template=template,
        draft=draft,
        labels=safe_labels,
        reviewers=safe_reviewers,
        atomic=atomic,
        body=body,
        amend=amend,
        undo=undo,
        force_main=force_main,
        quiet=quiet,
        warnings=tuple(warnings),
    )


def _infer_context_key(path: str) -> str:
    norm = path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    parts = norm.split("/")
    lower_name = parts[-1].lower()

    if norm.startswith(".github/workflows/"):
        return "ci"
    if parts[0] == "docs" or lower_name.endswith(".md"):
        return "docs"
    if parts[0] == "tests" or lower_name.startswith("test_") or lower_name.endswith("_test.py"):
        return "tests"
    config_names = {"pyproject.toml", "uv.lock", "dockerfile", ".gitignore"}
    if lower_name in config_names or lower_name.endswith((".toml", ".yaml", ".yml", ".json")):
        return "config"
    if parts[0] == "src" and len(parts) >= 3:
        return parts[2]
    if len(parts) >= 2:
        return parts[0]
    return "root"


def detect_mixed_contexts(files: Sequence[FileChange]) -> tuple[str, ...]:
    """Return sorted distinct logical contexts present in ``files``."""
    return tuple(sorted({_infer_context_key(item.path) for item in files}))


def group_files_for_atomic(files: Sequence[FileChange]) -> tuple[AtomicGroup, ...]:
    """Group changed files into disjoint cohesive ``AtomicGroup`` buckets."""
    buckets: dict[str, list[FileChange]] = {}
    for item in files:
        key = _infer_context_key(item.path)
        buckets.setdefault(key, []).append(item)
    return tuple(
        AtomicGroup(context=key, files=tuple(buckets[key])) for key in sorted(buckets)
    )


def _slugify(value: str) -> str:
    slug = _SLUG_CLEAN_RE.sub("-", value.lower()).strip("-")
    return slug or "changes"


def _infer_commit_type(files: Sequence[FileChange], contexts: tuple[str, ...]) -> CommitType:
    if not files:
        return CommitType.CHORE
    context_set = set(contexts)
    if context_set == {"docs"}:
        return CommitType.DOCS
    if context_set == {"tests"}:
        return CommitType.TEST
    if context_set == {"ci"}:
        return CommitType.CI
    if context_set == {"config"}:
        return CommitType.CHORE
    return CommitType.FEAT


def suggest_branch_name(
    files: Sequence[FileChange],
    commit_type: CommitType | None = None,
) -> str:
    """Suggest a valid branch name derived from changed files and commit type."""
    contexts = detect_mixed_contexts(files)
    effective_type = commit_type or _infer_commit_type(files, contexts)
    if len(contexts) == 1:
        raw_slug = contexts[0]
    elif contexts:
        raw_slug = f"{contexts[0]}-{contexts[1]}"
    else:
        raw_slug = "update"
    slug = _slugify(raw_slug)[:50].rstrip("-")
    candidate = f"{effective_type.value}/{slug}"
    return validate_branch_name(candidate)


def build_offline_commit_proposal(
    diff_context: DiffContext,
    *,
    allowed_scopes: tuple[str, ...] = (),
    include_body: bool = False,
    attempt: int = 0,
) -> CommitProposal:
    """Build a deterministic valid Conventional Commit proposal without calling OpenRouter."""
    files = diff_context.files
    contexts = detect_mixed_contexts(files)
    commit_type = _infer_commit_type(files, contexts)

    scope: str | None = None
    if len(contexts) == 1 and contexts[0] != "root":
        candidate_scope = _slugify(contexts[0])
        if not allowed_scopes or candidate_scope in allowed_scopes:
            scope = candidate_scope

    if not files:
        subject = "update repository state"
    elif len(files) == 1:
        file_name = files[0].path.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
        subject = f"update {file_name}"
    elif len(contexts) == 1:
        subject = f"update {contexts[0]} files"
    else:
        subject = f"update {len(files)} files across {len(contexts)} areas"

    subject = subject[:MAX_SUBJECT_CHARS].rstrip(". ")
    if subject and subject[0].isupper():
        subject = subject[0].lower() + subject[1:]

    body: str | None = None
    if include_body and files:
        preview = files[:8]
        bullets = [f"- update `{item.path}`" for item in preview]
        if len(files) > len(preview):
            bullets.append(f"- update {len(files) - len(preview)} additional file(s)")
        body = "\n".join(bullets)

    return CommitProposal(
        commit_type=commit_type,
        scope=scope,
        subject=subject,
        body=body,
        source=ProposalSource.OFFLINE_FALLBACK,
        attempt=attempt,
    )


def build_offline_pr_description(
    diff_context: DiffContext,
    *,
    base_branch: str,
    head_branch: str,
    template: PRTemplate | None = None,
    issue_numbers: Sequence[int] = (),
) -> PRDescription:
    """Build a structured Markdown PR description without network access."""
    contexts = detect_mixed_contexts(diff_context.files)
    commit_type = _infer_commit_type(diff_context.files, contexts)
    title = f"{commit_type.value}: merge {head_branch} into {base_branch}"
    if len(title) > MAX_SUBJECT_CHARS:
        title = title[:MAX_SUBJECT_CHARS].rstrip()

    summary = (
        f"Automated offline summary for `{head_branch}` -> `{base_branch}` "
        f"covering {len(diff_context.files)} changed file(s) "
        f"and {len(diff_context.recent_commits)} commit(s)."
    )
    if issue_numbers and template is None:
        refs = ", ".join(f"Closes #{num}" for num in issue_numbers)
        summary = f"{summary} ({refs})"

    changes: list[str] = []
    if diff_context.recent_commits:
        changes.extend(diff_context.recent_commits[:15])
    else:
        changes.extend(f"`{item.path}` ({item.status.value})" for item in diff_context.files[:15])

    pr = PRDescription(
        title=title,
        summary=summary,
        changes=tuple(changes),
        type_of_change=(commit_type.value,),
        testing=("Run `uv run ruff check .`, `uv run mypy src/`, and `uv run pytest`.",),
        base_branch=base_branch,
        head_branch=head_branch,
        source=ProposalSource.OFFLINE_FALLBACK,
        template_path=template.path if template is not None else None,
    )
    if template is not None:
        rendered = render_template_offline(template, pr, issue_numbers=issue_numbers)
        return PRDescription(
            title=pr.title,
            summary=pr.summary,
            changes=pr.changes,
            type_of_change=pr.type_of_change,
            testing=pr.testing,
            breaking_changes=pr.breaking_changes,
            base_branch=pr.base_branch,
            head_branch=pr.head_branch,
            source=pr.source,
            rendered_body=rendered,
            template_path=template.path,
        )
    return pr
