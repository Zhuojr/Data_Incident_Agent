import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import openlineage      # noqa: E402

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "fixtures", "openlineage_events.jsonl")


class OpenLineageTest(unittest.TestCase):
    def setUp(self):
        self.events = openlineage.load_events(FIXTURE)

    def test_detects_dropped_column(self):
        changes, state = openlineage.to_change_events(self.events)
        dropped = [c for c in changes if c["change_type"] == "drop_column"]
        self.assertEqual(len(dropped), 1)
        self.assertEqual(dropped[0]["table_name"], "stg_products")
        self.assertEqual(dropped[0]["column_name"], "cost_price")

    def test_detects_row_drop(self):
        changes, _state = openlineage.to_change_events(self.events)
        dropped = [c for c in changes if c["change_type"] == "row_drop"]
        self.assertEqual(len(dropped), 1)
        self.assertEqual(dropped[0]["table_name"], "mart_revenue")
        self.assertIn("5 → 1", dropped[0]["detail"])

    def test_ts_conversion(self):
        changes, _state = openlineage.to_change_events(self.events)
        self.assertEqual(changes[0]["event_time"], "2026-12-09 07:00:00")

    def test_state_suppresses_duplicate_change(self):
        _changes, state = openlineage.to_change_events(self.events)
        # state 已经是"删列之后"的最终 schema，再喂一次同样的输出事件，
        # 不应该重复报 drop_column
        only_second = [self.events[1]]
        changes2, _state2 = openlineage.to_change_events(only_second, state)
        self.assertEqual([c for c in changes2
                          if c["change_type"] == "drop_column"], [])

    def test_missing_facets_do_not_crash(self):
        events = [{"eventType": "COMPLETE", "eventTime": "2026-12-09T00:00:00Z",
                   "outputs": [{"name": "t1"}]}]
        changes, state = openlineage.to_change_events(events)
        self.assertEqual(changes, [])
        self.assertIn("t1", state)


if __name__ == "__main__":
    unittest.main(verbosity=2)