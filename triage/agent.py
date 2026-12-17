import json
import re

import config
from triage import llm_client, tools

SYSTEM_PROMPT = """你是数据平台的 on-call 工程师，负责数据链路的故障分诊。

一次 pipeline 运行刚结束，可能出现三种情况：
  1. 有模型执行失败（下游会被阻塞）
  2. 没有报错，但数据质量异常（行数骤降、空值率飙升、表为空、列缺失）
  3. 一切正常

你的任务：判断根因、算影响面、给出处置建议。**只能基于工具返回的事实下结论。**

工作方法（建议但不强制）：
  1. get_incident 看这次哪里失败、哪里被阻塞
  2. get_lineage 看失败模型的上游（血缘）
  3. get_recent_changes 查上游源表最近 7 天的变更
  4. get_quality_findings 看有没有不报错但不对的地方
  5. get_blast_radius 算影响面
  6. 需要时用 get_sample_rows 看数据长什么样

硬性规则：
  - root_cause_model 必须是「可选模型」列表里的名字，不许编造
  - blast_radius 必须来自 get_blast_radius 的返回值，不要自己推理
  - 最近没有变更事件、也没有质量异常 → status 必须是 no_incident
  - 证据链只写工具实际返回过的内容
  
停止条件（优先级高于"继续验证"）：
  - 只要你已经同时具备这三样，立刻输出最终 JSON，不要再调用任何工具：
      ① 最早失败/异常的模型
      ② 与它上游源表匹配的变更事件
      ③ 影响面（下游列表）
  - 同一个工具 + 同样的参数，最多调用一次。
  - "逐个模型确认"最多做 2 个模型，不要遍历所有模型。
  - 工具调用总次数达到 6 次时，必须开始收尾；不要等到第 8 步。

最后一步只输出一个 JSON 对象（不要解释、不要 Markdown 代码块以外的文字）：
{
  "status": "incident" 或 "no_incident",
  "root_cause_model": "模型名",
  "root_cause_event": {"table_name": "raw_xxx", "change_type": "drop_column",
                       "column_name": "可选"},
  "confidence": "high|medium|low",
  "blast_radius": ["下游模型名", "..."],
  "action": "一句话处置建议",
  "evidence": ["事实1", "事实2"]
}
"""

USER_TEMPLATE = """【本次运行】
失败模型：{failed}
被阻塞模型：{blocked}
质量异常：{n_findings} 项

【可选模型（必须从这里选）】
{model_list}

开始排查。最后只输出那个 JSON。"""

TOOL_SCHEMAS = llm_client.to_openai_tools(tools.TOOL_SPECS)

MAX_TOOL_OUTPUT = 4000

def diagnose(manifest, run_results, findings, db_path=None,
             chat_fn=None, max_steps=None):
    """
    返回和 heuristic.diagnose 同构的报告，额外带 engine / steps / usage。

    chat_fn: 可注入的对话函数，签名 (messages, tools) -> dict。
             生产用 llm_client.chat，测试用脚本化的假函数。
    """
    chat_fn = chat_fn or llm_client.chat
    max_steps = max_steps or config.MAX_AGENT_STEPS
    db_path = db_path or config.DB_PATH

    incident = tools.get_incident(run_results, findings)
    model_list = ", ".join(manifest.get("order", []))
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": USER_TEMPLATE.format(
            failed=", ".join(incident["failed"]) or "无",
            blocked=", ".join(incident["blocked"]) or "无",
            n_findings=incident["quality_findings"],
            model_list=model_list)},
    ]

    context = {"manifest": manifest, "run_results": run_results,
               "findings": findings, "db_path": db_path}
    usage_total = {}
    trace = []

    for step in range(1, max_steps + 1):
        response = chat_fn(messages, tools=TOOL_SCHEMAS)
        _accumulate_usage(usage_total, response.get("usage") or {})
        trace.append({"step": step, "type": "llm",
                      "tool_calls": [call["name"] for call
                                     in response.get("tool_calls") or []]})

        if not response["tool_calls"]:
            report = _build_report(response.get("content", ""), manifest,
                                   step, usage_total, trace)
            return report

        messages.append(llm_client.assistant_message(
            response.get("content", ""), response["tool_calls"]))

        for call in response["tool_calls"]:
            try:
                output = _dispatch(call["name"], call.get("arguments") or {},
                                   context)
            except Exception as exc:                  # noqa: BLE001
                output = "工具执行异常：%s: %s" % (type(exc).__name__, exc)
            messages.append(llm_client.tool_message(call["id"], output))
            trace.append({"step": step, "type": "tool",
                          "name": call["name"],
                          "arguments": call.get("arguments"),
                          "output": output[:300]})

    return {
        "status": "incomplete",
        "root_cause_model": None,
        "root_cause_event": None,
        "confidence": "low",
        "blast_radius": [],
        "action": "模型在 %d 步内没有给出结论，转人工" % max_steps,
        "evidence": ["达到最大步数仍未输出 JSON 结论"],
        "engine": "llm",
        "steps": max_steps,
        "usage": usage_total,
        "trace": trace,
    }

#工具分发
def _dispatch(name, args, context):
    manifest = context["manifest"]
    run_results = context["run_results"]
    findings = context["findings"]
    db_path = context["db_path"]

    if name == "get_incident":
        result = tools.get_incident(run_results, findings)
    elif name == "get_lineage":
        result = tools.get_lineage(manifest, args.get("model", ""))
    elif name == "get_blast_radius":
        result = tools.get_blast_radius(manifest, args.get("model", ""),
                                        db_path=db_path)
    elif name == "get_recent_changes":
        result = tools.get_recent_changes(db_path, args.get("tables") or [])
    elif name == "get_quality_findings":
        result = tools.get_quality_findings(findings, args.get("model"))
    elif name == "get_sample_rows":
        result = tools.get_sample_rows(db_path, args.get("table", ""),
                                       args.get("limit") or 5)
    else:
        return "未知工具：%s" % name

    text = json.dumps(result, ensure_ascii=False, default=str)
    if len(text) > MAX_TOOL_OUTPUT:
        text = text[:MAX_TOOL_OUTPUT] + " …（已截断）"
    return text

#报告
def _build_report(content, manifest, steps, usage, trace):
    try:
        payload = _extract_json(content)
    except ValueError as exc:
        return {
            "status": "parse_error",
            "root_cause_model": None,
            "root_cause_event": None,
            "confidence": "low",
            "blast_radius": [],
            "action": "模型输出无法解析为 JSON，转人工",
            "evidence": ["解析失败：%s" % exc,
                         "原始输出：%s" % (content or "")[:300]],
            "engine": "llm",
            "steps": steps,
            "usage": usage,
            "trace": trace,
        }

    model = payload.get("root_cause_model")
    known = set(manifest.get("models", {}))
    valid_model = model in known if model else True

    event = payload.get("root_cause_event") or {}
    if not isinstance(event, dict):
        event = {"table_name": str(event)}

    blast = payload.get("blast_radius") or []
    if not isinstance(blast, list):
        blast = [str(blast)]

    evidence = payload.get("evidence") or []
    if not isinstance(evidence, list):
        evidence = [str(evidence)]

    if not valid_model:
        evidence = ["⚠ 模型名不在 manifest 里：%s" % model] + list(evidence)

    return {
        "status": payload.get("status") or "incident",
        "root_cause_model": model,
        "root_cause_event": {
            "table_name": event.get("table_name"),
            "change_type": event.get("change_type"),
            "column_name": event.get("column_name"),
            "detail": event.get("detail", "（模型推断）"),
        } if event else None,
        "confidence": payload.get("confidence") or "medium",
        "blast_radius": [str(x) for x in blast],
        "action": payload.get("action") or "",
        "evidence": [str(x) for x in evidence][:config.MAX_EVIDENCE],
        "engine": "llm",
        "steps": steps,
        "usage": usage,
        "trace": trace,
        "valid_model": valid_model,
    }


def _extract_json(text):
    """从模型输出里抠出第一个 JSON 对象。允许 ```json 围栏。"""
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)

    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")

    if start < 0 or end <= start:
        raise ValueError("没有找到 JSON 对象")
    snippet = text[start:end + 1]
    try:
        return json.loads(snippet)
    except json.JSONDecodeError as exc:
        raise ValueError("JSON 非法：%s" % exc)


def _accumulate_usage(total, usage):
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        total[key] = total.get(key, 0) + (usage.get(key) or 0)


if __name__ == "__main__":
    print("M2 LLM 分诊：API Key 已配置 =", llm_client.is_configured())
    print("模型 =", config.LLM_MODEL, "| 接口 =", config.LLM_BASE_URL)
    print("工具数 =", len(TOOL_SCHEMAS))