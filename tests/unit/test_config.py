"""Unit tests for layered configuration loading, validation, and secret redaction."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from quill.core.config import (
    MAX_CONFIG_BYTES,
    get_global_config_path,
    load_config,
    load_global_config,
    load_local_config,
    save_global_config,
    write_local_config,
)
from quill.domain.errors import ConfigError
from quill.domain.models import (
    DEFAULT_PROTECTED_BRANCHES,
    AppConfig,
    DiffContext,
    GlobalConfig,
    LocalConfig,
)


def _synthetic_key(tag: str = "global") -> str:
    return "sk-or-v1-" + tag + "-" + ("0" * 24)


def test_config_precedence_and_additive_protected_branches(tmp_path: Path) -> None:
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    repo.mkdir()

    global_path = get_global_config_path(home)
    global_path.parent.mkdir(parents=True)
    global_path.write_text(
        json.dumps(
            {
                "openrouter_api_key": _synthetic_key("global"),
                "default_model": "model/global",
                "protected_branches": ["release"],
                "max_diff_chars": 4000,
            }
        ),
        encoding="utf-8",
    )

    (repo / ".quill.json").write_text(
        json.dumps(
            {
                "default_model": "model/local",
                "allowed_scopes": ["core", "cli"],
                "protected_branches": ["staging"],
                "base_branch": "develop",
            }
        ),
        encoding="utf-8",
    )

    (repo / ".quill.local.json").write_text(
        json.dumps(
            {
                "default_model": "model/override",
                "max_diff_chars": 6000,
            }
        ),
        encoding="utf-8",
    )

    env_key = _synthetic_key("env")
    cfg = load_config(
        repo,
        home_dir=home,
        env={"OPENROUTER_API_KEY": env_key},
        cli_overrides={"base_branch": "main"},
    )

    assert cfg.openrouter_api_key == env_key
    assert cfg.model == "model/override"
    assert cfg.max_diff_chars == 6000
    assert cfg.allowed_scopes == ("core", "cli")
    assert cfg.base_branch == "main"
    # Default protected branches can never be removed by config files.
    assert set(DEFAULT_PROTECTED_BRANCHES).issubset(cfg.protected_branches)
    assert "release" in cfg.protected_branches
    assert "staging" in cfg.protected_branches


def test_global_api_key_used_when_env_missing(tmp_path: Path) -> None:
    home = tmp_path / "home"
    global_key = _synthetic_key("saved")
    save_global_config(
        GlobalConfig(openrouter_api_key=global_key, default_model="google/gemini-2.0-flash-001"),
        get_global_config_path(home),
    )

    cfg = load_config(home_dir=home, env={})
    assert cfg.openrouter_api_key == global_key
    assert cfg.has_api_key is True
    assert cfg.masked_api_key.startswith("***REDACTED*** (sha256:")
    assert global_key not in cfg.masked_api_key


@pytest.mark.parametrize(
    "forbidden_key",
    [
        "openrouter_api_key",
        "api_key",
        "api_url",
        "base_url",
        "endpoint",
        "headers",
        "proxy",
        "verify_ssl",
        "hooks",
        "command",
        "shell",
        "allow_secrets",
        "unknown_setting",
    ],
)
def test_local_config_rejects_forbidden_and_unknown_keys(
    tmp_path: Path,
    forbidden_key: str,
) -> None:
    path = tmp_path / ".quill.json"
    path.write_text(json.dumps({forbidden_key: "value"}), encoding="utf-8")

    with pytest.raises(ConfigError, match="Disallowed or unknown key"):
        load_local_config(path)


def test_config_rejects_corrupt_json_non_object_and_oversized(tmp_path: Path) -> None:
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{invalid", encoding="utf-8")
    with pytest.raises(ConfigError, match="Invalid JSON"):
        load_global_config(corrupt)

    non_obj = tmp_path / "list.json"
    non_obj.write_text("[]", encoding="utf-8")
    with pytest.raises(ConfigError, match="JSON object"):
        load_local_config(non_obj)

    oversized = tmp_path / "big.json"
    oversized.write_text(" " * (MAX_CONFIG_BYTES + 1), encoding="utf-8")
    with pytest.raises(ConfigError, match="exceeds"):
        load_local_config(oversized)


def test_config_rejects_invalid_types_and_ranges(tmp_path: Path) -> None:
    bad_chars = tmp_path / ".quill.json"
    bad_chars.write_text(json.dumps({"max_diff_chars": 500}), encoding="utf-8")
    with pytest.raises(ConfigError, match="max_diff_chars"):
        load_local_config(bad_chars)

    bad_bool_as_int = tmp_path / "bool.json"
    bad_bool_as_int.write_text(json.dumps({"max_diff_chars": True}), encoding="utf-8")
    with pytest.raises(ConfigError, match="integer"):
        load_local_config(bad_bool_as_int)


def test_config_rejects_symlinks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / ".quill.json"
    cfg_file.write_text("{}", encoding="utf-8")

    original_is_symlink = Path.is_symlink

    def fake_is_symlink(self: Path) -> bool:
        if self == cfg_file:
            return True
        return original_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
    with pytest.raises(ConfigError, match="symlink"):
        load_local_config(cfg_file)


def test_save_global_config_is_atomic_and_restricts_posix_permissions(tmp_path: Path) -> None:
    target = get_global_config_path(tmp_path)
    key = _synthetic_key("atomic")
    save_global_config(GlobalConfig(openrouter_api_key=key), target)

    assert target.exists()
    loaded = load_global_config(target)
    assert loaded.openrouter_api_key == key
    if os.name == "posix":
        mode = target.stat().st_mode & 0o777
        assert mode == 0o600


def test_write_local_config_respects_overwrite_flag(tmp_path: Path) -> None:
    cfg = LocalConfig(base_branch="develop", allowed_scopes=("core", "cli"))
    target = write_local_config(cfg, tmp_path)
    assert target.exists()
    content = target.read_text(encoding="utf-8")
    assert "openrouter_api_key" not in content

    with pytest.raises(ConfigError, match="already exists"):
        write_local_config(cfg, tmp_path, overwrite=False)

    write_local_config(LocalConfig(base_branch="main"), tmp_path, overwrite=True)
    reloaded = load_local_config(target)
    assert reloaded.base_branch == "main"


def test_repr_never_exposes_secrets_or_raw_diffs(tmp_path: Path) -> None:
    secret = _synthetic_key("repr")
    raw_secret_diff = "+TOKEN=" + secret

    global_cfg = GlobalConfig(openrouter_api_key=secret)
    app_cfg = AppConfig(openrouter_api_key=secret)
    diff_ctx = DiffContext(
        repo_root=str(tmp_path),
        branch="feat/security",
        raw_diff=raw_secret_diff,
        truncated_diff=raw_secret_diff,
        total_diff_chars=len(raw_secret_diff),
    )

    assert secret not in repr(global_cfg)
    assert secret not in repr(app_cfg)
    assert secret not in repr(diff_ctx)
    assert app_cfg.is_protected_branch("refs/heads/main") is True
    assert app_cfg.is_protected_branch("feat/custom") is False
