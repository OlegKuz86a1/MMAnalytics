"""Start the local MMA dev instance, loading only search credentials on explicit opt-in."""

import argparse
import os
from pathlib import Path
import uvicorn
from dotenv import dotenv_values

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--public-keys", type=Path)
    args = parser.parse_args()
    if args.public_keys:
        if not args.public_keys.is_file():
            parser.error("Файл настроек не найден")
        settings = dotenv_values(args.public_keys, interpolate=False)
        for k in (
            "CHECKO_API_KEY",
            "EXA_API_KEY",
            "TAVILY_API_KEY",
            "OPENALEX_API_KEY",
            "EPO_OPS_TOKEN",
        ):
            if settings.get(k):
                os.environ["MMA_PUBLIC_" + k] = settings[k]
        del settings
        os.environ["MMA_PUBLIC_LIVE"] = "1"
    uvicorn.run("osint_agent.main:app", host="127.0.0.1", port=8000, proxy_headers=False)
