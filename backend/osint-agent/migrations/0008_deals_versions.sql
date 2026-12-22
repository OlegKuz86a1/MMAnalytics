-- Knowledge schema v0008 (задание Б B2, K2 группы «Компании и сделки» и
-- «Происхождение»). Сделки и этапы; привязка документа и фрагмента к версии;
-- отзыв документа. Additive only; прежнее чтение сохраняется.

CREATE TABLE IF NOT EXISTS deals (
  id TEXT PRIMARY KEY,               -- внутренний идентификатор сделки
  workspace_id TEXT NOT NULL,
  code TEXT NOT NULL,                -- человекочитаемый код (D-2024-11 и т.п.)
  title TEXT,
  current_stage TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (workspace_id, code)
);

CREATE TABLE IF NOT EXISTS deal_entities (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  deal_id TEXT NOT NULL REFERENCES deals(id),
  legal_entity_inn TEXT NOT NULL,    -- нормализованный ИНН
  link_kind TEXT NOT NULL DEFAULT 'explicit', -- только явная связь (K3.4)
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (deal_id, legal_entity_inn)
);
CREATE INDEX IF NOT EXISTS idx_deal_entities_inn ON deal_entities(legal_entity_inn);

CREATE TABLE IF NOT EXISTS deal_stages (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  deal_id TEXT NOT NULL REFERENCES deals(id),
  stage TEXT NOT NULL,
  valid_from TIMESTAMPTZ NOT NULL DEFAULT now(),
  valid_to TIMESTAMPTZ,
  note TEXT
);
CREATE INDEX IF NOT EXISTS idx_deal_stages_deal ON deal_stages(deal_id);

-- Привязка документа к версии и сделке; отзыв документа (K4/K5).
ALTER TABLE documents
  ADD COLUMN IF NOT EXISTS version_id TEXT,     -- analysis_versions_k.id
  ADD COLUMN IF NOT EXISTS deal_id TEXT,        -- сделки.id (только явная связь)
  ADD COLUMN IF NOT EXISTS withdrawn_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_documents_version ON documents(version_id);
CREATE INDEX IF NOT EXISTS idx_documents_deal ON documents(deal_id);
CREATE INDEX IF NOT EXISTS idx_documents_withdrawn ON documents(withdrawn_at)
  WHERE withdrawn_at IS NOT NULL;

-- Привязка фрагмента к версии (денормализовано для фильтра в SQL).
ALTER TABLE chunks
  ADD COLUMN IF NOT EXISTS version_id TEXT;
CREATE INDEX IF NOT EXISTS idx_chunks_version ON chunks(version_id);
