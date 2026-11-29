"""LLM client abstractions for OpenAI, Gemini, and OpenRouter providers (``mp_ocr.clients`` re-export)."""

from __future__ import annotations

from mp_ocr.clients import (
    _IMAGE_MIME_TYPES,
    _MAX_IMAGE_BYTES,
    _MAX_PDF_BYTES,
    BaseLLMClient,
    GeminiClient,
    LLMClientError,
    LLMConfigurationError,
    OpenAIClient,
    OpenRouterClient,
    _has_invalid_header_chars,
    _is_retryable_status,
    _read_image,
    _read_pdf,
    _validate_image_paths,
)

__all__ = [
    "BaseLLMClient",
    "GeminiClient",
    "LLMClientError",
    "LLMConfigurationError",
    "OpenAIClient",
    "OpenRouterClient",
    "_IMAGE_MIME_TYPES",
    "_MAX_IMAGE_BYTES",
    "_MAX_PDF_BYTES",
    "_has_invalid_header_chars",
    "_is_retryable_status",
    "_read_image",
    "_read_pdf",
    "_validate_image_paths",
]
