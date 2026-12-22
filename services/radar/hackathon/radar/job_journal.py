"""Постоянный журнал выданных результатов. Секреты запросов HTTP сюда не попадают."""
import json
import re
from pathlib import Path

from .ledger import _atomic_write


def save(root: Path, job: dict):
    identity = job.get('id', '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', identity):
        raise ValueError('Некорректный идентификатор выдачи')
    visible = {k: v for k, v in job.items() if not k.startswith('_') and k != 'trace'}
    _atomic_write(root / 'request-journal' / (identity + '.json'), visible)


def load(root: Path, identity: str):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', identity):
        return None
    try:
        return json.loads((root / 'request-journal' / (identity + '.json')).read_text())
    except (OSError, ValueError):
        return None


def history(root: Path):
    rows = []
    for path in (root / 'request-journal').glob('*.json'):
        job = load(root, path.stem)
        if job:
            rows.append({k: job.get(k) for k in (
                'id', 'query', 'status', 'started', 'finished', 'run_id',
                'cached', 'cards_from_cache', 'cost_rub', 'elapsed_seconds')})
            rows[-1]['cards'] = len(job.get('trends', []))
    return sorted(rows, key=lambda r: r.get('started') or '', reverse=True)
