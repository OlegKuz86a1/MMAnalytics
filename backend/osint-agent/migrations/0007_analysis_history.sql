-- Knowledge schema v0007 (задание Б B1, K2 группа «Запуск и версии»).
-- История исследований: аддитивное расширение существующей таблицы
-- analysis_versions_k (миграция 0001). Прежнее чтение сохраняется:
-- version/status/summary_json остаются как были; перенос добавляет
-- происхождение (исходный ID, система), область, хеш и карантин.
-- Исходный пакет хранится в summary_json неизменяемым (K3.3).

ALTER TABLE analysis_versions_k
  ADD COLUMN IF NOT EXISTS workspace_id TEXT;
ALTER TABLE analysis_versions_k
  ADD COLUMN IF NOT EXISTS batch_id TEXT;         -- пакет переноса (0006)
ALTER TABLE analysis_versions_k
  ADD COLUMN IF NOT EXISTS source_system TEXT NOT NULL DEFAULT 'market.sqlite';
ALTER TABLE analysis_versions_k
  ADD COLUMN IF NOT EXISTS source_id TEXT;        -- исходный идентификатор записи
ALTER TABLE analysis_versions_k
  ADD COLUMN IF NOT EXISTS as_of DATE;
ALTER TABLE analysis_versions_k
  ADD COLUMN IF NOT EXISTS content_hash TEXT NOT NULL DEFAULT '';
ALTER TABLE analysis_versions_k
  ADD COLUMN IF NOT EXISTS evidence_count INT NOT NULL DEFAULT 0;
ALTER TABLE analysis_versions_k
  ADD COLUMN IF NOT EXISTS source_count INT NOT NULL DEFAULT 0;
ALTER TABLE analysis_versions_k
  ADD COLUMN IF NOT EXISTS quarantine_reason TEXT;
ALTER TABLE analysis_versions_k
  ADD COLUMN IF NOT EXISTS index_status TEXT NOT NULL DEFAULT 'pending';
  -- pending | queued | done | error | skipped
ALTER TABLE analysis_versions_k
  ADD COLUMN IF NOT EXISTS actor TEXT;

-- Строки без владельца (старые записи) попадают в карантин (K2); уникальность
-- и повторобезопасность обеспечивает сервис + уникальный dedupe_key outbox,
-- чтобы миграция не падала на исторических данных с коллизиями.
CREATE INDEX IF NOT EXISTS idx_avk_ws ON analysis_versions_k(workspace_id);
CREATE INDEX IF NOT EXISTS idx_avk_batch ON analysis_versions_k(batch_id);
CREATE INDEX IF NOT EXISTS idx_avk_source ON analysis_versions_k(workspace_id, source_system, source_id, version);
CREATE INDEX IF NOT EXISTS idx_avk_quarantine ON analysis_versions_k(quarantine_reason)
  WHERE quarantine_reason IS NOT NULL;
