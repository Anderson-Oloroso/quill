"""Core business logic for quill (depends solely on ``quill.domain`` and stdlib)."""

from __future__ import annotations

from quill.core.config import (
    GLOBAL_CONFIG_ALLOWLIST,
    LOCAL_CONFIG_ALLOWLIST,
    MAX_CONFIG_BYTES,
    get_global_config_path,
    load_config,
    load_global_config,
    load_local_config,
    save_global_config,
    write_local_config,
)
from quill.core.planner import (
    AtomicGroup,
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
    render_template_offline,
    resolve_pr_template,
)
from quill.core.sanitizer import (
    classify_context,
    redact_secret,
    sanitize_for_llm,
    scan_pre_commit,
    strip_terminal_escapes,
)
from quill.core.validator import (
    BRANCH_NAME_REGEX,
    CONVENTIONAL_COMMIT_REGEX,
    clean_llm_output,
    parse_commit_proposal,
    should_retry_llm,
    validate_branch_name,
    validate_commit_header,
    validate_protected_branch,
)

__all__ = [
    "BRANCH_NAME_REGEX",
    "CONVENTIONAL_COMMIT_REGEX",
    "GLOBAL_CONFIG_ALLOWLIST",
    "LOCAL_CONFIG_ALLOWLIST",
    "MAX_CONFIG_BYTES",
    "AtomicGroup",
    "ExecutionMode",
    "ExecutionPlan",
    "PRTemplate",
    "build_offline_commit_proposal",
    "build_offline_pr_description",
    "classify_context",
    "clean_llm_output",
    "detect_mixed_contexts",
    "discover_pr_templates",
    "extract_issue_numbers",
    "get_global_config_path",
    "group_files_for_atomic",
    "load_config",
    "load_global_config",
    "load_local_config",
    "parse_commit_proposal",
    "redact_secret",
    "render_template_offline",
    "resolve_execution_plan",
    "resolve_pr_template",
    "sanitize_for_llm",
    "save_global_config",
    "scan_pre_commit",
    "should_retry_llm",
    "strip_terminal_escapes",
    "suggest_branch_name",
    "validate_branch_name",
    "validate_commit_header",
    "validate_protected_branch",
    "write_local_config",
]
