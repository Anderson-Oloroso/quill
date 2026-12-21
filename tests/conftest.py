"""Shared pytest fixtures for quill unit and integration tests."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from quill.domain.models import (
    AppConfig,
    ChangeArea,
    DiffContext,
    FileChange,
    FileStatus,
)


@pytest.fixture
def sample_app_config() -> AppConfig:
    """Return a deterministic ``AppConfig`` without real credentials."""
    return AppConfig(
        openrouter_api_key=None,
        model="google/gemini-2.0-flash-001",
        max_diff_chars=8000,
    )


@pytest.fixture
def make_file_change() -> Callable[..., FileChange]:
    """Factory fixture to build ``FileChange`` instances concisely."""

    def _factory(
        path: str = "src/quill/core/example.py",
        *,
        status: FileStatus = FileStatus.MODIFIED,
        area: ChangeArea = ChangeArea.STAGED,
        original_path: str | None = None,
        is_binary: bool = False,
        additions: int = 5,
        deletions: int = 2,
    ) -> FileChange:
        return FileChange(
            path=path,
            status=status,
            area=area,
            original_path=original_path,
            is_binary=is_binary,
            additions=additions,
            deletions=deletions,
        )

    return _factory


@pytest.fixture
def make_diff_context(
    tmp_path: Path,
    make_file_change: Callable[..., FileChange],
) -> Callable[..., DiffContext]:
    """Factory fixture to build ``DiffContext`` snapshots."""

    def _factory(
        *,
        branch: str | None = "feat/sample",
        is_detached_head: bool = False,
        files: tuple[FileChange, ...] | None = None,
        raw_diff: str = "",
        recent_commits: tuple[str, ...] = (),
    ) -> DiffContext:
        effective_files = files if files is not None else (make_file_change(),)
        return DiffContext(
            repo_root=str(tmp_path),
            branch=None if is_detached_head else branch,
            is_detached_head=is_detached_head,
            files=effective_files,
            raw_diff=raw_diff,
            total_diff_chars=len(raw_diff),
            recent_commits=recent_commits,
        )

    return _factory
