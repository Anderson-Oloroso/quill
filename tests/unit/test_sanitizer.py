"""Unit tests for double-gate secret scanning, SEC-FILE, sanitization, and anti-ReDoS."""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest

from quill.core.sanitizer import (
    SECRET_RULES,
    classify_context,
    sanitize_for_llm,
    scan_pre_commit,
    strip_terminal_escapes,
)
from quill.domain.models import (
    AppConfig,
    ChangeArea,
    ContextCategory,
    DiffContext,
    FileChange,
    FileStatus,
)


def _make_diff(path: str, added_line: str, *, removed_line: str | None = None) -> str:
    lines = [
        f"diff --git a/{path} b/{path}",
        f"--- a/{path}",
        f"+++ b/{path}",
        "@@ -1,1 +1,1 @@",
    ]
    if removed_line is not None:
        lines.append(f"-{removed_line}")
    lines.append(f"+{added_line}")
    return "\n".join(lines) + "\n"


def _synthetic_samples() -> list[tuple[str, str]]:
    """Build synthetic tokens dynamically so GitHub Push Protection never flags tests."""
    return [
        ("SEC-001", "API_KEY=" + "synth_" + ("0" * 16)),
        ("SEC-002", "ghp_" + ("0" * 36)),
        ("SEC-003", "sk-or-v1-" + ("0" * 64)),
        ("SEC-004", "sk-" + ("0" * 48)),
        ("SEC-005", "AKIA" + ("0" * 16)),
        ("SEC-006", "-----BEGIN " + "PRIVATE KEY-----"),
        ("SEC-007", "AIza" + ("0" * 35)),
        ("SEC-008", "xoxb-" + ("0" * 24)),
        ("SEC-009", "sk_live_" + ("0" * 24)),
        ("SEC-010", "postgresql://demo:" + "synth_pass" + "@localhost:5432/app"),
        ("SEC-011", "eyJ" + ("A" * 20) + ".eyJ" + ("B" * 20) + "." + ("C" * 20)),
        ("SEC-012", "Bearer " + ("0" * 32)),
    ]


@pytest.mark.parametrize(("expected_rule", "sample"), _synthetic_samples())
def test_all_secret_rules_detect_synthetic_tokens_and_redact(
    expected_rule: str,
    sample: str,
    sample_app_config: AppConfig,
    make_file_change: Callable[..., FileChange],
    make_diff_context: Callable[..., DiffContext],
) -> None:
    diff = _make_diff("src/app.py", sample)
    ctx = make_diff_context(files=(make_file_change("src/app.py"),), raw_diff=diff)

    result = sanitize_for_llm(ctx, sample_app_config)

    assert result.is_blocked is True
    assert result.sanitized_diff == ""
    rule_ids = {finding.rule_id for finding in result.findings}
    assert expected_rule in rule_ids
    for finding in result.findings:
        assert "***REDACTED***" in finding.redacted_excerpt
        assert sample not in finding.redacted_excerpt


def test_placeholder_assignment_does_not_trigger_sec_001(
    sample_app_config: AppConfig,
    make_file_change: Callable[..., FileChange],
    make_diff_context: Callable[..., DiffContext],
) -> None:
    diff = _make_diff(".env.example", "API_KEY=placeholder_value")
    ctx = make_diff_context(files=(make_file_change(".env.example"),), raw_diff=diff)

    result = sanitize_for_llm(ctx, sample_app_config)
    assert result.is_blocked is False
    assert result.findings == ()


def test_pre_llm_gate_scans_beyond_truncation_limit(
    make_file_change: Callable[..., FileChange],
    make_diff_context: Callable[..., DiffContext],
) -> None:
    padding = "\n".join(f"+line {idx} = 'ok'" for idx in range(550))
    secret = "gho_" + ("1" * 36)
    diff = _make_diff("src/large.py", padding + "\n+TOKEN = '" + secret + "'")
    assert len(diff) > 8000

    cfg = AppConfig(max_diff_chars=2000)
    ctx = make_diff_context(files=(make_file_change("src/large.py"),), raw_diff=diff)

    result = sanitize_for_llm(ctx, cfg)
    assert result.is_blocked is True
    assert result.scanned_chars == len(diff)
    assert result.sanitized_diff == ""
    assert any(item.rule_id == "SEC-002" for item in result.findings)


@pytest.mark.parametrize(
    "blocked_path",
    [
        ".env",
        ".env.production",
        "certs/server.pem",
        "keys/private.key",
        "secrets/bundle.p12",
        ".ssh/id_ed25519",
        "credentials.json",
        "service-account-prod.json",
        ".quill.local.json",
        "infra/prod.tfvars",
        "infra/terraform.tfstate",
    ],
)
def test_sec_file_blocks_sensitive_paths(
    blocked_path: str,
    sample_app_config: AppConfig,
    make_file_change: Callable[..., FileChange],
    make_diff_context: Callable[..., DiffContext],
) -> None:
    ctx = make_diff_context(files=(make_file_change(blocked_path, status=FileStatus.ADDED),))
    result = sanitize_for_llm(ctx, sample_app_config)

    assert result.is_blocked is True
    assert any(item.rule_id == "SEC-FILE" for item in result.findings)


@pytest.mark.parametrize(
    "allowed_path",
    [".env.example", ".env.sample", ".env.template", ".ssh/id_ed25519.pub"],
)
def test_sec_file_allows_explicit_safe_templates_and_public_keys(
    allowed_path: str,
    sample_app_config: AppConfig,
    make_file_change: Callable[..., FileChange],
    make_diff_context: Callable[..., DiffContext],
) -> None:
    ctx = make_diff_context(files=(make_file_change(allowed_path, status=FileStatus.ADDED),))
    result = sanitize_for_llm(ctx, sample_app_config)

    assert result.is_blocked is False
    assert all(item.rule_id != "SEC-FILE" for item in result.findings)


def test_sec_file_allows_deleting_previously_committed_secret_file(
    sample_app_config: AppConfig,
    make_file_change: Callable[..., FileChange],
    make_diff_context: Callable[..., DiffContext],
) -> None:
    deleted = make_file_change(".env", status=FileStatus.DELETED, area=ChangeArea.STAGED)
    ctx = make_diff_context(files=(deleted,), raw_diff="")

    result = sanitize_for_llm(ctx, sample_app_config)
    assert result.is_blocked is False


def test_pre_commit_gate_allows_removing_secret_line_but_blocks_added_or_message(
    make_file_change: Callable[..., FileChange],
) -> None:
    old_secret = "ghp_" + ("2" * 36)
    removal_diff = _make_diff("src/app.py", "clean_value = True", removed_line=old_secret)
    ok_result = scan_pre_commit((make_file_change("src/app.py"),), removal_diff)
    assert ok_result.is_blocked is False

    bad_msg = "chore: rotate " + ("sk-or-v1-" + ("3" * 40))
    blocked_msg = scan_pre_commit(
        (make_file_change("src/app.py"),),
        removal_diff,
        commit_message=bad_msg,
    )
    assert blocked_msg.is_blocked is True
    assert any(item.rule_id == "SEC-003" for item in blocked_msg.findings)

    added_secret_diff = _make_diff("src/app.py", "new = '" + old_secret + "'")
    blocked_diff = scan_pre_commit((make_file_change("src/app.py"),), added_secret_diff)
    assert blocked_diff.is_blocked is True
    assert any(item.rule_id == "SEC-002" for item in blocked_diff.findings)


def test_sanitizer_excludes_lockfiles_artifacts_and_binaries_with_manifest(
    sample_app_config: AppConfig,
    make_file_change: Callable[..., FileChange],
    make_diff_context: Callable[..., DiffContext],
) -> None:
    raw_diff = "\n".join(
        [
            "diff --git a/uv.lock b/uv.lock",
            "@@ -1 +1 @@",
            "+huge lockfile entry",
            "diff --git a/dist/bundle.min.js b/dist/bundle.min.js",
            "@@ -1 +1 @@",
            "+var minified=1;",
            "diff --git a/assets/logo.png b/assets/logo.png",
            "Binary files /dev/null and b/assets/logo.png differ",
            "diff --git a/src/main.py b/src/main.py",
            "@@ -1 +1 @@",
            "+print('hello')",
        ]
    )
    files = (
        make_file_change("uv.lock", additions=1, deletions=1),
        make_file_change("dist/bundle.min.js", additions=1, deletions=1),
        make_file_change("assets/logo.png", is_binary=True),
        make_file_change("src/main.py", additions=1, deletions=0),
    )
    ctx = make_diff_context(files=files, raw_diff=raw_diff)

    result = sanitize_for_llm(ctx, sample_app_config)
    assert result.is_blocked is False
    assert "[omitted lockfile: uv.lock" in result.sanitized_diff
    assert "[omitted artifact: dist/bundle.min.js" in result.sanitized_diff
    assert "[omitted binary: assets/logo.png]" in result.sanitized_diff
    assert "+print('hello')" in result.sanitized_diff
    assert "huge lockfile entry" not in result.sanitized_diff


def test_sanitizer_truncates_and_strips_ansi_and_bidi(
    make_file_change: Callable[..., FileChange],
    make_diff_context: Callable[..., DiffContext],
) -> None:
    dirty = "safe \x1b[31mred\x1b[0m \x1b]8;;https://evil.example\x07link\x1b\\ \u202ehidden"
    assert strip_terminal_escapes(dirty) == "safe red link hidden"

    cfg = AppConfig(max_diff_chars=1000)
    big_diff = _make_diff("src/big.py", "\n".join(f"+row_{i} = {i}" for i in range(250)))
    ctx = make_diff_context(
        branch="feat/truncate",
        files=(make_file_change("src/big.py"),),
        raw_diff=big_diff,
    )

    result = sanitize_for_llm(ctx, cfg)
    assert result.is_blocked is False
    assert result.was_truncated is True
    assert len(result.sanitized_diff) <= cfg.max_diff_chars
    assert "[... diff truncated at 1000 chars;" in result.sanitized_diff


def test_classify_context_categories() -> None:
    assert classify_context("src/quill/core/config.py") is ContextCategory.SOURCE_CODE
    assert classify_context("tests/unit/test_config.py") is ContextCategory.TEST
    assert classify_context("docs/SECURITY.md") is ContextCategory.DOCUMENTATION
    assert classify_context(".env") is ContextCategory.ENV_FILE
    assert classify_context(".env.example") is ContextCategory.EXAMPLE_TEMPLATE
    assert classify_context("uv.lock") is ContextCategory.LOCKFILE
    assert classify_context("pyproject.toml") is ContextCategory.CONFIG


def test_secret_regex_rules_meet_redos_latency_budget() -> None:
    adversarial_inputs = (
        "Bearer " + ("a" * 100_000) + "!",
        "API_KEY=" + ("x" * 100_000) + "!",
        "sk-" + ("z" * 100_000) + "!",
        "eyJ" + ("A" * 100_000),
    )
    for rule in SECRET_RULES:
        for payload in adversarial_inputs:
            start = time.perf_counter()
            rule.pattern.search(payload)
            elapsed_ms = (time.perf_counter() - start) * 1000
            assert elapsed_ms < 50.0, f"{rule.rule_id} exceeded 50ms budget: {elapsed_ms:.2f}ms"
