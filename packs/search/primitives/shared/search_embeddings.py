"""Shared embedding helper for search backends.

Offline test guard: when POWERPACKS_FAKE_EMBEDDINGS=1 is set, `embedding`
returns a deterministic 3-dim vector derived from the text instead of calling
OpenAI. This exists ONLY so hermetic tests can run retrieval subprocesses with
no API key; production flows never set it, and the tiny dimension matches the
3-dim vectors the test fixtures write.

Changelog:
- 2026-12-04: add in-process query embedding cache, in-flight deduplication, and
  shared AsyncOpenAI client so parallel verticals never issue duplicate embedding
  API calls for the same query.
- 2026-07-26: add the POWERPACKS_FAKE_EMBEDDINGS=1 offline test guard.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[4]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
from packs.shared import models  # noqa: E402

_EMBEDDING_CACHE: dict[tuple[str, str], list[float]] = {}
_INFLIGHT: dict[tuple[str, str], asyncio.Future[list[float]]] = {}
_ASYNC_CLIENT: Any = None


def ensure_openai_package() -> None:
    try:
        __import__("openai")
        return
    except ModuleNotFoundError:
        raise RuntimeError("Missing required package: openai. Run bin/setup-python.")


def _fake_embedding(text: str) -> list[float]:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return [byte / 255.0 for byte in digest[:3]]


def _get_async_client() -> Any:
    global _ASYNC_CLIENT
    if _ASYNC_CLIENT is None:
        from openai_client import make_async_openai_client

        _ASYNC_CLIENT = make_async_openai_client()
    return _ASYNC_CLIENT


async def embedding(text: str) -> list[float]:
    if os.getenv("POWERPACKS_FAKE_EMBEDDINGS") == "1":
        return _fake_embedding(text)
    cache_key = (str(models.EMBEDDING), str(text))
    cached = _EMBEDDING_CACHE.get(cache_key)
    if cached is not None:
        return list(cached)
    inflight = _INFLIGHT.get(cache_key)
    if inflight is not None and not inflight.done():
        return list(await inflight)

    loop = asyncio.get_running_loop()
    future: asyncio.Future[list[float]] = loop.create_future()
    _INFLIGHT[cache_key] = future
    try:
        ensure_openai_package()
        client = _get_async_client()
        response = await client.embeddings.create(
            input=[text],
            model=models.EMBEDDING,
        )
        vec = list(response.data[0].embedding)
        if len(_EMBEDDING_CACHE) < 512:
            _EMBEDDING_CACHE[cache_key] = vec
        if not future.done():
            future.set_result(vec)
        return list(vec)
    except BaseException as exc:
        if not future.done():
            future.set_exception(exc)
        raise
    finally:
        if _INFLIGHT.get(cache_key) is future:
            _INFLIGHT.pop(cache_key, None)
