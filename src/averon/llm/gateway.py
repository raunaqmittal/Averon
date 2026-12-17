"""
LLM Gateway — routes all LLM calls through LiteLLM.

Provider chain:
  - tier_fast / tier_reasoning → Groq
  - tier_verifier              → Gemini only (cross-family; never used as fallback)
  - tier_guard                 → Groq only (prompt injection guard; not routed here)

Design:
  - All model names come from settings.llm_tier_* — never hardcoded here.
  - Retries use exponential backoff: 1s → 2s → 4s.
  - Fallback: reasoning model exhausts retries → retry once on fast model.
    The verifier model (Gemini) is NEVER used as a fallback.
  - Structured output: pass a Pydantic model class → get back a validated instance.
    The JSON schema is added to the prompt; a bad reply is re-asked once.
  - Every call has a timeout and temperature=0 (repeatable output).
  - Returns (result, prompt_tokens, completion_tokens) for token accounting.
  - LangSmith tracing: wraps complete() with @traceable when LANGSMITH_TRACING=true.
    Set LANGSMITH_API_KEY and LANGSMITH_PROJECT=averon in .env to enable.
"""

import asyncio
import json
import logging
import os
import re

from litellm import (
    APIConnectionError,
    RateLimitError,
    ServiceUnavailableError,
    Timeout,
    acompletion,
)
from pydantic import BaseModel, ValidationError

from averon.config import get_settings
from averon.db import demo

# ---------------------------------------------------------------------------
# Optional LangSmith tracing
# Wraps LLMGateway.complete() with @traceable when tracing is enabled.
# No-op identity decorator when LangSmith is disabled or not installed.
# ---------------------------------------------------------------------------
_langsmith_tracing = os.environ.get("LANGSMITH_TRACING", "false").lower() == "true"

try:
    if _langsmith_tracing:
        from langsmith import traceable as _traceable

        def _trace(fn):  # type: ignore[return]
            """Wrap fn with LangSmith @traceable."""
            return _traceable(name="llm_gateway.complete", run_type="llm")(fn)

        _init_logger = logging.getLogger(__name__)
        _init_logger.info(
            "LangSmith tracing enabled — project: %s",
            os.environ.get("LANGSMITH_PROJECT", "averon"),
        )
    else:
        def _trace(fn):  # type: ignore[return]
            return fn
except ImportError:
    # langsmith not installed — silently disable tracing
    def _trace(fn):  # type: ignore[return]
        return fn

logger = logging.getLogger(__name__)

# Errors that are transient and safe to retry
_TRANSIENT_ERRORS = (RateLimitError, ServiceUnavailableError, APIConnectionError, Timeout)
# Backoff delays in seconds for each retry attempt (1s, 2s, 4s)
_BACKOFF = [1, 2, 4]
# A per-minute limit tells us when it resets ("Please try again in 1m2.5s"). Wait that long,
# but not for a daily limit: a person is waiting for the answer.
_RETRY_IN = re.compile(r"try again in (?:(\d+)m(?!s))?(?:([\d.]+)s)?", re.IGNORECASE)
_MAX_WAIT_S = 30
# Seconds to wait for one LLM call before treating it as a transient failure
_TIMEOUT_S = 30
# The guard answers with one word or score, and refuses a limit above its own 512 tokens
_GUARD_MAX_OUTPUT = 64


class GatewayError(Exception):
    """Raised when all retries and fallbacks are exhausted."""


class BadOutputError(GatewayError):
    """The LLM replied, but not with valid JSON matching the requested schema."""


def _retry_wait(exc: Exception, attempt: int) -> float | None:
    """Seconds to wait before trying again, or None if the limit resets too late to wait for."""
    wait = float(_BACKOFF[min(attempt, len(_BACKOFF) - 1)])
    if isinstance(exc, RateLimitError) and (told := _RETRY_IN.search(str(exc))):
        wait = max(wait, int(told[1] or 0) * 60 + float(told[2] or 0) + 0.5)
    return wait if wait <= _MAX_WAIT_S else None


class LLMGateway:
    """
    Provider-agnostic LLM client. Single entry point for all LLM calls.

    Usage:
        gateway = LLMGateway()
        result, p_tok, c_tok = await gateway.complete(
            model=settings.llm_tier_fast,
            messages=[{"role": "user", "content": "Hello"}],
        )
        # With structured output:
        extracted, p_tok, c_tok = await gateway.complete(
            model=settings.llm_tier_reasoning,
            messages=[...],
            response_model=ExtractedRequest,
        )
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        # Apply LangSmith tracing to this method at construction time.
        # _trace() is a no-op when LANGSMITH_TRACING=false.
        self.complete = _trace(self.complete)  # type: ignore[method-assign]

    async def complete(
        self,
        model: str,
        messages: list[dict],
        response_model: type[BaseModel] | None = None,
        max_retries: int = 3,
    ) -> tuple[BaseModel | str, int, int]:
        """
        Call an LLM and return the result with token counts.

        Args:
            model:          Model string from settings.llm_tier_*
                            (e.g. "groq/llama-3.3-70b-versatile").
            messages:       OpenAI-format message list [{"role": ..., "content": ...}].
            response_model: Optional Pydantic class. If given, parses JSON → validated instance.
            max_retries:    How many times to retry on transient errors before falling back.

        Returns:
            (result, prompt_tokens, completion_tokens)
            result is a Pydantic instance if response_model is set, else a plain string.

        Raises:
            GatewayError: All retries and fallbacks exhausted, provider error,
                          or (BadOutputError) the reply was still invalid after one re-ask.
        """
        if response_model is None:
            return await self._complete_once(model, messages, None, max_retries)

        # Structured output: tell the LLM the exact JSON schema we expect
        schema = json.dumps(response_model.model_json_schema())
        hint = f"Reply with ONLY a JSON object matching this JSON schema:\n{schema}"
        messages = [{"role": "system", "content": hint}, *messages]

        try:
            return await self._complete_once(model, messages, response_model, max_retries)
        except BadOutputError as exc:
            # Re-ask once, showing the LLM what was wrong with its reply
            logger.warning("LLM returned invalid output, re-asking once", extra={"model": model})
            fix = f"Your previous reply was invalid: {exc}. Reply again with ONLY valid JSON."
            messages = [*messages, {"role": "user", "content": fix}]
            return await self._complete_once(model, messages, response_model, max_retries)

    async def _complete_once(
        self,
        model: str,
        messages: list[dict],
        response_model: type[BaseModel] | None,
        max_retries: int,
    ) -> tuple[BaseModel | str, int, int]:
        """Call the model with retries, then fall back to tier_fast if allowed."""
        # Try the requested model with retries
        result = await self._call_with_retry(model, messages, response_model, max_retries)
        if result is not None:
            return result

        # Fallback: if the model is NOT the verifier (Gemini), try tier_fast once.
        # We never fall back to the verifier — it is reserved for cross-family checking.
        verifier = self._settings.llm_tier_verifier
        fast = self._settings.llm_tier_fast

        if model != verifier and model != fast:
            logger.warning(
                "Primary model exhausted retries, falling back to tier_fast",
                extra={"primary_model": model, "fallback_model": fast},
            )
            result = await self._call_with_retry(fast, messages, response_model, max_retries=1)
            if result is not None:
                return result

        raise GatewayError(
            f"All retries exhausted for model '{model}'. "
            "Check provider status or increase rate-limit quota."
        )

    async def _call_with_retry(
        self,
        model: str,
        messages: list[dict],
        response_model: type[BaseModel] | None,
        max_retries: int,
    ) -> tuple[BaseModel | str, int, int] | None:
        """
        Try calling the model up to max_retries times with exponential backoff.
        Returns None if all attempts fail with transient errors.
        Raises immediately on non-transient errors.
        """
        # Build LiteLLM kwargs
        kwargs: dict = {
            "model": model,
            "messages": messages,
            "temperature": 0,
            "timeout": _TIMEOUT_S,
            "drop_params": True,   # some models (e.g. the Gemini verifier) refuse `temperature`
        }
        if response_model is not None:
            kwargs["response_format"] = {"type": "json_object"}

        reserve = 0
        if demo.current_demo_run.get():
            # Bound completion size and charge a conservative UTF-8 input estimate.
            # Retry/fallback decisions stay in this gateway, never inside the SDK.
            output = get_settings().demo_max_output_tokens
            if model == self._settings.llm_tier_guard:
                output = min(output, _GUARD_MAX_OUTPUT)
            kwargs.update(max_tokens=output, num_retries=0)
            reserve = len(json.dumps(messages, ensure_ascii=False).encode()) + 128 + output

        for attempt in range(max_retries):
            charge = await demo.reserve_attempt(reserve) if reserve else None
            try:
                response = await acompletion(**kwargs)
                if charge:
                    usage = getattr(response, "usage", None)
                    prompt = getattr(usage, "prompt_tokens", 0) or 0
                    completion = getattr(usage, "completion_tokens", 0) or 0
                    if prompt and completion:
                        await demo.settle_attempt(
                            charge, max(getattr(usage, "total_tokens", 0) or 0, prompt + completion)
                        )
                return self._parse_response(response, response_model, model)

            except _TRANSIENT_ERRORS as exc:
                wait = _retry_wait(exc, attempt)
                logger.warning(
                    "Transient LLM error, retrying",
                    extra={
                        "model": model,
                        "attempt": attempt + 1,
                        "max_retries": max_retries,
                        "wait_s": wait,
                        "error": str(exc),
                    },
                )
                if wait is None:
                    return None
                if attempt < max_retries - 1:
                    await asyncio.sleep(wait)

            except GatewayError:
                raise  # bad output — handled by complete()

            except Exception as exc:
                if response_model is not None and "json_validate_failed" in str(exc):
                    # The provider checked the reply itself: ask again, as for any bad JSON
                    raise BadOutputError("The reply was not valid JSON.") from exc
                # Non-transient provider error (bad key, unknown model, bad request).
                # Log the detail, but keep it out of the error message shown to callers.
                logger.error("LLM provider error", extra={"model": model, "error": str(exc)})
                raise GatewayError(
                    f"LLM provider error for model '{model}': {type(exc).__name__}"
                ) from exc

        return None  # all attempts failed transiently

    def _parse_response(
        self,
        response,  # litellm ModelResponse
        response_model: type[BaseModel] | None,
        model: str,
    ) -> tuple[BaseModel | str, int, int]:
        """Extract content and token counts from a LiteLLM response."""
        # Token accounting
        usage = response.usage or {}
        prompt_tokens: int = getattr(usage, "prompt_tokens", 0) or 0
        completion_tokens: int = getattr(usage, "completion_tokens", 0) or 0

        # Actual model/provider that served the request (may differ after LiteLLM routing)
        served_by = getattr(response, "model", model)
        logger.info(
            "LLM call completed",
            extra={
                "requested_model": model,
                "served_by": served_by,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
        )

        raw_content: str = response.choices[0].message.content or ""

        if response_model is None:
            return raw_content, prompt_tokens, completion_tokens

        # Parse JSON → Pydantic. Bad output raises BadOutputError (re-asked once by complete()).
        try:
            data = json.loads(raw_content)
        except json.JSONDecodeError as exc:
            raise BadOutputError(
                f"LLM returned non-JSON content when structured output was requested. "
                f"Model: {served_by}. Content preview: {raw_content[:200]!r}"
            ) from exc

        try:
            parsed = response_model.model_validate(data)
        except ValidationError as exc:
            raise BadOutputError(f"JSON does not match the schema: {exc}") from exc
        return parsed, prompt_tokens, completion_tokens
