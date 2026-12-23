import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from collections import Counter
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID


def require(condition):
    if not condition:
        raise ValueError("Invalid snapshot or target")


def identifier(value):
    require(str(UUID(value)) == value)
    return value


def digest(body):
    return hashlib.sha256(body).hexdigest()


def read(path):
    require(path.is_file() and not path.is_symlink())
    return path.read_bytes()


@contextmanager
def source(file):
    require(file.is_file() and not file.is_symlink())
    for suffix in ("-wal", "-journal", "-shm"):
        require(not file.with_name(file.name + suffix).exists())
    with closing(sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        yield db


def archive_bucket(endpoint, bucket):
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError

    address = urlsplit(endpoint)
    require(address.hostname and not address.username and not address.password)
    require(not address.query and not address.fragment and address.path in ("", "/"))
    require(
        address.scheme == "https"
        or (address.scheme == "http" and address.hostname in {"localhost", "127.0.0.1", "::1"})
    )
    require(re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket))
    key = os.environ["MMA_WORKSPACE_S3_ACCESS_KEY"]
    secret = os.environ["MMA_WORKSPACE_S3_SECRET_KEY"]
    require(key and secret)
    s3 = boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name="us-east-1",
        aws_access_key_id=key,
        aws_secret_access_key=secret,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=5,
            read_timeout=60,
            proxies={},
            retries={"max_attempts": 2},
        ),
    )
    try:
        policy = json.loads(s3.get_bucket_policy(Bucket=bucket)["Policy"])
    except ClientError as error:
        if error.response["Error"]["Code"] != "NoSuchBucketPolicy":
            raise
    else:
        for rule in policy["Statement"]:
            require(
                rule["Effect"] == "Deny"
                or ("Principal" in rule and "*" not in json.dumps(rule["Principal"]))
            )
    for grant in s3.get_bucket_acl(Bucket=bucket)["Grants"]:
        require(grant["Grantee"]["Type"] != "Group")
    return s3


def put(s3, bucket, key, content, sha):
    from botocore.exceptions import ClientError

    try:
        s3.put_object(Bucket=bucket, Key=key, Body=content, IfNoneMatch="*")
    except ClientError as error:
        if error.response["Error"]["Code"] not in {"PreconditionFailed", "412"}:
            raise
    with closing(s3.get_object(Bucket=bucket, Key=key)["Body"]) as body:
        require(digest(body.read(len(content) + 1)) == sha)


class Archive:
    def __init__(self, db=None, s3=None, bucket=None):
        self.db = db
        self.s3 = s3
        self.bucket = bucket
        self.counts = Counter()
        self.stored = set()

    def save(self, table, keys, **fields):
        self.counts[table] += 1
        if self.db is None:
            return

        from psycopg import sql

        names = [sql.Identifier(column) for column in fields]
        updates = [sql.Identifier(column) for column in fields if column not in keys]
        join = sql.SQL(", ").join
        query = sql.SQL(
            "INSERT INTO workspace.{} AS t ({}) VALUES ({}) ON CONFLICT ({}) "
            "DO UPDATE SET {} WHERE ({}) IS DISTINCT FROM ({})"
        ).format(
            sql.Identifier(table),
            join(names),
            join(sql.Placeholder() for _ in names),
            join(map(sql.Identifier, keys)),
            join(sql.SQL("{0} = EXCLUDED.{0}").format(x) for x in updates),
            join(sql.SQL("t.{}").format(x) for x in updates),
            join(sql.SQL("EXCLUDED.{}").format(x) for x in updates),
        )
        self.db.execute(query, tuple(fields.values()))

    def store(self, content, expected=None, size=None):
        sha = digest(content)
        require(expected is None or expected == sha)
        require(size is None or size == len(content))
        key = f"workspace/sha256/{sha[:2]}/{sha}"
        if key not in self.stored:
            if self.db is not None:
                put(self.s3, self.bucket, key, content, sha)
            self.stored.add(key)
            self.counts["objects"] += 1
        return dict(sha256=sha, size_bytes=len(content), bucket=self.bucket, object_key=key)

    def reports(self, folder, project_id, current):
        reports = list(folder.glob("summary-v*.json"))
        if current is not None:
            reports.append(folder / "summary.json")
        seen = set()
        for path in reports:
            content = current if path.name == "summary.json" else read(path)
            version = json.loads(content)["version"]
            require(type(version) is int and version > 0)
            require(path.name in {"summary.json", f"summary-v{version}.json"})
            if digest(content) not in seen:
                self.save(
                    "report_versions",
                    ("project_id", "version", "sha256"),
                    project_id=project_id,
                    version=version,
                    **self.store(content),
                )
                seen.add(digest(content))

    def organization(self, folder, result):
        path = folder / "verification.json"
        if not path.exists() or not result:
            return
        stored = json.loads(read(path))
        fields = json.loads(result)
        binding = [fields.get(k) for k in ("slides", "facts", "insights")]
        stamp = digest(json.dumps(binding, sort_keys=True).encode())
        if not stored.get("company") or stored.get("digest") != stamp:
            self.counts["unbound_organizations"] += 1
            return
        return dict(
            company=stored["company"],
            inn=(stored.get("profile") or {}).get("inn"),
            ogrn=stored.get("ogrn"),
            checked_on=stored.get("checked"),
            binding_digest=stamp,
        )

    def projects(self, root, src):
        for row in src.execute("SELECT * FROM analyses"):
            project = identifier(row["id"])
            folder = root / project
            require(folder.is_dir() and not folder.is_symlink())
            summary = folder / "summary.json"
            current = read(summary) if summary.exists() else None
            identity = self.organization(folder, row["result_json"])
            self.save(
                "projects",
                ("project_id",),
                project_id=project,
                status=row["status"],
                done_slides=row["done_slides"],
                total_slides=row["total_slides"],
                error_code=row["error_code"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                current_report_sha256=digest(current) if current is not None else None,
                binding_digest=identity["binding_digest"] if identity else None,
            )
            if identity:
                self.save(
                    "organizations",
                    ("project_id", "binding_digest"),
                    project_id=project,
                    **identity,
                )
            extras = folder / "extra.json"
            docs = [{"name": row["filename"]}]
            if extras.exists():
                docs.extend(json.loads(read(extras)))
            for index, doc in enumerate(docs):
                stem = doc["sha"] if index else "deck"
                require(not index or re.fullmatch(r"[0-9a-f]{64}", stem))
                suffix = Path(doc["name"]).suffix.lower()
                require(suffix in {".docx", ".pptx", ".pdf", ".xlsx"})
                data = self.store(read(folder / (stem + suffix)), doc.get("sha"), doc.get("size"))
                self.save(
                    "documents",
                    ("project_id", "document_id"),
                    project_id=project,
                    document_id=data["sha256"],
                    kind="attachment" if index else "pitchdeck",
                    original_name=doc["name"],
                    removed=False,
                    **data,
                )
            self.reports(folder, project, current)

    def deals(self, src):
        for row in src.execute("SELECT * FROM deals"):
            self.save(
                "deals",
                ("deal_id",),
                deal_id=identifier(row["id"]),
                project_id=row["project_id"],
                name=row["name"],
                stage=row["stage"],
                owner=row["owner"],
                next_action=row["next_action"],
                revision=row["revision"],
                updated_at=row["updated"],
            )
        for row in src.execute("SELECT deal_id,revision,stamp,description FROM changes"):
            self.save("changes", ("deal_id", "revision"), **dict(row))
        for row in src.execute("SELECT deal_id,period,indicator_key,payload FROM metrics"):
            json.loads(row["payload"])
            self.save("metrics", ("deal_id", "period", "indicator_key"), **dict(row))
        rows = src.execute("SELECT f.*,b.data FROM filings f LEFT JOIN blobs b USING(deal_id,sha)")
        for row in rows:
            data = dict(size_bytes=row["size"])
            if not row["removed"]:
                require(row["sha"] and row["data"] is not None)
                data = self.store(row["data"], row["sha"], row["size"])
            self.save(
                "documents",
                ("project_id", "document_id"),
                project_id=row["deal_id"],
                document_id=identifier(row["id"]),
                kind="filing",
                original_name=row["name"],
                stage=row["stage"],
                version=row["version"],
                added_at=row["added"],
                removed=bool(row["removed"]),
                **data,
            )


def sync(root, target):
    require(root.is_absolute() and root.is_dir() and root.resolve() == root)
    found = False
    for name in ("pitchdeck.db", "deals.sqlite3"):
        path = root / name
        if path.exists():
            found = True
            with source(path) as src:
                if name == "pitchdeck.db":
                    target.projects(root, src)
                else:
                    target.deals(src)
    require(found)
    return target.counts


def run(apply):
    root = Path(os.environ["PITCHDECK_DATA_DIR"])
    if not apply:
        return sync(root, Archive())

    import psycopg

    bucket = os.environ["MMA_WORKSPACE_S3_BUCKET"]
    dsn = os.environ["MMA_WORKSPACE_DATABASE_URL"]
    require(dsn)
    params = psycopg.conninfo.conninfo_to_dict(dsn)
    host = params.get("host", os.environ.get("PGHOST", ""))
    mode = params.get("sslmode", os.environ.get("PGSSLMODE", ""))
    require("service" not in params and not os.getenv("PGSERVICE"))
    require("hostaddr" not in params and not os.getenv("PGHOSTADDR"))
    require(
        host in {"", "localhost", "127.0.0.1", "::1"}
        or host.startswith("/")
        or mode == "verify-full"
    )
    with psycopg.connect(dsn, connect_timeout=5) as db:
        require(db.execute("SELECT pg_try_advisory_xact_lock(608012347)").fetchone()[0])
        db.execute("SELECT project_id,binding_digest FROM workspace.projects LIMIT 0")
        require(db.execute("SELECT to_regclass('public.audit_events') IS NULL").fetchone()[0])
        with closing(archive_bucket(os.environ["MMA_WORKSPACE_S3_ENDPOINT"], bucket)) as s3:
            return sync(root, Archive(db, s3, bucket))


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        counts = run(args.apply)
    except Exception as error:
        print(f"Archive failed ({type(error).__name__})", file=sys.stderr)
        return 1
    print(json.dumps({"mode": "apply" if args.apply else "dry-run", "counts": counts}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
