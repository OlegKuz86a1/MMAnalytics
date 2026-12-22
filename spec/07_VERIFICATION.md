# 07. Проверка перед началом работ

Работайте из корня переданной папки. Для B0 достаточно проверки исходников, схемы и локальных тестов. Реальные документы, ключи и рабочая база для этого не нужны.

## Сервер MMA

```bash
python3 checks/verify_sources.py
python3 -m venv backend/osint-agent/.venv
backend/osint-agent/.venv/bin/python -m pip install -e './backend/osint-agent[dev]' jsonschema
backend/osint-agent/.venv/bin/python checks/check_contract.py
(cd backend/osint-agent && .venv/bin/python -m pytest -q tests/unit/test_research_collection.py)
```

Первая команда сравнивает перенесённые файлы с исходниками. После правок различия ожидаемы. Не восстанавливайте файлы автоматически. Проверка схемы принимает пример и отклоняет пять ошибочных вариантов.

Для полной исходной проверки нужен Docker с локальным образом pgvector/pgvector:pg16. Если образа нет, сначала загрузите его командой `docker pull pgvector/pgvector:pg16`. Запускайте без рабочего .env.

```bash
bash checks/test_pg.sh
```

Сценарий создаёт временную PostgreSQL, применяет миграции 0001–0004 и удаляет контейнер после проверки. Он запускает tests/unit, tests/knowledge и tests/integration/test_full_pipeline.py. Новые миграции и тесты Б проверяйте отдельно на одноразовой базе. Для B0 после создания тестов выполните следующую команду.

```bash
(cd backend/osint-agent && .venv/bin/python -m pytest -q tests/privacy)
```

Для подсчёта истории доступна команда `python3 checks/audit.py /путь/к/копии/market.db`. Она только читает файл. В переданном архиве реальной базы нет.

## Интерфейс и радар

```bash
(cd front && npm ci --ignore-scripts && npm test && npm run build)
(cd services/radar/tech-trend-searcher && npm ci --ignore-scripts && npm run build)
(cd prototype && mkdir -p dist && python3 build.py)
```

Радар использует собственную среду. Для B0 она не нужна. Установка может потребовать значительный объём диска.

```bash
cd services/radar
python3 -m venv .venv
.venv/bin/python -m pip install -r hackathon/requirements.txt pytest
PYTHONPATH=hackathon .venv/bin/python -m pytest -q hackathon/radar/tests
```

## Ручная проверка

Запускайте каждую команду из корня проекта в отдельном терминале. Проверьте конфигурацию по [исходному руководству](../README_MMA.md). Используйте отдельные пути данных. Указаны команды локальной разработки, доступность внешних поставщиков они не проверяют.

```bash
(cd backend/osint-agent && .venv/bin/python -m uvicorn osint_agent.main:app --host 127.0.0.1 --port 8000)
(cd front && npm run dev -- --host 127.0.0.1 --port 5174)
(cd services/radar && PYTHONPATH=hackathon .venv/bin/python -m uvicorn radar.public:app --host 127.0.0.1 --port 8015)
```

| Существующий сценарий | Маршрут |
|---|---|
| Поиск компании и карточка | GET /api/v1/companies/search и GET /api/v1/counterparties/{inn} |
| Финансы и реестры | GET /api/v1/companies/{inn}/finances и GET /api/v1/companies/{inn}/registry/{method} |
| Исследование и версии | POST и GET /api/v1/market/auto-analysis, GET /api/v1/market/auto-analysis/versions |
| Питч-дек | POST /api/v1/pitchdeck/analyses и GET /api/v1/pitchdeck/analyses/{analysis_id} |
| Знания | POST /api/v1/knowledge/search, /api/v1/knowledge/ingestions и /api/v1/knowledge/bridge/market |
| Радар, отдельный процесс | POST /api/search и GET /api/search/{job_id} |

## Исходный замер перед передачей

| Проверка | Результат |
|---|---|
| Копии исходников | 485 файлов совпали |
| Сервер MMA с временной PostgreSQL | 658 тестов прошли, включая 6 тестов нового сбора сведений |
| Интерфейс MMA | 96 прошли, сборка успешна, есть предупреждение о размере блока |
| Радар | 216 прошли, 3 пропущены из-за отсутствия прошлых запусков. Интерфейс собран |
| Макет | Собранная страница совпала с исходным образцом |

Замер использовал готовую среду Python 3.10 и дополнительные зависимости. У радара версии части библиотек отличались от закреплённых. В проверке использовались numpy 1.26.4, lightgbm 4.7 и scikit-learn 1.7.2. Чистую установку с нуля нужно подтвердить отдельно.

Внешние ответы для нового поиска имитировали. Качество реального поиска и работу моделей по этим числам оценить нельзя. Критерии проверки на реальных исследованиях приведены в [приложении 06](06_ACCEPTANCE.md).
