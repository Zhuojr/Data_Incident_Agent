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

#构建
def _build_agent(manifest, run_results, findings, db_path, llm=None):
    from langchain.agents import create_agent
    from triage.tools_lc import make_tools

    if llm is None:
        from langchain_openai import ChatOpenAI
        llm = ChatOpenAI(
            model=config.LLM_MODEL,
            base_url=config.LLM_BASE_URL,  # 指向 DeepSeek / 任意兼容端点
            api_key=config.LLM_API_KEY,
            temperature=config.LLM_TEMPERATURE,
            timeout=config.LLM_TIMEOUT,
        )

    return create_agent(
        llm,
        make_tools(manifest, run_results, findings, db_path),
        system_prompt=SYSTEM_PROMPT,  # v1 的参数名；0.3 是 prompt
    )


def _last_ai_text(messages):
    """
    取出最后一条 AI 消息的文本。
    注意：LangChain 的消息是 Message，不是 AgentMessage。
    """
    for message in reversed(messages):
        if getattr(message, "type", None) != "ai":
            continue
        return _content_to_text(getattr(message, "content", ""))
    return ""

def _content_to_text(content):

    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                parts.append(block.get("text", ""))
            else:
                parts.append(str(block))
        return "".join(parts)
    return str(content)


def _collect_usage(messages):
    """
    把每条消息的 usage_metadata 累加起来。
    注意字段名：LangChain 用 input/output_tokens，本项目的报告用 prompt/completion_tokens。
    """
    total = {}
    for message in messages:
        meta = getattr(message, "usage_metadata", None) or {}
        total["prompt_tokens"] = (total.get("prompt_tokens", 0)
                                  + (meta.get("input_tokens") or 0))
        total["completion_tokens"] = (total.get("completion_tokens", 0)
                                      + (meta.get("output_tokens") or 0))
        total["total_tokens"] = (total.get("total_tokens", 0)
                                 + (meta.get("total_tokens") or 0))
    return total


if __name__ == "__main__":
    print("M2.5 LangChain 引擎")
    print("模型 =", config.LLM_MODEL, "| 接口 =", config.LLM_BASE_URL)
    print("步数上限 =", config.MAX_AGENT_STEPS)
    try:
        from langchain.agents import create_agent      # noqa: F401
        print("langchain: 已安装")
    except ImportError:
        print("langchain: 未安装（不影响 import 本模块，也不影响其他引擎）")

