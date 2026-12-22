"""Common voice for the MMA analyst. No change to source quotations or output schemas."""

from __future__ import annotations

# Only for fields that an analyst reads. Keep prompt-specific evidence rules and JSON constraints.
# Prefix before adding source text so changes also affect the existing prompt fingerprints.
STYLE = (
    "В пояснениях для аналитика сразу дай ответ. Пиши коротко и по существу. "
    "Называй действие и результат. Убери рекламу, вводные фразы и повторы. "
    "Различай факт, слова команды, план и допущение. Не усиливай вывод сверх источника. "
    "Если вопрос необязателен, задай его только при влиянии на решение фонда. "
    "Сохрани заданный формат, обязательные поля, числа, ссылки и дословные цитаты.\n"
)


def for_reader(prompt: str) -> str:
    """Apply before evidence, schema and template slots. Never apply to the model client."""
    return prompt if prompt.startswith(STYLE) else STYLE + prompt


def writers(prompts: dict, *keys: str) -> dict:
    """Only modify named authoring prompts. Leave extraction and verification unchanged."""
    return prompts | {key: for_reader(prompts[key]) for key in keys}
