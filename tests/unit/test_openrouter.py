"""Unit tests for OpenRouterClient (MockTransport) and clipboard adapter."""

from __future__ import annotations

import json

import httpx
import pytest

from quill.adapters.clipboard import copy_to_clipboard
from quill.adapters.openrouter import MAX_RESPONSE_BYTES, OpenRouterClient
from quill.core.pr_template import PRTemplate
from quill.domain.errors import LLMError
from quill.domain.models import AppConfig, ProposalSource


def _fake_key() -> str:
    return "sk-or-v1-" + ("0" * 32)


def _ok_response(content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": content}}]},
    )


def _config_with_key(*, max_retries: int = 2) -> AppConfig:
    return AppConfig(openrouter_api_key=_fake_key(), max_llm_retries=max_retries)


def test_generate_commit_success_on_first_attempt() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.scheme == "https"
        assert request.headers["Authorization"].startswith("Bearer ")
        return _ok_response("feat(core): add openrouter client")

    client = OpenRouterClient(_config_with_key(), transport=httpx.MockTransport(handler))
    try:
        proposal = client.generate_commit("+def hello(): pass")
    finally:
        client.close()

    assert proposal.source is ProposalSource.LLM
    assert proposal.attempt == 1
    assert proposal.header == "feat(core): add openrouter client"


def test_generate_commit_retries_once_on_invalid_format() -> None:
    attempts = 0
    responses = [
        "feat: Added uppercase and period.",
        "feat(core): add retry validation",
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        reply = responses[attempts]
        attempts += 1
        return _ok_response(reply)

    client = OpenRouterClient(_config_with_key(), transport=httpx.MockTransport(handler))
    try:
        proposal = client.generate_commit("+pass")
    finally:
        client.close()

    assert attempts == 2
    assert proposal.source is ProposalSource.LLM_RETRY
    assert proposal.attempt == 2
    assert proposal.header == "feat(core): add retry validation"


def test_generate_commit_exhausts_two_retries_and_raises_llm_error() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return _ok_response("INVALID MESSAGE.")

    client = OpenRouterClient(_config_with_key(), transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(LLMError, match="after 3 attempts") as exc_info:
            client.generate_commit("+pass")
    finally:
        client.close()

    assert attempts == 3
    assert exc_info.value.retryable is False


@pytest.mark.parametrize(
    ("status_code", "expected_retryable"),
    [
        (401, False),
        (403, False),
        (302, False),
        (429, True),
        (500, True),
        (503, True),
    ],
)
def test_openrouter_http_errors_never_leak_api_key(
    status_code: int,
    expected_retryable: bool,
) -> None:
    key = _fake_key()
    cfg = AppConfig(openrouter_api_key=key)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"error": "failed"})

    client = OpenRouterClient(cfg, transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(LLMError) as exc_info:
            client.generate_commit("+x = 1")
    finally:
        client.close()

    assert exc_info.value.retryable is expected_retryable
    assert exc_info.value.status_code == status_code
    assert key not in exc_info.value.message


def test_openrouter_timeout_and_missing_key() -> None:
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    client = OpenRouterClient(_config_with_key(), transport=httpx.MockTransport(timeout_handler))
    try:
        with pytest.raises(LLMError, match="timed out") as exc_info:
            client.generate_commit("+x = 1")
        assert exc_info.value.retryable is True
    finally:
        client.close()

    no_key_client = OpenRouterClient(AppConfig(openrouter_api_key=None))
    try:
        with pytest.raises(LLMError, match="not configured") as exc_info:
            no_key_client.generate_commit("+x = 1")
        assert exc_info.value.retryable is False
    finally:
        no_key_client.close()


def test_openrouter_rejects_oversized_response() -> None:
    huge = "x" * (MAX_RESPONSE_BYTES + 1024)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=huge.encode("utf-8"))

    client = OpenRouterClient(_config_with_key(), transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(LLMError, match="exceeded"):
            client.generate_commit("+x = 1")
    finally:
        client.close()


def test_suggest_branch_and_generate_pr_description() -> None:
    pr_payload = json.dumps(
        {
            "title": "feat(adapters): add openrouter client",
            "summary": "Implement OpenRouter HTTP adapter with strict validation.",
            "changes": ["Add streaming size guard", "Add retry loop"],
            "type_of_change": ["feat"],
            "how_to_test": ["Run uv run pytest"],
        }
    )
    replies = iter(["feat/openrouter-client", pr_payload])

    def handler(request: httpx.Request) -> httpx.Response:
        return _ok_response(next(replies))

    client = OpenRouterClient(_config_with_key(), transport=httpx.MockTransport(handler))
    try:
        assert client.suggest_branch("+def call(): pass") == "feat/openrouter-client"
        pr = client.generate_pr_description(
            base_branch="main",
            head_branch="feat/openrouter-client",
            commits=("feat(adapters): add client",),
            diff_stat="1 file changed",
            sanitized_diff="+def call(): pass",
        )
    finally:
        client.close()

    markdown = pr.to_markdown()
    assert "## Summary" in markdown
    assert "Add streaming size guard" in markdown
    assert "Run uv run pytest" in markdown


def test_clipboard_sanitizes_ansi_and_degrades_gracefully() -> None:
    captured: list[str] = []
    assert copy_to_clipboard("hello \x1b[31mworld\x1b[0m", copy_fn=captured.append) is True
    assert captured == ["hello world"]

    def failing_copy(_text: str) -> None:
        raise RuntimeError("No clipboard backend")

    assert copy_to_clipboard("text", copy_fn=failing_copy) is False


def test_generate_pr_description_adapts_to_template_and_issues() -> None:
    captured_payload: dict[str, object] = {}
    tpl = PRTemplate(
        path=".github/pull_request_template.md",
        name="pull_request_template.md",
        content="## What\n\n## Issues\n",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        captured_payload["body"] = json.loads(request.content.decode("utf-8"))
        return _ok_response(
            json.dumps(
                {
                    "title": "feat(pr): adapt to template",
                    "body": "## What\nAdded template support.\n\n## Issues\n- Closes #42\n",
                }
            )
        )

    client = OpenRouterClient(_config_with_key(), transport=httpx.MockTransport(handler))
    try:
        pr = client.generate_pr_description(
            base_branch="main",
            head_branch="feat/issue-42",
            commits=("feat: add template",),
            diff_stat="1 file changed",
            sanitized_diff="+def load(): pass",
            template=tpl,
            issue_numbers=(42,),
        )
    finally:
        client.close()

    assert pr.template_path == ".github/pull_request_template.md"
    assert "## What" in pr.to_markdown()
    assert "Closes #42" in pr.to_markdown()
    req_json = str(captured_payload["body"])
    assert "pr_template_" in req_json
    assert "#42" in req_json
