import json

import httpx2
import pytest

from triage_agent.clients.llm import LLMClient, LLMError, LLMRateLimited


def completion(content=None, tool_calls=None, finish_reason="stop"):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = [
            {"id": f"call_{n}", "type": "function", "function": {"name": name, "arguments": args}}
            for n, (name, args) in enumerate(tool_calls)
        ]
    return {
        "id": "gen-1",
        "object": "chat.completion",
        "created": 1,
        "model": "z-ai/glm-5.3:free",
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
    }


def llm_answering(status=200, body=None, seen=None):
    """The real OpenAI SDK, talking to a fake OpenRouter."""

    def answer(request):
        if seen is not None:
            seen.append(request)
        return httpx2.Response(status, content=json.dumps(body or completion("hello")))

    return LLMClient(
        api_key="sk-or-example",
        model="z-ai/glm-5.3:free",
        http_client=httpx2.Client(transport=httpx2.MockTransport(answer)),
        max_retries=0,
    )


def test_text_reply_is_returned_with_token_counts():
    seen = []

    reply = llm_answering(seen=seen).complete([{"role": "user", "content": "hi"}], tools=[])

    assert reply.content == "hello"
    assert reply.tool_calls == []
    assert (reply.prompt_tokens, reply.completion_tokens) == (120, 30)
    [request] = seen
    assert request.url == "https://openrouter.ai/api/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer sk-or-example"
    assert json.loads(request.content)["model"] == "z-ai/glm-5.3:free"


def test_tool_calls_are_returned():
    body = completion(
        tool_calls=[("search_code", '{"query": "due_by"}')], finish_reason="tool_calls"
    )

    reply = llm_answering(body=body).complete([{"role": "user", "content": "hi"}], tools=[])

    [call] = reply.tool_calls
    assert (call.id, call.name, call.arguments) == ("call_0", "search_code", '{"query": "due_by"}')
    assert reply.finish_reason == "tool_calls"


def test_tools_are_sent_only_when_there_are_some():
    seen = []
    tool = {"type": "function", "function": {"name": "x", "parameters": {"type": "object"}}}
    client = llm_answering(seen=seen)

    client.complete([{"role": "user", "content": "hi"}], tools=[tool])
    client.complete([{"role": "user", "content": "hi"}], tools=[])

    assert json.loads(seen[0].content)["tools"] == [tool]
    assert "tools" not in json.loads(seen[1].content)


def test_rate_limit_raises_llm_rate_limited():
    with pytest.raises(LLMRateLimited):
        llm_answering(429, {"error": {"message": "free limit"}}).complete([], tools=[])


@pytest.mark.parametrize("status", [401, 500])
def test_other_failures_raise_llm_error(status):
    with pytest.raises(LLMError):
        llm_answering(status, {"error": {"message": "nope"}}).complete([], tools=[])


def test_reply_without_choices_raises_llm_error():
    body = completion("x") | {"choices": []}

    with pytest.raises(LLMError, match="no answer"):
        llm_answering(body=body).complete([], tools=[])


def test_calls_are_logged_without_prompts_or_key(caplog):
    caplog.set_level("INFO")

    llm_answering().complete([{"role": "user", "content": "private prompt"}], tools=[])

    assert "LLM call model=z-ai/glm-5.3:free" in caplog.text
    assert "prompt_tokens=120 completion_tokens=30" in caplog.text
    assert "private prompt" not in caplog.text
    assert "sk-or-example" not in caplog.text


def test_reply_without_choices_is_logged(caplog):
    with pytest.raises(LLMError):
        llm_answering(body=completion() | {"choices": []}).complete([], tools=[])

    assert "failed: the response has no answer in it" in caplog.text


@pytest.mark.parametrize(
    "model", ["z-ai/glm-5.3", "openai/gpt-5:nitro", "free", "x:free-trial", ""]
)
def test_a_model_that_is_not_free_is_refused(model):
    with pytest.raises(ValueError, match="only free models"):
        LLMClient(api_key="sk-or-example", model=model)
