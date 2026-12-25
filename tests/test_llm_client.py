import json
import threading
import time

import httpx2
import pytest

from triage_agent.clients.llm import LLMClient, LLMError, LLMInterrupted, LLMRateLimited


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
        models=["z-ai/glm-5.3:free"],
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

    assert "failed: the LLM sent no answer" in caplog.text


@pytest.mark.parametrize(
    "model", ["z-ai/glm-5.3", "openai/gpt-5:nitro", "free", "x:free-trial", ""]
)
def test_a_model_that_is_not_free_is_refused(model):
    with pytest.raises(ValueError, match="only free models"):
        LLMClient(api_key="sk-or-example", models=["x:free", model])


def choice(**message):
    return {"choices": [{"index": 0, "finish_reason": "stop", "message": message}]}


@pytest.mark.parametrize(
    "content",
    [
        b"<html>Bad gateway</html>",
        b"",
        b"null",
        b"[]",
        b'{"error": {"code": 502, "message": "private prompt"}}',
        b'{"choices": [{"index": 0, "message": null}]}',
        b'{"choices": [null]}',
        json.dumps(choice(content=None, tool_calls=[{"id": "1", "type": "custom"}])).encode(),
        json.dumps(choice(content=None, tool_calls=[{"id": "1", "function": None}])).encode(),
    ],
)
def test_answer_we_cannot_read_is_an_llm_error(content, caplog):
    headers = {"content-type": "application/json"}
    client = LLMClient(
        api_key="sk-or-example",
        models=["z-ai/glm-5.3:free"],
        http_client=httpx2.Client(
            transport=httpx2.MockTransport(
                lambda r: httpx2.Response(200, content=content, headers=headers)
            )
        ),
        max_retries=0,
    )

    with pytest.raises(LLMError):
        client.complete([], tools=[])
    assert "LLM call model=z-ai/glm-5.3:free failed" in caplog.text
    assert "private prompt" not in caplog.text


def test_tool_call_without_an_id_gets_one():
    body = completion() | choice(
        content=None, tool_calls=[{"function": {"name": "search_code", "arguments": None}}]
    )

    [call] = llm_answering(body=body).complete([], tools=[]).tool_calls

    assert (call.id, call.arguments) == ("call_0", "")


def test_half_characters_are_replaced_so_they_can_be_sent_and_stored():
    """JSON can smuggle in half of a character, which then can't be encoded anywhere."""
    reply = llm_answering(body=completion("ok " + chr(0xD800))).complete([], tools=[])

    assert reply.content == "ok ?"


def test_error_inside_a_normal_response_is_logged_with_its_code(caplog):
    with pytest.raises(LLMError, match="code 429"):
        llm_answering(body={"error": {"code": 429, "message": "private"}}).complete([], tools=[])

    assert "code 429" in caplog.text
    assert "private" not in caplog.text


class Clock:
    """Time that only moves when the client waits."""

    def __init__(self):
        self.now = 1000.0
        self.waits = []

    def __call__(self):
        return self.now

    def wait(self, seconds):
        self.waits.append(seconds)
        self.now += seconds
        return False


BUSY = {"error": {"code": 429, "message": "busy", "metadata": {"headers": {"Retry-After": "5"}}}}


def limit_used_up(**headers):
    """Our own limit, shared by all free models. OpenRouter sends these headers only for that."""
    return {
        "error": {
            "code": 429,
            "metadata": {"headers": {"X-RateLimit-Remaining": "0"} | headers},
        }
    }


def models_asked(seen):
    return [json.loads(request.content)["model"] for request in seen]


def paced_llm(clock, *answers, **options):
    """Answers in order, then keeps giving the last one. Each is (status, body) or an exception."""
    seen = []

    def answer(request):
        reply = answers[min(len(seen), len(answers) - 1)]
        seen.append(request)
        if isinstance(reply, Exception):
            raise reply
        return httpx2.Response(reply[0], json=reply[1])

    client = LLMClient(
        api_key="sk-or-example",
        http_client=httpx2.Client(transport=httpx2.MockTransport(answer)),
        **(
            {
                "models": ["z-ai/glm-5.3:free"],
                "clock": clock,
                "wait": getattr(clock, "wait", None),
            }
            | options
        ),
    )
    return client, seen


OK = (200, completion("hello"))


def test_calls_are_spaced_out():
    clock = Clock()
    client, _ = paced_llm(clock, OK, seconds_between_calls=4)

    client.complete([], tools=[])
    client.complete([], tools=[])
    clock.now += 3  # Work in between counts towards the pause.
    client.complete([], tools=[])
    clock.now += 60
    client.complete([], tools=[])

    assert clock.waits == [4, 1]


@pytest.mark.parametrize(
    "problem",
    [
        (429, BUSY),
        (503, {"error": {"message": "down"}}),
        (200, {"error": {"code": 429, "message": "busy"}}),
        httpx2.ConnectTimeout("slow"),
    ],
)
def test_with_retries_there_is_a_pause_before_asking_again(problem):
    clock = Clock()
    client, seen = paced_llm(clock, problem, problem, OK, max_retries=2)

    assert client.complete([], tools=[]).content == "hello"
    assert clock.waits == [20, 40]
    assert len(seen) == 3


def test_a_short_limit_of_our_own_is_waited_out():
    clock = Clock()
    used_up = limit_used_up(**{"Retry-After": "90"})
    client, _ = paced_llm(clock, (429, used_up), OK, models=["a:free", "b:free"])

    client.complete([], tools=[])

    assert clock.waits == [90]


def test_after_giving_up_the_next_call_waits_too():
    clock = Clock()
    client, seen = paced_llm(clock, (429, BUSY), max_retries=2)

    with pytest.raises(LLMRateLimited, match="rate limit was reached"):
        client.complete([], tools=[])
    assert len(seen) == 3
    clock.waits.clear()
    with pytest.raises(LLMRateLimited):
        client.complete([], tools=[])

    assert clock.waits[0] == 60


def test_no_calls_are_made_once_the_daily_limit_is_used_up():
    clock = Clock()
    reset = str(int((time.time() + 3 * 3600) * 1000))
    used_up = limit_used_up(**{"X-RateLimit-Reset": reset})
    client, seen = paced_llm(clock, (429, used_up), OK, models=["a:free", "b:free"])

    for _ in range(2):
        with pytest.raises(LLMRateLimited, match="used up; try again after .* UTC"):
            client.complete([], tools=[])
    assert len(seen) == 1
    assert clock.waits == []

    clock.now += 3 * 3600 + 1
    assert client.complete([], tools=[]).content == "hello"


@pytest.mark.parametrize("value", ["soon", "nan", "inf", "-5", ""])
def test_a_strange_retry_time_is_ignored(value):
    clock = Clock()
    used_up = limit_used_up(**{"Retry-After": value})
    client, _ = paced_llm(clock, (429, used_up), OK, max_retries=1)

    client.complete([], tools=[])

    assert clock.waits == [20]


@pytest.mark.parametrize(
    "problem",
    [
        (429, BUSY),
        (404, {"error": {"message": "gone"}}),
        (503, {"error": {"message": "down"}}),
        (200, {"error": {"code": 429, "message": "busy"}}),
        httpx2.ConnectTimeout("slow"),
    ],
)
def test_the_next_model_is_asked_and_kept_when_one_fails(problem):
    clock = Clock()
    client, seen = paced_llm(clock, problem, OK, models=["a:free", "b:free", "c:free"])

    assert client.complete([], tools=[]).content == "hello"
    client.complete([], tools=[])

    assert models_asked(seen) == ["a:free", "b:free", "b:free"]
    assert client.model == "b:free"
    assert clock.waits == [4, 4]  # Only the usual space between calls.


def test_when_every_model_is_busy_each_is_asked_once():
    clock = Clock()
    client, seen = paced_llm(clock, (429, BUSY), models=["a:free", "b:free", "c:free"])

    with pytest.raises(LLMRateLimited, match=r"no free model answered \(tried 3\)"):
        client.complete([], tools=[])

    assert models_asked(seen) == ["a:free", "b:free", "c:free"]
    assert client.model == "a:free"  # The next run starts with the preferred model again.


def test_it_is_not_called_a_rate_limit_if_a_model_failed_otherwise():
    down = (503, {"error": {"message": "down"}})
    client, _ = paced_llm(Clock(), down, (429, BUSY), models=["a:free", "b:free"])

    with pytest.raises(LLMError, match="no free model answered") as error:
        client.complete([], tools=[])

    assert not isinstance(error.value, LLMRateLimited)


def test_stopping_the_app_ends_the_search_for_a_model():
    """A slow failure can use up the space between calls, and then there is no pause to end."""
    client, seen = paced_llm(
        Clock(), (429, BUSY), models=["a:free", "b:free"], seconds_between_calls=0
    )
    call = client._call

    def stop_during_call(*args):
        client.stopping.set()
        return call(*args)

    client._call = stop_during_call

    with pytest.raises(LLMInterrupted, match="the app was stopped"):
        client.complete([], tools=[])
    assert len(seen) == 1


def test_at_least_one_model_is_needed():
    with pytest.raises(ValueError, match="at least one model"):
        LLMClient(api_key="sk-or-example", models=[])


@pytest.mark.parametrize("status", [401, 402])
def test_a_problem_with_our_account_stops_the_search(status):
    clock = Clock()
    refused = (status, {"error": {"message": "bad key"}})
    client, seen = paced_llm(clock, refused, models=["a:free", "b:free"], max_retries=2)

    with pytest.raises(LLMError):
        client.complete([], tools=[])

    assert len(seen) == 1


def test_stopping_the_app_ends_a_real_pause():
    """Uses the real clock and the real wait."""
    client, seen = paced_llm(time.monotonic, (429, BUSY), max_retries=2)
    threading.Timer(0.2, lambda: client.stopping.set()).start()
    started = time.monotonic()

    with pytest.raises(LLMInterrupted, match="the app was stopped"):
        client.complete([], tools=[])

    assert time.monotonic() - started < 5
    assert len(seen) == 1
