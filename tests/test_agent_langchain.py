import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from triage import agent_lc      # noqa: E402

MANIFEST = {
    "order": ["stg_products", "int_order_lines"],
    "models": {"stg_products": {}, "int_order_lines": {}},
}

GOOD_REPORT = {
    "status": "incident",
    "root_cause_model": "stg_products",
    "root_cause_event": {"table_name": "raw_products",
                         "change_type": "drop_column"},
    "confidence": "high",
    "blast_radius": ["int_order_lines"],
    "action": "回滚并重跑",
    "evidence": ["no such column: cost_price"],
}


class StubMessage(object):
    """模拟 langchain 的消息对象：只保留我们真正用到的三个属性。"""

    def __init__(self, type_, content, usage=None):
        self.type = type_
        self.content = content
        self.usage_metadata = usage


class FakeAgent(object):
    """模拟 create_agent 的产物：只需要一个 invoke 方法。"""

    def __init__(self, messages):
        self.messages = messages
        self.calls = []

    def invoke(self, inputs, config=None):
        self.calls.append((inputs, config))
        return {"messages": self.messages}


def usage(tokens=140):
    return {"input_tokens": tokens - 40, "output_tokens": 40,
            "total_tokens": tokens}


class LangChainEngineTest(unittest.TestCase):
    def test_report_contract_matches_m2(self):
        agent = FakeAgent([
            StubMessage("human", "请排查"),
            StubMessage("ai", "", usage()),
            StubMessage("tool", "...", usage()),
            StubMessage("ai", json.dumps(GOOD_REPORT), usage()),
        ])
        report = agent_lc.diagnose(MANIFEST, {"results": {}}, [], agent=agent)

        self.assertEqual(report["engine"], "langchain")
        self.assertEqual(report["status"], "incident")
        self.assertEqual(report["root_cause_model"], "stg_products")
        self.assertEqual(report["blast_radius"], ["int_order_lines"])
        self.assertTrue(report["valid_model"])

    def test_list_content_from_v1(self):
        blocks = [{"type": "text", "text": json.dumps(GOOD_REPORT)}]
        agent = FakeAgent([StubMessage("ai", blocks, usage())])
        report = agent_lc.diagnose(MANIFEST, {"results": {}}, [], agent=agent)
        self.assertEqual(report["root_cause_model"], "stg_products")

    def test_usage_field_names_are_mapped(self):
        agent = FakeAgent([
            StubMessage("ai", json.dumps(GOOD_REPORT), usage(100)),
            StubMessage("ai", json.dumps(GOOD_REPORT), usage(140)),
        ])
        report = agent_lc.diagnose(MANIFEST, {"results": {}}, [], agent=agent)
        self.assertEqual(report["usage"]["total_tokens"], 240)
        self.assertEqual(report["usage"]["prompt_tokens"], 160)
        self.assertEqual(report["usage"]["completion_tokens"], 80)

    def test_hallucinated_model_is_flagged(self):
        bad = dict(GOOD_REPORT)
        bad["root_cause_model"] = "stg_不存在"
        agent = FakeAgent([StubMessage("ai", json.dumps(bad), usage())])
        report = agent_lc.diagnose(MANIFEST, {"results": {}}, [], agent=agent)
        self.assertFalse(report["valid_model"])

    def test_no_ai_message_becomes_parse_error(self):
        agent = FakeAgent([StubMessage("human", "请排查")])
        report = agent_lc.diagnose(MANIFEST, {"results": {}}, [], agent=agent)
        self.assertEqual(report["status"], "parse_error")

    def test_recursion_limit_is_passed(self):
        agent = FakeAgent([StubMessage("ai", json.dumps(GOOD_REPORT), usage())])
        agent_lc.diagnose(MANIFEST, {"results": {}}, [], agent=agent,
                          max_steps=5)
        _inputs, config = agent.calls[0]
        self.assertGreaterEqual(config["recursion_limit"], 10)


if __name__ == "__main__":
    unittest.main(verbosity=2)