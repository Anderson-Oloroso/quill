"""Safe clipboard adapter with graceful degradation in headless environments."""

from __future__ import annotations

from collections.abc import Callable

import pyperclip

from quill.core.sanitizer import strip_terminal_escapes


def copy_to_clipboard(
    text: str,
    *,
    copy_fn: Callable[[str], None] | None = None,
) -> bool:
    """Copy ANSI-sanitized ``text`` to the system clipboard.

    Returns ``False`` instead of raising when no graphical backend is available.
    """
    clean_text = strip_terminal_escapes(text)
    target_fn: Callable[[str], None] = copy_fn if copy_fn is not None else pyperclip.copy
    try:
        target_fn(clean_text)
    except Exception:
        return False
    return True
