import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipline import dbt_adapter      # noqa: E402

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "fixtures", "dbt_manifest_min.json")


class GraphTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = dbt_adapter.load_json(FIXTURE)
        cls.graph = dbt_adapter.to_graph(cls.manifest)

    def test_filters_non_model_nodes(self):
        # 5 个 node（4 模型 + 1 测试），只留 4 个
        self.assertEqual(len(self.graph["models"]), 4)
        self.assertNotIn("not_null_stg_orders_order_id", self.graph["models"])

    def test_refs_and_sources(self):
        stg = self.graph["models"]["stg_orders"]
        self.assertEqual(stg["refs"], [])
        self.assertEqual(stg["raws"], ["raw_orders"])
        self.assertEqual(stg["layer"], "staging")

        inter = self.graph["models"]["int_order_lines"]
        self.assertEqual(sorted(inter["refs"]), ["stg_orders", "stg_products"])
        self.assertEqual(inter["layer"], "intermediate")

        mart = self.graph["models"]["mart_revenue"]
        self.assertEqual(mart["refs"], ["int_order_lines"])
        self.assertEqual(mart["layer"], "mart")

    def test_order_is_topological(self):
        seen = set()
        for name in self.graph["order"]:
            for ref in self.graph["models"][name]["refs"]:
                self.assertIn(ref, seen, "%s 应在 %s 之后" % (ref, name))
            seen.add(name)

    def test_parent_map_consistency(self):
        self.assertEqual(
            dbt_adapter.check_parent_map(self.manifest, self.graph), [])

    def test_duplicate_names_raise(self):
        broken = dbt_adapter.load_json(FIXTURE)
        broken["nodes"]["model.other.stg_orders"] = dict(
            broken["nodes"]["model.bi_demo.stg_orders"],
            unique_id="model.other.stg_orders")
        with self.assertRaises(ValueError):
            dbt_adapter.to_graph(broken)


class RunResultsTest(unittest.TestCase):
    def test_status_mapping(self):
        payload = {"results": [
            {"unique_id": "model.bi_demo.stg_orders", "status": "success",
             "execution_time": 0.4},
            {"unique_id": "model.bi_demo.stg_products", "status": "error",
             "message": "no such column: cost_price", "execution_time": 0.2},
            {"unique_id": "model.bi_demo.mart_revenue", "status": "skipped"},
            {"unique_id": "test.bi_demo.not_null", "status": "fail"},
        ]}
        results = dbt_adapter.to_run_results(payload)["results"]
        self.assertEqual(results["stg_orders"]["status"], "ok")
        self.assertEqual(results["stg_products"]["status"], "failed")
        self.assertIn("no such column", results["stg_products"]["error"])
        self.assertEqual(results["mart_revenue"]["status"], "blocked")
        self.assertNotIn("not_null", results)          # 测试结果被过滤

    def test_row_counts_from_db(self):
        tmp = tempfile.mkdtemp()
        db_path = os.path.join(tmp, "wh.db")
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE stg_orders (order_id TEXT)")
        conn.executemany("INSERT INTO stg_orders VALUES (?)",
                         [("o1",), ("o2",), ("o3",)])
        conn.commit()
        conn.close()

        payload = {"results": [
            {"unique_id": "model.bi_demo.stg_orders", "status": "success"},
            {"unique_id": "model.bi_demo.ghost", "status": "success"},
        ]}
        results = dbt_adapter.to_run_results(payload, db_path=db_path)["results"]
        self.assertEqual(results["stg_orders"]["row_count"], 3)
        self.assertEqual(results["ghost"]["row_count"], 0)   # 表不存在


if __name__ == "__main__":
    unittest.main(verbosity=2)