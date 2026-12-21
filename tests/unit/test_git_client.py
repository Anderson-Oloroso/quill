"""Unit tests for GitClient using temporary Git repos and fake command runners."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from quill.adapters.git_client import (
    CommandResult,
    GitClient,
    build_safe_env,
)
from quill.domain.errors import ConfigError, GitError
from quill.domain.models import ChangeArea, FileStatus


def _run_raw_git(cwd: Path, *args: str) -> str:
    git_bin = shutil.which("git")
    assert git_bin is not None
    completed = subprocess.run(  # noqa: S603
        [git_bin, *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return completed.stdout.strip()


def _init_repo_with_remote(tmp_path: Path) -> tuple[Path, Path]:
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _run_raw_git(bare, "init", "--bare", "-b", "main")

    repo = tmp_path / "repo"
    repo.mkdir()
    _run_raw_git(repo, "init", "-b", "main")
    _run_raw_git(repo, "config", "user.name", "Quill Tester")
    _run_raw_git(repo, "config", "user.email", "tester@example.com")
    _run_raw_git(repo, "remote", "add", "origin", str(bare))

    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _run_raw_git(repo, "add", "README.md")
    _run_raw_git(repo, "commit", "-m", "chore: initial commit")
    _run_raw_git(repo, "push", "-u", "origin", "main")
    return repo, bare


def test_build_safe_env_strips_openrouter_key_and_disables_prompts() -> None:
    fake_key = "sk-or-v1-" + ("0" * 32)
    safe = build_safe_env({"OPENROUTER_API_KEY": fake_key, "PATH": "/usr/bin"})
    assert "OPENROUTER_API_KEY" not in safe
    assert safe["GIT_TERMINAL_PROMPT"] == "0"
    assert safe["GCM_INTERACTIVE"] == "never"
    assert safe["PATH"] == "/usr/bin"


def test_git_client_branch_status_stage_commit_undo_and_push_flow(tmp_path: Path) -> None:
    repo, _bare = _init_repo_with_remote(tmp_path)
    observed: list[tuple[tuple[str, ...], bool]] = []
    client = GitClient(repo, on_command=lambda argv, dry: observed.append((tuple(argv), dry)))

    assert client.get_repo_root().resolve() == repo.resolve()
    branch, detached = client.get_current_branch()
    assert branch == "main"
    assert detached is False
    assert client.is_head_pushed() is True

    # Cannot undo or amend already-pushed HEAD.
    with pytest.raises(GitError, match="already been pushed"):
        client.undo_last_commit()
    with pytest.raises(GitError, match="already been pushed"):
        client.commit("chore: bad amend", amend=True)

    # Create feature branch, add file, stage, commit, undo local, commit again, push -u.
    client.create_and_switch_branch("feat/sample")
    assert client.get_current_branch() == ("feat/sample", False)

    (repo / "hello.py").write_text("print('hi')\n", encoding="utf-8")
    status_untracked = client.get_status()
    assert any(
        item.path == "hello.py" and item.area is ChangeArea.UNTRACKED for item in status_untracked
    )

    client.stage_files(["hello.py"])
    status_staged = client.get_status()
    assert any(
        item.path == "hello.py"
        and item.area is ChangeArea.STAGED
        and item.status is FileStatus.ADDED
        for item in status_staged
    )
    assert "print('hi')" in client.get_diff(staged=True)

    client.commit("feat: add hello script\n\n- greet user")
    assert client.is_head_pushed() is False

    # Undo local unpushed commit succeeds and keeps file staged.
    client.undo_last_commit()
    assert client.get_current_branch() == ("feat/sample", False)
    assert any(
        item.path == "hello.py" and item.area is ChangeArea.STAGED for item in client.get_status()
    )

    # Re-commit and push with upstream.
    client.commit("feat: add hello script")
    client.push(branch="feat/sample", set_upstream=True)
    assert client.is_head_pushed() is True

    # Verify transparency observer captured real commands with dry_run=False.
    assert (("git", "checkout", "-b", "feat/sample"), False) in observed
    assert (("git", "add", "--", "hello.py"), False) in observed
    assert (("git", "commit", "-m", "feat: add hello script"), False) in observed
    assert (("git", "reset", "--soft", "HEAD~1"), False) in observed
    assert (("git", "push", "-u", "origin", "feat/sample"), False) in observed


def test_git_client_push_aborts_when_remote_is_ahead(tmp_path: Path) -> None:
    repo, bare = _init_repo_with_remote(tmp_path)
    other = tmp_path / "other"
    _run_raw_git(tmp_path, "clone", str(bare), str(other))
    _run_raw_git(other, "config", "user.name", "Other User")
    _run_raw_git(other, "config", "user.email", "other@example.com")
    (other / "remote.txt").write_text("remote update\n", encoding="utf-8")
    _run_raw_git(other, "add", "remote.txt")
    _run_raw_git(other, "commit", "-m", "chore: remote commit")
    _run_raw_git(other, "push", "origin", "main")

    # Local branch diverges.
    (repo / "local.txt").write_text("local update\n", encoding="utf-8")
    _run_raw_git(repo, "add", "local.txt")
    _run_raw_git(repo, "commit", "-m", "chore: local commit")

    client = GitClient(repo)
    with pytest.raises(GitError, match="ahead by 1 commit"):
        client.push(auto_fetch=True)


def test_git_client_dry_run_emits_planned_commands_without_running(tmp_path: Path) -> None:
    calls: list[tuple[str, ...]] = []
    observed: list[tuple[tuple[str, ...], bool]] = []

    def fake_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        stdin: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 20.0,
    ) -> CommandResult:
        calls.append(tuple(argv))
        return CommandResult(argv=tuple(argv), returncode=0, stdout="", stderr="")

    client = GitClient(
        tmp_path,
        runner=fake_runner,
        on_command=lambda argv, dry: observed.append((tuple(argv), dry)),
        dry_run=True,
    )

    client.create_and_switch_branch("feat/dry-run")
    client.stage_all()
    client.commit("feat: test dry run")
    client.push(branch="feat/dry-run", set_upstream=True)
    client.create_pr(
        base_branch="main",
        head_branch="feat/dry-run",
        title="feat: dry run PR",
        body="## Summary\n\nDry run body",
    )

    # Only read-only check-ref-format calls executed; zero mutating commands ran.
    assert all(call[1] == "check-ref-format" for call in calls)
    assert (("git", "checkout", "-b", "feat/dry-run"), True) in observed
    assert (("git", "add", "-A"), True) in observed
    assert (("git", "commit", "-m", "feat: test dry run"), True) in observed
    assert (("git", "push", "-u", "origin", "feat/dry-run"), True) in observed
    assert any(argv[0] == "gh" and dry is True for argv, dry in observed)


def test_git_client_create_pr_passes_body_via_stdin(tmp_path: Path) -> None:
    captured: dict[str, object] = {}

    def fake_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        stdin: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 20.0,
    ) -> CommandResult:
        if argv[0] == "gh":
            captured["argv"] = tuple(argv)
            captured["stdin"] = stdin
            return CommandResult(
                argv=tuple(argv),
                returncode=0,
                stdout="https://github.com/Anderson-Oloroso/quill/pull/1\n",
                stderr="",
            )
        return CommandResult(argv=tuple(argv), returncode=0, stdout="", stderr="")

    client = GitClient(tmp_path, runner=fake_runner)
    pr_body = "## Summary\n\nDetailed PR body with `quotes` and $symbols."
    url = client.create_pr(
        base_branch="main",
        head_branch="feat/pr-body",
        title="feat: add pr creation",
        body=pr_body,
    )

    assert url == "https://github.com/Anderson-Oloroso/quill/pull/1"
    argv = captured["argv"]
    assert argv == (
        "gh",
        "pr",
        "create",
        "--base",
        "main",
        "--head",
        "feat/pr-body",
        "--title",
        "feat: add pr creation",
        "--body-file",
        "-",
    )
    assert captured["stdin"] == pr_body


def test_git_client_rejects_unsafe_branch_name(tmp_path: Path) -> None:
    client = GitClient(tmp_path, runner=lambda *a, **kw: CommandResult((), 0, "", ""))
    with pytest.raises(ConfigError):
        client.create_and_switch_branch("-malicious")


def test_git_client_detached_head(tmp_path: Path) -> None:
    repo, _bare = _init_repo_with_remote(tmp_path)
    _run_raw_git(repo, "checkout", "--detach", "HEAD")
    client = GitClient(repo)
    branch, detached = client.get_current_branch()
    assert branch is None
    assert detached is True


def test_git_client_get_pr_files_uses_merge_base(tmp_path: Path) -> None:
    repo, _bare = _init_repo_with_remote(tmp_path)
    _run_raw_git(repo, "checkout", "-b", "feat/pr-scope")
    (repo / "branch_only.py").write_text("x = 1\n", encoding="utf-8")
    _run_raw_git(repo, "add", "branch_only.py")
    _run_raw_git(repo, "commit", "-m", "feat: add branch_only")

    # Advance main so ..HEAD vs ...HEAD differ.
    _run_raw_git(repo, "checkout", "main")
    (repo / "main_only.py").write_text("y = 2\n", encoding="utf-8")
    _run_raw_git(repo, "add", "main_only.py")
    _run_raw_git(repo, "commit", "-m", "chore: advance main")

    _run_raw_git(repo, "checkout", "feat/pr-scope")
    # Also create an untracked working tree file that must NOT appear in PR files.
    (repo / "dirty_local.tmp").write_text("local\n", encoding="utf-8")

    client = GitClient(repo)
    pr_files = client.get_pr_files("main")
    assert [item.path for item in pr_files] == ["branch_only.py"]
    assert "branch_only.py" in client.get_pr_diff_stat("main")
    assert "main_only.py" not in client.get_pr_diff_stat("main")


def test_git_client_create_pr_supports_draft_labels_reviewers_and_rejects_dash(
    tmp_path: Path,
) -> None:
    captured: dict[str, object] = {}

    def fake_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        stdin: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 20.0,
    ) -> CommandResult:
        if argv[0] == "gh":
            captured["argv"] = tuple(argv)
            captured["stdin"] = stdin
            return CommandResult(
                argv=tuple(argv),
                returncode=0,
                stdout="https://github.com/Anderson-Oloroso/quill/pull/9\n",
                stderr="",
            )
        return CommandResult(argv=tuple(argv), returncode=0, stdout="", stderr="")

    client = GitClient(tmp_path, runner=fake_runner)
    url = client.create_pr(
        base_branch="main",
        head_branch="feat/pr-opts",
        title="feat: add pr flags",
        body="## Summary\n\nBody",
        draft=True,
        labels=("feat", "cli"),
        reviewers=("octocat",),
    )
    assert url.endswith("/pull/9")
    assert captured["argv"] == (
        "gh",
        "pr",
        "create",
        "--base",
        "main",
        "--head",
        "feat/pr-opts",
        "--title",
        "feat: add pr flags",
        "--body-file",
        "-",
        "--draft",
        "--label",
        "feat",
        "--label",
        "cli",
        "--reviewer",
        "octocat",
    )

    with pytest.raises(GitError, match="Invalid PR label"):
        client.create_pr(
            base_branch="main",
            head_branch="feat/x",
            title="feat: bad",
            body="body",
            labels=("--exec",),
        )
