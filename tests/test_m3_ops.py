"""M3 的离线测试：去重、审批、幂等执行。"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from action import approval, executor, policy     # noqa: E402
from incidents import store                        # noqa: E402

REPORT = {
    "status": "incident",
    "root_cause_model": "stg_products",
    "root_cause_event": {"table_name": "raw_products",
                         "change_type": "drop_column"},
    "confidence": "high",
    "blast_radius": ["int_order_lines"],
    "action": "回滚并重跑",
    "evidence": ["no such column: cost_price"],
}


class OpsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.ops_db = os.path.join(self.tmp, "ops.db")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------------- 去重 ----------------
    def test_dedupe_same_fingerprint(self):
        first = store.record_incident(REPORT, db_path=self.ops_db)
        second = store.record_incident(REPORT, db_path=self.ops_db)
        self.assertFalse(first["deduped"])
        self.assertTrue(second["deduped"])
        self.assertEqual(first["incident"]["incident_id"],
                         second["incident"]["incident_id"])
        self.assertEqual(second["incident"]["alert_count"], 2)

    def test_different_change_type_is_new_incident(self):
        other = dict(REPORT, root_cause_event={"table_name": "raw_orders",
                                               "change_type": "truncate"})
        store.record_incident(REPORT, db_path=self.ops_db)
        result = store.record_incident(other, db_path=self.ops_db)
        self.assertFalse(result["deduped"])

    # ---------------- 审批 ----------------
    def test_execute_requires_approval(self):
        incident = store.record_incident(REPORT, db_path=self.ops_db)["incident"]
        action = policy.propose(REPORT)
        apr = approval.request(incident["incident_id"], action["action_key"],
                               db_path=self.ops_db)
        with self.assertRaises(executor.ExecutionError):
            executor.execute(incident["incident_id"], apr["approval_id"],
                             ops_db=self.ops_db)

    def test_approval_is_single_use(self):
        incident = store.record_incident(REPORT, db_path=self.ops_db)["incident"]
        apr = approval.request(incident["incident_id"],
                               "restore_rerun:stg_products",
                               db_path=self.ops_db)
        approval.decide(apr["approval_id"], True, db_path=self.ops_db)
        approval.consume(apr["approval_id"], db_path=self.ops_db)
        with self.assertRaises(approval.ApprovalError):
            approval.consume(apr["approval_id"], db_path=self.ops_db)

    def test_expired_approval_cannot_consume(self):
        incident = store.record_incident(REPORT, db_path=self.ops_db)["incident"]
        apr = approval.request(incident["incident_id"],
                               "restore_rerun:stg_products",
                               ttl_minutes=0, db_path=self.ops_db)
        approval.decide(apr["approval_id"], True, db_path=self.ops_db)
        with self.assertRaises(approval.ApprovalError):
            approval.consume(apr["approval_id"], db_path=self.ops_db)

    # ---------------- 幂等执行 ----------------
    def test_execute_is_idempotent(self):
        incident = store.record_incident(REPORT, db_path=self.ops_db)["incident"]
        apr = approval.request(incident["incident_id"],
                               "restore_rerun:stg_products",
                               db_path=self.ops_db)
        approval.decide(apr["approval_id"], True, db_path=self.ops_db)

        first = executor.execute(incident["incident_id"], apr["approval_id"],
                                 ops_db=self.ops_db)
        second = executor.execute(incident["incident_id"], apr["approval_id"],
                                  ops_db=self.ops_db)

        self.assertFalse(first["idempotent_replay"])
        self.assertTrue(second["idempotent_replay"])
        self.assertEqual(first["execution_id"], second["execution_id"])

    def test_success_resolves_incident(self):
        incident = store.record_incident(REPORT, db_path=self.ops_db)["incident"]
        apr = approval.request(incident["incident_id"],
                               "restore_rerun:stg_products",
                               db_path=self.ops_db)
        approval.decide(apr["approval_id"], True, db_path=self.ops_db)
        executor.execute(incident["incident_id"], apr["approval_id"],
                         ops_db=self.ops_db)

        refreshed = store.get_incident(incident["incident_id"], self.ops_db)
        self.assertEqual(refreshed["status"], "resolved")


if __name__ == "__main__":
    unittest.main(verbosity=2)