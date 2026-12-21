"""External adapter layer isolating Git/gh subprocesses, OpenRouter HTTP, and clipboard."""

from __future__ import annotations

from quill.adapters.clipboard import copy_to_clipboard
from quill.adapters.git_client import (
    CommandObserver,
    CommandResult,
    CommandRunner,
    GitClient,
    build_safe_env,
)
from quill.adapters.openrouter import (
    MAX_RESPONSE_BYTES,
    OPENROUTER_ENDPOINT,
    OpenRouterClient,
)

__all__ = [
    "MAX_RESPONSE_BYTES",
    "OPENROUTER_ENDPOINT",
    "CommandObserver",
    "CommandResult",
    "CommandRunner",
    "GitClient",
    "OpenRouterClient",
    "build_safe_env",
    "copy_to_clipboard",
]
