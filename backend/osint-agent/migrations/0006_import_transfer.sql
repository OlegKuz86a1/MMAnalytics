-- Knowledge schema v0006 (задание Б B1, K2 группа «Перенос»).
-- import_batches / import_rows / outbox. Уникальный ключ переноса:
-- (workspace_id, source_system, source_id). Отложенная индексация — outbox.
-- Additive only.

CREATE TABLE IF NOT EXISTS import_batches (
  id TEXT PRIMARY KEY,               -- идентификатор пакета (--batch)
  workspace_id TEXT NOT NULL,        -- пространство назначения
  source_system TEXT NOT NULL,       -- 'market.sqlite' и т.п.
  source_path TEXT,                  -- без персональных путей в журналах
  source_fingerprint TEXT,           -- контрольная сумма исходного файла
  actor TEXT,
  status TEXT NOT NULL DEFAULT 'open', -- open | applied | verified | rolled_back
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (workspace_id, source_system, id)
);

CREATE TABLE IF NOT EXISTS import_rows (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  batch_id TEXT NOT NULL REFERENCES import_batches(id),
  source_id TEXT NOT NULL,           -- исходный идентификатор версии
  version_no INT,
  outcome TEXT NOT NULL,             -- added | existed | conflict | quarantine | error
  quarantine_reason TEXT,
  content_hash TEXT,
  target_id UUID,                    -- ссылка на analysis_versions_k.id
  detail JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_import_rows_batch ON import_rows(batch_id);
CREATE INDEX IF NOT EXISTS idx_import_rows_outcome ON import_rows(batch_id, outcome);

-- Отложенные события индексации: версия и событие сохраняются в одной
-- транзакции (K3.7). Повтор события не создаёт дубликат.
CREATE TABLE IF NOT EXISTS outbox (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  event_type TEXT NOT NULL DEFAULT 'index_version',
  target_id UUID NOT NULL,           -- analysis_versions_k.id
  workspace_id TEXT NOT NULL,
  payload_hash TEXT NOT NULL,        -- хеш текста для индексации
  dedupe_key TEXT NOT NULL,          -- версия+хеш+модель+редакция+правила (K3.7)
  status TEXT NOT NULL DEFAULT 'queued', -- queued | done | error | cancelled
  attempts INT NOT NULL DEFAULT 0,
  last_error TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  processed_at TIMESTAMPTZ,
  UNIQUE (dedupe_key)
);
CREATE INDEX IF NOT EXISTS idx_outbox_status ON outbox(status) WHERE status = 'queued';
