"""Safe discovery, loading, issue extraction, and offline rendering of PR templates.

Security invariants (docs/SECURITY.md):
- Rejects symlinks and verifies resolved path stays within ``repo_root``.
- Enforces a strict 64 KiB cap per template file and UTF-8 decoding.
- Strips ANSI/OSC/bidi control sequences from untrusted repository templates.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from quill.core.sanitizer import strip_terminal_escapes
from quill.domain.errors import ConfigError
from quill.domain.models import PRDescription

MAX_TEMPLATE_BYTES: Final[int] = 65_536
_TEMPLATE_FILENAME_LOWER: Final[str] = "pull_request_template.md"
_TEMPLATE_DIR_LOWER: Final[str] = "pull_request_template"

_ISSUE_BRANCH_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[/\-_])(?:issue|gh|fix|feat|bug|close|closes|fixes)[/\-_](\d+)(?=$|[/\-_])",
    re.IGNORECASE,
)
_ISSUE_COMMIT_RE: Final[re.Pattern[str]] = re.compile(r"(?<![A-Za-z0-9/])#(\d+)\b")
_HEADING_RE: Final[re.Pattern[str]] = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_CHECKBOX_RE: Final[re.Pattern[str]] = re.compile(r"^(\s*[-*]\s+)\[[ xX]\](\s+.*)$")


@dataclass(frozen=True, slots=True)
class PRTemplate:
    """Loaded and sanitized repository Pull Request template."""

    path: str
    name: str
    content: str


def _normalize_rel(repo_root: Path, candidate: Path) -> str:
    return candidate.resolve().relative_to(repo_root.resolve()).as_posix()


def _read_template_file(repo_root: Path, candidate: Path) -> PRTemplate:
    if candidate.is_symlink():
        raise ConfigError(
            f"Refusing to load symlinked PR template: {candidate.name}",
            source_path=str(candidate),
            hint="Replace the symlink with a regular Markdown file inside the repository.",
        )

    resolved_root = repo_root.resolve()
    try:
        resolved_candidate = candidate.resolve()
    except OSError as exc:
        raise ConfigError(
            f"Unable to resolve PR template path: {candidate.name}",
            source_path=str(candidate),
        ) from exc

    if not resolved_candidate.is_relative_to(resolved_root):
        raise ConfigError(
            f"PR template escapes repository root: {candidate.name}",
            source_path=str(candidate),
        )

    try:
        size = resolved_candidate.stat().st_size
    except OSError as exc:
        raise ConfigError(
            f"Unable to inspect PR template: {candidate.name}",
            source_path=str(candidate),
        ) from exc

    if size > MAX_TEMPLATE_BYTES:
        raise ConfigError(
            f"PR template exceeds {MAX_TEMPLATE_BYTES} bytes limit: {candidate.name}",
            source_path=str(candidate),
        )

    try:
        raw_content = resolved_candidate.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(
            f"Unable to read PR template as UTF-8: {candidate.name}",
            source_path=str(candidate),
        ) from exc

    clean_content = strip_terminal_escapes(raw_content)
    rel_path = resolved_candidate.relative_to(resolved_root).as_posix()
    return PRTemplate(path=rel_path, name=resolved_candidate.name, content=clean_content)


def _find_child_ci(directory: Path, target_lower: str) -> Path | None:
    if not directory.is_dir() or directory.is_symlink():
        return None
    try:
        for entry in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
            if entry.name.lower() == target_lower:
                return entry
    except OSError:
        return None
    return None


def _is_safe_file_entry(entry: Path) -> bool:
    return entry.is_symlink() or entry.is_file()


def discover_pr_templates(repo_root: Path) -> tuple[PRTemplate, ...]:
    """Discover PR templates following GitHub standard precedence (case-insensitive).

    Order:
    1. ``.github/pull_request_template.md``
    2. ``.github/PULL_REQUEST_TEMPLATE/*.md`` (alphabetical)
    3. ``docs/pull_request_template.md``
    4. ``pull_request_template.md`` (repository root)
    """
    discovered: list[PRTemplate] = []
    seen_paths: set[str] = set()

    def _add_if_present(candidate: Path) -> None:
        if not _is_safe_file_entry(candidate):
            return
        template = _read_template_file(repo_root, candidate)
        if template.path not in seen_paths:
            seen_paths.add(template.path)
            discovered.append(template)

    github_dir = _find_child_ci(repo_root, ".github")
    if github_dir is not None:
        gh_single = _find_child_ci(github_dir, _TEMPLATE_FILENAME_LOWER)
        if gh_single is not None:
            _add_if_present(gh_single)

        gh_multi_dir = _find_child_ci(github_dir, _TEMPLATE_DIR_LOWER)
        if gh_multi_dir is not None and gh_multi_dir.is_dir() and not gh_multi_dir.is_symlink():
            try:
                entries = sorted(gh_multi_dir.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                entries = []
            for entry in entries:
                if entry.suffix.lower() == ".md":
                    _add_if_present(entry)

    docs_dir = _find_child_ci(repo_root, "docs")
    if docs_dir is not None:
        docs_single = _find_child_ci(docs_dir, _TEMPLATE_FILENAME_LOWER)
        if docs_single is not None:
            _add_if_present(docs_single)

    root_single = _find_child_ci(repo_root, _TEMPLATE_FILENAME_LOWER)
    if root_single is not None:
        _add_if_present(root_single)

    return tuple(discovered)


def resolve_pr_template(
    repo_root: Path,
    *,
    template_name: str | None = None,
) -> PRTemplate | None:
    """Resolve an explicit PR template name or return the highest-priority template."""
    templates = discover_pr_templates(repo_root)
    if template_name is None:
        return templates[0] if templates else None

    query = template_name.strip().replace("\\", "/")
    if not query or "\x00" in query or ".." in query.split("/"):
        raise ConfigError(
            f"Invalid PR template name: {template_name!r}",
            hint="Pass a template filename (e.g. 'feature.md') or relative path.",
        )
    query_lower = query.lower()

    for template in templates:
        stem_lower = Path(template.name).stem.lower()
        if (
            template.path.lower() == query_lower
            or template.name.lower() == query_lower
            or stem_lower == query_lower
        ):
            return template

    available = ", ".join(item.path for item in templates) or "none found"
    raise ConfigError(
        f"PR template '{template_name}' was not found.",
        hint=f"Available templates: {available}",
    )


def extract_issue_numbers(
    branch: str | None,
    commits: Sequence[str],
) -> tuple[int, ...]:
    """Extract sorted unique issue numbers from branch name and commit subjects."""
    numbers: set[int] = set()
    if branch:
        for match in _ISSUE_BRANCH_RE.finditer(branch):
            value = int(match.group(1))
            if value > 0:
                numbers.add(value)
    for subject in commits:
        for match in _ISSUE_COMMIT_RE.finditer(subject):
            value = int(match.group(1))
            if value > 0:
                numbers.add(value)
    return tuple(sorted(numbers))


def _classify_heading(heading_text: str) -> str | None:
    clean = re.sub(r"[*`:_]", "", heading_text).strip().lower()
    if any(key in clean for key in ("breaking", "ruptura")):
        return "breaking"
    if any(key in clean for key in ("type of change", "tipo de cambio", "change type")):
        return "type"
    if any(key in clean for key in ("how to test", "testing", "test plan", "pruebas")):
        return "testing"
    if any(key in clean for key in ("issue", "related", "linked", "ticket", "referenc")):
        return "issues"
    if any(key in clean for key in ("summary", "description", "resumen", "overview", "context")):
        return "summary"
    if any(key in clean for key in ("changes", "cambios", "what changed", "modificaciones")):
        return "changes"
    return None


def _matches_change_type(label: str, active_types: set[str]) -> bool:
    low = label.lower()
    synonyms: dict[str, tuple[str, ...]] = {
        "feat": ("feat", "feature", "new feature", "nueva funcionalidad"),
        "fix": ("fix", "bug", "bugfix", "corrección", "correccion"),
        "docs": ("docs", "doc", "documentation", "documentación", "documentacion"),
        "refactor": ("refactor",),
        "test": ("test", "testing", "pruebas"),
        "perf": ("perf", "performance", "rendimiento"),
        "chore": ("chore", "maintenance", "mantenimiento"),
        "ci": ("ci", "workflow", "build"),
        "style": ("style", "estilo", "format"),
    }
    return any(
        t in active_types and any(word in low for word in words)
        for t, words in synonyms.items()
    )


def _format_bullets(items: Sequence[str], fallback: str) -> list[str]:
    if items:
        return [f"- {item}" for item in items]
    return [f"- {fallback}"]


def render_template_offline(
    template: PRTemplate,
    pr: PRDescription,
    *,
    issue_numbers: Sequence[int] = (),
) -> str:
    """Fill recognized sections and checkboxes of ``template`` offline without losing structure."""
    lines = template.content.splitlines()
    active_types = {item.lower() for item in (pr.type_of_change or ("chore",))}
    output: list[str] = []
    current_section: str | None = None
    section_buffer: list[str] = []
    saw_issues_section = False

    def _flush_section() -> None:
        if current_section is None:
            output.extend(section_buffer)
            section_buffer.clear()
            return

        if current_section == "summary":
            comments = [line for line in section_buffer if line.strip().startswith("<!--")]
            output.extend(comments)
            output.append(pr.summary.strip())
            output.append("")
        elif current_section == "changes":
            comments = [line for line in section_buffer if line.strip().startswith("<!--")]
            output.extend(comments)
            output.extend(_format_bullets(pr.changes, "Update repository files."))
            output.append("")
        elif current_section == "testing":
            comments = [line for line in section_buffer if line.strip().startswith("<!--")]
            output.extend(comments)
            output.extend(
                _format_bullets(pr.testing, "Review diff and run automated checks.")
            )
            output.append("")
        elif current_section == "breaking":
            comments = [line for line in section_buffer if line.strip().startswith("<!--")]
            output.extend(comments)
            output.extend(_format_bullets(pr.breaking_changes, "None."))
            output.append("")
        elif current_section == "issues":
            comments = [line for line in section_buffer if line.strip().startswith("<!--")]
            output.extend(comments)
            if issue_numbers:
                output.extend(f"- Closes #{num}" for num in issue_numbers)
            else:
                preserved = [line for line in section_buffer if line.strip()]
                if preserved:
                    output.extend(preserved)
                else:
                    output.append("- None.")
            output.append("")
        elif current_section == "type":
            has_checkboxes = False
            for buf_line in section_buffer:
                cb_match = _CHECKBOX_RE.match(buf_line)
                if cb_match:
                    has_checkboxes = True
                    prefix, label = cb_match.group(1), cb_match.group(2)
                    mark = "x" if _matches_change_type(label, active_types) else " "
                    output.append(f"{prefix}[{mark}]{label}")
                else:
                    output.append(buf_line)
            if not has_checkboxes:
                output.extend(f"- [x] `{item}`" for item in sorted(active_types))
                output.append("")
        else:
            output.extend(section_buffer)

        section_buffer.clear()

    for line in lines:
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            _flush_section()
            output.append(line)
            current_section = _classify_heading(heading_match.group(2))
            if current_section == "issues":
                saw_issues_section = True
        else:
            section_buffer.append(line)

    _flush_section()

    if issue_numbers and not saw_issues_section:
        if output and output[-1].strip():
            output.append("")
        output.append("## Related issues")
        output.extend(f"- Closes #{num}" for num in issue_numbers)

    # Collapse excessive trailing blank lines.
    while output and not output[-1].strip():
        output.pop()
    return "\n".join(output) + "\n"
