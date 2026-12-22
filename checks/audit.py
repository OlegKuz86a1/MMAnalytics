"""Read-only inventory of legacy market.db. Prints aggregate counters only."""
from pathlib import Path
import argparse
import collections
import hashlib
import json
import sqlite3


def inventory(path: Path):
    uri = path.resolve(strict=True).as_uri() + '?mode=ro'
    conn = sqlite3.connect(uri, uri=True)
    by_status, metrics = collections.Counter(), collections.Counter()
    inns, ids = set(), set()
    fingerprints = []
    try:
        conn.execute('PRAGMA query_only=ON')
        conn.execute('BEGIN')
        if conn.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise ValueError('Повреждение базы. Используйте резервную копию.')
        for key, inn, ver, status, raw, created in conn.execute(
            'SELECT id,legal_entity_inn,version,status,summary_json,created_at '
            'FROM analysis_versions ORDER BY id'
        ):
            metrics['versions'] += 1
            by_status[status] += 1
            if inn:
                inns.add(inn)
            if not key or key in ids:
                metrics['bad_ids'] += 1
            ids.add(key)
            fingerprints.append(hashlib.sha256(json.dumps(
                [key, inn, ver, status, raw, created], ensure_ascii=False
            ).encode()).hexdigest())
            try:
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    raise ValueError()
            except (TypeError, ValueError):
                metrics['bad_payloads'] += 1
                continue
            if payload.get('legal_entity_inn') and str(payload['legal_entity_inn']) != str(inn):
                metrics['inn_conflicts'] += 1
            report = payload.get('analytical_report')
            if isinstance(report, dict) and report:
                metrics['with_report'] += 1
                sections = report.get('sections')
                if isinstance(sections, dict) and any(sections.values()):
                    metrics['with_sections'] += 1
                if (isinstance(report.get('company'), dict) and report['company'].get('inn')
                        and str(report['company']['inn']) != str(inn)):
                    metrics['report_inn_conflicts'] += 1
            if payload.get('evidence_refs'):
                metrics['with_refs'] += 1
            if payload.get('report_html'):
                metrics['with_html'] += 1
        return dict(metrics, distinct_inns=len(inns), by_status=dict(by_status),
                    rows_sha256=hashlib.sha256(''.join(fingerprints).encode()).hexdigest())
    finally:
        conn.close()


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('sqlite', type=Path)
    result = inventory(ap.parse_args().sqlite)
    print(json.dumps(result, indent=2, sort_keys=True))
    raise SystemExit(2 if any(result.get(x) for x in
                     ('bad_ids','bad_payloads','inn_conflicts','report_inn_conflicts')) else 0)

