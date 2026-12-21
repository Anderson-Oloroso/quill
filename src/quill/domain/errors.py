"""Domain exception hierarchy carrying canonical ``ExitCode`` mappings."""

from __future__ import annotations

from typing import TYPE_CHECKING

from quill.domain.models import ExitCode

if TYPE_CHECKING:
    from quill.domain.models import SanitizationResult


class QuillError(Exception):
    """Base class for all controlled errors raised by quill."""

    exit_code: ExitCode = ExitCode.RUNTIME_ERROR

    def __init__(
        self,
        message: str,
        *,
        exit_code: ExitCode | None = None,
        hint: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if exit_code is not None:
            self.exit_code = exit_code
        self.hint = hint


class ConfigError(QuillError):
    """Raised when a global or local configuration file is invalid or unsafe."""

    def __init__(
        self,
        message: str,
        *,
        source_path: str | None = None,
        hint: str | None = None,
    ) -> None:
        super().__init__(message, exit_code=ExitCode.RUNTIME_ERROR, hint=hint)
        self.source_path = source_path


class GitError(QuillError):
    """Raised when a Git or GitHub CLI command fails or cannot be executed safely."""

    def __init__(
        self,
        message: str,
        *,
        command: tuple[str, ...] = (),
        returncode: int | None = None,
        stderr_excerpt: str | None = None,
        hint: str | None = None,
    ) -> None:
        super().__init__(message, exit_code=ExitCode.RUNTIME_ERROR, hint=hint)
        self.command = command
        self.returncode = returncode
        self.stderr_excerpt = stderr_excerpt


class SecurityBlockError(QuillError):
    """Raised when a Pre-LLM or Pre-commit gate detects blocking findings."""

    exit_code: ExitCode = ExitCode.SECURITY_BLOCK

    def __init__(
        self,
        result: SanitizationResult,
        message: str | None = None,
        *,
        hint: str | None = None,
    ) -> None:
        default_msg = (
            f"Security gate '{result.gate}' blocked execution with "
            f"{result.critical_count} critical, {result.high_count} high, "
            f"{result.medium_count} medium finding(s)."
        )
        super().__init__(
            message or default_msg,
            exit_code=ExitCode.SECURITY_BLOCK,
            hint=hint or "Remove or rotate exposed secrets before retrying.",
        )
        self.result = result


class ProtectedBranchError(QuillError):
    """Raised when attempting a direct commit on a protected branch."""

    exit_code: ExitCode = ExitCode.PROTECTED_BRANCH

    def __init__(
        self,
        branch: str,
        protected_branches: frozenset[str],
        *,
        hint: str | None = None,
    ) -> None:
        msg = f"Direct commits to protected branch '{branch}' are blocked."
        default_hint = (
            "Create a working branch with '-b [name]' or explicitly pass '--force-main'."
        )
        super().__init__(
            msg,
            exit_code=ExitCode.PROTECTED_BRANCH,
            hint=hint or default_hint,
        )
        self.branch = branch
        self.protected_branches = protected_branches


class LLMError(QuillError):
    """Raised when OpenRouter returns an error, times out, or produces invalid output."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = True,
        hint: str | None = None,
    ) -> None:
        super().__init__(message, exit_code=ExitCode.RUNTIME_ERROR, hint=hint)
        self.status_code = status_code
        self.retryable = retryable
