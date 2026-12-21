"""Layered configuration loader and safe atomic persistence for quill.

Precedence (non-secret settings):
    defaults < ~/.config/quill/config.json < .quill.json < .quill.local.json < cli_overrides

Precedence (API key):
    env OPENROUTER_API_KEY > GlobalConfig.openrouter_api_key
    (never accepted from repository-level .quill.json or .quill.local.json)
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from quill.domain.errors import ConfigError
from quill.domain.models import (
    DEFAULT_MAX_DIFF_CHARS,
    DEFAULT_MODEL,
    DEFAULT_PROTECTED_BRANCHES,
    AppConfig,
    GlobalConfig,
    LocalConfig,
)

MAX_CONFIG_BYTES: Final[int] = 65_536
LOCAL_CONFIG_FILENAME: Final[str] = ".quill.json"
LOCAL_OVERRIDE_FILENAME: Final[str] = ".quill.local.json"
OPENROUTER_ENV_VAR: Final[str] = "OPENROUTER_API_KEY"

GLOBAL_CONFIG_ALLOWLIST: Final[frozenset[str]] = frozenset(
    {
        "openrouter_api_key",
        "default_model",
        "fallback_model",
        "request_timeout_s",
        "protected_branches",
        "max_diff_chars",
        "auto_fetch_before_push",
        "strict_medium_findings",
    }
)

LOCAL_CONFIG_ALLOWLIST: Final[frozenset[str]] = frozenset(
    {
        "protected_branches",
        "allowed_scopes",
        "default_model",
        "fallback_model",
        "max_diff_chars",
        "request_timeout_s",
        "auto_fetch_before_push",
        "strict_medium_findings",
        "ignore_paths",
        "base_branch",
    }
)


def get_global_config_path(home_dir: Path | None = None) -> Path:
    """Return the canonical global configuration file path."""
    base = home_dir if home_dir is not None else Path.home()
    return base / ".config" / "quill" / "config.json"


def _read_json_file(path: Path, allowlist: frozenset[str]) -> dict[str, object]:
    if path.is_symlink():
        raise ConfigError(
            f"Refusing to load symlinked configuration file: {path.name}",
            source_path=str(path),
            hint="Replace the symlink with a regular JSON file.",
        )
    try:
        file_size = path.stat().st_size
    except OSError as exc:
        raise ConfigError(
            f"Unable to inspect configuration file: {path.name}",
            source_path=str(path),
        ) from exc

    if file_size > MAX_CONFIG_BYTES:
        raise ConfigError(
            f"Configuration file exceeds {MAX_CONFIG_BYTES} bytes limit: {path.name}",
            source_path=str(path),
        )

    try:
        raw_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(
            f"Unable to read configuration file as UTF-8: {path.name}",
            source_path=str(path),
        ) from exc

    try:
        parsed: object = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"Invalid JSON in configuration file {path.name}: {exc.msg}",
            source_path=str(path),
        ) from exc

    if not isinstance(parsed, dict):
        raise ConfigError(
            f"Configuration file {path.name} must contain a JSON object",
            source_path=str(path),
        )

    disallowed = sorted(key for key in parsed if not isinstance(key, str) or key not in allowlist)
    if disallowed:
        joined = ", ".join(str(item) for item in disallowed)
        raise ConfigError(
            f"Disallowed or unknown key(s) in {path.name}: {joined}",
            source_path=str(path),
            hint="Remove unsupported or secret keys from repository configuration.",
        )

    return {str(key): value for key, value in parsed.items()}


def _expect_optional_str(data: Mapping[str, object], key: str, path: Path) -> str | None:
    if key not in data or data[key] is None:
        return None
    value = data[key]
    if not isinstance(value, str):
        raise ConfigError(f"'{key}' in {path.name} must be a string", source_path=str(path))
    return value


def _expect_optional_bool(data: Mapping[str, object], key: str, path: Path) -> bool | None:
    if key not in data or data[key] is None:
        return None
    value = data[key]
    if not isinstance(value, bool):
        raise ConfigError(f"'{key}' in {path.name} must be a boolean", source_path=str(path))
    return value


def _expect_optional_int(data: Mapping[str, object], key: str, path: Path) -> int | None:
    if key not in data or data[key] is None:
        return None
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"'{key}' in {path.name} must be an integer", source_path=str(path))
    return value


def _expect_optional_float(data: Mapping[str, object], key: str, path: Path) -> float | None:
    if key not in data or data[key] is None:
        return None
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"'{key}' in {path.name} must be a number", source_path=str(path))
    return float(value)


def _expect_optional_str_tuple(
    data: Mapping[str, object],
    key: str,
    path: Path,
) -> tuple[str, ...] | None:
    if key not in data or data[key] is None:
        return None
    value = data[key]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(
            f"'{key}' in {path.name} must be a list of strings",
            source_path=str(path),
        )
    return tuple(value)


def load_global_config(path: Path) -> GlobalConfig:
    """Load and validate user-level ``GlobalConfig`` from ``path``."""
    data = _read_json_file(path, GLOBAL_CONFIG_ALLOWLIST)
    default_model = _expect_optional_str(data, "default_model", path)
    request_timeout_s = _expect_optional_float(data, "request_timeout_s", path)
    protected_branches = _expect_optional_str_tuple(data, "protected_branches", path)
    max_diff_chars = _expect_optional_int(data, "max_diff_chars", path)
    auto_fetch = _expect_optional_bool(data, "auto_fetch_before_push", path)
    strict_medium = _expect_optional_bool(data, "strict_medium_findings", path)

    try:
        return GlobalConfig(
            openrouter_api_key=_expect_optional_str(data, "openrouter_api_key", path),
            default_model=default_model if default_model is not None else DEFAULT_MODEL,
            fallback_model=_expect_optional_str(data, "fallback_model", path),
            request_timeout_s=request_timeout_s if request_timeout_s is not None else 20.0,
            protected_branches=(
                protected_branches
                if protected_branches is not None
                else DEFAULT_PROTECTED_BRANCHES
            ),
            max_diff_chars=max_diff_chars if max_diff_chars is not None else DEFAULT_MAX_DIFF_CHARS,
            auto_fetch_before_push=auto_fetch if auto_fetch is not None else True,
            strict_medium_findings=strict_medium if strict_medium is not None else False,
        )
    except ValueError as exc:
        raise ConfigError(str(exc), source_path=str(path)) from exc


def load_local_config(path: Path) -> LocalConfig:
    """Load and validate repository-level ``LocalConfig`` from ``path``."""
    data = _read_json_file(path, LOCAL_CONFIG_ALLOWLIST)
    allowed_scopes = _expect_optional_str_tuple(data, "allowed_scopes", path)
    ignore_paths = _expect_optional_str_tuple(data, "ignore_paths", path)

    try:
        return LocalConfig(
            protected_branches=_expect_optional_str_tuple(data, "protected_branches", path),
            allowed_scopes=allowed_scopes if allowed_scopes is not None else (),
            default_model=_expect_optional_str(data, "default_model", path),
            fallback_model=_expect_optional_str(data, "fallback_model", path),
            max_diff_chars=_expect_optional_int(data, "max_diff_chars", path),
            request_timeout_s=_expect_optional_float(data, "request_timeout_s", path),
            auto_fetch_before_push=_expect_optional_bool(data, "auto_fetch_before_push", path),
            strict_medium_findings=_expect_optional_bool(data, "strict_medium_findings", path),
            ignore_paths=ignore_paths if ignore_paths is not None else (),
            base_branch=_expect_optional_str(data, "base_branch", path),
        )
    except ValueError as exc:
        raise ConfigError(str(exc), source_path=str(path)) from exc


def _merge_protected_branches(
    *branch_groups: tuple[str, ...] | None,
) -> frozenset[str]:
    merged: set[str] = set(DEFAULT_PROTECTED_BRANCHES)
    for group in branch_groups:
        if group is not None:
            merged.update(group)
    return frozenset(merged)


def load_config(
    repo_root: Path | None = None,
    *,
    home_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
    cli_overrides: Mapping[str, object] | None = None,
) -> AppConfig:
    """Resolve effective ``AppConfig`` across all layered sources."""
    environ = env if env is not None else os.environ
    global_path = get_global_config_path(home_dir)
    sources: list[str] = []

    global_cfg = GlobalConfig()
    if global_path.exists() or global_path.is_symlink():
        global_cfg = load_global_config(global_path)
        sources.append(str(global_path))

    local_cfg = LocalConfig()
    override_cfg = LocalConfig()
    if repo_root is not None:
        local_path = repo_root / LOCAL_CONFIG_FILENAME
        if local_path.exists() or local_path.is_symlink():
            local_cfg = load_local_config(local_path)
            sources.append(str(local_path))

        local_override_path = repo_root / LOCAL_OVERRIDE_FILENAME
        if local_override_path.exists() or local_override_path.is_symlink():
            override_cfg = load_local_config(local_override_path)
            sources.append(str(local_override_path))

    env_key = environ.get(OPENROUTER_ENV_VAR)
    if env_key and env_key.strip():
        api_key: str | None = env_key.strip()
        sources.append(f"env:{OPENROUTER_ENV_VAR}")
    else:
        api_key = global_cfg.openrouter_api_key

    model = override_cfg.default_model or local_cfg.default_model or global_cfg.default_model
    fallback_model = (
        override_cfg.fallback_model
        if override_cfg.fallback_model is not None
        else local_cfg.fallback_model
        if local_cfg.fallback_model is not None
        else global_cfg.fallback_model
    )
    timeout_s = (
        override_cfg.request_timeout_s
        if override_cfg.request_timeout_s is not None
        else local_cfg.request_timeout_s
        if local_cfg.request_timeout_s is not None
        else global_cfg.request_timeout_s
    )
    max_diff_chars = (
        override_cfg.max_diff_chars
        if override_cfg.max_diff_chars is not None
        else local_cfg.max_diff_chars
        if local_cfg.max_diff_chars is not None
        else global_cfg.max_diff_chars
    )
    auto_fetch = (
        override_cfg.auto_fetch_before_push
        if override_cfg.auto_fetch_before_push is not None
        else local_cfg.auto_fetch_before_push
        if local_cfg.auto_fetch_before_push is not None
        else global_cfg.auto_fetch_before_push
    )
    strict_medium = (
        override_cfg.strict_medium_findings
        if override_cfg.strict_medium_findings is not None
        else local_cfg.strict_medium_findings
        if local_cfg.strict_medium_findings is not None
        else global_cfg.strict_medium_findings
    )
    allowed_scopes = override_cfg.allowed_scopes or local_cfg.allowed_scopes
    ignore_paths = override_cfg.ignore_paths or local_cfg.ignore_paths
    base_branch = (
        override_cfg.base_branch if override_cfg.base_branch is not None else local_cfg.base_branch
    )
    protected_branches = _merge_protected_branches(
        global_cfg.protected_branches,
        local_cfg.protected_branches,
        override_cfg.protected_branches,
    )

    if cli_overrides:
        if "model" in cli_overrides and isinstance(cli_overrides["model"], str):
            model = cli_overrides["model"]
        if "base_branch" in cli_overrides and isinstance(cli_overrides["base_branch"], str):
            base_branch = cli_overrides["base_branch"]
        if "strict_medium_findings" in cli_overrides and isinstance(
            cli_overrides["strict_medium_findings"], bool
        ):
            strict_medium = cli_overrides["strict_medium_findings"]
        if "max_diff_chars" in cli_overrides and isinstance(cli_overrides["max_diff_chars"], int):
            max_diff_chars = cli_overrides["max_diff_chars"]

    try:
        return AppConfig(
            openrouter_api_key=api_key,
            model=model,
            fallback_model=fallback_model,
            request_timeout_s=timeout_s,
            protected_branches=protected_branches,
            allowed_scopes=allowed_scopes,
            max_diff_chars=max_diff_chars,
            auto_fetch_before_push=auto_fetch,
            strict_medium_findings=strict_medium,
            ignore_paths=ignore_paths,
            base_branch=base_branch,
            config_sources=tuple(sources),
        )
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def save_global_config(config: GlobalConfig, path: Path) -> Path:
    """Persist ``GlobalConfig`` atomically with restrictive permissions on POSIX."""
    if path.is_symlink():
        raise ConfigError(
            f"Refusing to overwrite symlinked configuration file: {path.name}",
            source_path=str(path),
        )

    parent = path.parent
    parent.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(parent, 0o700)

    payload: dict[str, object] = {
        "openrouter_api_key": config.openrouter_api_key,
        "default_model": config.default_model,
        "fallback_model": config.fallback_model,
        "request_timeout_s": config.request_timeout_s,
        "protected_branches": list(config.protected_branches),
        "max_diff_chars": config.max_diff_chars,
        "auto_fetch_before_push": config.auto_fetch_before_push,
        "strict_medium_findings": config.strict_medium_findings,
    }
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

    fd, tmp_name = tempfile.mkstemp(prefix=".quill-cfg-", suffix=".tmp", dir=str(parent))
    tmp_path = Path(tmp_name)
    try:
        if os.name == "posix":
            os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
        os.replace(tmp_path, path)
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        raise ConfigError(
            f"Failed to write global configuration file: {path.name}",
            source_path=str(path),
        ) from exc

    return path


def write_local_config(
    config: LocalConfig,
    repo_root: Path,
    *,
    overwrite: bool = False,
) -> Path:
    """Write ``.quill.json`` in ``repo_root`` without any credentials or secrets."""
    target = repo_root / LOCAL_CONFIG_FILENAME
    if target.is_symlink():
        raise ConfigError(
            f"Refusing to overwrite symlinked local config: {target.name}",
            source_path=str(target),
        )
    if target.exists() and not overwrite:
        raise ConfigError(
            f"Local configuration file already exists: {target.name}",
            source_path=str(target),
            hint="Pass --force to overwrite the existing .quill.json.",
        )

    payload: dict[str, object] = {}
    if config.base_branch is not None:
        payload["base_branch"] = config.base_branch
    if config.protected_branches is not None:
        payload["protected_branches"] = list(config.protected_branches)
    if config.allowed_scopes:
        payload["allowed_scopes"] = list(config.allowed_scopes)
    if config.ignore_paths:
        payload["ignore_paths"] = list(config.ignore_paths)
    if config.default_model is not None:
        payload["default_model"] = config.default_model
    if config.fallback_model is not None:
        payload["fallback_model"] = config.fallback_model
    if config.max_diff_chars is not None:
        payload["max_diff_chars"] = config.max_diff_chars
    if config.request_timeout_s is not None:
        payload["request_timeout_s"] = config.request_timeout_s
    if config.auto_fetch_before_push is not None:
        payload["auto_fetch_before_push"] = config.auto_fetch_before_push
    if config.strict_medium_findings is not None:
        payload["strict_medium_findings"] = config.strict_medium_findings

    try:
        serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        target.write_text(serialized, encoding="utf-8")
    except OSError as exc:
        raise ConfigError(
            f"Failed to write local configuration file: {target.name}",
            source_path=str(target),
        ) from exc

    return target
