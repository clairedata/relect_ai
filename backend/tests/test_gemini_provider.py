"""Gemini (Google AI Studio) configuration and response handling."""

import asyncio

import httpx
import pytest

from app.ai.providers import GeminiProvider, LLMProviderError, _gemini_text, build_llm_provider


def _settings(test_settings, **update):
    return test_settings.model_copy(update={"llm_provider": "gemini", **update})


def test_gemini_uses_its_own_key_and_model(test_settings):
    s = _settings(
        test_settings,
        llm_api_key="sk-openai",
        llm_model="gpt-4o-mini",
        gemini_api_key="AIza-test",
        gemini_model="gemini-2.5-pro",
    )
    prov = build_llm_provider(s)
    assert isinstance(prov.inner, GeminiProvider)
    assert prov.inner.api_key == "AIza-test"
    assert prov.inner.model == "gemini-2.5-pro"
    # The OpenAI setup is untouched when switching back
    openai = build_llm_provider(s.model_copy(update={"llm_provider": "openai"}))
    assert openai.inner.api_key == "sk-openai"
    assert openai.inner.model == "gpt-4o-mini"


def test_gemini_legacy_single_key_still_works(test_settings):
    s = _settings(
        test_settings, llm_api_key="AIza-old", llm_model="gemini-2.0-flash", gemini_api_key=""
    )
    prov = build_llm_provider(s)
    assert prov.inner.api_key == "AIza-old"
    assert prov.inner.model == "gemini-2.0-flash"


def test_gemini_without_key_is_refused(test_settings):
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        build_llm_provider(_settings(test_settings, llm_api_key="", gemini_api_key=""))


def test_gemini_never_falls_back_to_the_openai_key(test_settings):
    s = _settings(
        test_settings, llm_api_key="sk-openai", llm_model="gpt-4o-mini", gemini_api_key=""
    )
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        build_llm_provider(s)
    s = _settings(
        test_settings, llm_api_key="sk-openai", llm_model="gemini-2.5-flash", gemini_api_key=""
    )
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        build_llm_provider(s)


def test_gemini_text_handles_blocked_and_empty_answers():
    ok = {"candidates": [{"content": {"parts": [{"text": '{"a":'}, {"text": " 1}"}]}}]}
    assert _gemini_text(ok) == '{"a": 1}'

    with pytest.raises(LLMProviderError) as blocked:
        _gemini_text({"promptFeedback": {"blockReason": "SAFETY"}})
    assert not blocked.value.retryable

    with pytest.raises(LLMProviderError) as empty:
        _gemini_text({"candidates": [{"finishReason": "SAFETY", "content": {"parts": []}}]})
    assert not empty.value.retryable

    with pytest.raises(LLMProviderError) as truncated:
        _gemini_text(
            {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "{"}]}}]}
        )
    assert truncated.value.retryable


def test_gemini_request_sends_key_in_header_only(monkeypatch):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("x-goog-api-key")
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
        )

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    prov = GeminiProvider(api_key="AIza-secret", model="gemini-2.5-flash", timeout_seconds=10)
    assert asyncio.run(prov._post_json("sys", "user")) == {"ok": True}
    assert seen["key"] == "AIza-secret"
    assert "AIza-secret" not in seen["url"]
    assert "models/gemini-2.5-flash:generateContent" in seen["url"]


def test_quota_error_carries_the_requested_wait():
    from app.ai.providers import _retry_after_seconds

    google = httpx.Response(
        429,
        json={
            "error": {
                "code": 429,
                "details": [
                    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "57s"}
                ],
            }
        },
    )
    assert _retry_after_seconds(google) == 57.0
    assert _retry_after_seconds(httpx.Response(429, headers={"retry-after": "12"})) == 12.0
    assert _retry_after_seconds(httpx.Response(429, text="quota")) is None


def test_pipeline_waits_what_the_provider_asked(monkeypatch):
    from app.ai import pipeline

    waits: list[float] = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(pipeline.asyncio, "sleep", fake_sleep)
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise LLMProviderError("429", retryable=True, retry_after=57)
        return "ok"

    result = asyncio.run(
        pipeline._run_with_retry(
            flaky, asyncio.Semaphore(1), log_label="t", batch_size=1, max_retries=3
        )
    )
    assert result == "ok"
    assert waits == [58]


def test_pipeline_gives_up_at_once_when_quota_is_exhausted_for_hours(monkeypatch):
    from app.ai import pipeline

    waits: list[float] = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(pipeline.asyncio, "sleep", fake_sleep)

    async def daily_quota():
        raise LLMProviderError("429 per day", retryable=True, retry_after=78552)

    with pytest.raises(LLMProviderError):
        asyncio.run(
            pipeline._run_with_retry(
                daily_quota, asyncio.Semaphore(1), log_label="t", batch_size=1, max_retries=4
            )
        )
    assert waits == []
