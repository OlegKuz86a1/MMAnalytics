"""Rebuild the public evidence index for the configured local fund. No network."""

import json
import re

from osint_agent.research.library import index
from osint_agent.research.service import library_path, root, topics


def main():
    added = seen = 0
    registry = topics()
    if not registry:
        raise SystemExit("Нет согласованных тем фонда")
    for key, topic in registry.items():
        for path in sorted((root() / key).glob("*.json")):
            if not re.fullmatch("[a-f0-9]{32}", path.stem):
                continue
            report = json.loads(path.read_text())
            if (report["id"], report["ru"], report["en"]) != (
                path.stem,
                topic.ru,
                topic.en,
            ):
                raise ValueError("Проверьте тему и номер версии")
            added += index(library_path(), report)
            seen += 1
    print(f"Проверено версий {seen}. Добавлено {added}.")


if __name__ == "__main__":
    main()
