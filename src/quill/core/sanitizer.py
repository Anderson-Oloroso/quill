"""Double-gate secret scanner, sensitive-file guard, and diff sanitizer.

Implements the normative rules documented in ``docs/SECURITY.md``:
- Gate 1 (``pre_llm``): scans ``SEC-FILE`` on all files and ``SEC-001``..``SEC-012``
  on the **full untruncated** diff before any network call or truncation.
- Gate 2 (``pre_commit``): re-scans ``SEC-FILE``, added (``+``) lines in the staged diff,
  and final commit/PR text immediately before ``git commit`` / ``gh pr create``.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from quill.domain.models import (
    AppConfig,
    ContextCategory,
    DiffContext,
    FileChange,
    FileStatus,
    GateName,
    SanitizationResult,
    SecurityFinding,
    Severity,
    mask_value,
)

CHUNK_SIZE: Final[int] = 4096
CHUNK_OVERLAP: Final[int] = 256

_SEVERITY_ORDER: Final[dict[Severity, int]] = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
}

# Terminal control sequences: OSC, DCS, CSI, stray ESC, C0/C1 controls (keep \n and \t), bidi.
_TERMINAL_ESCAPE_RE: Final[re.Pattern[str]] = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1bP[^\x1b]*\x1b\\"
    r"|\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b[@-Z\\-_]"
    r"|[\x00-\x08\x0b-\x1a\x1c-\x1f\x7f-\x9f]"
    r"|[\u200e\u200f\u202a-\u202e\u2066-\u2069]"
)

_ENV_TEMPLATE_NAMES: Final[frozenset[str]] = frozenset(
    {".env.example", ".env.sample", ".env.template"}
)
_SSH_PRIVATE_NAMES: Final[frozenset[str]] = frozenset(
    {"id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"}
)
_SENSITIVE_FILENAMES: Final[frozenset[str]] = frozenset(
    {
        ".npmrc",
        ".pypirc",
        ".netrc",
        ".git-credentials",
        "credentials.json",
        ".quill.local.json",
    }
)
_SENSITIVE_EXTENSIONS: Final[tuple[str, ...]] = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".ppk",
    ".der",
)
_LOCKFILES: Final[frozenset[str]] = frozenset(
    {
        "package-lock.json",
        "uv.lock",
        "yarn.lock",
        "pnpm-lock.yaml",
        "cargo.lock",
        "poetry.lock",
    }
)
_ARTIFACT_DIRS: Final[frozenset[str]] = frozenset(
    {"dist", "build", "node_modules", "__pycache__", ".venv"}
)
_ARTIFACT_SUFFIXES: Final[tuple[str, ...]] = (".min.js", ".min.css", ".map")

_DIFF_HEADER_RE: Final[re.Pattern[str]] = re.compile(r"^diff --git a/(.+?) b/(.+?)$")
_HUNK_HEADER_RE: Final[re.Pattern[str]] = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


@dataclass(frozen=True, slots=True)
class _SecretRule:
    rule_id: str
    title: str
    pattern: re.Pattern[str]
    severity: Severity = Severity.CRITICAL
    remediation: str = "Remove the exposed credential, rotate it immediately, and retry."


SECRET_RULES: Final[tuple[_SecretRule, ...]] = (
    _SecretRule(
        rule_id="SEC-001",
        title="Generic secret or credential assignment",
        pattern=re.compile(
            r"(?i)\b(?:api_?key|secret|access_?token|auth_?token|password|client_?secret)\b"
            r"[ \t]*[=:][ \t]*[\"']?(?!example|placeholder|changeme|your_)"
            r"[A-Za-z0-9._~+/=-]{8,128}"
        ),
    ),
    _SecretRule(
        rule_id="SEC-002",
        title="GitHub Personal Access or OAuth token",
        pattern=re.compile(
            r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})\b"
        ),
    ),
    _SecretRule(
        rule_id="SEC-003",
        title="OpenRouter API key",
        pattern=re.compile(r"\bsk-or-(?:v1-)?[A-Za-z0-9_-]{24,128}\b"),
    ),
    _SecretRule(
        rule_id="SEC-004",
        title="OpenAI or generic sk- API key",
        pattern=re.compile(r"\bsk-(?!or-)[A-Za-z0-9_-]{20,128}\b"),
    ),
    _SecretRule(
        rule_id="SEC-005",
        title="AWS Access Key ID",
        pattern=re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ),
    _SecretRule(
        rule_id="SEC-006",
        title="PEM private key block",
        pattern=re.compile(r"-----BEGIN (?:[A-Z0-9 ]{0,24})?PRIVATE KEY-----"),
    ),
    _SecretRule(
        rule_id="SEC-007",
        title="Google Cloud / Gemini API key",
        pattern=re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ),
    _SecretRule(
        rule_id="SEC-008",
        title="Slack token",
        pattern=re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,72}\b"),
    ),
    _SecretRule(
        rule_id="SEC-009",
        title="Stripe secret or restricted key",
        pattern=re.compile(r"\b(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{16,99}\b"),
    ),
    _SecretRule(
        rule_id="SEC-010",
        title="URI with embedded credentials",
        pattern=re.compile(
            r"\b[a-zA-Z][a-zA-Z0-9+.-]{0,15}://[^/\s:@]{1,64}:[^/\s@]{1,128}@[^\s/]{1,253}"
        ),
    ),
    _SecretRule(
        rule_id="SEC-011",
        title="JSON Web Token (JWT)",
        pattern=re.compile(
            r"\beyJ[A-Za-z0-9_-]{10,512}\.eyJ[A-Za-z0-9_-]{10,1024}\.[A-Za-z0-9_-]{10,512}\b"
        ),
    ),
    _SecretRule(
        rule_id="SEC-012",
        title="HTTP Bearer authorization token",
        pattern=re.compile(r"(?i)\bBearer[ \t]+[A-Za-z0-9._~+/=-]{20,512}"),
    ),
)


def redact_secret(value: str) -> str:
    """Return a safe non-reversible redaction string for a secret value."""
    return mask_value(value)


def strip_terminal_escapes(text: str) -> str:
    """Remove ANSI escape sequences, unsafe control characters, and bidi overrides."""
    return _TERMINAL_ESCAPE_RE.sub("", text)


def _normalize_posix(path: str) -> str:
    norm = path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def classify_context(path: str) -> ContextCategory:
    """Classify a repository-relative path into an auditable ``ContextCategory``."""
    norm = _normalize_posix(path).lower()
    name = norm.rsplit("/", maxsplit=1)[-1]

    if name in _ENV_TEMPLATE_NAMES or name.endswith((".sample", ".template")):
        return ContextCategory.EXAMPLE_TEMPLATE
    if name == ".env" or name.startswith(".env."):
        return ContextCategory.ENV_FILE
    if name in _LOCKFILES:
        return ContextCategory.LOCKFILE
    if (
        norm.startswith("tests/")
        or "/tests/" in norm
        or name.startswith("test_")
        or name.endswith("_test.py")
        or ".spec." in name
    ):
        return ContextCategory.TEST
    if norm.startswith("docs/") or name.endswith(".md") or name.startswith("readme"):
        return ContextCategory.DOCUMENTATION
    if name.endswith((".json", ".toml", ".yaml", ".yml", ".ini", ".cfg")) or name == "dockerfile":
        return ContextCategory.CONFIG
    if name.endswith((".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".java", ".rs", ".c", ".cpp")):
        return ContextCategory.SOURCE_CODE
    return ContextCategory.UNKNOWN


def _is_sensitive_file(path: str) -> str | None:
    """Return a reason string if ``path`` violates the ``SEC-FILE`` policy, else None."""
    norm = _normalize_posix(path).lower()
    parts = norm.split("/")
    name = parts[-1]

    if name in _ENV_TEMPLATE_NAMES:
        return None
    if name == ".env" or name.startswith(".env."):
        return "Environment file containing potential secrets"

    if name.endswith(_SENSITIVE_EXTENSIONS):
        return "Private key or keystore file"

    if name in _SSH_PRIVATE_NAMES:
        return "SSH private key file"
    if ".ssh" in parts and not name.endswith(".pub"):
        return "Sensitive file inside .ssh directory"

    if name in _SENSITIVE_FILENAMES:
        return "Sensitive credentials or local override file"
    if name.startswith(("service-account", "client_secret")) and name.endswith(".json"):
        return "Cloud service account or OAuth credentials file"
    if norm.endswith((".aws/credentials", ".kube/config")):
        return "Cloud/cluster credentials configuration file"

    if name.endswith(".tfvars") and not name.endswith(".tfvars.example"):
        return "Terraform variables file"
    if name.endswith(".tfstate") or ".tfstate." in name:
        return "Terraform state file"

    return None


def _is_lockfile(path: str) -> bool:
    name = _normalize_posix(path).lower().rsplit("/", maxsplit=1)[-1]
    return name in _LOCKFILES


def _is_artifact(path: str) -> bool:
    norm = _normalize_posix(path).lower()
    parts = norm.split("/")
    name = parts[-1]
    if any(part in _ARTIFACT_DIRS for part in parts[:-1]):
        return True
    return name.endswith(_ARTIFACT_SUFFIXES)


def _matches_ignored_path(path: str, ignore_paths: tuple[str, ...]) -> bool:
    if not ignore_paths:
        return False
    norm = _normalize_posix(path)
    return any(
        fnmatch.fnmatch(norm, _normalize_posix(pattern))
        or norm.startswith(_normalize_posix(pattern).rstrip("/") + "/")
        for pattern in ignore_paths
    )


def _iter_windows(line: str) -> Sequence[str]:
    """Split oversized lines into overlapping windows to avoid ReDoS exposure."""
    if len(line) <= CHUNK_SIZE:
        return (line,)
    step = CHUNK_SIZE - CHUNK_OVERLAP
    windows: list[str] = []
    start = 0
    while start < len(line):
        end = start + CHUNK_SIZE
        windows.append(line[start:end])
        if end >= len(line):
            break
        start += step
    return windows


def _scan_text_block(
    text: str,
    *,
    file_path: str,
    gate: GateName,
    start_line: int = 1,
) -> list[SecurityFinding]:
    findings: list[SecurityFinding] = []
    seen_keys: set[tuple[str, str, int | None]] = set()
    category = classify_context(file_path)

    for offset, line in enumerate(text.splitlines()):
        line_no = start_line + offset
        for window in _iter_windows(line):
            for rule in SECRET_RULES:
                for match in rule.pattern.finditer(window):
                    dedupe_key = (rule.rule_id, file_path, line_no)
                    if dedupe_key in seen_keys:
                        continue
                    seen_keys.add(dedupe_key)
                    findings.append(
                        SecurityFinding(
                            rule_id=rule.rule_id,
                            severity=rule.severity,
                            category=category,
                            file_path=strip_terminal_escapes(file_path),
                            line_number=line_no,
                            title=rule.title,
                            redacted_excerpt=redact_secret(match.group(0)),
                            remediation=rule.remediation,
                            gate=gate,
                        )
                    )
    return findings


def _scan_diff_content(
    diff_text: str,
    *,
    gate: GateName,
    added_lines_only: bool,
) -> list[SecurityFinding]:
    findings: list[SecurityFinding] = []
    seen_keys: set[tuple[str, str, int | None]] = set()
    current_file = "<diff>"
    current_line: int | None = None

    for raw_line in diff_text.splitlines():
        header_match = _DIFF_HEADER_RE.match(raw_line)
        if header_match:
            current_file = _normalize_posix(header_match.group(2))
            current_line = None
            continue

        hunk_match = _HUNK_HEADER_RE.match(raw_line)
        if hunk_match:
            current_line = int(hunk_match.group(1))
            continue

        if raw_line.startswith(("+++ ", "--- ", "index ", "new file ", "deleted file ")):
            continue

        if raw_line.startswith("+"):
            content = raw_line[1:]
            line_no = current_line
            if current_line is not None:
                current_line += 1
        elif raw_line.startswith("-"):
            if added_lines_only:
                continue
            content = raw_line[1:]
            line_no = current_line
        elif raw_line.startswith(" "):
            if added_lines_only:
                if current_line is not None:
                    current_line += 1
                continue
            content = raw_line[1:]
            line_no = current_line
            if current_line is not None:
                current_line += 1
        else:
            if added_lines_only:
                continue
            content = raw_line
            line_no = current_line

        category = classify_context(current_file)
        safe_file = strip_terminal_escapes(current_file)
        for window in _iter_windows(content):
            for rule in SECRET_RULES:
                for match in rule.pattern.finditer(window):
                    dedupe_key = (rule.rule_id, safe_file, line_no)
                    if dedupe_key in seen_keys:
                        continue
                    seen_keys.add(dedupe_key)
                    findings.append(
                        SecurityFinding(
                            rule_id=rule.rule_id,
                            severity=rule.severity,
                            category=category,
                            file_path=safe_file,
                            line_number=line_no,
                            title=rule.title,
                            redacted_excerpt=redact_secret(match.group(0)),
                            remediation=rule.remediation,
                            gate=gate,
                        )
                    )
    return findings


def _scan_sensitive_files(files: Sequence[FileChange], gate: GateName) -> list[SecurityFinding]:
    findings: list[SecurityFinding] = []
    for file_change in files:
        if file_change.status is FileStatus.DELETED:
            continue
        reason = _is_sensitive_file(file_change.path)
        if reason is not None:
            safe_path = strip_terminal_escapes(_normalize_posix(file_change.path))
            findings.append(
                SecurityFinding(
                    rule_id="SEC-FILE",
                    severity=Severity.CRITICAL,
                    category=classify_context(file_change.path),
                    file_path=safe_path,
                    line_number=None,
                    title=reason,
                    redacted_excerpt=redact_secret(file_change.path),
                    remediation="Unstage and exclude this sensitive file from Git.",
                    gate=gate,
                )
            )
    return findings


def _sort_findings(findings: Sequence[SecurityFinding]) -> tuple[SecurityFinding, ...]:
    return tuple(
        sorted(
            findings,
            key=lambda item: (
                _SEVERITY_ORDER[item.severity],
                item.file_path,
                item.line_number if item.line_number is not None else 0,
                item.rule_id,
            ),
        )
    )


def _filter_diff_sections(
    raw_diff: str,
    files: Sequence[FileChange],
    ignore_paths: tuple[str, ...],
) -> str:
    """Exclude lockfiles, build artifacts, binaries, and ignored paths with a manifest."""
    file_map: dict[str, FileChange] = {_normalize_posix(item.path): item for item in files}
    manifest_lines: list[str] = []
    kept_sections: list[str] = []

    sections: list[tuple[str | None, list[str]]] = []
    current_path: str | None = None
    current_lines: list[str] = []

    for line in raw_diff.splitlines():
        header_match = _DIFF_HEADER_RE.match(line)
        if header_match:
            if current_lines:
                sections.append((current_path, current_lines))
            current_path = _normalize_posix(header_match.group(2))
            current_lines = [line]
        else:
            current_lines.append(line)
    if current_lines:
        sections.append((current_path, current_lines))

    for path, lines in sections:
        if path is None:
            kept_sections.append("\n".join(lines))
            continue

        change = file_map.get(path)
        safe_path = strip_terminal_escapes(path)
        stats = f" (+{change.additions}/-{change.deletions})" if change is not None else ""
        has_binary_marker = any(
            line.startswith("Binary files ") and line.endswith(" differ") for line in lines
        )
        has_nul = any("\x00" in line for line in lines)

        if (change is not None and change.is_binary) or has_binary_marker or has_nul:
            manifest_lines.append(f"[omitted binary: {safe_path}]")
            continue
        if _is_lockfile(path):
            manifest_lines.append(f"[omitted lockfile: {safe_path}{stats}]")
            continue
        if _is_artifact(path):
            manifest_lines.append(f"[omitted artifact: {safe_path}{stats}]")
            continue
        if _matches_ignored_path(path, ignore_paths):
            manifest_lines.append(f"[omitted ignored: {safe_path}{stats}]")
            continue

        kept_sections.append("\n".join(lines))

    parts: list[str] = []
    if manifest_lines:
        parts.append("\n".join(manifest_lines))
    if kept_sections:
        parts.append("\n".join(kept_sections))
    return "\n\n".join(parts)


def _truncate_diff(text: str, max_diff_chars: int) -> tuple[str, bool]:
    if len(text) <= max_diff_chars:
        return text, False

    omitted = len(text) - max_diff_chars
    marker = f"\n[... diff truncated at {max_diff_chars} chars; {omitted} chars omitted ...]"
    budget = max(0, max_diff_chars - len(marker))
    if budget == 0:
        return text[:max_diff_chars], True

    sliced = text[:budget]
    last_newline = sliced.rfind("\n")
    if last_newline > 0:
        sliced = sliced[:last_newline]

    actual_omitted = len(text) - len(sliced)
    final_marker = (
        f"\n[... diff truncated at {max_diff_chars} chars; {actual_omitted} chars omitted ...]"
    )
    return sliced + final_marker, True


def sanitize_for_llm(diff_context: DiffContext, config: AppConfig) -> SanitizationResult:
    """Run Gate 1 (``pre_llm``): scan full untruncated diff, then filter and truncate."""
    raw_diff = diff_context.raw_diff
    findings: list[SecurityFinding] = []
    findings.extend(_scan_sensitive_files(diff_context.files, gate="pre_llm"))
    findings.extend(_scan_diff_content(raw_diff, gate="pre_llm", added_lines_only=False))
    if diff_context.branch:
        findings.extend(
            _scan_text_block(diff_context.branch, file_path="<branch>", gate="pre_llm")
        )

    sorted_findings = _sort_findings(findings)
    preliminary = SanitizationResult(
        gate="pre_llm",
        findings=sorted_findings,
        scanned_files=len(diff_context.files),
        scanned_chars=len(raw_diff),
        sanitized_diff="",
        was_truncated=False,
        strict_medium=config.strict_medium_findings,
    )
    if preliminary.is_blocked:
        return preliminary

    filtered = _filter_diff_sections(raw_diff, diff_context.files, config.ignore_paths)
    cleaned = strip_terminal_escapes(filtered)
    truncated, was_truncated = _truncate_diff(cleaned, config.max_diff_chars)

    return SanitizationResult(
        gate="pre_llm",
        findings=sorted_findings,
        scanned_files=len(diff_context.files),
        scanned_chars=len(raw_diff),
        sanitized_diff=truncated,
        was_truncated=was_truncated,
        strict_medium=config.strict_medium_findings,
    )


def scan_pre_commit(
    files: Sequence[FileChange],
    staged_diff: str,
    *,
    commit_message: str = "",
    pr_body: str = "",
    strict_medium: bool = False,
) -> SanitizationResult:
    """Run Gate 2 (``pre_commit``): inspect staged paths, added lines, and final text."""
    findings: list[SecurityFinding] = []
    findings.extend(_scan_sensitive_files(files, gate="pre_commit"))
    findings.extend(_scan_diff_content(staged_diff, gate="pre_commit", added_lines_only=True))
    if commit_message:
        findings.extend(
            _scan_text_block(commit_message, file_path="<commit-message>", gate="pre_commit")
        )
    if pr_body:
        findings.extend(_scan_text_block(pr_body, file_path="<pr-body>", gate="pre_commit"))

    scanned_chars = len(staged_diff) + len(commit_message) + len(pr_body)
    return SanitizationResult(
        gate="pre_commit",
        findings=_sort_findings(findings),
        scanned_files=len(files),
        scanned_chars=scanned_chars,
        sanitized_diff="",
        was_truncated=False,
        strict_medium=strict_medium,
    )
