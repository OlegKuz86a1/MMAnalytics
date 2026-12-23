import json
import re
import unittest
from pathlib import Path


DASHBOARD = Path(__file__).resolve().parents[1] / "grafana" / "dashboard.json"
SOURCE = {"type": "grafana-postgresql-datasource", "uid": "mma-audit"}


class DashboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dashboard = json.loads(DASHBOARD.read_text(encoding="utf-8"))
        cls.panels = cls.dashboard["panels"]
        cls.queries = [panel["targets"][0]["rawSql"] for panel in cls.panels]

    def test_provisioned_layout(self):
        self.assertEqual(self.dashboard["uid"], "mma-operations")
        self.assertEqual(self.dashboard["schemaVersion"], 39)
        self.assertFalse(self.dashboard["editable"])
        self.assertEqual(self.dashboard["time"]["to"], "now")
        self.assertFalse(self.dashboard["templating"]["list"])
        self.assertEqual(len({p["id"] for p in self.panels}), len(self.panels))
        occupied = set()
        for panel in self.panels:
            with self.subTest(panel=panel["title"]):
                self.assertIn(panel["type"], {"stat", "timeseries", "table"})
                self.assertRegex(panel["title"], "[А-Яа-я]")
                self.assertTrue(panel["description"])
                grid = panel["gridPos"]
                x, y, w, h = (grid[k] for k in ("x", "y", "w", "h"))
                self.assertGreaterEqual(min(x, y), 0)
                self.assertGreater(min(w, h), 0)
                self.assertLessEqual(x + w, 24)
                cells = {(i, j) for i in range(x, x + w) for j in range(y, y + h)}
                self.assertTrue(occupied.isdisjoint(cells))
                occupied.update(cells)

    def test_queries_use_only_restricted_views_and_time_macros(self):
        views = set()
        for panel in self.panels:
            with self.subTest(panel=panel["title"]):
                self.assertEqual(panel["datasource"], SOURCE)
                self.assertEqual(len(panel["targets"]), 1)
                target = panel["targets"][0]
                self.assertEqual(target["datasource"], SOURCE)
                self.assertTrue(target["rawQuery"])
                sql = target["rawSql"]
                self.assertRegex(sql, r"^(?:SELECT|WITH) ")
                statement = re.sub(r"'[^']*'", "", sql)
                self.assertNotRegex(statement, r";|--|/\*|(?i:\b(?:INSERT|UPDATE|DELETE|ALTER|DROP|GRANT|COPY|TRUNCATE|CALL|EXECUTE|INTO)\b)")
                self.assertNotRegex(sql, r"(?i:\b(?:actor_id|source_ip|document_sha256|project_id|document_id|source_ids)\b|\bSELECT\s+(?:\w+\.)?\*)")
                relations = set(re.findall(r"(?i:\b(?:FROM|JOIN))\s+([a-zA-Z_.]+)", sql))
                aliases = set(re.findall(r"\b(\w+)\s+AS\s*\(", sql))
                views.update(relations - aliases)
                self.assertRegex(sql, r"\$__timeFilter\((?:occurred_at|first_event)\)")
                self.assertNotIn("$", re.sub(r"\$__timeFilter\((?:occurred_at|first_event)\)|\$__timeGroupAlias\(first_event, '\$__interval'\)|\$(?=')", "", sql))
                if panel["type"] == "timeseries":
                    self.assertEqual(target["format"], "time_series")
                    self.assertIn("$__timeGroupAlias(", sql)
                    self.assertIn("ORDER BY 1", sql)
                else:
                    self.assertEqual(target["format"], "table")
                if panel["type"] == "table":
                    self.assertRegex(sql, r"\bLIMIT (?:30|100|150)\b")
        self.assertEqual(views, {"observability.events", "observability.runs", "observability.findings"})

    def test_session_and_report_counts_are_not_event_counts(self):
        metrics = [p["targets"][0]["rawSql"] for p in self.panels if p["type"] == "stat"]
        self.assertEqual(sum("count(DISTINCT session_id)" in q for q in metrics), 1)
        for sql in metrics:
            if "count(DISTINCT session_id)" not in sql:
                self.assertIn("FROM observability.runs", sql)
                self.assertNotIn("observability.events", sql)
        for percentile in ("0.5", "0.95"):
            self.assertTrue(any(f"percentile_disc({percentile})" in q and "status = 'success'" in q for q in metrics))
        self.assertTrue(any("bool_or(authenticated)" in q for q in self.queries))
        self.assertTrue(any("event_type='document.upload'" in q and "status='failure'" in q for q in self.queries))
        self.assertTrue(any("edition=1" in q and "edition=2" in q and "status='success'" in q for q in self.queries))

    def test_model_timings_separate_background_and_session_calls(self):
        summaries = [q for q in self.queries if "event_type='model.call'" in q and "sum(duration_ms)" in q]
        self.assertEqual(len(summaries), 2)
        self.assertEqual(sum("session_id IS NULL" in q for q in summaries), 1)
        self.assertEqual(sum("session_id IS NOT NULL" in q for q in summaries), 1)
        for sql in summaries:
            self.assertIn("status IN ('success','failure','cancelled')", sql)
            self.assertIn("percentile_disc(0.95)", sql)
