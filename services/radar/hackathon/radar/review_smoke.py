"""Три настоящих API-вызова на одном сохранённом примере; не обучающий набор."""
import json
import tempfile
from pathlib import Path

from .config import Settings
from .corroborate import saved_texts
from .extract import YandexLLM
from .review_agents import review


def main():
    paths = sorted(Path('/app/samples').rglob('candidates.jsonl'))
    if not paths:
        raise RuntimeError('Нет сохранённого примера для проверки')
    source = paths[0]
    c = json.loads(source.read_text().splitlines()[0])
    llm = YandexLLM(Settings(), max_tokens=800)
    with tempfile.TemporaryDirectory(prefix='review-smoke-') as folder:
        result = review([c], c.get('area') or 'Технологии', llm, Path(folder), saved_texts(source.parent))[0]
    print(json.dumps({'model': result['model'], 'checks': result['checks'],
                      'status': result['status'], 'spent_rub': llm.spent_rub,
                      'note': 'Проверка связи и формата. Не оценка качества.'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
