#!/usr/bin/env bash
# Compare the actual files, including uncommitted changes. Never inspect project data or secrets.
set -euo pipefail
source "$(dirname "$0")/model-target.sh"
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -f -- "$work/manifest.py" "$work/current" "$work/remote"; rmdir "$work"' EXIT
cat > "$work/manifest.py" <<'PY'
import hashlib
import sys
from pathlib import Path


def emit(base, client):
    if not (base / "pitchdeck/orchestrator.py").is_file() or not (client / "index.html").is_file():
        raise SystemExit("Отсутствует серверный код или сборка интерфейса")
    for root, group in [(base, "backend"), (client, "front")]:
        for p in sorted(root.rglob("*")):
            if p.is_symlink() or "__pycache__" in p.parts or not p.is_file():
                continue
            if root == base and p.suffix not in {".json", ".txt", ".py", ".sql", ".pem", ".yaml", ".md"}:
                continue
            print(group + "/" + p.relative_to(root).as_posix(), hashlib.sha256(p.read_bytes()).hexdigest())


if sys.argv[1] == "local":
    emit(Path("backend/osint-agent/src/osint_agent"), Path("front/dist-home"))
else:
    for folder in ("mma-harness/mma2", "mma-portal/site"):
        root = Path.home() / "apps" / folder
        print("==", folder)
        emit(root / "src/osint_agent", root / "front")
PY
python3 "$work/manifest.py" local > "$work/current"
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=8 "$MMA_APP_SSH" python3 - remote \
  < "$work/manifest.py" > "$work/remote"
python3 - "$work/current" "$work/remote" <<'PY'
import sys
from pathlib import Path


def files(lines):
    return dict(row.rsplit(" ", 1) for row in lines.splitlines() if row)


expected = files(Path(sys.argv[1]).read_text())
servers = Path(sys.argv[2]).read_text().split("== ")[1:]
ok = len(servers) == 2
for server in servers:
    title, _, lines = server.partition("\n")
    actual = files(lines)
    changed = {k for k, v in expected.items() if actual.get(k) != v}
    # Support open tabs that still use a previous build's hashed assets.
    changed.update(k for k in actual.keys() - expected.keys() if not k.startswith("front/assets/"))
    print(f"{title} · проверено файлов {len(expected)} · расхождений {len(changed)}")
    if changed:
        print(*sorted(changed)[:25], sep="\n")
        ok = False
sys.exit(0 if ok else 1)
PY
