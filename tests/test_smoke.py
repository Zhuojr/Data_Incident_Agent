
# -*- coding: utf-8 -*-
"""
冒烟测试：不联网、不调模型，2 秒内跑完。
===============================================================================
测的是"系统骨架有没有断"：
    · 12 个模型全部能物化
    · 拓扑顺序真的是拓扑顺序
    · 血缘影响面算对
    · 工具能返回数据
    · 一个完整故障场景能被诊断出来
===============================================================================
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config                     # noqa: E402
from data import seed             # noqa: E402
from pipline import lineage, runner   # noqa: E402


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        seed.build()
        cls.outcome = runner.run()
        cls.manifest = lineage.load_manifest()

    def test_all_models_materialized(self):
        self.assertEqual(len(self.outcome["order"]), 12)
        broken = [name for name, result in self.outcome["results"].items()
                  if result["status"] != "ok"]
        self.assertEqual(broken, [], "有模型没跑成功：%s" % broken)

    def test_order_is_topological(self):
        seen = set()
        for name in self.outcome["order"]:
            for ref in self.manifest["models"][name]["refs"]:
                self.assertIn(ref, seen,
                              "%s 应该排在它的依赖 %s 之后" % (name, ref))
            seen.add(name)

    def test_blast_radius(self):
        blast = lineage.downstream(self.manifest, "stg_products")
        self.assertEqual(len(blast), 5)
        self.assertIn("mart_daily_revenue", blast)
        self.assertNotIn("stg_products", blast)

    def test_tool_returns_rows(self):
        from triage import tools
        out = tools.get_sample_rows(config.DB_PATH, "stg_orders", limit=3)
        self.assertEqual(len(out["rows"]), 3)
        self.assertIn("order_id", out["columns"])


class IncidentTest(unittest.TestCase):
    def test_drop_column_is_diagnosed(self):
        from eval import cases, run_eval
        report, _elapsed, _outcome = run_eval.run_case(cases.by_id("C01"))
        self.assertEqual(report["status"], "incident")
        self.assertEqual(report["root_cause_model"], "stg_products")
        self.assertEqual(report["root_cause_event"]["table_name"],
                         "raw_products")
        self.assertEqual(report["root_cause_event"]["change_type"],
                         "drop_column")


if __name__ == "__main__":
    unittest.main(verbosity=2)