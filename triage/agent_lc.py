from langchain.agents import create_agent
import config
from triage import tools
from triage.agent import (SYSTEM_PROMPT, USER_TEMPLATE, _accumulate_usage,
                          _build_report)

def diagnose(manifest, run_results, findings, db_path=None,
             agent=None, llm=None, max_steps=None):
    """
    跑一次 LangChain 分诊。

    agent: 可注入的已编译 agent（测试用假对象）；不传则现建
    llm:   可注入的模型（测试/换模型用）；不传则用 config 里的配置
    """
    incident = tools.get_incident(run_results, findings)
    prompt = USER_TEMPLATE.format(
        failed=", ".join(incident["failed"]) or "无",
        blocked=", ".join(incident["blocked"]) or "无",
        n_findings=incident["quality_findings"],
        model_list=", ".join(manifest.get("order", [])),
    )

    if agent is None:
        agent = _build_agent(manifest, run_results, findings, db_path, llm)

    config_ = {"recursion_limit": (max_steps or config.MAX_AGENT_STEPS) * 2 + 4}
    state = agent.invoke({"messages": [{"role": "user", "content": prompt}]},
                         config_)
    messages = state.get("messages", []) if isinstance(state, dict) else []

    answer = _last_ai_text(messages)
    usage = _collect_usage(messages)
    report = _build_report(answer, manifest, len(messages), usage, [])
    report["engine"] = "langchain"
    return report