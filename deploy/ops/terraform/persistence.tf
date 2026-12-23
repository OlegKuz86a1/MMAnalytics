variable "persistent" {
  type    = bool
  default = false
}

locals {
  db_host_port = local.public ? 15432 : (local.workspace ? 15434 : 15433)
  persistent_environment = {
    MMA_PERSISTENCE         = "true"
    SPRING_PROFILES_ACTIVE  = "persistent"
    MMA_JDBC_URL            = "jdbc:postgresql://db:5432/mma_audit"
    MMA_DB_USER             = "mma_gateway"
    MMA_DB_PASSWORD_FILE    = "/run/secrets/db_gateway"
    MMA_REDIS_HOST          = "redis"
    MMA_REDIS_PORT          = "6379"
    MMA_REDIS_PASSWORD_FILE = "/run/secrets/redis_password"
    MMA_S3_ENDPOINT         = "http://minio:9000"
    MMA_S3_ACCESS_KEY_FILE  = "/run/secrets/s3_access"
    MMA_S3_SECRET_KEY_FILE  = "/run/secrets/s3_secret"
    MMA_S3_BUCKET           = "mma-reports"
    MMA_S3_REGION           = "us-east-1"
  }
  gateway_secrets = ["db_gateway", "redis_password", "s3_access", "s3_secret"]
  store_secrets   = ["s3_admin", "s3_admin_key"]
  db_secrets      = ["db_admin", "db_gateway", "db_writer", "db_grafana"]
  all_secrets = toset(concat(
    local.gateway_secrets, local.store_secrets, local.db_secrets, ["redis_config"],
    local.workspace ? ["workspace_key", "workspace_password", "workspace_db", "workspace_hmac"] : [],
    local.registry_keys
  ))
  stateful = merge(local.common, {
    networks  = ["storage"]
    cpus      = 1
    mem_limit = "1g"
    cap_add   = ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID"]
  })
  check = {
    interval     = "3s"
    timeout      = "4s"
    retries      = 30
    start_period = "10s"
  }
  object_image = "mma-expert-storage:${var.release}"
  databases = {
    db = merge(local.stateful, {
      image    = "pgvector/pgvector:pg16"
      networks = concat(["storage", "localdb"], local.workspace ? ["audit"] : [])
      ports    = ["127.0.0.1:${local.db_host_port}:5432"]
      tmpfs    = concat(local.common.tmpfs, ["/var/run/postgresql:mode=3777,size=16m,noexec,nosuid"])
      environment = {
        POSTGRES_USER          = "postgres"
        POSTGRES_DB            = "mma_audit"
        POSTGRES_PASSWORD_FILE = "/run/secrets/db_admin"
        POSTGRES_INITDB_ARGS   = "--auth-host=scram-sha-256"
      }
      secrets     = local.db_secrets
      volumes     = ["db_data:/var/lib/postgresql/data", "./init.sql:/docker-entrypoint-initdb.d/10-access.sql:ro"]
      healthcheck = merge(local.check, { test = ["CMD", "pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-d", "mma_audit"] })
    })
    redis = merge(local.stateful, {
      image       = "redis:7.4-alpine"
      command     = ["redis-server", "/run/secrets/redis_config"]
      volumes     = ["redis_data:/data"]
      secrets     = ["redis_config"]
      mem_limit   = "512m"
      healthcheck = merge(local.check, { test = ["CMD-SHELL", "redis-cli ping | grep -q '^NOAUTH'"] })
    })
    minio = merge(local.common, {
      image       = local.object_image
      pull_policy = "never"
      networks    = ["storage"]
      volumes     = ["object_data:/data"]
      secrets     = local.store_secrets
      entrypoint  = ["/bin/sh", "-ec"]
      command     = ["export MINIO_ROOT_USER=$$(cat /run/secrets/s3_admin) MINIO_ROOT_PASSWORD=$$(cat /run/secrets/s3_admin_key); exec minio server /data --address :9000 --quiet"]
      environment = { MINIO_BROWSER = "off", MINIO_REGION_NAME = "us-east-1" }
      cpus        = 2
      mem_limit   = "2g"
    })
    provision = merge(local.common, {
      image       = local.object_image
      pull_policy = "never"
      restart     = "no"
      networks    = ["storage"]
      depends_on  = ["minio"]
      secrets     = concat(local.store_secrets, ["s3_access", "s3_secret"])
      entrypoint  = ["/usr/local/bin/provision"]
      cpus        = 0.5
      mem_limit   = "256m"
    })
  }
}

resource "local_file" "init" {
  count           = var.persistent ? 1 : 0
  filename        = "${path.root}/init.sql"
  file_permission = "0644"
  content         = <<-SQL
    CREATE EXTENSION IF NOT EXISTS vector;
    REVOKE ALL ON DATABASE mma_audit FROM PUBLIC;
    REVOKE CREATE ON SCHEMA public FROM PUBLIC;
    CREATE ROLE mma_event_writer NOLOGIN;
    DO $init$
    BEGIN
        EXECUTE format('CREATE ROLE mma_gateway LOGIN PASSWORD %L', trim(pg_read_file('/run/secrets/db_gateway')));
        EXECUTE format('CREATE ROLE mma_writer LOGIN PASSWORD %L', trim(pg_read_file('/run/secrets/db_writer')));
    END;
    $init$;
    GRANT mma_event_writer TO mma_writer;
    GRANT CONNECT ON DATABASE mma_audit TO mma_gateway, mma_writer;
    GRANT USAGE, CREATE ON SCHEMA public TO mma_gateway;
    GRANT USAGE ON SCHEMA public TO mma_event_writer;
  SQL
}
