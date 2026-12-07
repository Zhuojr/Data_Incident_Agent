import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from triage import agent      # noqa: E402

MANIFEST = {
    "order": ["stg_products", "int_order_lines", "mart_daily_revenue"],
    "models": {
        "stg_products": {"refs": [], "raws": ["raw_products"], "columns": []},
        "int_order_lines": {"refs": ["stg_products"], "raws": [],
                            "columns": []},
        "mart_daily_revenue": {"refs": ["int_order_lines"], "raws": [],
                               "columns": []},
    },
}

RUN_RESULTS = {
    "results": {
        "stg_products": {"status": "failed",
                         "error": "OperationalError: no such column: cost_price",
                         "row_count": 0},
        "int_order_lines": {"status": "blocked", "error": "上游失败",
                            "row_count": 0},
        "mart_daily_revenue": {"status": "blocked", "error": "上游失败",
                               "row_count": 0},
    }
}

GOOD_REPORT = {
    "status": "incident",
    "root_cause_model": "stg_products",
    "root_cause_event": {"table_name": "raw_products",
                         "change_type": "drop_column",
                         "column_name": "cost_price"},
    "confidence": "high",
    "blast_radius": ["int_order_lines", "mart_daily_revenue"],
    "action": "回滚上游变更并重跑",
    "evidence": ["stg_products 报 no such column"],
}


def fake_chat(script, calls=None):
    """返回一个按顺序吐预设响应的假 chat 函数。"""
    calls = calls if calls is not None else []

    def _chat(messages, tools=None):
        calls.append(messages)
        if not script:
            raise AssertionError("模型被调用次数超过脚本长度")
        return script.pop(0)

    return _chat, calls


def tool_call(call_id, name, args):
    return {"id": call_id, "name": name, "arguments": args}


def llm_response(content="", tool_calls=None, usage=None):
    return {"content": content, "tool_calls": tool_calls or [],
            "usage": usage or {"prompt_tokens": 100, "completion_tokens": 20,
                               "total_tokens": 120},
            "raw": {}}


class AgentLoopTest(unittest.TestCase):
    def test_calls_tool_then_reports(self):
        chat, calls = fake_chat([
            llm_response(tool_calls=[tool_call("c1", "get_incident", {})]),
            llm_response(content=json.dumps(GOOD_REPORT)),
        ])
        report = agent.diagnose(MANIFEST, RUN_RESULTS, [], chat_fn=chat)

        self.assertEqual(report["status"], "incident")
        self.assertEqual(report["root_cause_model"], "stg_products")
        self.assertEqual(report["root_cause_event"]["table_name"],
                         "raw_products")
        self.assertEqual(report["engine"], "llm")
        self.assertEqual(report["usage"]["total_tokens"], 240)

        # 第二次调用时，历史里必须有一条 tool 消息（工具结果回填）
        roles = [m["role"] for m in calls[1]]
        self.assertEqual(roles, ["system", "user", "assistant", "tool"])
        self.assertEqual(calls[1][-1]["tool_call_id"], "c1")

    def test_json_fence_is_stripped(self):
        fenced = "```json\n%s\n```" % json.dumps(GOOD_REPORT)
        chat, _ = fake_chat([llm_response(content=fenced)])
        report = agent.diagnose(MANIFEST, RUN_RESULTS, [], chat_fn=chat)
        self.assertEqual(report["root_cause_model"], "stg_products")

    def test_parse_error_is_reported_not_guessed(self):
        chat, _ = fake_chat([llm_response(content="我觉得是上游的问题")])
        report = agent.diagnose(MANIFEST, RUN_RESULTS, [], chat_fn=chat)
        self.assertEqual(report["status"], "parse_error")
        self.assertIsNone(report["root_cause_model"])

    def test_hallucinated_model_is_flagged(self):
        bad = dict(GOOD_REPORT)
        bad["root_cause_model"] = "stg_不存在"
        chat, _ = fake_chat([llm_response(content=json.dumps(bad))])
        report = agent.diagnose(MANIFEST, RUN_RESULTS, [], chat_fn=chat)
        self.assertFalse(report["valid_model"])
        self.assertTrue(any("不在 manifest" in e for e in report["evidence"]))

    def test_stops_at_max_steps(self):
        infinite = [llm_response(tool_calls=[tool_call("c%d" % i,
                                                       "get_incident", {})])
                    for i in range(10)]
        chat, calls = fake_chat(infinite)
        report = agent.diagnose(MANIFEST, RUN_RESULTS, [], chat_fn=chat,
                                max_steps=3)
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(len(calls), 3)

    def test_no_incident_path(self):
        chat, _ = fake_chat([llm_response(
            content=json.dumps({"status": "no_incident",
                                "root_cause_model": None,
                                "root_cause_event": None,
                                "confidence": "high",
                                "blast_radius": [],
                                "action": "无需处理",
                                "evidence": []}))])
        report = agent.diagnose(MANIFEST, RUN_RESULTS, [], chat_fn=chat)
        self.assertEqual(report["status"], "no_incident")


class EvalIntegrationTest(unittest.TestCase):
    """用假模型跑一遍完整的评测链路：造数 → 注入 → 分诊 → 打分。"""

    def test_scoring_works_with_llm_engine(self):
        from eval import cases, run_eval

        def _chat(messages, tools=None):
            return llm_response(content=json.dumps({
                "status": "incident",
                "root_cause_model": "stg_products",
                "root_cause_event": {"table_name": "raw_products",
                                     "change_type": "drop_column"},
                "confidence": "high",
                "blast_radius": cases.BLAST_STG_PRODUCTS,
                "action": "回滚并重跑",
                "evidence": ["no such column: cost_price"],
            }))

        case = cases.by_id("C01")
        report, _elapsed, _outcome = run_eval.run_case(
            case, engine="llm", chat_fn=_chat)
        result = run_eval.score(case, report)
        self.assertTrue(result["ok"], result["reason"])
        self.assertEqual(result["jaccard"], 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)