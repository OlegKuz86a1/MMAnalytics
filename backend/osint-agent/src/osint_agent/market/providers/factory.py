"""Unified LLM client factory (MIMO Market Recovery §3).

Returns YandexStudioLLM or LocalLLM based on settings.llm_provider.
All creation points must go through this factory.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import httpx

    from osint_agent.market.providers.local_llm import LocalLLM, LocalLLMSettings
    from osint_agent.market.providers.yandex_llm import YandexStudioLLM


def get_llm_client(
    *,
    local_http: "httpx.AsyncClient | None" = None,
    local_profile: "LocalLLMSettings | None" = None,
) -> "YandexStudioLLM | LocalLLM":
    """Return the configured LLM client. One way for all callers."""
    from osint_agent.config import settings
    from osint_agent.pitchdeck.private import workspace_inference

    if url := workspace_inference():
        from osint_agent.market.providers.local_llm import LocalLLM, LocalLLMSettings

        profile = LocalLLMSettings(
            base_url=url,
            model="qwen4",
            timeout_s=local_profile.timeout_s if local_profile else settings.llm_timeout_s,
            max_tokens=local_profile.max_tokens if local_profile else settings.llm_max_tokens,
            context_size=settings.llm_context_size,
        )
        return LocalLLM(settings=profile, client=local_http)

    provider = (settings.llm_provider or "yandex").lower()

    if provider == "local" or local_profile is not None:
        from osint_agent.market.providers.local_llm import LocalLLM, load_local_llm_settings

        return LocalLLM(settings=local_profile or load_local_llm_settings(), client=local_http)

    # default: yandex
    from osint_agent.market.providers.yandex_llm import YandexStudioLLM

    return YandexStudioLLM()
