CREATE SCHEMA workspace;
REVOKE ALL ON SCHEMA workspace FROM PUBLIC;

CREATE TABLE workspace.projects (
    project_id text PRIMARY KEY,
    status text NOT NULL,
    done_slides integer NOT NULL,
    total_slides integer NOT NULL,
    error_code text,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    current_report_sha256 varchar(64),
    binding_digest varchar(64)
);

CREATE TABLE workspace.organizations (
    project_id text NOT NULL REFERENCES workspace.projects,
    company text NOT NULL,
    inn text,
    ogrn text,
    checked_on date,
    binding_digest varchar(64) NOT NULL,
    PRIMARY KEY (project_id, binding_digest)
);

CREATE TABLE workspace.report_versions (
    project_id text NOT NULL REFERENCES workspace.projects,
    version integer NOT NULL CHECK (version > 0),
    sha256 varchar(64) NOT NULL,
    size_bytes bigint NOT NULL CHECK (size_bytes > 0),
    bucket text NOT NULL,
    object_key text NOT NULL,
    PRIMARY KEY (project_id, version, sha256)
);

CREATE TABLE workspace.deals (
    deal_id text PRIMARY KEY,
    project_id text,
    name text NOT NULL,
    stage text NOT NULL,
    owner text NOT NULL,
    next_action text NOT NULL,
    revision integer NOT NULL,
    updated_at timestamptz NOT NULL
);

CREATE INDEX workspace_deals_project ON workspace.deals(project_id);

CREATE TABLE workspace.metrics (
    deal_id text NOT NULL REFERENCES workspace.deals,
    period text NOT NULL,
    indicator_key text NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (deal_id, period, indicator_key)
);

CREATE TABLE workspace.changes (
    deal_id text NOT NULL REFERENCES workspace.deals,
    revision integer NOT NULL,
    stamp timestamptz NOT NULL,
    description text NOT NULL,
    PRIMARY KEY (deal_id, revision)
);

CREATE TABLE workspace.documents (
    project_id text NOT NULL,
    document_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('pitchdeck','attachment','filing')),
    original_name text NOT NULL,
    sha256 varchar(64),
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    bucket text,
    object_key text,
    stage text,
    version integer,
    added_at timestamptz,
    removed boolean NOT NULL,
    PRIMARY KEY (project_id, document_id),
    CHECK (removed OR (sha256 IS NOT NULL AND bucket IS NOT NULL AND object_key IS NOT NULL)),
    CHECK ((kind = 'filing') OR (sha256 = document_id AND NOT removed))
);

CREATE INDEX workspace_documents_sha ON workspace.documents(sha256);
