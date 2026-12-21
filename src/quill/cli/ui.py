"""Rich terminal rendering and Questionary interactive flows for quill.

Security invariants (docs/SECURITY.md & ADR-008):
- Escapes all dynamic external data with ``rich.markup.escape()`` and strips ANSI/bidi.
- Prints every real or simulated Git/gh command by default (``[dim]→ ...[/dim]`` or
  ``[dim][dry-run] → ...[/dim]``) unless ``quiet=True``.
- Never prints ``stdin`` payloads, API keys, or unredacted secrets.
- Maps cancelled Questionary prompts / Ctrl+C to ``KeyboardInterrupt`` (``ExitCode 130``).
"""

from __future__ import annotations

import shlex
from collections.abc import Sequence

import questionary
from rich.console import Console
from rich.markdown import Markdown
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from quill.core.pr_template import PRTemplate
from quill.core.sanitizer import strip_terminal_escapes
from quill.core.validator import validate_branch_name, validate_commit_header
from quill.domain.errors import ConfigError
from quill.domain.models import (
    DEFAULT_MAX_DIFF_CHARS,
    DEFAULT_MODEL,
    DEFAULT_PROTECTED_BRANCHES,
    CommitProposal,
    CommitType,
    FileChange,
    GlobalConfig,
    LocalConfig,
    PRDescription,
    ProposalSource,
    SanitizationResult,
    Severity,
)


def _safe(text: str) -> str:
    """Strip terminal control/bidi sequences and escape Rich markup."""
    return escape(strip_terminal_escapes(text))


def _require_answer(value: object) -> object:
    if value is None:
        raise KeyboardInterrupt
    return value


class QuillUI:
    """Terminal presentation and interactive prompt facade (no Git or HTTP calls)."""

    def __init__(
        self,
        *,
        console: Console | None = None,
        err_console: Console | None = None,
        quiet: bool = False,
    ) -> None:
        self.console: Console = console if console is not None else Console()
        self.err_console: Console = err_console if err_console is not None else Console(stderr=True)
        self.quiet = quiet

    @property
    def is_interactive(self) -> bool:
        """Return True when stdout is attached to an interactive terminal."""
        return self.console.is_terminal

    def render_command(self, argv: Sequence[str], dry_run: bool = False) -> None:
        """Display the exact Git/gh command in dim text (learning mode, ADR-008)."""
        if self.quiet:
            return
        safe_args = [strip_terminal_escapes(part) for part in argv]
        joined = escape(shlex.join(safe_args))
        prefix = f"{escape('[dry-run]')} → " if dry_run else "→ "
        self.console.print(f"[dim]{prefix}{joined}[/dim]")

    def show_info(self, message: str) -> None:
        """Render an informational message."""
        self.console.print(f"[cyan]{_safe(message)}[/cyan]")

    def show_warning(self, message: str) -> None:
        """Render a non-fatal warning message."""
        self.err_console.print(f"[yellow]Warning: {_safe(message)}[/yellow]")

    def show_success(self, message: str) -> None:
        """Render a success message."""
        self.console.print(f"[green]{_safe(message)}[/green]")

    def show_error(self, message: str, *, hint: str | None = None) -> None:
        """Render a controlled error message with optional remediation hint."""
        self.err_console.print(f"[bold red]Error:[/bold red] {_safe(message)}")
        if hint:
            self.err_console.print(f"[dim]Hint: {_safe(hint)}[/dim]")

    def show_status_table(
        self,
        branch: str | None,
        files: Sequence[FileChange],
        *,
        dry_run: bool = False,
        suggested_branch: str | None = None,
    ) -> None:
        """Render repository branch and changed-files summary table."""
        branch_label = branch if branch is not None else "(detached HEAD)"
        title = "Repository Status (dry-run)" if dry_run else "Repository Status"
        table = Table(title=title, show_header=True, header_style="bold")
        table.add_column("Area", style="cyan")
        table.add_column("Status", style="magenta")
        table.add_column("Path")
        table.add_column("+/-", justify="right", style="dim")

        for item in files:
            stats = "binary" if item.is_binary else f"+{item.additions}/-{item.deletions}"
            table.add_row(item.area.value, item.status.value, _safe(item.path), stats)

        self.console.print(f"Branch: [bold]{_safe(branch_label)}[/bold]")
        if suggested_branch:
            self.console.print(f"Suggested branch: [cyan]{_safe(suggested_branch)}[/cyan]")
        if files:
            self.console.print(table)
        else:
            self.console.print("[dim]No changed files detected.[/dim]")

    def show_security_findings(self, result: SanitizationResult) -> None:
        """Render redacted security findings with clear severity alerts."""
        heading = (
            f"CRITICAL [Security Gate: {result.gate}] — Aborting (exit code 3)"
            if result.is_blocked
            else f"Security Warnings [Gate: {result.gate}]"
        )
        border = "red" if result.is_blocked else "yellow"
        lines: list[str] = []
        for finding in result.findings:
            loc = f":{finding.line_number}" if finding.line_number is not None else ""
            sev_color = "bold red" if finding.severity is Severity.CRITICAL else "yellow"
            lines.append(
                f"[{sev_color}]{finding.severity.value}[/{sev_color}] "
                f"[{_safe(finding.rule_id)}] {_safe(finding.file_path)}{loc} "
                f"— {_safe(finding.title)}\n"
                f"  Excerpt: {_safe(finding.redacted_excerpt)}\n"
                f"  Action: {_safe(finding.remediation)}"
            )
        target = self.err_console if result.is_blocked else self.console
        target.print(Panel("\n\n".join(lines), title=_safe(heading), border_style=border))

    def show_commit_proposal(
        self,
        proposal: CommitProposal,
        *,
        dry_run: bool = False,
        title: str | None = None,
    ) -> None:
        """Render a proposed Conventional Commit message inside a Rich panel."""
        default_title = "Proposed Commit (dry-run)" if dry_run else "Proposed Commit"
        panel_title = f"{title or default_title} [{proposal.source.value}]"
        self.console.print(
            Panel(
                _safe(proposal.format_message()),
                title=_safe(panel_title),
                border_style="blue" if dry_run else "green",
            )
        )

    def show_pr_description(
        self,
        pr: PRDescription,
        *,
        copied: bool,
        pr_url: str | None = None,
    ) -> None:
        """Render generated Pull Request title, Markdown body, clipboard and URL status."""
        subtitle = f"Template: {pr.template_path}" if pr.template_path else None
        self.console.print(
            Panel(
                Markdown(strip_terminal_escapes(pr.to_markdown())),
                title=_safe(f"PR: {pr.title} ({pr.head_branch} → {pr.base_branch})"),
                subtitle=_safe(subtitle) if subtitle else None,
                border_style="cyan",
            )
        )
        if copied:
            self.console.print("[green]PR description copied to clipboard.[/green]")
        else:
            self.console.print(
                "[yellow]Clipboard unavailable; copy the Markdown above manually.[/yellow]"
            )
        if pr_url:
            self.console.print(f"[green]Pull Request created:[/green] {_safe(pr_url)}")

    def prompt_protected_branch_action(self, branch: str, suggested_branch: str) -> str:
        """Ask how to proceed when on a protected branch."""
        choice = _require_answer(
            questionary.select(
                f"Branch '{branch}' is protected. What would you like to do?",
                choices=[
                    questionary.Choice(
                        f"Create new branch '{suggested_branch}' (recommended)",
                        value="create_branch",
                    ),
                    questionary.Choice("Cancel", value="cancel"),
                    questionary.Choice(
                        f"Continue directly on '{branch}' (not recommended)",
                        value="continue",
                    ),
                ],
            ).ask()
        )
        return str(choice)

    def prompt_branch_name(self, default_name: str) -> str:
        """Prompt for a valid branch name."""
        while True:
            raw = str(
                _require_answer(
                    questionary.text("New branch name:", default=default_name).ask()
                )
            )
            try:
                return validate_branch_name(raw)
            except ConfigError as exc:
                self.show_error(exc.message, hint=exc.hint)

    def prompt_staging_action(self) -> str:
        """Ask how to stage files when the Git index is empty."""
        choice = _require_answer(
            questionary.select(
                "No staged changes found. How would you like to stage files?",
                choices=[
                    questionary.Choice("Stage all changes (git add -A)", value="stage_all"),
                    questionary.Choice("Select specific files", value="select"),
                    questionary.Choice("Cancel", value="cancel"),
                ],
            ).ask()
        )
        return str(choice)

    def prompt_select_files(self, files: Sequence[FileChange]) -> list[str]:
        """Prompt the user to choose specific changed files to stage."""
        unique_paths: list[str] = list(dict.fromkeys(item.path for item in files))
        selected = _require_answer(
            questionary.checkbox(
                "Select files to stage:",
                choices=[questionary.Choice(title=path, value=path) for path in unique_paths],
            ).ask()
        )
        if isinstance(selected, list):
            return [str(path) for path in selected]
        return []

    def prompt_commit_action(self) -> str:
        """Ask whether to accept, edit, regenerate, or cancel a proposed commit."""
        choice = _require_answer(
            questionary.select(
                "Commit action:",
                choices=[
                    questionary.Choice("Accept", value="accept"),
                    questionary.Choice("Edit", value="edit"),
                    questionary.Choice("Regenerate", value="regenerate"),
                    questionary.Choice("Cancel", value="cancel"),
                ],
            ).ask()
        )
        return str(choice)

    def prompt_edit_commit_message(self, initial: str) -> str:
        """Prompt the user to edit a commit message (supports multiline text)."""
        edited = _require_answer(
            questionary.text(
                "Edit commit message:",
                default=initial,
                multiline=True,
            ).ask()
        )
        return str(edited).strip()

    def prompt_confirm_push(self, branch: str, *, set_upstream: bool) -> bool:
        """Ask whether to push commits to the remote repository."""
        prompt = (
            f"Push and set upstream 'origin/{branch}'?"
            if set_upstream
            else f"Push '{branch}' to remote?"
        )
        answer = _require_answer(questionary.confirm(prompt, default=False).ask())
        return bool(answer)

    def prompt_pr_template(self, templates: Sequence[PRTemplate]) -> PRTemplate:
        """Prompt the user to choose among multiple PR templates."""
        choice = _require_answer(
            questionary.select(
                "Multiple PR templates found. Select one:",
                choices=[
                    questionary.Choice(title=item.path, value=item.path) for item in templates
                ],
            ).ask()
        )
        selected_path = str(choice)
        for item in templates:
            if item.path == selected_path:
                return item
        return templates[0]

    def prompt_pr_action(self) -> str:
        """Ask whether to accept, edit, regenerate, or cancel a generated PR description."""
        choice = _require_answer(
            questionary.select(
                "Pull Request action:",
                choices=[
                    questionary.Choice("Accept", value="accept"),
                    questionary.Choice("Edit body", value="edit"),
                    questionary.Choice("Regenerate", value="regenerate"),
                    questionary.Choice("Cancel", value="cancel"),
                ],
            ).ask()
        )
        return str(choice)

    def prompt_edit_pr_body(self, initial: str) -> str:
        """Prompt the user to edit the generated PR Markdown body."""
        edited = _require_answer(
            questionary.text(
                "Edit PR Markdown body:",
                default=initial,
                multiline=True,
            ).ask()
        )
        return str(edited).strip()

    def prompt_offline_commit(self, default_proposal: CommitProposal) -> CommitProposal:
        """Guided offline Conventional Commits assistant."""
        self.show_info("Offline mode: build your Conventional Commit manually.")
        type_choice = _require_answer(
            questionary.select(
                "Commit type:",
                choices=[item.value for item in CommitType],
                default=default_proposal.commit_type.value,
            ).ask()
        )
        scope_raw = str(
            _require_answer(
                questionary.text(
                    "Scope (optional, lowercase kebab-case):",
                    default=default_proposal.scope or "",
                ).ask()
            )
        ).strip()
        scope: str | None = scope_raw or None
        breaking = bool(
            _require_answer(questionary.confirm("Breaking change (!)?", default=False).ask())
        )

        while True:
            subject = str(
                _require_answer(
                    questionary.text(
                        "Description (English, imperative, lowercase, no trailing period):",
                        default=default_proposal.subject,
                    ).ask()
                )
            ).strip()
            candidate = CommitProposal(
                commit_type=CommitType(str(type_choice)),
                scope=scope,
                breaking=breaking,
                subject=subject,
                source=ProposalSource.USER_EDITED,
                attempt=0,
            )
            errors = validate_commit_header(candidate.header)
            if not errors:
                return candidate
            self.show_error(" ".join(errors))

    def prompt_config_wizard(self, current: GlobalConfig) -> GlobalConfig:
        """Interactive wizard to update ``~/.config/quill/config.json``."""
        raw_key = str(
            _require_answer(
                questionary.password(
                    "OpenRouter API key (leave empty to keep current):"
                ).ask()
            )
        ).strip()
        api_key = raw_key or current.openrouter_api_key
        model = str(
            _require_answer(
                questionary.text("Default OpenRouter model:", default=current.default_model).ask()
            )
        ).strip()
        max_chars_raw = str(
            _require_answer(
                questionary.text(
                    "Max diff chars (1000-32000):",
                    default=str(current.max_diff_chars or DEFAULT_MAX_DIFF_CHARS),
                ).ask()
            )
        ).strip()
        try:
            max_chars = int(max_chars_raw)
        except ValueError as exc:
            raise ConfigError("max_diff_chars must be an integer between 1000 and 32000.") from exc

        return GlobalConfig(
            openrouter_api_key=api_key,
            default_model=model or DEFAULT_MODEL,
            fallback_model=current.fallback_model,
            request_timeout_s=current.request_timeout_s,
            protected_branches=current.protected_branches or DEFAULT_PROTECTED_BRANCHES,
            max_diff_chars=max_chars,
            auto_fetch_before_push=current.auto_fetch_before_push,
            strict_medium_findings=current.strict_medium_findings,
        )

    def prompt_init_wizard(self) -> LocalConfig:
        """Interactive wizard to generate repository-level ``.quill.json``."""
        base_branch = str(
            _require_answer(questionary.text("Default PR base branch:", default="main").ask())
        ).strip()
        scopes_raw = str(
            _require_answer(
                questionary.text(
                    "Allowed scopes (comma-separated, optional):",
                    default="",
                ).ask()
            )
        ).strip()
        ignore_raw = str(
            _require_answer(
                questionary.text(
                    "Additional ignored diff paths (comma-separated, optional):",
                    default="",
                ).ask()
            )
        ).strip()
        scopes = tuple(s.strip() for s in scopes_raw.split(",") if s.strip())
        ignored = tuple(p.strip() for p in ignore_raw.split(",") if p.strip())
        return LocalConfig(
            base_branch=base_branch or "main",
            allowed_scopes=scopes,
            ignore_paths=ignored,
            protected_branches=DEFAULT_PROTECTED_BRANCHES,
        )
