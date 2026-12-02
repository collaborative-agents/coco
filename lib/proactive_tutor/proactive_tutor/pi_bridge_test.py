import json
import threading
import time
from types import SimpleNamespace

import pytest
from external_api.litellm_api import FunctionCall, LiteLLMMessage, ToolCall
from fastapi import FastAPI
from fastapi.testclient import TestClient
from proactive_tutor import pi_bridge
from proactive_tutor.tools.screen_history import ScreenHistoryToolProvider


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.setenv("COCO_PI_BRIDGE_TOKEN", "secret")
    calls = []
    agent = SimpleNamespace(
        model="configured/model",
        prompt="Be helpful.",
        _tool_definitions=lambda: [
            {"type": "function", "function": {"name": "observe_screen"}}
        ],
        _execute_tool_call=lambda call: (
            calls.append(call) or {"observation": "A spreadsheet"}
        ),
    )
    tutor = SimpleNamespace(
        tutor_agent=agent,
        problem_statement="Current task",
        memory="User memory",
        conversation_history=["Earlier suggestion"],
        _chat_messages=[],
        _user_name_context_block=lambda: "User",
        _ai_tools_context_block=lambda: "Tools",
        _curriculum_context_block=lambda: "Curriculum",
    )
    app = FastAPI()
    app.include_router(pi_bridge.create_pi_router(lambda: tutor))
    return TestClient(app), tutor, calls


def test_bridge_requires_desktop_token(bridge):
    client, _, _ = bridge
    assert client.get("/agent/context").status_code == 401
    assert (
        client.get(
            "/agent/context", headers={"Authorization": "Bearer wrong"}
        ).status_code
        == 401
    )
    response = client.get("/agent/context", headers={"Authorization": "Bearer secret"})
    assert response.json()["tools"][0]["function"]["name"] == "observe_screen"


def test_bridge_uses_existing_tools_and_records_turn_for_other_coco_flows(bridge):
    client, tutor, calls = bridge
    client.headers["Authorization"] = "Bearer secret"
    response = client.post(
        "/agent/tools/execute",
        json={"name": "observe_screen", "arguments": {"focus": "error"}},
    )
    assert response.json()["observation"] == "A spreadsheet"
    assert calls == [{"name": "observe_screen", "arguments": {"focus": "error"}}]
    response = client.post("/agent/turn", json={"user_text": "Do it", "text": "Done"})
    assert response.json()["history_length"] == 3
    assert tutor._chat_messages[-1] == {"role": "assistant", "content": "Done"}


def test_execution_bridge_exposes_history_tool_and_preserves_images(
    bridge, monkeypatch
):
    client, _, existing_calls = bridge
    client.headers["Authorization"] = "Bearer secret"
    context = client.get("/agent/context").json()
    assert "search_screen_history" in [
        tool["function"]["name"] for tool in context["tools"]
    ]
    assert "confidence probabilities" in context["instructions"]
    result = {
        "matches": [{"id": 1}],
        "images": [{"data": "image-bytes", "mimeType": "image/jpeg"}],
    }
    calls = []
    monkeypatch.setattr(
        ScreenHistoryToolProvider,
        "execute",
        lambda self, name, args: calls.append((name, args)) or result,
    )
    response = client.post(
        "/agent/tools/execute",
        json={"name": "search_screen_history", "arguments": {"query": "researcher"}},
    )
    assert response.json() == result
    assert calls == [("search_screen_history", {"query": "researcher"})]
    assert existing_calls == []


def test_completion_preserves_tools_and_streaming_while_using_configured_model(
    bridge, monkeypatch
):
    client, _, _ = bridge
    client.headers["Authorization"] = "Bearer secret"
    received = {}

    def completion(messages, **kwargs):
        received.update(kwargs)
        kwargs["on_chunk"]("Working…")
        return LiteLLMMessage(
            role="assistant",
            tool_calls=[
                ToolCall(
                    id="call-1",
                    function=FunctionCall(
                        name="write", arguments='{"path":"out.txt","content":"ok"}'
                    ),
                )
            ],
        ), {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    monkeypatch.setattr(pi_bridge, "chat_completion", completion)
    tools = [
        {
            "type": "function",
            "function": {"name": "write", "parameters": {"type": "object"}},
        }
    ]
    response = client.post(
        "/agent/v1/chat/completions",
        json={
            "model": "untrusted/override",
            "messages": [{"role": "user", "content": "Do it"}],
            "tools": tools,
        },
    )
    assert response.status_code == 200
    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ") and line != "data: [DONE]"
    ]
    assert received["model"] == "configured/model"
    assert received["tools"] == tools
    assert any(
        event["choices"][0]["delta"].get("content") == "Working…" for event in events
    )
    assert (
        events[-2]["choices"][0]["delta"]["tool_calls"][0]["function"]["name"]
        == "write"
    )
    assert events[-1]["choices"][0]["finish_reason"] == "tool_calls"
    assert events[-1]["usage"]["total_tokens"] == 15
    assert response.text.endswith("data: [DONE]\n\n")


def test_completion_failure_is_reported_in_stream(bridge, monkeypatch):
    client, _, _ = bridge
    client.headers["Authorization"] = "Bearer secret"

    def fail(*args, **kwargs):
        raise RuntimeError("Provider unavailable")

    monkeypatch.setattr(pi_bridge, "chat_completion", fail)
    response = client.post("/agent/v1/chat/completions", json={"messages": []})
    assert "Provider unavailable" in response.text
    assert '"error"' in response.text


@pytest.mark.parametrize("partial", ["", "Partial reply"])
def test_idle_model_ends_turn_and_next_request_can_succeed(
    bridge, monkeypatch, partial
):
    client, _, _ = bridge
    client.headers["Authorization"] = "Bearer secret"
    release = threading.Event()

    def stalled(messages, **kwargs):
        kwargs["on_chunk"](partial)
        release.wait(5)
        kwargs["on_chunk"]("late result")
        return LiteLLMMessage(role="assistant"), {}

    monkeypatch.setattr(pi_bridge, "MODEL_IDLE_SECONDS", 0.05)
    monkeypatch.setattr(pi_bridge, "chat_completion", stalled)
    with client:
        try:
            response = client.post("/agent/v1/chat/completions", json={"messages": []})
            assert "Retry your message" in response.text
            assert response.text.endswith("data: [DONE]\n\n")
            assert "late result" not in response.text
            monkeypatch.setattr(
                pi_bridge,
                "chat_completion",
                lambda *a, **kw: (LiteLLMMessage(role="assistant"), {}),
            )
            retry = client.post("/agent/v1/chat/completions", json={"messages": []})
            assert '"finish_reason": "stop"' in retry.text
        finally:
            release.set()


def test_tool_stream_progress_extends_idle_deadline(bridge, monkeypatch):
    client, _, _ = bridge
    client.headers["Authorization"] = "Bearer secret"

    def generating_tool(messages, **kwargs):
        for _ in range(12):
            time.sleep(0.1)
            kwargs["on_stream_progress"]()
        return LiteLLMMessage(
            role="assistant",
            tool_calls=[
                ToolCall(
                    id="call-1", function=FunctionCall(name="read", arguments="{}")
                )
            ],
        ), {}

    monkeypatch.setattr(pi_bridge, "MODEL_IDLE_SECONDS", 0.5)
    monkeypatch.setattr(pi_bridge, "chat_completion", generating_tool)
    response = client.post("/agent/v1/chat/completions", json={"messages": []})
    assert '"finish_reason": "tool_calls"' in response.text
    assert '"error"' not in response.text


def test_execution_sessions_isolate_model_task_history_and_turns(bridge):
    client, foreground, _ = bridge
    client.headers["Authorization"] = "Bearer secret"
    for session_id in ("a", "b"):
        result = client.post(
            f"/agent/sessions/{session_id}",
            json={
                "model": f"model-{session_id}",
                "problem": f"task-{session_id}",
                "messages": [{"role": "user", "text": f"history-{session_id}"}],
            },
        )
        assert result.status_code == 200
        assert result.json()["model"] == f"model-{session_id}"
        assert f"task-{session_id}" in result.json()["profile"]
    client.post(
        "/agent/turn",
        headers={"X-Coco-Session": "a"},
        json={"user_text": "only A", "text": "A finished"},
    )
    a = client.get("/agent/context", headers={"X-Coco-Session": "a"}).json()
    b = client.get("/agent/context", headers={"X-Coco-Session": "b"}).json()
    assert any("A finished" in message for message in a["history"])
    assert not any("A finished" in message for message in b["history"])
    assert not any("history-a" in message for message in b["history"])
    assert foreground.conversation_history == ["Earlier suggestion"]
    assert (
        client.get("/agent/context", headers={"X-Coco-Session": "unknown"}).status_code
        == 404
    )


def test_only_foreground_execution_updates_coaching_history(bridge):
    client, foreground, _ = bridge
    client.headers["Authorization"] = "Bearer secret"
    for session_id in ("a", "b"):
        client.post(f"/agent/sessions/{session_id}", json={"model": "fake"})
    client.post("/agent/active/b")
    for session_id in ("a", "b"):
        client.post(
            "/agent/turn",
            headers={"X-Coco-Session": session_id},
            json={"user_text": session_id, "text": f"reply-{session_id}"},
        )
    assert any("reply-b" in message for message in foreground.conversation_history)
    assert not any("reply-a" in message for message in foreground.conversation_history)


@pytest.mark.parametrize("enabled", [False, True])
def test_qwen_thinking_options_and_response_separation(bridge, monkeypatch, enabled):
    client, tutor, _ = bridge
    tutor.tutor_agent.model = "hosted_vllm/nvidia/Qwen3.8-27B-NVFP4"
    client.headers["Authorization"] = "Bearer secret"
    received = {}

    def completion(messages, **kwargs):
        received.update(kwargs)
        kwargs["on_reasoning_chunk"]("Private reasoning.")
        kwargs["on_chunk"]("Final answer.")
        return LiteLLMMessage(
            role="assistant",
            tool_calls=[
                ToolCall(
                    id="call-1", function=FunctionCall(name="read", arguments="{}")
                )
            ],
        ), {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    monkeypatch.setattr(pi_bridge, "chat_completion", completion)
    request = {"messages": [{"role": "user", "content": "Hi"}]}
    if enabled:
        request["chat_template_kwargs"] = {"enable_thinking": True}
    response = client.post("/agent/v1/chat/completions", json=request)
    assert received["extra_body"]["chat_template_kwargs"]["enable_thinking"] is enabled
    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ") and line != "data: [DONE]"
    ]
    deltas = [event["choices"][0]["delta"] for event in events]
    assert "".join(d.get("content", "") for d in deltas) == "Final answer."
    assert (
        "".join(d.get("reasoning_content", "") for d in deltas) == "Private reasoning."
    )
    assert any(d.get("tool_calls") for d in deltas)
    assert events[-1]["usage"]["total_tokens"] == 15
