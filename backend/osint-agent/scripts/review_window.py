"""Preview public evidence or open one manually approved short window in the UI."""

import argparse
import json
import uuid

from osint_agent.research import memo
from osint_agent.research.interpretation import packet
from osint_agent.research.review import ReviewUnavailable, approve, proof, snapshot

if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("snapshot", type=uuid.UUID)
    cli.add_argument("--approved-sha")
    cli.add_argument("--memo", action="store_true")
    args = cli.parse_args()
    report = snapshot(args.snapshot)
    sha = memo.fingerprint(report) if args.memo else proof(report)
    if not args.approved_sha:
        print(
            json.dumps(
                memo.make_sources(report) if args.memo else packet(report)[0],
                ensure_ascii=False,
                indent=2,
            )
        )
        print(sha)
    elif args.approved_sha != sha:
        cli.error("Материалы изменились. Заново проверьте выборку.")
    else:
        try:
            approve(report, analytical=args.memo)
        except ReviewUnavailable as e:
            cli.error(str(e))
        print(
            "Заключение — два вызова Qwen4 и сверка открытых ссылок."
            if args.memo
            else "Окно открыто. Обновите версию в интерфейсе. Один запрос, без автоповтора."
        )
