"""
Unit tests for LLMGateway.

All LiteLLM calls are mocked — no live API quota used.
Tests cover:
  - Successful plain-text response
  - Successful structured (Pydantic) response
  - Retry on transient 429 then success
  - Fallback from reasoning → fast model when retries exhausted
  - Verifier model is NOT used as fallback (raises GatewayError)
  - Non-JSON content raises GatewayError when response_model is set
  - Token counts are extracted and returned correctly
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import BaseModel

from averon.config import get_settings
from averon.llm.gateway import GatewayError, LLMGateway

settings = get_settings()


# ---------------------------------------------------------------------------
# Helpers — build fake LiteLLM response objects
# ---------------------------------------------------------------------------

def _make_response(
    content: str,
    prompt_tokens: int = 10,
    completion_tokens: int = 20,
) -> SimpleNamespace:
    """Build a minimal object that looks like a LiteLLM ModelResponse."""
    usage = SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)
    message = SimpleNamespace(content=content)
    choice = SimpleNamespace(message=message)
    return SimpleNamespace(choices=[choice], usage=usage, model="groq/llama-test")


# A simple Pydantic model for structured-output tests
class _Item(BaseModel):
    name: str
    count: int


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.asyncio
async def test_plain_text_success():
    """Happy path: gateway returns raw string and correct token counts."""
    fake = _make_response("Hello from LLM", prompt_tokens=5, completion_tokens=8)

    with patch("averon.llm.gateway.acompletion", new=AsyncMock(return_value=fake)):
        gw = LLMGateway()
        result, p_tok, c_tok = await gw.complete(
            model=settings.llm_tier_fast,
            messages=[{"role": "user", "content": "hi"}],
        )

    assert result == "Hello from LLM"
    assert p_tok == 5
    assert c_tok == 8


@pytest.mark.unit
@pytest.mark.asyncio
async def test_structured_output_success():
    """Gateway parses JSON response into the given Pydantic model."""
    payload = json.dumps({"name": "laptop", "count": 3})
    fake = _make_response(payload)

    with patch("averon.llm.gateway.acompletion", new=AsyncMock(return_value=fake)):
        gw = LLMGateway()
        result, _, _ = await gw.complete(
            model=settings.llm_tier_fast,
            messages=[{"role": "user", "content": "give me an item"}],
            response_model=_Item,
        )

    assert isinstance(result, _Item)
    assert result.name == "laptop"
    assert result.count == 3


@pytest.mark.unit
@pytest.mark.asyncio
async def test_retry_on_transient_then_success():
    """Gateway retries on RateLimitError and succeeds on the second attempt."""
    from litellm import RateLimitError

    fake_ok = _make_response("ok")
    err = RateLimitError("429", llm_provider="groq", model="x")
    mock_fn = AsyncMock(side_effect=[err, fake_ok])

    with (
        patch("averon.llm.gateway.acompletion", new=mock_fn),
        patch("asyncio.sleep", new=AsyncMock()),
    ):
        gw = LLMGateway()
        result, _, _ = await gw.complete(
            model=settings.llm_tier_fast,
            messages=[{"role": "user", "content": "x"}],
            max_retries=2,
        )

    assert result == "ok"
    assert mock_fn.call_count == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fallback_to_fast_after_reasoning_exhausted():
    """
    When the reasoning model exhausts all retries, the gateway falls back
    to tier_fast and succeeds.
    """
    from litellm import RateLimitError

    fast_response = _make_response("fallback response")

    def side_effect(**kwargs):
        if kwargs["model"] == settings.llm_tier_reasoning:
            raise RateLimitError("429", llm_provider="groq", model="x")
        return fast_response

    mock_fn = AsyncMock(side_effect=side_effect)

    with (
        patch("averon.llm.gateway.acompletion", new=mock_fn),
        patch("asyncio.sleep", new=AsyncMock()),
    ):
        gw = LLMGateway()
        result, _, _ = await gw.complete(
            model=settings.llm_tier_reasoning,
            messages=[{"role": "user", "content": "plan this"}],
            max_retries=2,
        )

    assert result == "fallback response"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_verifier_model_never_used_as_fallback():
    """
    When the verifier model (Gemini) exhausts retries, the gateway must
    raise GatewayError — it must NOT fall back to tier_fast.
    This enforces the cross-family verification invariant (Rule 5).
    """
    from litellm import RateLimitError

    err = RateLimitError("429", llm_provider="gemini", model="x")
    mock_fn = AsyncMock(side_effect=err)

    with (
        patch("averon.llm.gateway.acompletion", new=mock_fn),
        patch("asyncio.sleep", new=AsyncMock()),
    ):
        gw = LLMGateway()
        with pytest.raises(GatewayError):
            await gw.complete(
                model=settings.llm_tier_verifier,
                messages=[{"role": "user", "content": "verify this"}],
                max_retries=2,
            )

    # Confirm it only called the verifier model, never tier_fast
    for call in mock_fn.call_args_list:
        assert call.kwargs["model"] == settings.llm_tier_verifier


@pytest.mark.unit
@pytest.mark.asyncio
async def test_raises_gateway_error_when_all_exhausted():
    """All retries and fallbacks fail → GatewayError is raised."""
    from litellm import ServiceUnavailableError

    err = ServiceUnavailableError("503", llm_provider="groq", model="x")
    mock_fn = AsyncMock(side_effect=err)

    with (
        patch("averon.llm.gateway.acompletion", new=mock_fn),
        patch("asyncio.sleep", new=AsyncMock()),
    ):
        gw = LLMGateway()
        with pytest.raises(GatewayError):
            await gw.complete(
                model=settings.llm_tier_fast,
                messages=[{"role": "user", "content": "x"}],
                max_retries=2,
            )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_non_json_raises_gateway_error():
    """When response_model is requested but LLM returns non-JSON, GatewayError is raised."""
    fake = _make_response("Sorry, I cannot help with that.")

    with patch("averon.llm.gateway.acompletion", new=AsyncMock(return_value=fake)):
        gw = LLMGateway()
        with pytest.raises(GatewayError, match="non-JSON"):
            await gw.complete(
                model=settings.llm_tier_fast,
                messages=[{"role": "user", "content": "give me json"}],
                response_model=_Item,
            )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_token_counts_returned():
    """Token counts from usage field are correctly returned."""
    fake = _make_response("test", prompt_tokens=42, completion_tokens=99)

    with patch("averon.llm.gateway.acompletion", new=AsyncMock(return_value=fake)):
        gw = LLMGateway()
        _, p_tok, c_tok = await gw.complete(
            model=settings.llm_tier_fast,
            messages=[{"role": "user", "content": "count tokens"}],
        )

    assert p_tok == 42
    assert c_tok == 99


# ---------------------------------------------------------------------------
# Structured-output hardening: schema hint, one re-ask, timeout, provider errors
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.asyncio
async def test_schema_and_safety_settings_sent_to_llm():
    """Structured calls include the JSON schema, temperature=0 and a timeout."""
    mock_fn = AsyncMock(return_value=_make_response(json.dumps({"name": "x", "count": 1})))

    with patch("averon.llm.gateway.acompletion", new=mock_fn):
        await LLMGateway().complete(
            model=settings.llm_tier_fast,
            messages=[{"role": "user", "content": "give me an item"}],
            response_model=_Item,
        )

    kwargs = mock_fn.call_args.kwargs
    assert kwargs["temperature"] == 0
    assert kwargs["timeout"] > 0
    assert '"count"' in kwargs["messages"][0]["content"]  # schema hint is the first message
    assert kwargs["messages"][-1]["content"] == "give me an item"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_bad_json_is_reasked_once_then_succeeds():
    """First reply is not JSON → gateway re-asks once and returns the valid second reply."""
    good = _make_response(json.dumps({"name": "laptop", "count": 3}))
    mock_fn = AsyncMock(side_effect=[_make_response("Sure! Here you go"), good])

    with patch("averon.llm.gateway.acompletion", new=mock_fn):
        result, _, _ = await LLMGateway().complete(
            model=settings.llm_tier_fast,
            messages=[{"role": "user", "content": "give me an item"}],
            response_model=_Item,
        )

    assert result == _Item(name="laptop", count=3)
    assert mock_fn.call_count == 2
    assert "previous reply was invalid" in mock_fn.call_args.kwargs["messages"][-1]["content"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_wrong_schema_twice_raises_gateway_error():
    """Valid JSON that does not match the schema, twice → GatewayError after exactly 2 calls."""
    mock_fn = AsyncMock(return_value=_make_response(json.dumps({"name": "laptop"})))  # no count

    with (
        patch("averon.llm.gateway.acompletion", new=mock_fn),
        pytest.raises(GatewayError, match="does not match the schema"),
    ):
        await LLMGateway().complete(
            model=settings.llm_tier_fast,
            messages=[{"role": "user", "content": "give me an item"}],
            response_model=_Item,
        )

    assert mock_fn.call_count == 2  # original + one re-ask, never more


@pytest.mark.unit
@pytest.mark.asyncio
async def test_timeout_is_retried():
    """A timed-out call is treated as transient and retried."""
    from litellm import Timeout

    err = Timeout("timed out", model="x", llm_provider="groq")
    mock_fn = AsyncMock(side_effect=[err, _make_response("ok")])

    with (
        patch("averon.llm.gateway.acompletion", new=mock_fn),
        patch("asyncio.sleep", new=AsyncMock()),
    ):
        result, _, _ = await LLMGateway().complete(
            model=settings.llm_tier_fast,
            messages=[{"role": "user", "content": "x"}],
            max_retries=2,
        )

    assert result == "ok"
    assert mock_fn.call_count == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_provider_error_wrapped_without_leaking_details():
    """A non-transient provider error becomes GatewayError and its text is not exposed."""
    from litellm import AuthenticationError

    err = AuthenticationError("Invalid API key sk-secret-123", llm_provider="groq", model="x")
    mock_fn = AsyncMock(side_effect=err)

    with (
        patch("averon.llm.gateway.acompletion", new=mock_fn),
        pytest.raises(GatewayError) as caught,
    ):
        await LLMGateway().complete(
            model=settings.llm_tier_fast,
            messages=[{"role": "user", "content": "x"}],
        )

    assert "sk-secret-123" not in str(caught.value)
    assert "AuthenticationError" in str(caught.value)
    assert mock_fn.call_count == 1  # not retried


@pytest.mark.unit
@pytest.mark.parametrize(("told", "waits"), [
    ("Please try again in 9.57s.", [10.07]),          # per-minute limit: wait as told
    ("Please try again in 250ms.", [1.0]),            # never less than the normal backoff
    ("no hint", [1.0]),
])
async def test_a_rate_limit_is_waited_out_as_the_provider_says(told, waits):
    from litellm import RateLimitError

    sleep = AsyncMock()
    with (patch("averon.llm.gateway.acompletion", new=AsyncMock(side_effect=[
              RateLimitError(told, llm_provider="groq", model="x"), _make_response("ok")])),
          patch("asyncio.sleep", new=sleep)):
        text, _, _ = await LLMGateway().complete("groq/x", [{"role": "user", "content": "hi"}])
    assert text == "ok"
    assert [round(c.args[0], 2) for c in sleep.await_args_list] == waits


@pytest.mark.unit
async def test_a_daily_limit_is_not_waited_for():
    from litellm import RateLimitError

    gateway, sleep = LLMGateway(), AsyncMock()
    err = RateLimitError("Please try again in 7m12.5s.", llm_provider="groq", model="x")
    call = AsyncMock(side_effect=err)
    with (patch("averon.llm.gateway.acompletion", new=call), patch("asyncio.sleep", new=sleep),
          pytest.raises(GatewayError)):
        await gateway.complete(gateway._settings.llm_tier_fast, [{"role": "user", "content": "x"}])
    assert call.await_count == 1 and sleep.await_count == 0


@pytest.mark.unit
async def test_json_refused_by_the_provider_is_asked_again():
    from litellm import BadRequestError

    refused = BadRequestError('{"code":"json_validate_failed"}', model="x", llm_provider="groq")
    call = AsyncMock(side_effect=[refused, _make_response('{"name": "mice", "count": 4}')])
    with patch("averon.llm.gateway.acompletion", new=call):
        item, _, _ = await LLMGateway().complete(
            "groq/x", [{"role": "user", "content": "x"}], response_model=_Item)
    assert item.name == "mice" and call.await_count == 2
