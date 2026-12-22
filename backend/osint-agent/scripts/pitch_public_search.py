"""Generate a transferable public search snapshot. Never reads the deck or its report."""

import argparse
import asyncio
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from dotenv import dotenv_values

from osint_agent.pitchdeck.verification import (
    PublicProfile,
    cache_name,
    collect_public,
    credentials,
    public_snapshot,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--public-keys", type=Path)
    args = parser.parse_args()
    p = PublicProfile.model_validate_json(args.profile.read_text())
    values = (
        dotenv_values(args.public_keys, interpolate=False) if args.public_keys else credentials()
    )
    keys = {k: values.get(k) for k in ("EXA_API_KEY", "TAVILY_API_KEY")}
    if not all(keys.values()):
        parser.error("Нужны ключи Exa и Tavily")
    report = asyncio.run(collect_public(p, {"company": p.domain.split(".")[0]}, keys))
    result = public_snapshot(p, report)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=args.output, delete=False) as f:
        json.dump(result, f, ensure_ascii=False)
    Path(f.name).replace(args.output / cache_name(p))
    print(cache_name(p), len(result["deep"]["sources"]))


if __name__ == "__main__":
    main()
