"""File-based caching wrapper for LLM clients (``mp_ocr.cache`` re-export)."""

from __future__ import annotations

from mp_ocr.cache import (
    _CACHE_KEY_VERSION,
    _MODEL_CONFIG_FIELDS,
    _SHARED_CLIENT_ALIASES,
    CachedLLMClient,
    _is_cache_wrapper,
    _unwrap_client_chain,
)

__all__ = [
    "CachedLLMClient",
    "_CACHE_KEY_VERSION",
    "_MODEL_CONFIG_FIELDS",
    "_SHARED_CLIENT_ALIASES",
    "_is_cache_wrapper",
    "_unwrap_client_chain",
]
