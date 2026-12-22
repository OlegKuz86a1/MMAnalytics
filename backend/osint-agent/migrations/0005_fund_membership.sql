-- Knowledge schema v0005 (задание Б B1, K2 группа «Фонд, пользователь, роли»).
-- Минимум для проверки полномочий отправителя: пространство и членство.
-- Права на строку проверяются на сервере; эти таблицы — источник полномочий.
-- Additive only; ни одна существующая таблица не переписывается.

CREATE TABLE IF NOT EXISTS workspaces (
  id TEXT PRIMARY KEY,                -- стабильный идентификатор пространства фонда
  kind TEXT NOT NULL DEFAULT 'fund',  -- fund | internal | import | public
  title TEXT,
  policy_version TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS memberships (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
  actor TEXT NOT NULL,               -- служебное имя из сессии, не персональные данные
  role TEXT NOT NULL DEFAULT 'reader', -- reader | analyst | approver | exporter | service
  granted_by TEXT,
  policy_version TEXT,
  expires_at TIMESTAMPTZ,            -- срок и отзыв доступа (K2)
  revoked_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (workspace_id, actor)
);
CREATE INDEX IF NOT EXISTS idx_memberships_actor ON memberships(actor);

-- Пространство импорта создаётся явно; пустая область запрещена (K2).
INSERT INTO workspaces (id, kind, title)
VALUES ('import-quarantine', 'import', 'Карантин переноса истории')
ON CONFLICT (id) DO NOTHING;
