#极简llm客户端
import json
import time
import urllib.error
import urllib.request

import config


class LLMError(RuntimeError):
    pass


def is_configured():
    return bool(config.LLM_API_KEY)

def chat(messages,tools=None,temperature=None,retries=2):
    if not config.LLM_API_KEY:
        raise LLMError(
            "未配置 API Key。设置方式：\n"
            "  PowerShell:  $env:CHATBI_API_KEY=\"sk-xxx\"\n"
            "  bash:        export CHATBI_API_KEY=sk-xxx\n"
            "也可以用 CHATBI_BASE_URL / CHATBI_MODEL 切换到其它兼容接口。")
    payload = {
        "model": config.LLM_MODEL,
        "messages": messages,
        "temperature": (config.LLM_TEMPERATURE
                        if temperature is None else temperature),
        "stream": False,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"]="auto"

    url=config.LLM_BASE_URL.rstrip("/")+"/chat/completions"
    body=json.dumps(payload,ensure_ascii=False).encode("utf-8")

    last_err = None
    for attempt in range(retries + 1):
        request = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer %s" % config.LLM_API_KEY},
            method="POST")
        try:
            with urllib.request.urlopen(
                    request, timeout=config.LLM_TIMEOUT) as response:
                data = json.loads(response.read().decode("utf-8"))
            return _parse(data)

        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            last_err = LLMError("HTTP %s: %s" % (exc.code, detail))
            if exc.code in (400, 401, 403, 404):  # 配置类错误，重试没意义
                raise last_err

        except (urllib.error.URLError, TimeoutError) as exc:
            last_err = LLMError("网络错误：%s" % exc)

        if attempt < retries:
            time.sleep(2 ** attempt)  # 指数退避
    raise last_err

def _parse(data):
    try:
        choice = data["choices"][0]
    except (KeyError, IndexError) as exc:
        raise LLMError("返回格式异常：%s"
                       % json.dumps(data, ensure_ascii=False)[:400]) from exc

    message = choice.get("message", {})
    tool_calls = []
    for call in message.get("tool_calls") or []:
        function = call.get("function", {})
        raw_args = function.get("arguments") or "{}"
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
        except json.JSONDecodeError:
            args = {"_raw": raw_args}     # 模型偶尔生成非法 JSON，交上层兜底
        tool_calls.append({"id": call.get("id", ""),
                           "name": function.get("name", ""),
                           "arguments": args})

    return {"content": message.get("content") or "",
            "tool_calls": tool_calls,
            "usage": data.get("usage", {}),
            "raw": data}

def assistant_message(content, tool_calls):
    """把模型返回的内容重新组装成可回填进 messages 的 assistant 消息"""
    message = {"role": "assistant", "content": content or ""}
    if tool_calls:
        message["tool_calls"] = [{
            "id": call["id"], "type": "function",
            "function": {"name": call["name"],
                         "arguments": json.dumps(call["arguments"],
                                                 ensure_ascii=False)},
        } for call in tool_calls]
    return message


def tool_message(tool_call_id, content):
    return {"role": "tool", "tool_call_id": tool_call_id, "content": content}


def to_openai_tools(specs):
    """把 tools.TOOL_SPECS 转成 OpenAI function calling 的 schema。"""
    return [{"type": "function",
             "function": {"name": spec["name"],
                          "description": spec["description"],
                          "parameters": spec["parameters"]}}
            for spec in specs]


if __name__ == "__main__":
    print("API Key 已配置：", is_configured())
    print("接口地址：", config.LLM_BASE_URL)
    print("模型：", config.LLM_MODEL)
    if is_configured():
        reply = chat([{"role": "user", "content": "只回复两个字：收到"}])
        print("测试回复：", reply["content"], "| usage:", reply["usage"])