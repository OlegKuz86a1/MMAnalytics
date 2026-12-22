"""One real search per provider from the server. No decks, API keys or URLs in output."""

import asyncio
import os
from pathlib import Path

import httpx
from dotenv import dotenv_values
from osint_agent.pitchdeck.verification import credentials, deep, search_proxy


async def main():
    allowed = {"MMA_DECK_SEARCH_PROXY", "MMA_DECK_EXA_API_KEY", "MMA_DECK_TAVILY_API_KEY"}
    values = dotenv_values(Path("runtime.env"), interpolate=False)
    os.environ.update({k: values.get(k) or "" for k in allowed})
    try:
        proxy = search_proxy()
    except (ValueError, httpx.InvalidURL):
        print("Проверьте MMA_DECK_SEARCH_PROXY")
        return 2
    print("Маршрут через прокси" if proxy else "Прямое подключение")
    keys = credentials()
    passed = 0
    for name, lang in [("Exa", "en"), ("Tavily", "ru")]:
        key = name.upper() + "_API_KEY"
        if not keys[key]:
            print(name, "Ключ отсутствует")
            continue
        codes = []

        async def record(response, codes=codes):
            codes.append(response.status_code)

        try:
            async with httpx.AsyncClient(
                timeout=18, trust_env=False, proxy=proxy, event_hooks={"response": [record]}
            ) as client:
                result = await deep.fetch(client, {key: keys[key]}, lang, "industrial robots")
            count = len(result["items"])
            print(name, "HTTP", codes, "результатов", count)
            passed += int(200 in codes and count > 0)
        except (httpx.HTTPError, ValueError, OSError) as exc:
            print(name, "Ошибка подключения", type(exc).__name__)
    return 0 if passed == 2 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
