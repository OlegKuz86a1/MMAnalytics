import json
import re
import unittest
from pathlib import Path


FILE = Path(__file__).resolve().parents[1] / "grafana" / "gpu.json"
SOURCE = {"type": "prometheus", "uid": "mma-prometheus"}
UP = 'min(up{job="gpu"})'


class GpuDashboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dashboard = json.loads(FILE.read_text(encoding="utf-8"))
        cls.panels = cls.dashboard["panels"]

    def test_identity_refresh_and_layout(self):
        self.assertEqual(self.dashboard["uid"], "mma-gpu")
        self.assertEqual(self.dashboard["schemaVersion"], 39)
        self.assertEqual(self.dashboard["time"], {"from": "now-1h", "to": "now"})
        self.assertEqual(self.dashboard["refresh"], "15s")
        self.assertFalse(self.dashboard["editable"])
        self.assertFalse(self.dashboard["templating"]["list"])
        self.assertEqual(len({p["id"] for p in self.panels}), len(self.panels))
        occupied = set()
        for panel in self.panels:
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

    def test_only_one_gpu_job_and_no_host_labels(self):
        expected = {
            "utilization_percent": "percent",
            "memory_busy_percent": "percent",
            "memory_used_bytes": "bytes",
            "memory_total_bytes": "bytes",
            "temperature_celsius": "celsius",
            "power_watts": "watt",
            "power_limit_watts": "watt",
            "fan_percent": "percent",
        }
        seen = {}
        for panel in self.panels:
            self.assertIn(panel["type"], ("stat", "timeseries"))
            self.assertEqual(panel["datasource"], SOURCE)
            self.assertEqual(panel["interval"], "15s")
            self.assertTrue(panel["targets"])
            for target in panel["targets"]:
                self.assertEqual(target["datasource"], SOURCE)
                self.assertEqual(target["instant"], panel["type"] == "stat")
                self.assertEqual(target["range"], panel["type"] == "timeseries")
                self.assertNotRegex(target["legendFormat"], r"[{}$]")
                expr = target["expr"]
                self.assertNotRegex(expr, r"(?i)instance|host|address|\$|https?://|\bby\s*\(")
                if expr == UP:
                    continue
                self.assertTrue(expr.endswith(f" and on() ({UP} == 1)"))
                names = re.findall(r'max\(mma_gpu_([a-z_]+)\{job="gpu"\}\)', expr)
                self.assertTrue(names)
                self.assertEqual(len(names), expr.count("mma_gpu_"))
                if panel["type"] == "timeseries":
                    for name in names:
                        seen[name] = panel["fieldConfig"]["defaults"]["unit"]
                    self.assertFalse(panel["fieldConfig"]["defaults"]["custom"]["spanNulls"])
        self.assertEqual(seen, expected)

    def test_availability_and_vram_occupancy(self):
        stats = {p["targets"][0]["expr"]: p for p in self.panels if p["type"] == "stat"}
        maps = stats[UP]["fieldConfig"]["defaults"]["mappings"][0]["options"]
        self.assertEqual(maps["0"]["text"], "Нет связи")
        self.assertEqual(maps["1"]["text"], "Доступен")
        ratio = [expr for expr in stats if "memory_used_bytes" in expr]
        self.assertEqual(len(ratio), 1)
        self.assertIn('100 * max(mma_gpu_memory_used_bytes{job="gpu"})', ratio[0])
        self.assertIn('/ (max(mma_gpu_memory_total_bytes{job="gpu"}) > 0)', ratio[0])
        self.assertNotIn("busy", ratio[0])
        self.assertEqual(stats[ratio[0]]["fieldConfig"]["defaults"]["unit"], "percent")
