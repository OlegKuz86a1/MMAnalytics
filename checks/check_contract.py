"""Executable exchange contract for the two agents. Only synthetic examples."""
import copy
from datetime import date
import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

root = Path(__file__).resolve().parents[1] / 'contracts'
schema = json.loads((root / 'snapshot.schema.json').read_text())
Draft202012Validator.check_schema(schema)
validator = Draft202012Validator(schema, format_checker=FormatChecker())


def validate(row):
    validator.validate(row)
    for name in ('sources','claims'):
        if len(set(d['id'] for d in row[name])) != len(row[name]):
            raise ValueError('Duplicate ID')
    ids = {x['id'] for x in row['sources']}
    for claim in row['claims']:
        if not set(claim['source_ids']) <= ids:
            raise ValueError('Unknown source')
    cutoff = date.fromisoformat(row['as_of'])
    for item in row['sources']:
        if item['published_at'] and date.fromisoformat(item['published_at']) > cutoff:
            raise ValueError('Source published after cutoff')


if __name__ == '__main__':
    data = json.loads((root / 'example.json').read_text())
    validate(data)
    for change in (lambda d:d.update(stage=None),lambda d:d.update(classification="public"),
                   lambda d:d["sources"].clear(),lambda d:d.update(as_of="2024-01-01"),
                   lambda d:d["sources"].append(d["sources"][0])):
        test = copy.deepcopy(data)
        change(test)
        try:
            validate(test)
        except (ValidationError, ValueError):
            continue
        raise AssertionError('Invalid event accepted')
    print("Контракт. Корректный пример принят, 5 некорректных отклонены.")
