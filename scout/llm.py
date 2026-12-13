"""LLM access: one place to build models, request structured output, and recover from
malformed output (retry once on the fast model, then fall back to the strong model)."""

from __future__ import annotations

import logging
from typing import Callable, Sequence, TypeVar

from langchain_core.caches import BaseCache
from langchain_core.load import dumps, loads
from langchain_core.messages import BaseMessage
from pydantic import BaseModel

from .cache import DiskCache
from .config import settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class DiskLLMCache(BaseCache):
    """LangChain LLM cache on the project's DiskCache: the same prompt to the same model within 24h
    returns the stored answer, with no OpenAI call. Repeated requests cost nothing and run in seconds.
    shortcut: entries are per exact prompt, so a near-identical request still pays; upgrade to Redis
    (shared across servers) or semantic matching if many users ask similar questions."""

    def __init__(self, root):
        self.disk = DiskCache(root)

    def lookup(self, prompt: str, llm_string: str):
        hit = self.disk.get("llm", {"prompt": prompt, "llm": llm_string})
        return loads(hit, allowed_objects="core") if hit else None

    def update(self, prompt: str, llm_string: str, return_val) -> None:
        self.disk.set("llm", {"prompt": prompt, "llm": llm_string}, dumps(list(return_val)))

    def clear(self, **kwargs) -> None:
        pass


_llm_cache: DiskLLMCache | None = None


def _default_factory(strong: bool):
    from langchain_openai import ChatOpenAI

    global _llm_cache
    if _llm_cache is None and settings.llm_cache:
        _llm_cache = DiskLLMCache(settings.cache_dir)
    model = settings.openai_model_strong if strong else settings.openai_model
    return ChatOpenAI(model=model, temperature=0, timeout=90, max_retries=2, cache=_llm_cache or False)


_factory: Callable[[bool], object] = _default_factory


def set_llm_factory(factory: Callable[[bool], object]) -> None:
    """Swap the model factory (used by tests to inject a fake model)."""
    global _factory
    _factory = factory


def get_llm(strong: bool = False):
    return _factory(strong)


class StructuredOutputError(RuntimeError):
    pass


def structured(schema: type[T], messages: Sequence[BaseMessage], strong: bool = False,
               attempts: int = 2) -> T:
    """Ask for `schema` and return a validated instance.

    Uses OpenAI tool calling (non-strict) so Pydantic constraints are checked by Pydantic.
    Tries the chosen model `attempts` times, then the strong model once.
    """
    plan = [strong] * attempts + ([True] if not strong else [])
    last_exc: Exception | None = None
    for use_strong in plan:
        try:
            runnable = get_llm(use_strong).with_structured_output(schema, method="function_calling")
            result = runnable.invoke(list(messages))
            if isinstance(result, schema):
                return result
            return schema.model_validate(result)
        except Exception as exc:  # malformed JSON, validation errors, API errors
            last_exc = exc
            log.warning("Structured output for %s failed (%s: %s)", schema.__name__, type(exc).__name__, exc)
    raise StructuredOutputError(f"Could not get valid {schema.__name__}: {last_exc}") from last_exc
