"""Immutable domain models and semantic enums for quill.

Strictly standard library only: zero external imports and zero I/O.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from typing import Final, Literal

DEFAULT_MODEL: Final[str] = "google/gemini-2.0-flash-001"
DEFAULT_PROTECTED_BRANCHES: Final[tuple[str, ...]] = ("main", "master", "develop")
DEFAULT_MAX_DIFF_CHARS: Final[int] = 8000
MIN_MAX_DIFF_CHARS: Final[int] = 1000
MAX_MAX_DIFF_CHARS: Final[int] = 32000
MIN_TIMEOUT_S: Final[float] = 1.0
MAX_TIMEOUT_S: Final[float] = 120.0
MAX_LLM_RETRIES: Final[int] = 2
MAX_SUBJECT_CHARS: Final[int] = 72

SCOPE_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9-]+$")
RULE_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^(SEC-(00[1-9]|01[0-2])|SEC-FILE)$")

GateName = Literal["pre_llm", "pre_commit"]


def mask_value(secret: str) -> str:
    """Return a non-reversible redacted marker with a 12-hex SHA-256 fingerprint."""
    digest = hashlib.sha256(secret.encode("utf-8", errors="replace")).hexdigest()[:12]
    return f"***REDACTED*** (sha256:{digest})"


class ExitCode(IntEnum):
    """Canonical process exit codes for quill and git-quill."""

    OK = 0
    RUNTIME_ERROR = 1
    USAGE_ERROR = 2
    SECURITY_BLOCK = 3
    PROTECTED_BRANCH = 4
    CANCELLED = 130


class FileStatus(StrEnum):
    """File change statuses aligned with ``git status --porcelain=v1 -z``."""

    ADDED = "A"
    MODIFIED = "M"
    DELETED = "D"
    RENAMED = "R"
    COPIED = "C"
    UNTRACKED = "?"
    TYPE_CHANGED = "T"
    UNMERGED = "U"


class ChangeArea(StrEnum):
    """Git working area where a file change originates."""

    STAGED = "staged"
    UNSTAGED = "unstaged"
    UNTRACKED = "untracked"


class Severity(StrEnum):
    """Security finding severity level."""

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"


class ContextCategory(StrEnum):
    """File context category for auditable reports and heuristics."""

    SOURCE_CODE = "source_code"
    TEST = "test"
    DOCUMENTATION = "documentation"
    CONFIG = "config"
    ENV_FILE = "env_file"
    EXAMPLE_TEMPLATE = "example_template"
    LOCKFILE = "lockfile"
    UNKNOWN = "unknown"


class CommitType(StrEnum):
    """Allowed Conventional Commit types."""

    FEAT = "feat"
    FIX = "fix"
    DOCS = "docs"
    STYLE = "style"
    REFACTOR = "refactor"
    PERF = "perf"
    TEST = "test"
    BUILD = "build"
    CI = "ci"
    CHORE = "chore"
    REVERT = "revert"


class ProposalSource(StrEnum):
    """Origin of a generated or edited commit/PR proposal."""

    LLM = "llm"
    LLM_RETRY = "llm_retry"
    OFFLINE_FALLBACK = "offline_fallback"
    USER_EDITED = "user_edited"


def _validate_non_empty_string(value: str, field_name: str) -> None:
    if not value or not value.strip():
        msg = f"{field_name} must be a non-empty string"
        raise ValueError(msg)


def _validate_timeout(value: float) -> None:
    if not (MIN_TIMEOUT_S <= value <= MAX_TIMEOUT_S):
        msg = f"request_timeout_s must be between {MIN_TIMEOUT_S} and {MAX_TIMEOUT_S}"
        raise ValueError(msg)


def _validate_max_diff_chars(value: int) -> None:
    if not (MIN_MAX_DIFF_CHARS <= value <= MAX_MAX_DIFF_CHARS):
        msg = f"max_diff_chars must be between {MIN_MAX_DIFF_CHARS} and {MAX_MAX_DIFF_CHARS}"
        raise ValueError(msg)


def _validate_protected_branches(branches: tuple[str, ...]) -> None:
    for branch in branches:
        if not branch or any(ch.isspace() for ch in branch):
            msg = f"Invalid protected branch name: {branch!r}"
            raise ValueError(msg)


def _validate_scopes(scopes: tuple[str, ...]) -> None:
    for scope in scopes:
        if not SCOPE_PATTERN.match(scope):
            msg = f"Scope must match ^[a-z0-9-]+$: {scope!r}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class GlobalConfig:
    """User-level configuration stored at ``~/.config/quill/config.json``."""

    openrouter_api_key: str | None = field(default=None, repr=False)
    default_model: str = DEFAULT_MODEL
    fallback_model: str | None = None
    request_timeout_s: float = 20.0
    protected_branches: tuple[str, ...] = DEFAULT_PROTECTED_BRANCHES
    max_diff_chars: int = DEFAULT_MAX_DIFF_CHARS
    auto_fetch_before_push: bool = True
    strict_medium_findings: bool = False

    def __post_init__(self) -> None:
        if self.openrouter_api_key is not None and not self.openrouter_api_key.strip():
            object.__setattr__(self, "openrouter_api_key", None)
        _validate_non_empty_string(self.default_model, "default_model")
        if self.fallback_model is not None:
            _validate_non_empty_string(self.fallback_model, "fallback_model")
        _validate_timeout(self.request_timeout_s)
        _validate_protected_branches(self.protected_branches)
        _validate_max_diff_chars(self.max_diff_chars)


@dataclass(frozen=True, slots=True)
class LocalConfig:
    """Repository-level policy loaded from ``.quill.json`` or ``.quill.local.json``.

    Never stores credentials, endpoints, headers, proxies, or shell commands.
    """

    protected_branches: tuple[str, ...] | None = None
    allowed_scopes: tuple[str, ...] = ()
    default_model: str | None = None
    fallback_model: str | None = None
    max_diff_chars: int | None = None
    request_timeout_s: float | None = None
    auto_fetch_before_push: bool | None = None
    strict_medium_findings: bool | None = None
    ignore_paths: tuple[str, ...] = ()
    base_branch: str | None = None

    def __post_init__(self) -> None:
        if self.protected_branches is not None:
            _validate_protected_branches(self.protected_branches)
        _validate_scopes(self.allowed_scopes)
        if self.default_model is not None:
            _validate_non_empty_string(self.default_model, "default_model")
        if self.fallback_model is not None:
            _validate_non_empty_string(self.fallback_model, "fallback_model")
        if self.max_diff_chars is not None:
            _validate_max_diff_chars(self.max_diff_chars)
        if self.request_timeout_s is not None:
            _validate_timeout(self.request_timeout_s)
        if self.base_branch is not None:
            _validate_non_empty_string(self.base_branch, "base_branch")


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Effective immutable runtime configuration injected across layers."""

    openrouter_api_key: str | None = field(default=None, repr=False)
    model: str = DEFAULT_MODEL
    fallback_model: str | None = None
    request_timeout_s: float = 20.0
    protected_branches: frozenset[str] = field(
        default_factory=lambda: frozenset(DEFAULT_PROTECTED_BRANCHES)
    )
    allowed_scopes: tuple[str, ...] = ()
    max_diff_chars: int = DEFAULT_MAX_DIFF_CHARS
    max_llm_retries: int = MAX_LLM_RETRIES
    auto_fetch_before_push: bool = True
    strict_medium_findings: bool = False
    ignore_paths: tuple[str, ...] = ()
    base_branch: str | None = None
    config_sources: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.openrouter_api_key is not None and not self.openrouter_api_key.strip():
            object.__setattr__(self, "openrouter_api_key", None)
        _validate_non_empty_string(self.model, "model")
        if self.fallback_model is not None:
            _validate_non_empty_string(self.fallback_model, "fallback_model")
        _validate_timeout(self.request_timeout_s)
        _validate_protected_branches(tuple(self.protected_branches))
        _validate_scopes(self.allowed_scopes)
        _validate_max_diff_chars(self.max_diff_chars)
        if not (0 <= self.max_llm_retries <= MAX_LLM_RETRIES):
            msg = f"max_llm_retries must be between 0 and {MAX_LLM_RETRIES}"
            raise ValueError(msg)
        if self.base_branch is not None:
            _validate_non_empty_string(self.base_branch, "base_branch")

    @property
    def has_api_key(self) -> bool:
        """Return True if an OpenRouter API key is configured."""
        return bool(self.openrouter_api_key)

    @property
    def masked_api_key(self) -> str:
        """Return a safe display marker without exposing any portion of the key."""
        if not self.openrouter_api_key:
            return "<not set>"
        return mask_value(self.openrouter_api_key)

    def is_protected_branch(self, branch: str) -> bool:
        """Return True if ``branch`` (with optional ``refs/heads/`` prefix) is protected."""
        normalized = branch.strip().removeprefix("refs/heads/")
        return normalized in self.protected_branches


@dataclass(frozen=True, slots=True)
class FileChange:
    """Single changed file parsed from Git status/diff metadata."""

    path: str
    status: FileStatus
    area: ChangeArea
    original_path: str | None = None
    is_binary: bool = False
    additions: int = 0
    deletions: int = 0

    def __post_init__(self) -> None:
        _validate_non_empty_string(self.path, "path")
        requires_original = self.status in {FileStatus.RENAMED, FileStatus.COPIED}
        if requires_original and not self.original_path:
            msg = f"original_path is required for status {self.status.value!r}"
            raise ValueError(msg)
        if not requires_original and self.original_path is not None:
            msg = f"original_path must be None for status {self.status.value!r}"
            raise ValueError(msg)
        if self.additions < 0:
            msg = "additions must be >= 0"
            raise ValueError(msg)
        if self.deletions < 0:
            msg = "deletions must be >= 0"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class DiffContext:
    """Snapshot of the repository state and raw/truncated diffs for a workflow run."""

    repo_root: str
    branch: str | None
    upstream_branch: str | None = None
    is_detached_head: bool = False
    files: tuple[FileChange, ...] = ()
    raw_diff: str = field(default="", repr=False)
    truncated_diff: str = field(default="", repr=False)
    was_truncated: bool = False
    total_diff_chars: int = 0
    base_branch: str | None = None
    recent_commits: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _validate_non_empty_string(self.repo_root, "repo_root")
        if self.is_detached_head and self.branch is not None:
            msg = "branch must be None when is_detached_head is True"
            raise ValueError(msg)
        if not self.is_detached_head and self.branch is None:
            msg = "branch cannot be None when is_detached_head is False"
            raise ValueError(msg)
        if self.total_diff_chars < 0:
            msg = "total_diff_chars must be >= 0"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class SecurityFinding:
    """Redacted secret or sensitive-file finding emitted by Pre-flight gates."""

    rule_id: str
    severity: Severity
    category: ContextCategory
    file_path: str
    title: str
    redacted_excerpt: str
    remediation: str
    line_number: int | None = None
    gate: GateName = "pre_llm"

    def __post_init__(self) -> None:
        if not RULE_ID_PATTERN.match(self.rule_id):
            msg = f"Invalid rule_id format: {self.rule_id!r}"
            raise ValueError(msg)
        _validate_non_empty_string(self.file_path, "file_path")
        _validate_non_empty_string(self.title, "title")
        _validate_non_empty_string(self.remediation, "remediation")
        if "***REDACTED***" not in self.redacted_excerpt:
            msg = "redacted_excerpt must contain '***REDACTED***' marker"
            raise ValueError(msg)
        if self.line_number is not None and self.line_number < 1:
            msg = "line_number must be >= 1 when provided"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class SanitizationResult:
    """Outcome of a Pre-LLM or Pre-commit security gate scan."""

    gate: GateName
    findings: tuple[SecurityFinding, ...] = ()
    scanned_files: int = 0
    scanned_chars: int = 0
    sanitized_diff: str = field(default="", repr=False)
    was_truncated: bool = False
    strict_medium: bool = False

    def __post_init__(self) -> None:
        if self.scanned_files < 0:
            msg = "scanned_files must be >= 0"
            raise ValueError(msg)
        if self.scanned_chars < 0:
            msg = "scanned_chars must be >= 0"
            raise ValueError(msg)

    @property
    def critical_count(self) -> int:
        """Return count of CRITICAL findings."""
        return sum(1 for item in self.findings if item.severity is Severity.CRITICAL)

    @property
    def high_count(self) -> int:
        """Return count of HIGH findings."""
        return sum(1 for item in self.findings if item.severity is Severity.HIGH)

    @property
    def medium_count(self) -> int:
        """Return count of MEDIUM findings."""
        return sum(1 for item in self.findings if item.severity is Severity.MEDIUM)

    @property
    def is_blocked(self) -> bool:
        """Return True when findings must abort the workflow with ExitCode.SECURITY_BLOCK."""
        return (
            self.critical_count > 0
            or self.high_count > 0
            or (self.strict_medium and self.medium_count > 0)
        )

    @property
    def has_warnings(self) -> bool:
        """Return True when non-blocking MEDIUM findings exist."""
        return self.medium_count > 0 and not self.is_blocked


@dataclass(frozen=True, slots=True)
class CommitProposal:
    """Validated Conventional Commit proposal produced by LLM, fallback, or user edit."""

    commit_type: CommitType
    subject: str
    source: ProposalSource
    scope: str | None = None
    breaking: bool = False
    body: str | None = None
    footer: str | None = None
    attempt: int = 1

    def __post_init__(self) -> None:
        if self.scope is not None and not SCOPE_PATTERN.match(self.scope):
            msg = f"scope must match ^[a-z0-9-]+$: {self.scope!r}"
            raise ValueError(msg)
        if not self.subject or "\n" in self.subject or "\r" in self.subject:
            msg = "subject must be a single non-empty line"
            raise ValueError(msg)
        if len(self.subject) > MAX_SUBJECT_CHARS:
            msg = f"subject must be at most {MAX_SUBJECT_CHARS} characters"
            raise ValueError(msg)
        if not (0 <= self.attempt <= MAX_LLM_RETRIES + 1):
            msg = f"attempt must be between 0 and {MAX_LLM_RETRIES + 1}"
            raise ValueError(msg)

    @property
    def header(self) -> str:
        """Compose the Conventional Commit header line."""
        scope_part = f"({self.scope})" if self.scope else ""
        breaking_part = "!" if self.breaking else ""
        return f"{self.commit_type.value}{scope_part}{breaking_part}: {self.subject}"

    def format_message(self) -> str:
        """Serialize header, optional body, and optional footer separated by blank lines."""
        sections: list[str] = [self.header]
        if self.body and self.body.strip():
            sections.append(self.body.strip())
        if self.footer and self.footer.strip():
            sections.append(self.footer.strip())
        return "\n\n".join(sections)


@dataclass(frozen=True, slots=True)
class PRDescription:
    """Structured Pull Request description for clipboard and ``gh pr create --body-file -``."""

    title: str
    summary: str
    base_branch: str
    head_branch: str
    source: ProposalSource
    changes: tuple[str, ...] = ()
    testing: tuple[str, ...] = ()
    breaking_changes: tuple[str, ...] = ()
    type_of_change: tuple[str, ...] = ()
    rendered_body: str | None = None
    template_path: str | None = None

    def __post_init__(self) -> None:
        if not self.title or "\n" in self.title or "\r" in self.title:
            msg = "title must be a single non-empty line"
            raise ValueError(msg)
        if len(self.title) > MAX_SUBJECT_CHARS:
            msg = f"title must be at most {MAX_SUBJECT_CHARS} characters"
            raise ValueError(msg)
        _validate_non_empty_string(self.summary, "summary")
        _validate_non_empty_string(self.base_branch, "base_branch")
        _validate_non_empty_string(self.head_branch, "head_branch")

    def to_markdown(self) -> str:
        """Render clean Markdown, using ``rendered_body`` when adapted to a PR template."""
        if self.rendered_body and self.rendered_body.strip():
            return self.rendered_body.strip() + "\n"

        parts: list[str] = ["## Summary", "", self.summary.strip(), ""]

        parts.append("## Changes")
        parts.append("")
        if self.changes:
            parts.extend(f"- {item}" for item in self.changes)
        else:
            parts.append("- Update repository files.")
        parts.append("")

        parts.append("## Type of change")
        parts.append("")
        change_types = self.type_of_change or ("chore",)
        parts.extend(f"- [x] `{item}`" for item in change_types)
        parts.append("")

        if self.breaking_changes:
            parts.append("## Breaking changes")
            parts.append("")
            parts.extend(f"- {item}" for item in self.breaking_changes)
            parts.append("")

        parts.append("## How to test")
        parts.append("")
        if self.testing:
            parts.extend(f"- {item}" for item in self.testing)
        else:
            parts.append("- Review diff and run automated checks.")

        return "\n".join(parts) + "\n"
