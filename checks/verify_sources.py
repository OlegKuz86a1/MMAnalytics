"""Verify original transfer against the inventory, without access to donor folders."""
import csv
import hashlib
from pathlib import Path

root = Path(__file__).resolve().parents[1]
with (root/'spec/sources.tsv').open(encoding='utf-8') as file:
    rows = list(csv.DictReader(file, delimiter='\t'))
changed = []
for r in rows:
    p = (root / r['to']).resolve()
    if not (p.is_relative_to(root) and p.is_file() and
            hashlib.sha256(p.read_bytes()).hexdigest() == r['sha256']):
        changed.append(r['to'])
print('Проверено', len(rows), 'Отличий',len(changed))
for item in changed:
    print(item)
raise SystemExit(1 if changed or not rows else 0)
