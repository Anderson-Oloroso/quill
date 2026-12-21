"""Strict validators for Conventional Commits, branch names, and branch protection."""

from __future__ import annotations

import re
from typing import Final

from quill.domain.errors import ConfigError, ProtectedBranchError
from quill.domain.models import (
    MAX_LLM_RETRIES,
    MAX_SUBJECT_CHARS,
    AppConfig,
    CommitProposal,
    CommitType,
    ProposalSource,
)

CONVENTIONAL_COMMIT_REGEX: Final[re.Pattern[str]] = re.compile(
    r"^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)"
    r"(\([a-z0-9-]+\))?!?: .{1,72}$"
)

_HEADER_PARTS_REGEX: Final[re.Pattern[str]] = re.compile(
    r"^(?P<type>feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)"
    r"(?:\((?P<scope>[a-z0-9-]+)\))?"
    r"(?P<breaking>!)?: "
    r"(?P<subject>.{1,72})$"
)

BRANCH_NAME_REGEX: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9/_-]{0,79}$")

_NON_IMPERATIVE_VERBS: Final[frozenset[str]] = frozenset(
    {
        "added",
        "adding",
        "adds",
        "changed",
        "changing",
        "changes",
        "created",
        "creating",
        "creates",
        "deleted",
        "deleting",
        "deletes",
        "fixed",
        "fixing",
        "fixes",
        "implemented",
        "implementing",
        "implements",
        "improved",
        "improving",
        "improves",
        "moved",
        "moving",
        "moves",
        "refactored",
        "refactoring",
        "refactors",
        "removed",
        "removing",
        "removes",
        "renamed",
        "renaming",
        "renames",
        "updated",
        "updating",
        "updates",
    }
)

_CODE_FENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"^```[a-zA-Z0-9_-]*\s*\n(.*?)\n```$",
    re.DOTALL,
)


def clean_llm_output(raw: str) -> str:
    """Strip surrounding whitespace, quotes, or Markdown code fences from LLM text."""
    text = raw.strip()
    fence_match = _CODE_FENCE_RE.match(text)
    if fence_match:
        text = fence_match.group(1).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"`", '"', "'"}:
        text = text[1:-1].strip()
    return text


def validate_commit_header(
    header: str,
    *,
    allowed_scopes: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """Validate a Conventional Commit header and return a tuple of error messages."""
    errors: list[str] = []
    if "\n" in header or "\r" in header:
        return ("Header must be a single line.",)

    match = _HEADER_PARTS_REGEX.match(header)
    if not CONVENTIONAL_COMMIT_REGEX.match(header) or match is None:
        errors.append(
            "Header must match "
            "'^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)"
            "(\\([a-z0-9-]+\\))?!?: .{1,72}$'."
        )
        return tuple(errors)

    scope = match.group("scope")
    subject = match.group("subject")

    if len(subject) > MAX_SUBJECT_CHARS:
        errors.append(f"Description must be at most {MAX_SUBJECT_CHARS} characters.")
    if subject.startswith(" ") or subject.endswith(" "):
        errors.append("Description must not have leading or trailing whitespace.")
    if subject and subject[0].isupper():
        errors.append("Description must start with a lowercase letter.")
    if subject.endswith("."):
        errors.append("Description must not end with a period.")

    first_word = subject.split(maxsplit=1)[0].lower() if subject.strip() else ""
    if first_word in _NON_IMPERATIVE_VERBS:
        errors.append(
            f"Use imperative mood in English (got '{first_word}'; e.g. 'add', 'fix', 'update')."
        )

    if allowed_scopes and scope is not None and scope not in allowed_scopes:
        allowed_str = ", ".join(allowed_scopes)
        errors.append(f"Scope '{scope}' is not in allowed_scopes ({allowed_str}).")

    return tuple(errors)


def parse_commit_proposal(
    raw_text: str,
    *,
    source: ProposalSource,
    attempt: int = 1,
    allowed_scopes: tuple[str, ...] = (),
) -> CommitProposal:
    """Clean, parse, and strictly validate a commit message into a ``CommitProposal``."""
    cleaned = clean_llm_output(raw_text)
    if not cleaned:
        raise ValueError("Commit proposal text is empty.")

    lines = cleaned.splitlines()
    header = lines[0].strip()
    errors = validate_commit_header(header, allowed_scopes=allowed_scopes)
    if errors:
        raise ValueError(" ".join(errors))

    match = _HEADER_PARTS_REGEX.match(header)
    if match is None:
        raise ValueError("Invalid Conventional Commit header format.")

    commit_type = CommitType(match.group("type"))
    scope = match.group("scope")
    breaking = bool(match.group("breaking"))
    subject = match.group("subject")

    body_lines = lines[1:]
    while body_lines and not body_lines[0].strip():
        body_lines.pop(0)
    while body_lines and not body_lines[-1].strip():
        body_lines.pop()

    body: str | None = None
    footer: str | None = None
    if body_lines:
        blocks = "\n".join(body_lines).split("\n\n")
        if len(blocks) >= 2 and blocks[-1].strip().startswith("BREAKING CHANGE:"):
            footer = blocks[-1].strip()
            body = "\n\n".join(blocks[:-1]).strip() or None
        else:
            body = "\n".join(body_lines).strip() or None

    return CommitProposal(
        commit_type=commit_type,
        scope=scope,
        breaking=breaking,
        subject=subject,
        body=body,
        footer=footer,
        source=source,
        attempt=attempt,
    )


def validate_branch_name(branch_name: str) -> str:
    """Validate a candidate Git branch name against strict security and Git rules."""
    candidate = branch_name.strip()
    if not BRANCH_NAME_REGEX.match(candidate):
        raise ConfigError(
            f"Invalid branch name '{candidate}'.",
            hint="Use 1-80 characters matching ^[a-zA-Z0-9][a-zA-Z0-9/_-]{0,79}$.",
        )
    forbidden_substrings = ("..", "//", "@{")
    if any(token in candidate for token in forbidden_substrings):
        raise ConfigError(
            f"Branch name '{candidate}' contains a forbidden Git ref sequence.",
            hint="Avoid '..', '//', and '@{' in branch names.",
        )
    if candidate.endswith(("/", ".", ".lock")):
        raise ConfigError(
            f"Branch name '{candidate}' has a forbidden trailing suffix.",
            hint="Do not end branch names with '/', '.', or '.lock'.",
        )
    return candidate


def validate_protected_branch(
    branch: str | None,
    config: AppConfig,
    *,
    force_main: bool = False,
    target_new_branch: str | None = None,
) -> None:
    """Block direct commits on protected branches unless ``-b`` or ``--force-main`` is used."""
    if branch is None:
        return
    if target_new_branch is not None:
        return
    if force_main:
        return
    if config.is_protected_branch(branch):
        raise ProtectedBranchError(
            branch=branch.removeprefix("refs/heads/"),
            protected_branches=config.protected_branches,
        )


def should_retry_llm(attempt: int, max_retries: int = MAX_LLM_RETRIES) -> bool:
    """Return True if another corrective LLM retry is permitted (max 2 retries / 3 attempts)."""
    return 1 <= attempt <= max_retries
