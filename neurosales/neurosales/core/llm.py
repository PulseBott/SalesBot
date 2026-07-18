"""
neurosales/core/llm.py
──────────────────────
OpenRouter-backed OpenAI client.
Exposes call_llm() and call_llm_parsed() used by all agents.
"""

import json
import os
import logging
import re
from threading import Semaphore
from typing import Any, Dict, List, Optional

from openai import AsyncOpenAI, OpenAI
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from neurosales.core.config import settings

logger = logging.getLogger("NeuroSales.LLM")

# ── Sync client (used by agents in run_in_executor) ─────────────────
openai_client = OpenAI(
    api_key=settings.openrouter_api_key,
    base_url="https://openrouter.ai/api/v1",
)

# ── Async client (used by OrchestrationAgent) ───────────────────────
async_openai_client = AsyncOpenAI(
    api_key=settings.openrouter_api_key,
    base_url="https://openrouter.ai/api/v1",
    timeout=35.0,
)

print(f"OpenRouter key loaded: {os.getenv('OPENROUTER_API_KEY')[:10]}...")

# ── Concurrency guard (threading, for sync calls) ───────────────────
llm_semaphore = Semaphore(settings.max_concurrent_llm_calls)


# ── Utilities ────────────────────────────────────────────────────────

def safe_json_parse(text: str, fallback: Any = None) -> Any:
    """Safely parse JSON, stripping markdown fences if present."""
    if not text:
        return fallback
    cleaned = re.sub(r"^```(?:json)?\s*", "", text.strip())
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\}|\[.*\])", cleaned, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except Exception:
                pass
    return fallback


# ── Sync LLM call (agents) ───────────────────────────────────────────

@retry(
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=3, min=5, max=45),
    before_sleep=before_sleep_log(logger, logging.WARNING),
)
def call_llm(
    messages: List[Dict],
    model: str = None,
    max_tokens: int = 1200,
    temperature: float = 0.15,
    json_mode: bool = True,
) -> str:
    model = model or settings.model_fast
    kwargs: Dict[str, Any] = dict(
        model=model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    with llm_semaphore:
        resp = openai_client.chat.completions.create(
            timeout=settings.request_timeout_seconds,
            **kwargs,
        )
    return resp.choices[0].message.content


def call_llm_parsed(
    messages: List[Dict],
    model: str = None,
    max_tokens: int = 700,
    fallback: Optional[Any] = None,
) -> Any:
    """Call LLM and return parsed JSON dict/list."""
    raw = call_llm(messages, model=model or settings.model_fast, max_tokens=max_tokens)
    return safe_json_parse(raw, fallback or {})
