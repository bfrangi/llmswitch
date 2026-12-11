from __future__ import annotations

import json

import pytest
from fastapi import Request, Response

from llmswitch.providers.base import without_empty_enum_values
from tests.conftest import ANTHROPIC_SSE

pytestmark = pytest.mark.anyio

CLIENT_HEADERS = {
    "authorization": "Bearer oauth-token",
    "x-api-key": "sk-client",
    "anthropic-version": "2023-06-01",
    "anthropic-beta": "oauth-2025-04-20,interleaved-thinking",
    "x-claude-code-session-id": "s1",
    "content-type": "application/json",
}


async def test_prefixed_model_is_rewritten_and_streamed_verbatim(client, recorder) -> None:
    body = {
        "model": "ollama/qwen3:14b",
        "max_tokens": 5,
        "stream": True,
        "messages": [{"role": "user", "content": "hi"}],
    }
    r = await client.post("/v1/messages?beta=true", json=body, headers=CLIENT_HEADERS)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["request-id"] == "req_x"
    assert r.headers["anthropic-ratelimit-unified-status"] == "allowed"
    assert r.content == ANTHROPIC_SSE
    up = recorder.last
    assert up["host"] == "ollama.test" and up["path"] == "/v1/messages" and up["query"] == "beta=true"
    assert up["json"]["model"] == "qwen3:14b"
    # credentials never leak to a provider without passthrough; everything else is forwarded as an open list
    assert "authorization" not in up["headers"] and "x-api-key" not in up["headers"]
    assert up["headers"]["anthropic-beta"] == CLIENT_HEADERS["anthropic-beta"]
    assert up["headers"]["x-claude-code-session-id"] == "s1"


async def test_passthrough_keeps_bytes_and_credentials(client, recorder) -> None:
    raw = b'{"model": "claude-opus-5-5",  "max_tokens": 5, "messages": [{"role": "user", "content": "hi"}]}'
    r = await client.post("/v1/messages", content=raw, headers=CLIENT_HEADERS)
    assert r.status_code == 200
    assert r.json()["content"][0]["text"] == "hello"
    up = recorder.last
    assert up["host"] == "anthropic.test"
    assert up["raw"] == raw, "unchanged model must forward the client's exact bytes"
    assert up["headers"]["authorization"] == "Bearer oauth-token"
    assert up["headers"]["x-api-key"] == "sk-client"
    assert "host" in up["headers"] and up["headers"]["host"] == "anthropic.test"


async def test_upstream_error_body_is_forwarded_unmodified(client) -> None:
    r = await client.post("/v1/messages", json={"model": "anthropic/bad", "messages": []}, headers=CLIENT_HEADERS)
    assert r.status_code == 400
    assert r.json() == {"type": "error", "error": {"type": "invalid_request_error", "message": "upstream says no"}}


async def test_compat_surgery_and_configured_headers(client, recorder) -> None:
    body = {
        "model": "strict/m",
        "max_tokens": 1,
        "messages": [],
        "context_management": {"edits": []},
        "tools": [{"name": "t", "input_schema": {}, "strict": True}],
    }
    r = await client.post("/v1/messages", json=body, headers=CLIENT_HEADERS)
    assert r.status_code == 200
    up = recorder.last
    assert "context_management" not in up["json"]
    assert up["json"]["tools"] == [{"name": "t", "input_schema": {}}]
    assert "anthropic-beta" not in up["headers"]
    assert up["headers"]["x-extra"] == "1"


LINKS_SCHEMA = {
    "type": "object",
    "properties": {
        "links": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "platform": {"type": "string", "enum": ["", "web", "video"]},
                    "kind": {"type": "string", "enum": [""]},
                    "enum": {"type": "string", "enum": ["a", "b"]},
                },
            },
        },
    },
}


async def test_compat_drops_empty_enum_values_from_tool_schemas(client, recorder) -> None:
    tools = [{"name": "add_links", "input_schema": LINKS_SCHEMA}, {"type": "web_search_20250305", "name": "web_search"}]
    body = {"model": "strict/m", "max_tokens": 1, "messages": [], "tools": tools}
    r = await client.post("/v1/messages", json=body, headers=CLIENT_HEADERS)
    assert r.status_code == 200
    sent = recorder.last["json"]["tools"]
    assert sent[0]["input_schema"]["properties"]["links"]["items"]["properties"] == {
        "platform": {"type": "string", "enum": ["web", "video"]},
        "kind": {"type": "string"},
        "enum": {"type": "string", "enum": ["a", "b"]},
    }
    assert sent[1] == tools[1]


async def test_empty_enum_values_pass_through_without_the_compat_option(client, recorder) -> None:
    raw = json.dumps(
        {
            "model": "claude-opus-5-5",
            "messages": [],
            "tools": [{"name": "add_links", "input_schema": LINKS_SCHEMA}],
        }
    ).encode()
    r = await client.post("/v1/messages", content=raw, headers=CLIENT_HEADERS)
    assert r.status_code == 200
    assert recorder.last["raw"] == raw


def test_without_empty_enum_values_keeps_clean_schemas_identical() -> None:
    clean = {"type": "object", "properties": {"p": {"enum": ["a"]}, "q": {"anyOf": [{"enum": [0, False]}]}}}
    assert without_empty_enum_values(clean) is clean
    dirty = {"anyOf": [{"enum": ["", None]}, {"type": "string"}]}
    assert without_empty_enum_values(dirty) == {"anyOf": [{"enum": [None]}, {"type": "string"}]}
    assert dirty == {"anyOf": [{"enum": ["", None]}, {"type": "string"}]}, "the client's schema is not mutated"


async def test_openai_key_is_injected_and_translated(client, recorder) -> None:
    body = {
        "model": "openai/gpt-x",
        "max_tokens": 9,
        "system": "be brief",
        "messages": [{"role": "user", "content": "hi"}],
    }
    r = await client.post("/v1/messages", json=body, headers=CLIENT_HEADERS)
    assert r.status_code == 200
    msg = r.json()
    assert msg["type"] == "message" and msg["model"] == "openai/gpt-x"
    assert msg["content"] == [{"type": "text", "text": "Hello there"}]
    assert msg["stop_reason"] == "end_turn" and msg["usage"] == {"input_tokens": 7, "output_tokens": 2}
    up = recorder.last
    assert up["path"] == "/v1/chat/completions"
    assert up["headers"]["authorization"] == "Bearer sk-test" and "x-api-key" not in up["headers"]
    assert up["json"]["messages"][0] == {"role": "system", "content": "be brief"}
    assert up["json"]["model"] == "gpt-x" and up["json"]["max_tokens"] == 9


async def test_openai_stream_becomes_anthropic_events(client) -> None:
    body = {"model": "openai/gpt-x", "max_tokens": 9, "stream": True, "messages": [{"role": "user", "content": "hi"}]}
    r = await client.post("/v1/messages", json=body, headers=CLIENT_HEADERS)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:")]
    types = [e["type"] for e in events]
    assert types == [
        "message_start",
        "content_block_start",
        "content_block_delta",
        "content_block_delta",
        "content_block_stop",
        "content_block_start",
        "content_block_delta",
        "content_block_delta",
        "content_block_stop",
        "message_delta",
        "message_stop",
    ]
    assert events[1]["content_block"]["type"] == "text" and events[5]["content_block"] == {
        "type": "tool_use",
        "id": "call_1",
        "name": "read",
        "input": {},
    }
    assert "".join(e["delta"]["partial_json"] for e in events[6:8]) == '{"path":"a.py"}'
    assert events[9]["delta"]["stop_reason"] == "tool_use" and events[9]["usage"] == {
        "input_tokens": 10,
        "output_tokens": 5,
    }


async def test_count_tokens(client) -> None:
    r = await client.post(
        "/v1/messages/count_tokens", json={"model": "claude-x", "messages": []}, headers=CLIENT_HEADERS
    )
    assert r.status_code == 200 and r.json() == {"input_tokens": 42}
    r = await client.post(
        "/v1/messages/count_tokens", json={"model": "ollama/qwen3:14b", "messages": []}, headers=CLIENT_HEADERS
    )
    assert r.status_code == 404 and r.json()["error"]["type"] == "not_found_error"
    r = await client.post(
        "/v1/messages/count_tokens", json={"model": "openai/gpt-x", "messages": []}, headers=CLIENT_HEADERS
    )
    assert r.status_code == 404 and "OpenAI" in r.json()["error"]["message"]


async def test_model_listing(client) -> None:
    r = await client.get("/v1/models")
    data = r.json()["data"]
    ids = [m["id"] for m in data]
    assert "opus" in ids  # bare alias launches as-is
    assert "ollama/qwen3:14b" in ids and "openai/gpt-x" in ids
    qwen = next(m for m in data if m["id"] == "ollama/qwen3:14b")
    assert "14.8B" in qwen["description"] and "ctx 40k" in qwen["description"] and "tools" in qwen["description"]
    rich = (await client.get("/llmswitch/models")).json()
    assert rich["providers"]["ollama"]["ok"] is True and rich["providers"]["strict"]["ok"] is True
    entry = next(m for m in rich["models"] if m["id"] == "ollama/qwen3:14b")
    assert entry["launch_id"] == "ollama/qwen3:14b" and entry["details"]["context_length"] == 40960


async def test_bare_name_on_two_providers_is_ambiguous(client) -> None:
    r = await client.post("/v1/messages", json={"model": "shared-model", "messages": []}, headers=CLIENT_HEADERS)
    assert r.status_code == 404
    msg = r.json()["error"]["message"]
    assert "ollama/shared-model" in msg and "openai/shared-model" in msg


async def test_errors_and_probes(client) -> None:
    assert (await client.head("/api/hello")).status_code == 200
    assert (await client.get("/healthz")).json()["service"] == "llmswitch"
    r = await client.post("/v1/messages", json={"messages": []})
    assert r.status_code == 400 and "'model' is required" in r.json()["error"]["message"]
    r = await client.post("/v1/messages", content=b"not json", headers={"content-type": "application/json"})
    assert r.status_code == 400
    r = await client.post("/v1/messages", json={"model": "nowhere/x", "messages": []})
    assert r.status_code == 404 and "nowhere/x" in r.json()["error"]["message"]
    r = await client.get("/v1/complete")
    assert r.status_code == 404 and r.json()["type"] == "error"


async def test_antigravity_discovery_and_count_tokens(recorder) -> None:
    from pathlib import Path

    import httpx
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    from llmswitch.config import parse_config
    from llmswitch.gateway import create_app

    ag_app = FastAPI()

    @ag_app.get("/v1/models")
    async def get_models(request: Request) -> Response:
        return JSONResponse(
            {
                "object": "list",
                "data": [
                    {
                        "id": "gemini-3.8-flash-high",
                        "object": "model",
                        "description": "Gemini 3.8 Flash (High)",
                    }
                ],
            }
        )

    @ag_app.post("/v1/messages/count_tokens")
    async def count_tokens(request: Request) -> Response:
        return JSONResponse({"type": "error", "error": {"type": "not_implemented"}}, status_code=501)

    @ag_app.post("/v1/messages")
    async def messages(request: Request) -> Response:
        return JSONResponse(
            {"id": "msg_ag", "model": "gemini-3.8-flash-high", "content": [{"type": "text", "text": "ag hello"}]}
        )

    cfg = parse_config(
        {
            "gateway": {"port": 11436},
            "providers": {
                "antigravity": {
                    "protocol": "antigravity",
                    "base_url": "http://ag.test/v1",
                    "models": "antigravity",
                    "match": ["gemini-*"],
                }
            },
        },
        Path("/tmp/test_ag.yaml"),
    )

    upstream = httpx.AsyncClient(transport=httpx.ASGITransport(app=ag_app))
    app = create_app(cfg, http=upstream)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://client") as client,
    ):
        # 1. Models discovered even with /v1 in base_url and no auth
        r = await client.get("/llmswitch/models")
        assert r.status_code == 200
        models = r.json()["models"]
        assert len(models) == 1
        assert models[0]["launch_id"] == "gemini-3.8-flash-high"
        assert models[0]["display_name"] == "Gemini 3.8 Flash (High)"
        assert models[0]["description"] == "", "a description that only repeats the name is dropped"

        # 2. Token counting converts 501 into 404 for Claude Code compatibility
        r = await client.post(
            "/v1/messages/count_tokens",
            json={"model": "gemini-3.8-flash-high", "messages": [{"role": "user", "content": "hi"}]},
            headers=CLIENT_HEADERS,
        )
        assert r.status_code == 404
        assert r.json()["error"]["type"] == "not_found_error"

        # 3. Message routing to antigravity succeeds with URL normalized
        r = await client.post(
            "/v1/messages",
            json={"model": "gemini-3.8-flash-high", "messages": [{"role": "user", "content": "hi"}]},
            headers=CLIENT_HEADERS,
        )
        assert r.status_code == 200
        assert r.json()["content"][0]["text"] == "ag hello"
    await upstream.aclose()


# What other models leave in a conversation: Gemini through antigravity-claude-proxy puts a
# thoughtSignature on tool_use blocks and sends unsigned thinking; the native gemini provider
# signs thinking blocks with its own tag; a Claude turn carries a real signature.
MIXED_HISTORY = [
    {"role": "user", "content": "hi"},
    {
        "role": "assistant",
        "content": [
            {"type": "thinking", "thinking": "gemini via proxy", "signature": ""},
            {"type": "tool_use", "id": "t1", "name": "Bash", "input": {}, "thoughtSignature": "CiQB"},
        ],
    },
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]},
    {
        "role": "assistant",
        "content": [
            {"type": "thinking", "thinking": "native gemini", "signature": "llmswitch.gemini:SIG"},
            {"type": "thinking", "thinking": "claude", "signature": "EqQBCkgI"},
            {"type": "text", "text": "done"},
        ],
    },
    {"role": "user", "content": "next"},
]


async def test_strict_upstream_gets_a_clean_history_and_system(client, recorder) -> None:
    body = {
        "model": "strict/m",
        "max_tokens": 1,
        "system": [{"type": "text", "text": "You are Claude Code."}, {"type": "text", "text": "Be brief."}],
        "messages": MIXED_HISTORY,
    }
    r = await client.post("/v1/messages", json=body, headers=CLIENT_HEADERS)
    assert r.status_code == 200
    sent = recorder.last["json"]
    assert "system" not in sent
    system, *history = sent["messages"]
    assert system == {"role": "system", "content": body["system"]}, "the system prompt opens the conversation"
    assert history[1]["content"] == [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]
    assert history[3]["content"] == [
        {"type": "thinking", "thinking": "claude", "signature": "EqQBCkgI"},
        {"type": "text", "text": "done"},
    ]
    assert history[2] == MIXED_HISTORY[2], "untouched turns are forwarded as they came"


async def test_gateway_signatures_never_reach_another_provider(client, recorder) -> None:
    body = {"model": "ollama/qwen3:14b", "max_tokens": 1, "messages": MIXED_HISTORY}
    r = await client.post("/v1/messages", json=body, headers=CLIENT_HEADERS)
    assert r.status_code == 200
    sent = recorder.last["json"]
    assert sent["messages"][1] == MIXED_HISTORY[1], "without compat options, only the gateway's own tags go"
    assert [b.get("signature") for b in sent["messages"][3]["content"]] == ["EqQBCkgI", None]


async def test_clean_history_keeps_the_client_bytes(client, recorder) -> None:
    raw = (
        b'{"model": "claude-opus-5-5", "messages": [{"role": "assistant", "content": '
        b'[{"type": "thinking", "thinking": "x", "signature": "EqQB"}]}]}'
    )
    r = await client.post("/v1/messages", content=raw, headers=CLIENT_HEADERS)
    assert r.status_code == 200
    assert recorder.last["raw"] == raw


async def test_a_turn_left_empty_is_left_out(client, recorder) -> None:
    history = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": [{"type": "thinking", "thinking": "only this", "signature": ""}]},
        {"role": "user", "content": "again"},
    ]
    r = await client.post("/v1/messages", json={"model": "strict/m", "messages": history}, headers=CLIENT_HEADERS)
    assert r.status_code == 200
    assert recorder.last["json"]["messages"] == [history[0], history[2]]
