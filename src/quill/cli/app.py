"""Typer Composition Root for ``quill`` and ``git-quill`` (``git quill``)."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Final

import httpx
import typer

from quill import __version__
from quill.adapters.clipboard import copy_to_clipboard
from quill.adapters.git_client import CommandRunner, GitClient
from quill.adapters.openrouter import OpenRouterClient
from quill.cli.ui import QuillUI
from quill.core.config import (
    get_global_config_path,
    load_config,
    load_global_config,
    save_global_config,
    write_local_config,
)
from quill.core.planner import (
    ExecutionMode,
    ExecutionPlan,
    build_offline_commit_proposal,
    build_offline_pr_description,
    detect_mixed_contexts,
    group_files_for_atomic,
    resolve_execution_plan,
    suggest_branch_name,
)
from quill.core.pr_template import (
    PRTemplate,
    discover_pr_templates,
    extract_issue_numbers,
    resolve_pr_template,
)
from quill.core.sanitizer import sanitize_for_llm, scan_pre_commit
from quill.core.validator import (
    parse_commit_proposal,
    validate_branch_name,
    validate_protected_branch,
)
from quill.domain.errors import (
    GitError,
    LLMError,
    ProtectedBranchError,
    QuillError,
    SecurityBlockError,
)
from quill.domain.models import (
    DEFAULT_PROTECTED_BRANCHES,
    AppConfig,
    ChangeArea,
    CommitProposal,
    DiffContext,
    ExitCode,
    FileChange,
    GlobalConfig,
    LocalConfig,
    PRDescription,
    ProposalSource,
)

_AUTO_BRANCH_SENTINEL: Final[str] = "__AUTO__"

app = typer.Typer(
    name="quill",
    help=(
        "Interactive Git workflow CLI (quill / git quill) with branch protection, "
        "secret scanning, OpenRouter Conventional Commits, and PR descriptions."
    ),
    pretty_exceptions_show_locals=False,
    add_completion=False,
)


@dataclass(slots=True)
class RuntimeDeps:
    """Injectable runtime dependencies for clean CLI composition and testing."""

    cwd: Path | None = None
    home_dir: Path | None = None
    env: Mapping[str, str] | None = None
    git_runner: CommandRunner | None = None
    http_transport: httpx.BaseTransport | None = None
    ui: QuillUI | None = None
    copy_fn: Callable[[str], None] | None = None


_runtime_deps: RuntimeDeps | None = None


def configure_runtime_deps(deps: RuntimeDeps | None) -> None:
    """Inject runtime dependencies (used by integration tests)."""
    global _runtime_deps
    _runtime_deps = deps


def _get_deps(quiet: bool) -> tuple[Path, Path | None, Mapping[str, str], QuillUI, RuntimeDeps]:
    deps = _runtime_deps if _runtime_deps is not None else RuntimeDeps()
    cwd = deps.cwd if deps.cwd is not None else Path.cwd()
    env = deps.env if deps.env is not None else os.environ
    ui = deps.ui if deps.ui is not None else QuillUI(quiet=quiet)
    ui.quiet = quiet
    return cwd, deps.home_dir, env, ui, deps


def _make_git_client(cwd: Path, deps: RuntimeDeps, ui: QuillUI, *, dry_run: bool) -> GitClient:
    return GitClient(
        cwd,
        runner=deps.git_runner,
        on_command=ui.render_command,
        dry_run=dry_run,
    )


def _generate_proposal(
    ctx: DiffContext,
    config: AppConfig,
    deps: RuntimeDeps,
    ui: QuillUI,
    *,
    include_body: bool,
    interactive: bool,
) -> CommitProposal:
    fallback = build_offline_commit_proposal(
        ctx,
        allowed_scopes=config.allowed_scopes,
        include_body=include_body,
    )
    if not config.has_api_key:
        if interactive:
            ui.show_warning("OPENROUTER_API_KEY not set; using offline commit assistant.")
            return ui.prompt_offline_commit(fallback)
        ui.show_warning("OPENROUTER_API_KEY not set; using deterministic offline fallback.")
        return fallback

    client = OpenRouterClient(config, transport=deps.http_transport)
    try:
        return client.generate_commit(
            ctx.truncated_diff,
            include_body=include_body,
            allowed_scopes=config.allowed_scopes,
        )
    except LLMError as exc:
        ui.show_warning(f"OpenRouter unavailable ({exc.message}); falling back to offline mode.")
        if interactive:
            return ui.prompt_offline_commit(fallback)
        return fallback
    finally:
        client.close()


def _resolve_auto_branch_name(
    ctx: DiffContext,
    config: AppConfig,
    deps: RuntimeDeps,
    ui: QuillUI,
    *,
    sanitized_diff: str,
) -> str:
    if config.has_api_key and sanitized_diff:
        client = OpenRouterClient(config, transport=deps.http_transport)
        try:
            return client.suggest_branch(sanitized_diff)
        except LLMError:
            ui.show_warning("Could not generate branch name via OpenRouter; using heuristic.")
        finally:
            client.close()
    return suggest_branch_name(ctx.files)


def _enforce_pre_llm_gate(
    ctx: DiffContext,
    config: AppConfig,
    ui: QuillUI,
) -> DiffContext:
    sanitized = sanitize_for_llm(ctx, config)
    if sanitized.is_blocked:
        ui.show_security_findings(sanitized)
        raise SecurityBlockError(sanitized)
    if sanitized.has_warnings:
        ui.show_security_findings(sanitized)
    return DiffContext(
        repo_root=ctx.repo_root,
        branch=ctx.branch,
        upstream_branch=ctx.upstream_branch,
        is_detached_head=ctx.is_detached_head,
        files=ctx.files,
        raw_diff=ctx.raw_diff,
        truncated_diff=sanitized.sanitized_diff,
        was_truncated=sanitized.was_truncated,
        total_diff_chars=ctx.total_diff_chars,
        base_branch=ctx.base_branch,
        recent_commits=ctx.recent_commits,
    )


def _enforce_pre_commit_gate(
    files: Sequence[FileChange],
    staged_diff: str,
    config: AppConfig,
    ui: QuillUI,
    *,
    commit_message: str = "",
    pr_body: str = "",
) -> None:
    result = scan_pre_commit(
        files,
        staged_diff,
        commit_message=commit_message,
        pr_body=pr_body,
        strict_medium=config.strict_medium_findings,
    )
    if result.is_blocked:
        ui.show_security_findings(result)
        raise SecurityBlockError(result)
    if result.has_warnings:
        ui.show_security_findings(result)


def _review_commit_interactively(
    proposal: CommitProposal,
    ctx: DiffContext,
    config: AppConfig,
    deps: RuntimeDeps,
    ui: QuillUI,
    *,
    include_body: bool,
) -> CommitProposal:
    current = proposal
    while True:
        ui.show_commit_proposal(current)
        action = ui.prompt_commit_action()
        if action == "accept":
            return current
        if action == "cancel":
            raise KeyboardInterrupt
        if action == "regenerate":
            current = _generate_proposal(
                ctx,
                config,
                deps,
                ui,
                include_body=include_body,
                interactive=False,
            )
            continue
        if action == "edit":
            edited = ui.prompt_edit_commit_message(current.format_message())
            try:
                current = parse_commit_proposal(
                    edited,
                    source=ProposalSource.USER_EDITED,
                    attempt=current.attempt,
                    allowed_scopes=config.allowed_scopes,
                )
            except ValueError as exc:
                ui.show_error(str(exc))


def _run_undo_flow(git_client: GitClient, ui: QuillUI, *, dry_run: bool) -> None:
    if dry_run:
        ui.show_info("Dry-run: verifying undo eligibility.")
        if not git_client.has_head_commit():
            raise GitError("Cannot undo: repository has no commits yet.")
        if git_client.is_head_pushed():
            raise GitError("Cannot undo HEAD because it has already been pushed to a remote.")
        if not git_client.has_parent_commit():
            raise GitError("Cannot undo: HEAD has no parent commit (HEAD~1).")
        git_client.undo_last_commit()
        return

    git_client.undo_last_commit()
    ui.show_success("Undid last local commit (changes kept staged).")


def _generate_pr_desc(
    ctx_safe: DiffContext,
    config: AppConfig,
    deps: RuntimeDeps,
    ui: QuillUI,
    *,
    base_branch: str,
    head_branch: str,
    commits: Sequence[str],
    diff_stat: str,
    template: PRTemplate | None,
    issue_numbers: Sequence[int],
) -> PRDescription:
    if config.has_api_key:
        client = OpenRouterClient(config, transport=deps.http_transport)
        try:
            return client.generate_pr_description(
                base_branch=base_branch,
                head_branch=head_branch,
                commits=commits,
                diff_stat=diff_stat,
                sanitized_diff=ctx_safe.truncated_diff,
                template=template,
                issue_numbers=issue_numbers,
            )
        except LLMError as exc:
            ui.show_warning(f"OpenRouter unavailable ({exc.message}); using offline PR summary.")
        finally:
            client.close()
    return build_offline_pr_description(
        ctx_safe,
        base_branch=base_branch,
        head_branch=head_branch,
        template=template,
        issue_numbers=issue_numbers,
    )


def _review_pr_interactively(
    pr_desc: PRDescription,
    ctx_safe: DiffContext,
    config: AppConfig,
    deps: RuntimeDeps,
    ui: QuillUI,
    *,
    base_branch: str,
    head_branch: str,
    commits: Sequence[str],
    diff_stat: str,
    template: PRTemplate | None,
    issue_numbers: Sequence[int],
) -> PRDescription:
    current = pr_desc
    while True:
        ui.show_pr_description(current, copied=False)
        action = ui.prompt_pr_action()
        if action == "accept":
            return current
        if action == "cancel":
            raise KeyboardInterrupt
        if action == "regenerate":
            current = _generate_pr_desc(
                ctx_safe,
                config,
                deps,
                ui,
                base_branch=base_branch,
                head_branch=head_branch,
                commits=commits,
                diff_stat=diff_stat,
                template=template,
                issue_numbers=issue_numbers,
            )
            continue
        if action == "edit":
            edited = ui.prompt_edit_pr_body(current.to_markdown())
            if edited:
                current = PRDescription(
                    title=current.title,
                    summary=current.summary,
                    base_branch=current.base_branch,
                    head_branch=current.head_branch,
                    source=ProposalSource.USER_EDITED,
                    changes=current.changes,
                    testing=current.testing,
                    breaking_changes=current.breaking_changes,
                    type_of_change=current.type_of_change,
                    rendered_body=edited,
                    template_path=current.template_path,
                )


def _run_pr_flow(
    git_client: GitClient,
    config: AppConfig,
    plan: ExecutionPlan,
    deps: RuntimeDeps,
    ui: QuillUI,
) -> None:
    head_branch, is_detached = git_client.get_current_branch()
    if is_detached or head_branch is None:
        raise GitError("Cannot generate a PR description from a detached HEAD.")

    base_branch = plan.base or config.base_branch or "main"
    if base_branch == head_branch:
        raise GitError(
            f"Base branch '{base_branch}' cannot be the same as current branch '{head_branch}'."
        )

    repo_root = git_client.get_repo_root()
    template: PRTemplate | None
    if plan.template is not None:
        template = resolve_pr_template(repo_root, template_name=plan.template)
    else:
        templates = discover_pr_templates(repo_root)
        if len(templates) > 1 and not plan.auto and not plan.dry_run and ui.is_interactive:
            template = ui.prompt_pr_template(templates)
        else:
            template = templates[0] if templates else None
    if template is not None:
        ui.show_info(f"Using PR template: {template.path}")

    commits = git_client.get_recent_commits(base_branch=base_branch)
    diff_stat = git_client.get_pr_diff_stat(base_branch)
    issue_numbers = extract_issue_numbers(head_branch, commits)
    ctx = git_client.build_diff_context(base_branch=base_branch)
    ctx_safe = _enforce_pre_llm_gate(ctx, config, ui)

    pr_desc = _generate_pr_desc(
        ctx_safe,
        config,
        deps,
        ui,
        base_branch=base_branch,
        head_branch=head_branch,
        commits=commits,
        diff_stat=diff_stat,
        template=template,
        issue_numbers=issue_numbers,
    )

    if not plan.auto and not plan.dry_run and ui.is_interactive:
        pr_desc = _review_pr_interactively(
            pr_desc,
            ctx_safe,
            config,
            deps,
            ui,
            base_branch=base_branch,
            head_branch=head_branch,
            commits=commits,
            diff_stat=diff_stat,
            template=template,
            issue_numbers=issue_numbers,
        )

    markdown = pr_desc.to_markdown()
    _enforce_pre_commit_gate(
        ctx_safe.files,
        ctx_safe.raw_diff,
        config,
        ui,
        pr_body=markdown,
    )

    if plan.dry_run:
        ui.show_pr_description(pr_desc, copied=False)
        if plan.open_pr:
            git_client.create_pr(
                base_branch=base_branch,
                head_branch=head_branch,
                title=pr_desc.title,
                body=markdown,
                draft=plan.draft,
                labels=plan.labels,
                reviewers=plan.reviewers,
            )
        return

    copied = copy_to_clipboard(markdown, copy_fn=deps.copy_fn)
    pr_url: str | None = None
    if plan.open_pr:
        if not git_client.is_head_pushed():
            needs_upstream = git_client.get_upstream_branch() is None
            should_push = plan.auto or (
                ui.is_interactive
                and ui.prompt_confirm_push(head_branch, set_upstream=needs_upstream)
            )
            if should_push:
                git_client.push(
                    branch=head_branch,
                    set_upstream=needs_upstream,
                    auto_fetch=config.auto_fetch_before_push,
                )
        pr_url = git_client.create_pr(
            base_branch=base_branch,
            head_branch=head_branch,
            title=pr_desc.title,
            body=markdown,
            draft=plan.draft,
            labels=plan.labels,
            reviewers=plan.reviewers,
        )
    ui.show_pr_description(pr_desc, copied=copied, pr_url=pr_url)


def _run_amend_flow(
    git_client: GitClient,
    config: AppConfig,
    plan: ExecutionPlan,
    deps: RuntimeDeps,
    ui: QuillUI,
) -> None:
    if not git_client.has_head_commit():
        raise GitError("Cannot amend: repository has no commits yet.")
    if git_client.is_head_pushed():
        raise GitError("Cannot amend HEAD because the commit has already been pushed to a remote.")

    branch, is_detached = git_client.get_current_branch()
    head_diff = git_client.get_head_diff()
    ctx = DiffContext(
        repo_root=str(git_client.get_repo_root()),
        branch=branch,
        is_detached_head=is_detached,
        files=(),
        raw_diff=head_diff,
        total_diff_chars=len(head_diff),
    )
    ctx_safe = _enforce_pre_llm_gate(ctx, config, ui)
    proposal = _generate_proposal(
        ctx_safe,
        config,
        deps,
        ui,
        include_body=plan.body,
        interactive=(plan.mode is ExecutionMode.INTERACTIVE),
    )
    if plan.mode is ExecutionMode.INTERACTIVE:
        proposal = _review_commit_interactively(
            proposal,
            ctx_safe,
            config,
            deps,
            ui,
            include_body=plan.body,
        )
    else:
        ui.show_commit_proposal(proposal, dry_run=plan.dry_run, title="Amended Commit")

    message = proposal.format_message()
    _enforce_pre_commit_gate((), "", config, ui, commit_message=message)
    git_client.commit(message, amend=True)
    if not plan.dry_run:
        ui.show_success(f"Amended HEAD: {proposal.header}")


def _maybe_handle_protected_branch(
    git_client: GitClient,
    current_branch: str | None,
    files: Sequence[FileChange],
    config: AppConfig,
    plan: ExecutionPlan,
    ui: QuillUI,
) -> tuple[bool, bool, str | None]:
    """Return ``(force_main, should_create_branch, target_branch)``."""
    if current_branch is None or not config.is_protected_branch(current_branch):
        return plan.force_main, plan.create_branch, plan.branch
    if plan.create_branch or plan.force_main or plan.dry_run:
        return plan.force_main, plan.create_branch, plan.branch
    if plan.mode is ExecutionMode.AUTO:
        validate_protected_branch(current_branch, config, force_main=False)

    suggested = suggest_branch_name(files)
    action = ui.prompt_protected_branch_action(current_branch, suggested)
    if action == "cancel":
        raise KeyboardInterrupt
    if action == "continue":
        return True, False, None
    chosen = ui.prompt_branch_name(suggested)
    return False, True, chosen


def _ensure_staged_changes(
    git_client: GitClient,
    files: Sequence[FileChange],
    plan: ExecutionPlan,
    ui: QuillUI,
) -> tuple[FileChange, ...]:
    staged = tuple(item for item in files if item.area is ChangeArea.STAGED)
    if staged:
        return staged
    if not files:
        if plan.dry_run:
            return ()
        raise GitError("No changes found to commit.")

    if plan.dry_run:
        git_client.stage_all()
        return tuple(files)
    if plan.auto:
        git_client.stage_all()
        return tuple(item for item in git_client.get_status() if item.area is ChangeArea.STAGED)

    action = ui.prompt_staging_action()
    if action == "cancel":
        raise KeyboardInterrupt
    if action == "stage_all":
        git_client.stage_all()
    else:
        selected = ui.prompt_select_files(files)
        if not selected:
            raise KeyboardInterrupt
        git_client.stage_files(selected)
    return tuple(item for item in git_client.get_status() if item.area is ChangeArea.STAGED)


def _run_commit_flow(
    git_client: GitClient,
    config: AppConfig,
    plan: ExecutionPlan,
    deps: RuntimeDeps,
    ui: QuillUI,
) -> None:
    repo_root = git_client.get_repo_root()
    current_branch, is_detached = git_client.get_current_branch()
    all_files = git_client.get_status()

    if not all_files and not plan.dry_run:
        raise GitError("Working tree clean: no changes to commit.")

    force_main, should_create_branch, target_branch = _maybe_handle_protected_branch(
        git_client,
        current_branch,
        all_files,
        config,
        plan,
        ui,
    )

    if plan.dry_run:
        suggested = target_branch or suggest_branch_name(all_files)
        ui.show_status_table(
            current_branch,
            all_files,
            dry_run=True,
            suggested_branch=suggested if should_create_branch or (
                current_branch is not None and config.is_protected_branch(current_branch)
            ) else None,
        )
        if all_files:
            staged_files = tuple(f for f in all_files if f.area is ChangeArea.STAGED)
            raw_diff = (
                git_client.get_diff(staged=True)
                if staged_files
                else git_client.get_diff(staged=False)
            )
            ctx = DiffContext(
                repo_root=str(repo_root),
                branch=current_branch,
                is_detached_head=is_detached,
                files=staged_files or all_files,
                raw_diff=raw_diff,
                total_diff_chars=len(raw_diff),
            )
            ctx_safe = _enforce_pre_llm_gate(ctx, config, ui)
            if should_create_branch:
                git_client.create_and_switch_branch(suggested)
            if not staged_files:
                git_client.stage_all()
            if plan.atomic:
                for group in group_files_for_atomic(staged_files or all_files):
                    g_ctx = DiffContext(
                        repo_root=str(repo_root),
                        branch=current_branch,
                        is_detached_head=is_detached,
                        files=group.files,
                        raw_diff=ctx_safe.raw_diff,
                        truncated_diff=ctx_safe.truncated_diff,
                        total_diff_chars=ctx_safe.total_diff_chars,
                    )
                    proposal = _generate_proposal(
                        g_ctx,
                        config,
                        deps,
                        ui,
                        include_body=plan.body,
                        interactive=False,
                    )
                    ui.show_commit_proposal(
                        proposal,
                        dry_run=True,
                        title=f"Atomic Commit ({group.context})",
                    )
                    git_client.commit(proposal.format_message())
            else:
                proposal = _generate_proposal(
                    ctx_safe,
                    config,
                    deps,
                    ui,
                    include_body=plan.body,
                    interactive=False,
                )
                ui.show_commit_proposal(proposal, dry_run=True)
                git_client.commit(proposal.format_message())
        return

    # Atomic flow commits each context group sequentially.
    if plan.atomic:
        contexts = detect_mixed_contexts(all_files)
        groups = group_files_for_atomic(all_files)
        if should_create_branch:
            branch_name = target_branch or suggest_branch_name(all_files)
            active_branch = git_client.create_and_switch_branch(branch_name)
        else:
            validate_protected_branch(current_branch, config, force_main=force_main)
            active_branch = current_branch or ""

        if not groups:
            raise GitError("No changes found to commit atomically.")

        ui.show_info(f"Atomic mode: splitting changes across {len(groups)} context(s): {contexts}")
        for group in groups:
            paths = [item.path for item in group.files]
            raw_group_diff = git_client.get_diff(staged=False, paths=paths)
            if not raw_group_diff:
                raw_group_diff = git_client.get_diff(staged=True, paths=paths)
            g_ctx = DiffContext(
                repo_root=str(repo_root),
                branch=active_branch or current_branch,
                is_detached_head=is_detached,
                files=group.files,
                raw_diff=raw_group_diff,
                total_diff_chars=len(raw_group_diff),
            )
            g_safe = _enforce_pre_llm_gate(g_ctx, config, ui)
            proposal = _generate_proposal(
                g_safe,
                config,
                deps,
                ui,
                include_body=plan.body,
                interactive=(plan.mode is ExecutionMode.INTERACTIVE),
            )
            if plan.mode is ExecutionMode.INTERACTIVE:
                proposal = _review_commit_interactively(
                    proposal,
                    g_safe,
                    config,
                    deps,
                    ui,
                    include_body=plan.body,
                )
            else:
                ui.show_commit_proposal(proposal, title=f"Atomic Commit ({group.context})")

            message = proposal.format_message()
            _enforce_pre_commit_gate(
                group.files,
                g_safe.raw_diff,
                config,
                ui,
                commit_message=message,
            )
            git_client.stage_files(paths)
            git_client.commit(message)
            ui.show_success(f"Committed ({group.context}): {proposal.header}")

        if plan.auto and active_branch:
            git_client.push(
                branch=active_branch,
                set_upstream=should_create_branch,
                auto_fetch=config.auto_fetch_before_push,
            )
        return

    # Standard single-commit flow: scan before any branch switch or LLM call.
    staged_files = tuple(f for f in all_files if f.area is ChangeArea.STAGED)
    working_files = staged_files if staged_files else all_files
    contexts = detect_mixed_contexts(working_files)
    if len(contexts) > 1:
        ui.show_warning(
            f"Mixed contexts detected ({', '.join(contexts)}). "
            "Consider using '--atomic' to split into focused commits."
        )

    staged_files = _ensure_staged_changes(git_client, all_files, plan, ui)
    raw_diff = git_client.get_diff(staged=True)
    ctx = DiffContext(
        repo_root=str(repo_root),
        branch=current_branch,
        is_detached_head=is_detached,
        files=staged_files,
        raw_diff=raw_diff,
        total_diff_chars=len(raw_diff),
    )
    ctx_safe = _enforce_pre_llm_gate(ctx, config, ui)

    created_new_branch = False
    if should_create_branch:
        chosen_branch = target_branch or _resolve_auto_branch_name(
            ctx_safe,
            config,
            deps,
            ui,
            sanitized_diff=ctx_safe.truncated_diff,
        )
        active_branch = git_client.create_and_switch_branch(chosen_branch)
        created_new_branch = True
    else:
        validate_protected_branch(current_branch, config, force_main=force_main)
        active_branch = current_branch or ""

    proposal = _generate_proposal(
        ctx_safe,
        config,
        deps,
        ui,
        include_body=plan.body,
        interactive=(plan.mode is ExecutionMode.INTERACTIVE),
    )
    if plan.mode is ExecutionMode.INTERACTIVE:
        proposal = _review_commit_interactively(
            proposal,
            ctx_safe,
            config,
            deps,
            ui,
            include_body=plan.body,
        )
    else:
        ui.show_commit_proposal(proposal)

    message = proposal.format_message()
    _enforce_pre_commit_gate(staged_files, raw_diff, config, ui, commit_message=message)
    git_client.commit(message)
    ui.show_success(f"Committed: {proposal.header}")

    should_push = plan.auto or (
        bool(active_branch)
        and ui.prompt_confirm_push(active_branch, set_upstream=created_new_branch)
    )
    if should_push:
        git_client.push(
            branch=active_branch if created_new_branch else None,
            set_upstream=created_new_branch,
            auto_fetch=config.auto_fetch_before_push,
        )
        ui.show_success("Pushed to remote.")


@app.callback(invoke_without_command=True)
def main_callback(
    ctx: typer.Context,
    check: Annotated[
        bool,
        typer.Option("--check", help="Dry-run preview without modifying Git (overrides --auto)."),
    ] = False,
    branch: Annotated[
        str | None,
        typer.Option(
            "-b",
            "--branch",
            help="Create and switch to a new branch (auto-generated from diff if omitted).",
        ),
    ] = None,
    auto: Annotated[
        bool,
        typer.Option("--auto", help="Stage, commit, and push without interactive prompts."),
    ] = False,
    pr: Annotated[
        bool,
        typer.Option("--pr", help="Generate Markdown PR description and copy to clipboard."),
    ] = False,
    open_pr: Annotated[
        bool,
        typer.Option("--open", help="Create the PR via 'gh pr create' (requires --pr)."),
    ] = False,
    base: Annotated[
        str | None,
        typer.Option("--base", help="Override base branch for --pr (e.g. develop)."),
    ] = None,
    template: Annotated[
        str | None,
        typer.Option("--template", help="Select a PR template file (requires --pr)."),
    ] = None,
    draft: Annotated[
        bool,
        typer.Option("--draft", help="Open the Pull Request as a draft (requires --pr --open)."),
    ] = False,
    label: Annotated[
        list[str] | None,
        typer.Option("--label", help="Add label to PR (repeatable; requires --pr --open)."),
    ] = None,
    reviewer: Annotated[
        list[str] | None,
        typer.Option("--reviewer", help="Request PR reviewer (repeatable; requires --pr --open)."),
    ] = None,
    atomic: Annotated[
        bool,
        typer.Option("--atomic", help="Split mixed changes into sequential atomic commits."),
    ] = False,
    body: Annotated[
        bool,
        typer.Option("--body", help="Include bullet-point body explaining why changes were made."),
    ] = False,
    amend: Annotated[
        bool,
        typer.Option("--amend", help="Rewrite the last local unpushed commit message."),
    ] = False,
    undo: Annotated[
        bool,
        typer.Option("--undo", help="Soft-reset HEAD~1 only if unpushed."),
    ] = False,
    force_main: Annotated[
        bool,
        typer.Option("--force-main", help="Allow direct commits on protected branches."),
    ] = False,
    quiet: Annotated[
        bool,
        typer.Option("-q", "--quiet", help="Hide Git/gh command trace (minimal output)."),
    ] = False,
    version: Annotated[
        bool,
        typer.Option("--version", help="Show quill version and exit."),
    ] = False,
) -> None:
    """Run the primary quill Git workflow when no subcommand is specified."""
    if version:
        typer.echo(f"quill {__version__}")
        raise typer.Exit(code=int(ExitCode.OK))

    if ctx.invoked_subcommand is not None:
        return

    cwd, home_dir, env, ui, deps = _get_deps(quiet)
    create_branch = branch is not None
    explicit_branch = None if branch in {None, _AUTO_BRANCH_SENTINEL} else branch

    try:
        plan = resolve_execution_plan(
            check=check,
            auto=auto,
            branch=explicit_branch,
            create_branch=create_branch,
            pr=pr,
            open_pr=open_pr,
            base=base,
            template=template,
            draft=draft,
            labels=tuple(label) if label else (),
            reviewers=tuple(reviewer) if reviewer else (),
            atomic=atomic,
            body=body,
            amend=amend,
            undo=undo,
            force_main=force_main,
            quiet=quiet,
        )
        for warning in plan.warnings:
            ui.show_warning(warning)

        git_client = _make_git_client(cwd, deps, ui, dry_run=plan.dry_run)
        repo_root = git_client.get_repo_root()
        config = load_config(repo_root, home_dir=home_dir, env=env)

        if plan.undo:
            _run_undo_flow(git_client, ui, dry_run=plan.dry_run)
        elif plan.pr:
            _run_pr_flow(git_client, config, plan, deps, ui)
        elif plan.amend:
            _run_amend_flow(git_client, config, plan, deps, ui)
        else:
            _run_commit_flow(git_client, config, plan, deps, ui)
    except ProtectedBranchError as exc:
        ui.show_error(exc.message, hint=exc.hint)
        raise typer.Exit(code=int(exc.exit_code)) from exc
    except SecurityBlockError as exc:
        ui.show_error(exc.message, hint=exc.hint)
        raise typer.Exit(code=int(exc.exit_code)) from exc
    except QuillError as exc:
        ui.show_error(exc.message, hint=exc.hint)
        raise typer.Exit(code=int(exc.exit_code)) from exc
    except KeyboardInterrupt as exc:
        ui.show_warning("Cancelled by user.")
        raise typer.Exit(code=int(ExitCode.CANCELLED)) from exc


@app.command("config")
def config_command(
    show: Annotated[
        bool,
        typer.Option("--show", help="Display effective configuration with masked API key."),
    ] = False,
    quiet: Annotated[
        bool,
        typer.Option("-q", "--quiet", help="Hide Git/gh command trace."),
    ] = False,
) -> None:
    """Configure global OpenRouter credentials and defaults in ~/.config/quill/config.json."""
    cwd, home_dir, env, ui, _deps = _get_deps(quiet)
    global_path = get_global_config_path(home_dir)

    try:
        if show:
            cfg = load_config(cwd if (cwd / ".git").exists() else None, home_dir=home_dir, env=env)
            ui.console.print(f"Global config: {global_path}")
            ui.console.print(f"API key: {cfg.masked_api_key}")
            ui.console.print(f"Model: {cfg.model}")
            ui.console.print(f"Max diff chars: {cfg.max_diff_chars}")
            ui.console.print(
                f"Protected branches: {', '.join(sorted(cfg.protected_branches))}"
            )
            return

        current = load_global_config(global_path) if global_path.exists() else GlobalConfig()
        updated = ui.prompt_config_wizard(current)
        saved_path = save_global_config(updated, global_path)
        ui.show_success(f"Saved global configuration to {saved_path}")
    except QuillError as exc:
        ui.show_error(exc.message, hint=exc.hint)
        raise typer.Exit(code=int(exc.exit_code)) from exc
    except KeyboardInterrupt as exc:
        ui.show_warning("Cancelled by user.")
        raise typer.Exit(code=int(ExitCode.CANCELLED)) from exc


@app.command("init")
def init_command(
    force: Annotated[
        bool,
        typer.Option("--force", help="Overwrite an existing .quill.json."),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Write defaults without interactive prompts."),
    ] = False,
    base: Annotated[
        str,
        typer.Option("--base", help="Default PR base branch when using --yes."),
    ] = "main",
    quiet: Annotated[
        bool,
        typer.Option("-q", "--quiet", help="Hide Git/gh command trace."),
    ] = False,
) -> None:
    """Create a repository-level .quill.json policy file (never stores secrets)."""
    cwd, _home_dir, _env, ui, deps = _get_deps(quiet)
    try:
        git_client = _make_git_client(cwd, deps, ui, dry_run=False)
        repo_root = git_client.get_repo_root()
        if yes:
            safe_base = validate_branch_name(base)
            local_cfg = LocalConfig(
                base_branch=safe_base,
                protected_branches=DEFAULT_PROTECTED_BRANCHES,
            )
        else:
            local_cfg = ui.prompt_init_wizard()
        target = write_local_config(local_cfg, repo_root, overwrite=force)
        ui.show_success(f"Created local configuration at {target}")
    except QuillError as exc:
        ui.show_error(exc.message, hint=exc.hint)
        raise typer.Exit(code=int(exc.exit_code)) from exc
    except KeyboardInterrupt as exc:
        ui.show_warning("Cancelled by user.")
        raise typer.Exit(code=int(ExitCode.CANCELLED)) from exc


def normalize_cli_args(args: Sequence[str]) -> list[str]:
    """Allow bare ``-b`` / ``--branch`` (e.g. ``quill -b`` or ``quill -b --auto``).

    When ``-b`` or ``--branch`` is at the end of argv or immediately followed by
    another option starting with ``-``, inject the auto-branch sentinel so Typer
    treats the branch name as omitted without triggering deprecated Click flags.
    """
    normalized: list[str] = []
    idx = 0
    total = len(args)
    while idx < total:
        arg = args[idx]
        if arg == "--":
            normalized.extend(args[idx:])
            break
        if arg in {"-b", "--branch"}:
            next_arg = args[idx + 1] if idx + 1 < total else None
            if next_arg is None or next_arg.startswith("-"):
                normalized.extend([arg, _AUTO_BRANCH_SENTINEL])
                idx += 1
                continue
        normalized.append(arg)
        idx += 1
    return normalized


def run() -> None:
    """Entrypoint exposed by both ``quill`` and ``git-quill`` console scripts."""
    app(args=normalize_cli_args(sys.argv[1:]), prog_name="quill")
