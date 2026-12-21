"""Safe subprocess adapter for Git and GitHub CLI (``gh``).

Security invariants (docs/SECURITY.md & ADR-008):
- Never uses ``shell=True``; all executables resolved via ``shutil.which()``.
- Always passes ``--`` before dynamic file paths and sends commit/PR bodies via ``stdin``.
- Strips ``OPENROUTER_API_KEY`` from child environments and sets ``GIT_TERMINAL_PROMPT=0``.
- Emits every real or simulated command through the optional ``on_command`` hook
  without importing Rich.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from quill.core.config import OPENROUTER_ENV_VAR
from quill.core.sanitizer import strip_terminal_escapes
from quill.core.validator import validate_branch_name
from quill.domain.errors import GitError
from quill.domain.models import (
    MAX_SUBJECT_CHARS,
    ChangeArea,
    DiffContext,
    FileChange,
    FileStatus,
)

MAX_DIFF_BYTES: Final[int] = 10 * 1024 * 1024  # 10 MiB defensive cap

CommandObserver = Callable[[Sequence[str], bool], None]


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Captured output of a completed subprocess invocation."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str


class CommandRunner(Protocol):
    """Injectable subprocess runner contract for deterministic unit testing."""

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        stdin: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 20.0,
    ) -> CommandResult:
        """Execute ``argv`` without a shell and return a ``CommandResult``."""
        ...


def build_safe_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a child environment stripped of ``OPENROUTER_API_KEY`` and non-interactive."""
    source = base_env if base_env is not None else os.environ
    env = dict(source)
    env.pop(OPENROUTER_ENV_VAR, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    return env


def _subprocess_runner(
    argv: Sequence[str],
    *,
    cwd: Path,
    stdin: str | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float = 20.0,
) -> CommandResult:
    args = list(argv)
    safe_env = build_safe_env(env)
    try:
        completed = subprocess.run(  # noqa: S603
            args,
            cwd=str(cwd),
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            check=False,
            timeout=timeout,
            env=safe_env,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitError(
            f"Command timed out after {timeout:.0f}s: {args[0]}",
            command=tuple(args),
            hint="Check network connectivity or repository size and retry.",
        ) from exc
    except OSError as exc:
        raise GitError(
            f"Failed to execute '{args[0]}': {exc}",
            command=tuple(args),
        ) from exc

    return CommandResult(
        argv=tuple(args),
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
    )


def _normalize_path(path: str) -> str:
    norm = path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _map_status_char(char: str) -> FileStatus:
    mapping: dict[str, FileStatus] = {
        "A": FileStatus.ADDED,
        "M": FileStatus.MODIFIED,
        "D": FileStatus.DELETED,
        "R": FileStatus.RENAMED,
        "C": FileStatus.COPIED,
        "?": FileStatus.UNTRACKED,
        "T": FileStatus.TYPE_CHANGED,
        "U": FileStatus.UNMERGED,
    }
    return mapping.get(char, FileStatus.MODIFIED)


def _parse_numstat(output: str) -> dict[str, tuple[int, int, bool]]:
    stats: dict[str, tuple[int, int, bool]] = {}
    for line in output.splitlines():
        parts = line.split("\t", maxsplit=2)
        if len(parts) != 3:
            continue
        add_raw, del_raw, path_raw = parts
        is_binary = add_raw == "-" or del_raw == "-"
        additions = 0 if is_binary else int(add_raw)
        deletions = 0 if is_binary else int(del_raw)
        norm_path = _normalize_path(path_raw)
        stats[norm_path] = (additions, deletions, is_binary)
    return stats


def _parse_porcelain_z(
    output: str,
    staged_stats: Mapping[str, tuple[int, int, bool]],
    unstaged_stats: Mapping[str, tuple[int, int, bool]],
) -> tuple[FileChange, ...]:
    """Parse ``git status --porcelain=v1 -z`` into immutable ``FileChange`` entries."""
    if not output:
        return ()

    tokens = output.split("\0")
    changes: list[FileChange] = []
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if len(entry) < 4:
            continue

        x_code = entry[0]
        y_code = entry[1]
        raw_path = entry[3:]
        original_path: str | None = None

        if (x_code in {"R", "C"} or y_code in {"R", "C"}) and idx < len(tokens):
            original_path = _normalize_path(tokens[idx])
            idx += 1

        path = _normalize_path(raw_path)

        if x_code == "?" and y_code == "?":
            changes.append(
                FileChange(
                    path=path,
                    status=FileStatus.UNTRACKED,
                    area=ChangeArea.UNTRACKED,
                )
            )
            continue

        if x_code not in {" ", "?"}:
            status = _map_status_char(x_code)
            adds, dels, is_bin = staged_stats.get(path, (0, 0, False))
            changes.append(
                FileChange(
                    path=path,
                    status=status,
                    area=ChangeArea.STAGED,
                    original_path=(
                        original_path
                        if status in {FileStatus.RENAMED, FileStatus.COPIED}
                        else None
                    ),
                    is_binary=is_bin,
                    additions=adds,
                    deletions=dels,
                )
            )

        if y_code not in {" ", "?"}:
            status = _map_status_char(y_code)
            adds, dels, is_bin = unstaged_stats.get(path, (0, 0, False))
            changes.append(
                FileChange(
                    path=path,
                    status=status,
                    area=ChangeArea.UNSTAGED,
                    original_path=(
                        original_path
                        if status in {FileStatus.RENAMED, FileStatus.COPIED}
                        else None
                    ),
                    is_binary=is_bin,
                    additions=adds,
                    deletions=dels,
                )
            )

    return tuple(changes)


class GitClient:
    """High-level safe adapter for Git and GitHub CLI operations."""

    def __init__(
        self,
        cwd: Path,
        *,
        runner: CommandRunner | None = None,
        on_command: CommandObserver | None = None,
        dry_run: bool = False,
        local_timeout_s: float = 20.0,
        remote_timeout_s: float = 30.0,
    ) -> None:
        self.cwd = cwd
        self._runner: CommandRunner = runner if runner is not None else _subprocess_runner
        self._uses_custom_runner = runner is not None
        self._on_command = on_command
        self.dry_run = dry_run
        self.local_timeout_s = local_timeout_s
        self.remote_timeout_s = remote_timeout_s

    def _resolve_binary(self, name: str) -> str:
        if self._uses_custom_runner:
            return name
        resolved = shutil.which(name)
        if resolved is None:
            raise GitError(
                f"Required executable '{name}' was not found on PATH.",
                hint=f"Install '{name}' and ensure it is available in your PATH.",
            )
        return resolved

    def _emit(self, display_argv: Sequence[str], *, dry_run: bool) -> None:
        if self._on_command is not None:
            self._on_command(tuple(display_argv), dry_run)

    def emit_planned(self, display_argv: Sequence[str]) -> None:
        """Emit a planned command for ``--check`` dry-run transparency."""
        self._emit(display_argv, dry_run=True)

    def _run_tool(
        self,
        tool_name: str,
        args: Sequence[str],
        *,
        stdin: str | None = None,
        timeout: float | None = None,
        check: bool = True,
        display_argv: Sequence[str] | None = None,
        emit: bool = True,
    ) -> CommandResult:
        display = tuple(display_argv) if display_argv is not None else (tool_name, *args)
        if emit:
            self._emit(display, dry_run=False)

        executable = self._resolve_binary(tool_name)
        effective_timeout = timeout if timeout is not None else self.local_timeout_s
        result = self._runner(
            (executable, *args),
            cwd=self.cwd,
            stdin=stdin,
            timeout=effective_timeout,
        )
        if check and result.returncode != 0:
            stderr_clean = strip_terminal_escapes(result.stderr).strip()[:400]
            raise GitError(
                f"Command failed ({result.returncode}): {' '.join(display)}",
                command=display,
                returncode=result.returncode,
                stderr_excerpt=stderr_clean or None,
            )
        return result

    def _run_git(
        self,
        args: Sequence[str],
        *,
        stdin: str | None = None,
        timeout: float | None = None,
        check: bool = True,
        display_argv: Sequence[str] | None = None,
        emit: bool = True,
    ) -> CommandResult:
        return self._run_tool(
            "git",
            args,
            stdin=stdin,
            timeout=timeout,
            check=check,
            display_argv=display_argv,
            emit=emit,
        )

    def get_repo_root(self) -> Path:
        """Return the resolved top-level directory of the current Git repository."""
        result = self._run_git(["rev-parse", "--show-toplevel"], emit=False)
        return Path(result.stdout.strip())

    def has_head_commit(self) -> bool:
        """Return True if ``HEAD`` resolves to an existing commit."""
        result = self._run_git(["rev-parse", "--verify", "HEAD"], check=False, emit=False)
        return result.returncode == 0

    def has_parent_commit(self) -> bool:
        """Return True if ``HEAD~1`` resolves to an existing commit."""
        result = self._run_git(["rev-parse", "--verify", "HEAD~1"], check=False, emit=False)
        return result.returncode == 0

    def get_current_branch(self) -> tuple[str | None, bool]:
        """Return ``(branch_name, is_detached_head)`` handling unborn repositories."""
        symbolic = self._run_git(["symbolic-ref", "--short", "HEAD"], check=False, emit=False)
        if symbolic.returncode == 0:
            name = symbolic.stdout.strip()
            if name:
                return name, False
        if self.has_head_commit():
            return None, True
        return "main", False

    def get_upstream_branch(self) -> str | None:
        """Return the configured upstream tracking branch (e.g. ``origin/main``) or None."""
        result = self._run_git(
            ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
            check=False,
            emit=False,
        )
        if result.returncode != 0:
            return None
        upstream = result.stdout.strip()
        return upstream or None

    def get_ahead_behind(self) -> tuple[int, int]:
        """Return ``(ahead, behind)`` commit counts relative to upstream, or ``(0, 0)``."""
        if self.get_upstream_branch() is None:
            return 0, 0
        result = self._run_git(
            ["rev-list", "--left-right", "--count", "HEAD...@{u}"],
            check=False,
            emit=False,
        )
        if result.returncode != 0:
            return 0, 0
        parts = result.stdout.strip().split()
        if len(parts) != 2:
            return 0, 0
        return int(parts[0]), int(parts[1])

    def is_head_pushed(self) -> bool:
        """Return True if ``HEAD`` already exists on any remote tracking branch."""
        if not self.has_head_commit():
            return False
        upstream = self.get_upstream_branch()
        if upstream is not None:
            ahead, _behind = self.get_ahead_behind()
            if ahead == 0:
                return True
        contains = self._run_git(["branch", "-r", "--contains", "HEAD"], check=False, emit=False)
        return contains.returncode == 0 and bool(contains.stdout.strip())

    def get_status(self) -> tuple[FileChange, ...]:
        """Return all staged, unstaged, and untracked file changes."""
        porcelain = self._run_git(
            ["status", "--porcelain=v1", "-z"],
            emit=False,
        )
        staged_numstat = self._run_git(
            ["--no-pager", "diff", "--cached", "--numstat", "--no-ext-diff", "--no-textconv"],
            check=False,
            emit=False,
        )
        unstaged_numstat = self._run_git(
            ["--no-pager", "diff", "--numstat", "--no-ext-diff", "--no-textconv"],
            check=False,
            emit=False,
        )
        return _parse_porcelain_z(
            porcelain.stdout,
            _parse_numstat(staged_numstat.stdout),
            _parse_numstat(unstaged_numstat.stdout),
        )

    def get_diff(self, *, staged: bool = True, paths: Sequence[str] = ()) -> str:
        """Read Git diff safely with external diff/textconv disabled."""
        args: list[str] = ["--no-pager", "diff"]
        if staged:
            args.append("--cached")
        args.extend(["--no-ext-diff", "--no-textconv"])
        if paths:
            args.append("--")
            args.extend(paths)
        result = self._run_git(args, emit=False)
        raw = result.stdout
        if len(raw.encode("utf-8", errors="replace")) > MAX_DIFF_BYTES:
            raise GitError(
                f"Git diff exceeds defensive {MAX_DIFF_BYTES} bytes memory limit.",
                command=("git", *args),
                hint="Split changes into smaller commits or stage fewer files.",
            )
        return raw

    def get_head_diff(self) -> str:
        """Read the diff introduced by ``HEAD`` without altering working files (for ``--amend``)."""
        args = ["--no-pager", "show", "--no-ext-diff", "--no-textconv", "--format=", "HEAD"]
        result = self._run_git(args, emit=False)
        raw = result.stdout
        if len(raw.encode("utf-8", errors="replace")) > MAX_DIFF_BYTES:
            raise GitError(
                f"HEAD commit diff exceeds defensive {MAX_DIFF_BYTES} bytes memory limit.",
                command=("git", *args),
                hint="Use 'git commit --amend' manually for oversized commits.",
            )
        return raw

    def get_recent_commits(
        self,
        limit: int = 10,
        *,
        base_branch: str | None = None,
    ) -> tuple[str, ...]:
        """Return recent commit subjects, optionally bounded to ``<base>..HEAD``."""
        if not self.has_head_commit():
            return ()
        args: list[str] = ["--no-pager", "log", "--oneline"]
        if base_branch is not None:
            safe_base = validate_branch_name(base_branch)
            args.append(f"{safe_base}..HEAD")
        else:
            args.extend(["-n", str(limit)])
        result = self._run_git(args, check=False, emit=False)
        if result.returncode != 0:
            return ()
        return tuple(line.strip() for line in result.stdout.splitlines() if line.strip())

    def get_pr_diff_stat(self, base_branch: str) -> str:
        """Return ``git diff --stat <base>...HEAD`` (merge-base relative)."""
        safe_base = validate_branch_name(base_branch)
        result = self._run_git(
            [
                "--no-pager",
                "diff",
                "--stat",
                "--no-ext-diff",
                "--no-textconv",
                f"{safe_base}...HEAD",
            ],
            check=False,
            emit=False,
        )
        return result.stdout if result.returncode == 0 else ""

    def get_pr_files(self, base_branch: str) -> tuple[FileChange, ...]:
        """Return files changed between merge-base of ``base_branch`` and ``HEAD``."""
        safe_base = validate_branch_name(base_branch)
        name_status = self._run_git(
            [
                "--no-pager",
                "diff",
                "--name-status",
                "--no-ext-diff",
                "--no-textconv",
                f"{safe_base}...HEAD",
            ],
            check=False,
            emit=False,
        )
        if name_status.returncode != 0 or not name_status.stdout.strip():
            return ()

        numstat = self._run_git(
            [
                "--no-pager",
                "diff",
                "--numstat",
                "--no-ext-diff",
                "--no-textconv",
                f"{safe_base}...HEAD",
            ],
            check=False,
            emit=False,
        )
        stats_map = _parse_numstat(numstat.stdout) if numstat.returncode == 0 else {}
        changes: list[FileChange] = []
        for line in name_status.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            code = parts[0][0]
            status = _map_status_char(code)
            if status in {FileStatus.RENAMED, FileStatus.COPIED} and len(parts) >= 3:
                original_path: str | None = _normalize_path(parts[1])
                path = _normalize_path(parts[2])
            else:
                original_path = None
                path = _normalize_path(parts[1])
            adds, dels, is_bin = stats_map.get(path, (0, 0, False))
            changes.append(
                FileChange(
                    path=path,
                    status=status,
                    area=ChangeArea.STAGED,
                    original_path=original_path,
                    is_binary=is_bin,
                    additions=adds,
                    deletions=dels,
                )
            )
        return tuple(changes)

    def get_pr_diff(self, base_branch: str) -> str:
        """Return full ``git diff <base>...HEAD`` for Pre-LLM scanning and PR summary."""
        safe_base = validate_branch_name(base_branch)
        result = self._run_git(
            ["--no-pager", "diff", "--no-ext-diff", "--no-textconv", f"{safe_base}...HEAD"],
            check=False,
            emit=False,
        )
        return result.stdout if result.returncode == 0 else ""

    def build_diff_context(
        self,
        *,
        staged_only: bool = True,
        base_branch: str | None = None,
    ) -> DiffContext:
        """Build an immutable ``DiffContext`` snapshot from the current repository."""
        repo_root = self.get_repo_root()
        branch, is_detached = self.get_current_branch()
        upstream = self.get_upstream_branch()
        files = self.get_pr_files(base_branch) if base_branch else self.get_status()
        raw_diff = (
            self.get_pr_diff(base_branch) if base_branch else self.get_diff(staged=staged_only)
        )
        commits = self.get_recent_commits(base_branch=base_branch)
        return DiffContext(
            repo_root=str(repo_root),
            branch=branch,
            upstream_branch=upstream,
            is_detached_head=is_detached,
            files=files,
            raw_diff=raw_diff,
            total_diff_chars=len(raw_diff),
            base_branch=base_branch,
            recent_commits=commits,
        )

    def check_branch_ref(self, branch_name: str) -> str:
        """Validate a branch name locally and authoritatively with ``git check-ref-format``."""
        candidate = validate_branch_name(branch_name)
        result = self._run_git(
            ["check-ref-format", "--branch", candidate],
            check=False,
            emit=False,
        )
        if result.returncode != 0:
            raise GitError(
                f"Git rejected branch name '{candidate}'.",
                command=("git", "check-ref-format", "--branch", candidate),
                returncode=result.returncode,
            )
        return candidate

    def create_and_switch_branch(self, branch_name: str) -> str:
        """Create and switch to ``branch_name`` (or emit planned command in dry-run)."""
        candidate = self.check_branch_ref(branch_name)
        display = ["git", "checkout", "-b", candidate]
        if self.dry_run:
            self.emit_planned(display)
            return candidate
        self._run_git(["checkout", "-b", candidate], display_argv=display)
        return candidate

    def stage_all(self) -> None:
        """Stage all changes (``git add -A``)."""
        display = ["git", "add", "-A"]
        if self.dry_run:
            self.emit_planned(display)
            return
        self._run_git(["add", "-A"], display_argv=display)

    def stage_files(self, paths: Sequence[str]) -> None:
        """Stage explicit repository paths safely after ``--``."""
        if not paths:
            return
        display = ["git", "add", "--", *paths]
        if self.dry_run:
            self.emit_planned(display)
            return
        self._run_git(["add", "--", *paths], display_argv=display)

    def commit(self, message: str, *, amend: bool = False) -> str:
        """Commit using ``git commit -F -`` via stdin to avoid argument injection."""
        if amend and self.is_head_pushed():
            raise GitError(
                "Cannot amend HEAD because the commit has already been pushed to a remote.",
                hint="Create a new commit instead of rewriting shared history.",
            )

        header = message.splitlines()[0] if message.splitlines() else ""
        display = (
            ["git", "commit", "--amend", "-m", header]
            if amend
            else ["git", "commit", "-m", header]
        )
        if self.dry_run:
            self.emit_planned(display)
            return ""

        args = ["commit", "--amend", "-F", "-"] if amend else ["commit", "-F", "-"]
        result = self._run_git(args, stdin=message, display_argv=display)
        return result.stdout.strip()

    def undo_last_commit(self) -> None:
        """Execute ``git reset --soft HEAD~1`` only when HEAD is local and unpushed."""
        if not self.has_head_commit():
            raise GitError("Cannot undo: repository has no commits yet.")
        if self.is_head_pushed():
            raise GitError(
                "Cannot undo HEAD because the commit has already been pushed to a remote.",
                hint="Use 'git revert HEAD' to undo published commits safely.",
            )
        if not self.has_parent_commit():
            raise GitError("Cannot undo: HEAD has no parent commit (HEAD~1).")

        display = ["git", "reset", "--soft", "HEAD~1"]
        if self.dry_run:
            self.emit_planned(display)
            return
        self._run_git(["reset", "--soft", "HEAD~1"], display_argv=display)

    def fetch(self, remote: str = "origin") -> None:
        """Run a fast fail-closed ``git fetch`` before pushing."""
        safe_remote = validate_branch_name(remote)
        display = ["git", "fetch", "--quiet", safe_remote]
        if self.dry_run:
            self.emit_planned(display)
            return
        self._run_git(
            ["fetch", "--quiet", safe_remote],
            timeout=self.remote_timeout_s,
            display_argv=display,
        )

    def push(
        self,
        *,
        branch: str | None = None,
        set_upstream: bool = False,
        auto_fetch: bool = True,
        remote: str = "origin",
    ) -> None:
        """Push commits safely without ``--force``, verifying remote divergence first."""
        safe_remote = validate_branch_name(remote)
        safe_branch = validate_branch_name(branch) if branch is not None else None

        if set_upstream and safe_branch is not None:
            display = ["git", "push", "-u", safe_remote, safe_branch]
            args = ["push", "-u", safe_remote, safe_branch]
        elif safe_branch is not None:
            display = ["git", "push", safe_remote, safe_branch]
            args = ["push", safe_remote, safe_branch]
        else:
            display = ["git", "push"]
            args = ["push"]

        if self.dry_run:
            if auto_fetch and not set_upstream:
                self.emit_planned(["git", "fetch", "--quiet", safe_remote])
            self.emit_planned(display)
            return

        if auto_fetch and not set_upstream:
            self.fetch(safe_remote)
            _ahead, behind = self.get_ahead_behind()
            if behind > 0:
                raise GitError(
                    f"Remote branch is ahead by {behind} commit(s); push aborted.",
                    hint="Integrate remote changes first (e.g. 'git pull --rebase').",
                )

        self._run_git(args, timeout=self.remote_timeout_s, display_argv=display)

    def create_pr(
        self,
        *,
        base_branch: str,
        head_branch: str,
        title: str,
        body: str,
        draft: bool = False,
        labels: Sequence[str] = (),
        reviewers: Sequence[str] = (),
    ) -> str:
        """Create a GitHub Pull Request using ``gh pr create --body-file -`` via stdin."""
        safe_base = self.check_branch_ref(base_branch)
        safe_head = self.check_branch_ref(head_branch)
        clean_title = strip_terminal_escapes(title).replace("\n", " ").replace("\r", " ").strip()
        clean_title = clean_title[:MAX_SUBJECT_CHARS]
        if not clean_title:
            raise GitError("Pull Request title cannot be empty.")

        gh_args: list[str] = [
            "pr",
            "create",
            "--base",
            safe_base,
            "--head",
            safe_head,
            "--title",
            clean_title,
            "--body-file",
            "-",
        ]
        if draft:
            gh_args.append("--draft")
        for label in labels:
            clean_label = strip_terminal_escapes(label).replace("\n", "").replace("\r", "").strip()
            if not clean_label or clean_label.startswith("-"):
                raise GitError(f"Invalid PR label value: {label!r}")
            gh_args.extend(["--label", clean_label])
        for reviewer in reviewers:
            clean_rev = (
                strip_terminal_escapes(reviewer).replace("\n", "").replace("\r", "").strip()
            )
            if not clean_rev or clean_rev.startswith("-"):
                raise GitError(f"Invalid PR reviewer value: {reviewer!r}")
            gh_args.extend(["--reviewer", clean_rev])

        display = ["gh", *gh_args]
        if self.dry_run:
            self.emit_planned(display)
            return ""

        result = self._run_tool(
            "gh",
            gh_args,
            stdin=body,
            timeout=self.remote_timeout_s,
            display_argv=display,
        )
        return result.stdout.strip()
