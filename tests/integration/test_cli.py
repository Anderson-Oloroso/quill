"""End-to-end integration tests for the quill CLI (``CliRunner`` + temp Git repos)."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from io import StringIO
from pathlib import Path

import httpx
import pytest
from rich.console import Console
from typer.testing import CliRunner

from quill import __version__
from quill.adapters.git_client import CommandResult, _subprocess_runner
from quill.cli.app import RuntimeDeps, app, configure_runtime_deps, normalize_cli_args
from quill.cli.ui import QuillUI
from quill.core.sanitizer import strip_terminal_escapes
from quill.domain.models import ExitCode

runner = CliRunner()


def _raw_git(cwd: Path, *args: str) -> str:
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


def _init_repo(tmp_path: Path) -> tuple[Path, Path]:
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _raw_git(bare, "init", "--bare", "-b", "main")

    repo = tmp_path / "repo"
    repo.mkdir()
    _raw_git(repo, "init", "-b", "main")
    _raw_git(repo, "config", "user.name", "Quill Integration")
    _raw_git(repo, "config", "user.email", "integration@example.com")
    _raw_git(repo, "remote", "add", "origin", str(bare))

    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _raw_git(repo, "add", "README.md")
    _raw_git(repo, "commit", "-m", "chore: initial commit")
    _raw_git(repo, "push", "-u", "origin", "main")
    return repo, bare


def _fake_api_key() -> str:
    return "sk-or-v1-" + ("0" * 32)


def _make_ui() -> tuple[QuillUI, StringIO, StringIO]:
    out_buf = StringIO()
    err_buf = StringIO()
    ui = QuillUI(
        console=Console(file=out_buf, force_terminal=False, no_color=True, width=200),
        err_console=Console(file=err_buf, force_terminal=False, no_color=True, width=200),
    )
    return ui, out_buf, err_buf


def _ok_llm(content: str) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    return httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def _reset_deps() -> Iterator[None]:
    yield
    configure_runtime_deps(None)


def test_help_and_version() -> None:
    help_res = runner.invoke(app, ["--help"])
    assert help_res.exit_code == 0
    clean_help = strip_terminal_escapes(help_res.output)
    assert "--check" in clean_help
    assert "--quiet" in clean_help
    assert "--atomic" in clean_help

    ver_res = runner.invoke(app, ["--version"])
    assert ver_res.exit_code == 0
    assert f"quill {__version__}" in strip_terminal_escapes(ver_res.output)


def test_check_takes_precedence_over_auto_and_shows_dry_run_commands(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    (repo / "feature.py").write_text("x = 1\n", encoding="utf-8")
    before_head = _raw_git(repo, "rev-parse", "HEAD")

    ui, out_buf, err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={"OPENROUTER_API_KEY": _fake_api_key()},
            http_transport=_ok_llm("feat: add feature module"),
            ui=ui,
        )
    )

    result = runner.invoke(app, ["--check", "--auto"])
    assert result.exit_code == 0
    assert _raw_git(repo, "rev-parse", "HEAD") == before_head
    assert "precedence" in err_buf.getvalue()
    assert "[dry-run] → git add -A" in out_buf.getvalue()
    assert "[dry-run] → git commit" in out_buf.getvalue()


def test_auto_blocks_protected_main_without_branch_or_force_main(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    (repo / "a.py").write_text("a = 1\n", encoding="utf-8")
    ui, _out_buf, err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(cwd=repo, home_dir=tmp_path / "home", env={}, ui=ui)
    )

    result = runner.invoke(app, ["--auto"])
    assert result.exit_code == int(ExitCode.PROTECTED_BRANCH)
    assert "protected branch 'main'" in err_buf.getvalue()


def test_branch_auto_creates_branch_commits_pushes_and_shows_learning_trace(
    tmp_path: Path,
) -> None:
    repo, bare = _init_repo(tmp_path)
    (repo / "client.py").write_text("def call():\n    return 1\n", encoding="utf-8")

    ui, out_buf, _err_buf = _make_ui()
    replies = iter(["feat/openrouter-client", "feat(core): add openrouter client"])
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={"OPENROUTER_API_KEY": _fake_api_key()},
            http_transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": next(replies)}}]},
                )
            ),
            ui=ui,
        )
    )

    result = runner.invoke(app, normalize_cli_args(["-b", "--auto"]))
    assert result.exit_code == 0
    assert _raw_git(repo, "branch", "--show-current") == "feat/openrouter-client"
    assert _raw_git(repo, "log", "-1", "--format=%s") == "feat(core): add openrouter client"
    assert "feat/openrouter-client" in _raw_git(bare, "branch")
    # Learning mode is ON by default even with --auto.
    output = out_buf.getvalue()
    assert "→ git checkout -b feat/openrouter-client" in output
    assert "→ git push -u origin feat/openrouter-client" in output


def test_quiet_flag_hides_command_trace(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    (repo / "note.py").write_text("v = 2\n", encoding="utf-8")
    ui, out_buf, _err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={"OPENROUTER_API_KEY": _fake_api_key()},
            http_transport=_ok_llm("feat: add note module"),
            ui=ui,
        )
    )

    result = runner.invoke(app, ["-b", "feat/quiet-test", "--auto", "--quiet"])
    assert result.exit_code == 0
    assert "→ git " not in out_buf.getvalue()


def test_force_main_never_bypasses_secret_scanner(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    secret = "ghp_" + ("0" * 36)
    (repo / "leak.py").write_text(f"TOKEN = '{secret}'\n", encoding="utf-8")
    before_head = _raw_git(repo, "rev-parse", "HEAD")

    http_called = False

    def spy_transport(_req: httpx.Request) -> httpx.Response:
        nonlocal http_called
        http_called = True
        return httpx.Response(200, json={"choices": [{"message": {"content": "feat: bad"}}]})

    ui, _out_buf, err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={"OPENROUTER_API_KEY": _fake_api_key()},
            http_transport=httpx.MockTransport(spy_transport),
            ui=ui,
        )
    )

    result = runner.invoke(app, ["--auto", "--force-main"])
    assert result.exit_code == int(ExitCode.SECURITY_BLOCK)
    assert http_called is False
    assert _raw_git(repo, "rev-parse", "HEAD") == before_head
    assert "***REDACTED***" in err_buf.getvalue()
    assert secret not in err_buf.getvalue()


def test_atomic_splits_commits_and_mixed_warning_without_atomic(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    _raw_git(repo, "checkout", "-b", "feat/mixed")
    (repo / "docs").mkdir()
    (repo / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("print(1)\n", encoding="utf-8")

    ui, _out_buf, err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(cwd=repo, home_dir=tmp_path / "home", env={}, ui=ui)
    )
    dry_res = runner.invoke(app, ["--check"])
    assert dry_res.exit_code == 0

    ui2, _out2, err2 = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(cwd=repo, home_dir=tmp_path / "home", env={}, ui=ui2)
    )
    atomic_res = runner.invoke(app, ["--atomic", "--auto"])
    assert atomic_res.exit_code == 0
    log = _raw_git(repo, "log", "--oneline")
    assert len(log.splitlines()) >= 3
    assert "docs" in err_buf.getvalue() or "docs" in log or "src" in log
    _ = err2


def test_amend_and_undo_on_unpushed_and_pushed_commits(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    _raw_git(repo, "checkout", "-b", "feat/local-ops")
    (repo / "item.py").write_text("x = 1\n", encoding="utf-8")
    _raw_git(repo, "add", "item.py")
    _raw_git(repo, "commit", "-m", "chore: temp commit")

    ui, _out_buf, _err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={"OPENROUTER_API_KEY": _fake_api_key()},
            http_transport=_ok_llm("feat: add item module\n\n- define initial constant"),
            ui=ui,
        )
    )
    amend_res = runner.invoke(app, ["--amend", "--auto", "--body"])
    assert amend_res.exit_code == 0
    assert _raw_git(repo, "log", "-1", "--format=%s") == "feat: add item module"

    undo_res = runner.invoke(app, ["--undo"])
    assert undo_res.exit_code == 0
    assert "item.py" in _raw_git(repo, "diff", "--cached", "--name-only")

    # Pushed commit blocks --undo.
    _raw_git(repo, "commit", "-m", "feat: add item module")
    _raw_git(repo, "push", "-u", "origin", "feat/local-ops")
    blocked_undo = runner.invoke(app, ["--undo"])
    assert blocked_undo.exit_code == int(ExitCode.RUNTIME_ERROR)


def test_pr_and_pr_open_copy_markdown_and_invoke_gh_stdin(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    _raw_git(repo, "checkout", "-b", "feat/pr-demo")
    (repo / "pr_file.py").write_text("def ok():\n    return True\n", encoding="utf-8")
    _raw_git(repo, "add", "pr_file.py")
    _raw_git(repo, "commit", "-m", "feat: add pr demo file")

    captured_clipboard: list[str] = []
    captured_gh: dict[str, object] = {}

    def hybrid_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        stdin: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 20.0,
    ) -> CommandResult:
        if argv[0] == "gh":
            captured_gh["argv"] = tuple(argv)
            captured_gh["stdin"] = stdin
            return CommandResult(
                argv=tuple(argv),
                returncode=0,
                stdout="https://github.com/Anderson-Oloroso/quill/pull/42\n",
                stderr="",
            )
        return _subprocess_runner(argv, cwd=cwd, stdin=stdin, env=env, timeout=timeout)

    pr_json = json.dumps(
        {
            "title": "feat: add pr demo",
            "summary": "Adds PR demo module.",
            "changes": ["Add pr_file.py"],
            "type_of_change": ["feat"],
            "how_to_test": ["Run pytest"],
        }
    )
    ui, out_buf, _err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={"OPENROUTER_API_KEY": _fake_api_key()},
            git_runner=hybrid_runner,
            http_transport=_ok_llm(pr_json),
            ui=ui,
            copy_fn=captured_clipboard.append,
        )
    )

    result = runner.invoke(app, ["--pr", "--open", "--base", "main"])
    assert result.exit_code == 0
    assert captured_clipboard
    assert "## Summary" in captured_clipboard[0]
    assert captured_gh["stdin"] == captured_clipboard[0]
    assert "--body-file" in tuple(captured_gh["argv"])  # type: ignore[arg-type]
    assert "pull/42" in out_buf.getvalue()


def test_incompatible_flags_return_usage_error_2() -> None:
    assert runner.invoke(app, ["--open"]).exit_code == int(ExitCode.USAGE_ERROR)
    assert runner.invoke(app, ["--undo", "--amend"]).exit_code == int(ExitCode.USAGE_ERROR)


def test_init_and_config_show(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    home = tmp_path / "home"
    ui, out_buf, _err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=home,
            env={"OPENROUTER_API_KEY": _fake_api_key()},
            ui=ui,
        )
    )

    init_res = runner.invoke(app, ["init", "--yes", "--base", "develop"])
    assert init_res.exit_code == 0
    assert (repo / ".quill.json").exists()

    cfg_res = runner.invoke(app, ["config", "--show"])
    assert cfg_res.exit_code == 0
    assert "***REDACTED*** (sha256:" in out_buf.getvalue()
    assert _fake_api_key() not in out_buf.getvalue()


class _StubUI(QuillUI):
    def __init__(self, actions: list[str], *, edit_text: str = "") -> None:
        super().__init__(
            console=Console(file=StringIO(), force_terminal=False, no_color=True, width=200),
            err_console=Console(file=StringIO(), force_terminal=False, no_color=True, width=200),
        )
        self._actions = iter(actions)
        self._edit_text = edit_text

    def prompt_staging_action(self) -> str:
        return "stage_all"

    def prompt_commit_action(self) -> str:
        return next(self._actions)

    def prompt_edit_commit_message(self, initial: str) -> str:
        return self._edit_text or initial

    def prompt_confirm_push(self, branch: str, *, set_upstream: bool) -> bool:
        return False


def test_interactive_edit_accept_and_cancel(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    _raw_git(repo, "checkout", "-b", "feat/interactive")
    (repo / "ui_demo.py").write_text("ok = True\n", encoding="utf-8")

    stub_accept = _StubUI(["edit", "accept"], edit_text="refactor: simplify ui demo")
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={"OPENROUTER_API_KEY": _fake_api_key()},
            http_transport=_ok_llm("feat: add ui demo"),
            ui=stub_accept,
        )
    )
    res_ok = runner.invoke(app, [])
    assert res_ok.exit_code == 0
    assert _raw_git(repo, "log", "-1", "--format=%s") == "refactor: simplify ui demo"

    (repo / "ui_demo2.py").write_text("cancel = True\n", encoding="utf-8")
    stub_cancel = _StubUI(["cancel"])
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={"OPENROUTER_API_KEY": _fake_api_key()},
            http_transport=_ok_llm("feat: add demo two"),
            ui=stub_cancel,
        )
    )
    res_cancel = runner.invoke(app, [])
    assert res_cancel.exit_code == int(ExitCode.CANCELLED)


def test_normalize_cli_args_handles_optional_branch_value() -> None:
    assert normalize_cli_args(["-b"]) == ["-b", "__AUTO__"]
    assert normalize_cli_args(["-b", "--auto"]) == ["-b", "__AUTO__", "--auto"]
    assert normalize_cli_args(["--branch", "-q"]) == ["--branch", "__AUTO__", "-q"]
    assert normalize_cli_args(["-b", "feat/custom", "--auto"]) == ["-b", "feat/custom", "--auto"]
    assert normalize_cli_args(["--branch=feat/inline"]) == ["--branch=feat/inline"]


def test_edge_clean_repo_check_and_auto(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    ui, out_buf, err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(cwd=repo, home_dir=tmp_path / "home", env={}, ui=ui)
    )

    check_res = runner.invoke(app, ["--check"])
    assert check_res.exit_code == 0
    assert "No changed files detected" in out_buf.getvalue()

    auto_res = runner.invoke(app, ["--auto"])
    assert auto_res.exit_code == int(ExitCode.RUNTIME_ERROR)
    assert "no changes" in err_buf.getvalue().lower()


def test_edge_unicode_spaces_and_binary_file(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    spaced_dir = repo / "notas de prueba"
    spaced_dir.mkdir()
    (spaced_dir / "café.txt").write_text("hola mundo\n", encoding="utf-8")
    (repo / "image.bin").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")

    ui, out_buf, _err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(cwd=repo, home_dir=tmp_path / "home", env={}, ui=ui)
    )
    check_res = runner.invoke(app, ["--check"])
    assert check_res.exit_code == 0
    assert "café.txt" in out_buf.getvalue() or "notas de prueba" in out_buf.getvalue()

    auto_res = runner.invoke(app, ["-b", "feat/unicode-test", "--auto"])
    assert auto_res.exit_code == 0
    assert _raw_git(repo, "branch", "--show-current") == "feat/unicode-test"


def test_edge_large_diff_over_8000_chars_check_succeeds(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    big_content = "\n".join(f"item_{idx} = 'value_{idx}'" for idx in range(450))
    (repo / "big.py").write_text(big_content + "\n", encoding="utf-8")
    assert len(big_content) > 8000

    ui, _out_buf, _err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(cwd=repo, home_dir=tmp_path / "home", env={}, ui=ui)
    )
    result = runner.invoke(app, ["--check"])
    assert result.exit_code == 0


def test_edge_detached_head_pr_fails_clearly(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    _raw_git(repo, "checkout", "--detach", "HEAD")

    ui, _out_buf, err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(cwd=repo, home_dir=tmp_path / "home", env={}, ui=ui)
    )
    result = runner.invoke(app, ["--pr", "--base", "main"])
    assert result.exit_code == int(ExitCode.RUNTIME_ERROR)
    assert "detached HEAD" in err_buf.getvalue()


def test_edge_pr_open_when_gh_missing_copies_and_exits_1(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    _raw_git(repo, "checkout", "-b", "feat/no-gh")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    _raw_git(repo, "add", "a.py")
    _raw_git(repo, "commit", "-m", "feat: add a")

    copied: list[str] = []

    def runner_no_gh(
        argv: Sequence[str],
        *,
        cwd: Path,
        stdin: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 20.0,
    ) -> CommandResult:
        if argv[0] == "gh":
            return CommandResult(
                argv=tuple(argv),
                returncode=127,
                stdout="",
                stderr="gh: command not found",
            )
        return _subprocess_runner(argv, cwd=cwd, stdin=stdin, env=env, timeout=timeout)

    ui, _out_buf, err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={},
            git_runner=runner_no_gh,
            ui=ui,
            copy_fn=copied.append,
        )
    )
    result = runner.invoke(app, ["--pr", "--open", "--base", "main"])
    assert result.exit_code == int(ExitCode.RUNTIME_ERROR)
    assert copied and "## Summary" in copied[0]
    assert "gh" in err_buf.getvalue().lower()


def test_pr_uses_repo_template_offline_and_llm_and_links_issue(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    gh_dir = repo / ".github"
    gh_dir.mkdir()
    (gh_dir / "pull_request_template.md").write_text(
        "## Overview\n\n## Type of change\n- [ ] New feature\n- [ ] Bug fix\n\n## Issues\n",
        encoding="utf-8",
    )
    _raw_git(repo, "checkout", "-b", "feat/issue-42-template")
    (repo / "tpl_demo.py").write_text("x = 42\n", encoding="utf-8")
    _raw_git(repo, "add", ".")
    _raw_git(repo, "commit", "-m", "feat: add template demo (#42)")

    # Offline fallback follows the template and marks checkbox + Closes #42.
    copied_offline: list[str] = []
    ui, out_buf, _err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={},
            ui=ui,
            copy_fn=copied_offline.append,
        )
    )
    res_offline = runner.invoke(app, ["--pr", "--base", "main"])
    assert res_offline.exit_code == 0
    assert ".github/pull_request_template.md" in out_buf.getvalue()
    assert copied_offline
    assert "## Overview" in copied_offline[0]
    assert "- [x] New feature" in copied_offline[0]
    assert "- Closes #42" in copied_offline[0]

    # LLM mode passes template and returns adapted body.
    copied_llm: list[str] = []
    ui2, _out2, _err2 = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={"OPENROUTER_API_KEY": _fake_api_key()},
            http_transport=_ok_llm(
                json.dumps(
                    {
                        "title": "feat: add template demo",
                        "body": "## Overview\nAI summary.\n\n## Issues\n- Closes #42\n",
                    }
                )
            ),
            ui=ui2,
            copy_fn=copied_llm.append,
        )
    )
    res_llm = runner.invoke(app, ["--pr", "--base", "main"])
    assert res_llm.exit_code == 0
    assert "AI summary." in copied_llm[0]


def test_pr_open_auto_pushes_unpushed_branch_and_passes_gh_flags(tmp_path: Path) -> None:
    repo, bare = _init_repo(tmp_path)
    multi = repo / ".github" / "PULL_REQUEST_TEMPLATE"
    multi.mkdir(parents=True)
    (multi / "feature.md").write_text("## Feature Summary\n", encoding="utf-8")

    _raw_git(repo, "checkout", "-b", "feat/auto-push-pr")
    (repo / "new_mod.py").write_text("ok = 1\n", encoding="utf-8")
    _raw_git(repo, "add", ".")
    _raw_git(repo, "commit", "-m", "feat: add new module")

    captured_gh: dict[str, object] = {}

    def hybrid_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        stdin: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 20.0,
    ) -> CommandResult:
        if argv[0] == "gh":
            captured_gh["argv"] = tuple(argv)
            captured_gh["stdin"] = stdin
            return CommandResult(
                argv=tuple(argv),
                returncode=0,
                stdout="https://github.com/Anderson-Oloroso/quill/pull/101\n",
                stderr="",
            )
        return _subprocess_runner(argv, cwd=cwd, stdin=stdin, env=env, timeout=timeout)

    ui, _out_buf, _err_buf = _make_ui()
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={},
            git_runner=hybrid_runner,
            ui=ui,
            copy_fn=lambda _t: None,
        )
    )
    res = runner.invoke(
        app,
        [
            "--pr",
            "--open",
            "--auto",
            "--base",
            "main",
            "--template",
            "feature.md",
            "--draft",
            "--label",
            "feat",
            "--reviewer",
            "octocat",
        ],
    )
    assert res.exit_code == 0
    assert "feat/auto-push-pr" in _raw_git(bare, "branch")
    gh_argv = tuple(captured_gh["argv"])  # type: ignore[arg-type]
    assert "--draft" in gh_argv
    assert "--label" in gh_argv and "feat" in gh_argv
    assert "--reviewer" in gh_argv and "octocat" in gh_argv
    assert "## Feature Summary" in str(captured_gh["stdin"])


class _InteractivePRStubUI(QuillUI):
    def __init__(self, actions: list[str], *, edit_body: str = "") -> None:
        super().__init__(
            console=Console(file=StringIO(), force_terminal=False, no_color=True, width=200),
            err_console=Console(file=StringIO(), force_terminal=False, no_color=True, width=200),
        )
        self._actions = iter(actions)
        self._edit_body = edit_body

    @property
    def is_interactive(self) -> bool:
        return True

    def prompt_pr_action(self) -> str:
        return next(self._actions)

    def prompt_edit_pr_body(self, initial: str) -> str:
        return self._edit_body or initial


def test_pr_interactive_review_edit_accept_and_cancel(tmp_path: Path) -> None:
    repo, _bare = _init_repo(tmp_path)
    _raw_git(repo, "checkout", "-b", "feat/pr-review")
    (repo / "r.py").write_text("r = 1\n", encoding="utf-8")
    _raw_git(repo, "add", "r.py")
    _raw_git(repo, "commit", "-m", "feat: add r")

    copied: list[str] = []
    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={},
            ui=_InteractivePRStubUI(["edit", "accept"], edit_body="## Custom\nEdited body"),
            copy_fn=copied.append,
        )
    )
    res_ok = runner.invoke(app, ["--pr", "--base", "main"])
    assert res_ok.exit_code == 0
    assert copied == ["## Custom\nEdited body\n"]

    configure_runtime_deps(
        RuntimeDeps(
            cwd=repo,
            home_dir=tmp_path / "home",
            env={},
            ui=_InteractivePRStubUI(["cancel"]),
            copy_fn=lambda _t: None,
        )
    )
    res_cancel = runner.invoke(app, ["--pr", "--base", "main"])
    assert res_cancel.exit_code == int(ExitCode.CANCELLED)
