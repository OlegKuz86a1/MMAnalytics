import importlib.util
import io
import json
import os
import sqlite3
import sys
import unittest
from contextlib import ExitStack, closing, redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/archive_workspace.py"
spec = importlib.util.spec_from_file_location("archive_workspace", SCRIPT)
archive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(archive)

STAMP = "2026-01-02T03:04:05Z"


class Snapshot(unittest.TestCase):
    def setUp(self):
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        self.root = Path(contexts.enter_context(TemporaryDirectory())).resolve()
        self.project, self.deal, self.file = (str(uuid4()) for _ in range(3))
        self.folder = self.root / self.project
        self.folder.mkdir()
        (self.folder / "deck.pdf").write_bytes(b"synthetic-original")
        self.extra = b"synthetic-extra"
        self.sha = archive.digest(self.extra)
        self.attachment = self.folder / (self.sha + ".xlsx")
        self.attachment.write_bytes(self.extra)
        (self.folder / "extra.json").write_text(
            json.dumps(
                [{"name": "SensitiveExample.xlsx", "sha": self.sha, "size": len(self.extra)}]
            )
        )
        (self.folder / "summary-v1.json").write_bytes(b'{"version":1}')
        for name in ("summary-v2.json", "summary.json"):
            (self.folder / name).write_bytes(b'{"version":2}')
        verification = dict(company="Example", digest=archive.digest(b"[[], [], []]"))
        (self.folder / "verification.json").write_text(json.dumps(verification))
        with closing(sqlite3.connect(self.root / "pitchdeck.db")) as db, db:
            db.execute(
                "CREATE TABLE analyses(id,filename,status,done_slides,total_slides,"
                "error_code,created_at,updated_at,result_json)"
            )
            db.execute(
                "INSERT INTO analyses VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    self.project,
                    "SensitiveExample.pdf",
                    "done",
                    2,
                    2,
                    None,
                    STAMP,
                    STAMP,
                    '{"slides":[],"facts":[],"insights":[]}',
                ),
            )
        with closing(sqlite3.connect(self.root / "deals.sqlite3")) as db, db:
            db.executescript("""
                CREATE TABLE deals(id,project_id,name,stage,owner,next_action,revision,updated);
                CREATE TABLE changes(deal_id,revision,stamp,description);
                CREATE TABLE metrics(deal_id,period,indicator_key,payload);
                CREATE TABLE blobs(deal_id,sha,data);
                CREATE TABLE filings(id,deal_id,stage,name,version,sha,size,added,removed);
            """)
            db.execute(
                "INSERT INTO deals VALUES (?,?,?,?,?,?,?,?)",
                (self.deal, self.project, "Example", "review", "ExampleOwner", "", 1, STAMP),
            )
            db.execute("INSERT INTO changes VALUES (?,?,?,?)", (self.deal, 1, STAMP, "Example"))
            db.execute(
                "INSERT INTO metrics VALUES (?,?,?,?)",
                (self.deal, "2026-Q1", "metric", '{"actual":"10"}'),
            )
            db.execute("INSERT INTO blobs VALUES (?,?,?)", (self.deal, self.sha, self.extra))
            db.execute(
                "INSERT INTO filings VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    self.file,
                    self.deal,
                    "review",
                    "SensitiveExample.xlsx",
                    1,
                    self.sha,
                    len(self.extra),
                    STAMP,
                    0,
                ),
            )
        contexts.enter_context(patch.dict(os.environ, {"PITCHDECK_DATA_DIR": str(self.root)}))

    def fingerprint(self):
        return {file: file.read_bytes() for file in self.root.rglob("*") if file.is_file()}

    def test_default_is_readonly_no_network_or_names(self):
        before = self.fingerprint()
        output = io.StringIO()
        with (
            patch.object(sys, "argv", [str(SCRIPT)]),
            redirect_stdout(output),
            patch.object(archive, "archive_bucket", side_effect=AssertionError),
        ):
            self.assertEqual(archive.main(), 0)
        self.assertNotIn("SensitiveExample", output.getvalue())
        self.assertEqual(
            json.loads(output.getvalue()),
            {
                "mode": "dry-run",
                "counts": {
                    "projects": 1,
                    "organizations": 1,
                    "documents": 3,
                    "report_versions": 2,
                    "objects": 4,
                    "changes": 1,
                    "metrics": 1,
                    "deals": 1,
                },
            },
        )
        self.assertEqual(before, self.fingerprint())

    def test_invalid_extra_hash_fails_without_exposing_name(self):
        self.attachment.write_bytes(b"invalid")
        output = io.StringIO()
        with patch.object(sys, "argv", [str(SCRIPT)]), redirect_stderr(output):
            self.assertEqual(archive.main(), 1)
        self.assertEqual(output.getvalue(), "Archive failed (ValueError)\n")

    def test_unbound_organization_is_skipped(self):
        (self.folder / "verification.json").write_text('{"company":"Example","digest":"X"}')
        counts = archive.run(False)
        self.assertEqual(counts["organizations"], 0)
        self.assertEqual(counts["unbound_organizations"], 1)

    def test_symlink_or_wal_snapshot_is_rejected(self):
        (self.root / "deals.sqlite3-wal").touch()
        with self.assertRaises(ValueError):
            archive.run(False)
        (self.root / "deals.sqlite3-wal").unlink()
        deck = self.folder / "deck.pdf"
        deck.unlink()
        deck.symlink_to(self.attachment)
        with self.assertRaises(ValueError):
            archive.run(False)

    @unittest.skipUnless(os.getenv("MMA_ARCHIVE_TEST") == "1", "Requires disposable DB and Moto")
    def test_postgres_moto(self):
        import psycopg

        endpoint = os.environ["MMA_WORKSPACE_S3_ENDPOINT"]
        bucket = os.environ["MMA_WORKSPACE_S3_BUCKET"]
        dsn = os.environ["MMA_WORKSPACE_DATABASE_URL"]
        self.assertEqual(dsn, "dbname=mma_archivetest")
        self.assertEqual(os.environ["PGHOST"], "127.0.0.1")
        self.assertTrue(endpoint.startswith("http://127.0.0.1:"))
        self.assertEqual(bucket, "mma-archive-synthetic-test")
        before = self.fingerprint()
        with (
            closing(archive.archive_bucket(endpoint, bucket)) as client,
            psycopg.connect(dsn) as db,
        ):
            self.assertEqual(db.info.dbname, "mma_archivetest")
            dry = archive.run(False)
            self.assertEqual(archive.run(True), dry)
            self.assertEqual(archive.run(True), dry)
            self.assertEqual(before, self.fingerprint())
            groups = db.execute(
                "SELECT kind,document_id,original_name,object_key "
                "FROM workspace.documents WHERE project_id IN (%s,%s)",
                (self.deal, self.project),
            ).fetchall()
            self.assertEqual(len(groups), 3)
            for kind, doc, name, key in groups:
                self.assertIn("SensitiveExample", name)
                self.assertNotIn("SensitiveExample", key)
                if kind != "pitchdeck":
                    self.assertEqual(doc, self.file if kind == "filing" else self.sha)
                    self.assertEqual(
                        client.get_object(Bucket=bucket, Key=key)["Body"].read(), self.extra
                    )
            rows = db.execute(
                "SELECT r.version, d.owner, o.company, m.payload->>'actual' "
                "FROM workspace.report_versions r "
                "JOIN workspace.organizations o ON r.project_id=o.project_id "
                "JOIN workspace.deals d ON d.project_id=r.project_id "
                "JOIN workspace.metrics m USING(deal_id) "
                "WHERE r.project_id=%s ORDER BY r.version",
                (self.project,),
            ).fetchall()
            self.assertEqual(
                rows, [(1, "ExampleOwner", "Example", "10"), (2, "ExampleOwner", "Example", "10")]
            )
            with closing(sqlite3.connect(self.root / "deals.sqlite3")) as src, src:
                src.execute("UPDATE filings SET sha=NULL,removed=1")
            archive.run(True)
            self.assertEqual(
                db.execute(
                    "SELECT removed FROM workspace.documents "
                    "WHERE project_id=%s AND document_id=%s",
                    (self.deal, self.file),
                ).fetchone(),
                (True,),
            )


if __name__ == "__main__":
    unittest.main()
