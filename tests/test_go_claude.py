"""The client for Claude in Go has to read answers and count their cost as the Python service does.

This writes down what the library of Anthropic makes of invented streams, and ``internal/claude`` and ``internal/model``
have to come to the same. After a change: ``CLAWDIGGER_WRITE_CASES=1 pytest tests/test_go_claude.py``.
"""

from __future__ import annotations

import json
import random
from typing import Any

import anthropic
import httpx2
from test_go_github import INTERNAL, check

from clawdigger import limits
from clawdigger.engine import AskingProvider
from clawdigger.provider import (
    BATCH_SHARE,
    PRICES,
    SMALL_PRICES,
    Tool,
    Usage,
    _usage,
    plain_block,
)

USAGE = {"input_tokens": 12, "output_tokens": 1, "cache_creation_input_tokens": 700, "cache_read_input_tokens": 90,
         "cache_creation": {"ephemeral_5m_input_tokens": 500, "ephemeral_1h_input_tokens": 200}, "service_tier": "standard"}
TEXT = ({"type": "text", "text": ""}, [{"type": "text_delta", "text": part} for part in ("ä <b>", " & \u2028", "\n\"x\" 🦀")])
THINKING = ({"type": "thinking", "thinking": "", "signature": ""},
            [{"type": "thinking_delta", "thinking": "Hm, "}, {"type": "thinking_delta", "thinking": "yes"}, {"type": "signature_delta", "signature": "c2ln+/="}])
SILENT = ({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": "b25seQ=="}])
HIDDEN: Any = ({"type": "redacted_thinking", "data": "ZGF0YQ=="}, [])
CALL = ({"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {}, "caller": {"type": "direct"}},
        [{"type": "input_json_delta", "partial_json": part} for part in ("", '{"path": "a/\\u00e4', '.py", "first', '_line": 1, "deep": {"x": [1.50, null]}}')])
EMPTY: Any = ({"type": "tool_use", "id": "toolu_2", "name": "list", "input": {}}, [])
CITED = ({"type": "text", "text": "", "citations": None}, [
    {"type": "text_delta", "text": "so"},
    *({"type": "citations_delta", "citation": {"type": "char_location", "cited_text": text, "document_index": 0, "document_title": None,
                                               "start_char_index": 0, "end_char_index": 1, "file_id": None}} for text in "ab")])
BEGUN = ({"type": "text", "text": "already "}, [{"type": "text_delta", "text": "here"}])

STREAMS: dict[str, tuple[list[Any], str, dict[str, Any]]] = {
    "text": ([TEXT], "end_turn", {"output_tokens": 77}),
    "thinking and calls": ([THINKING, TEXT, CALL, EMPTY], "tool_use", {"output_tokens": 5, "input_tokens": 13, "cache_read_input_tokens": None}),
    "silent thinking": ([SILENT, HIDDEN, TEXT], "end_turn", {"output_tokens": 5, "cache_creation_input_tokens": 900, "cache_read_input_tokens": 91}),
    "citations": ([CITED, BEGUN], "end_turn", {"output_tokens": 5}),
    "nothing": ([], "refusal", {"output_tokens": 0}),
    "too long": ([TEXT], "max_tokens", {"output_tokens": 32000}),
    "no schema": ([TEXT], "schema_enforcement_failed", {"output_tokens": 9}),
}


def stream(blocks: list[Any], stop: str, last: dict[str, Any]) -> str:
    events: list[dict[str, Any]] = [
        {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [],
                                              "stop_reason": None, "stop_sequence": None, "usage": USAGE}},
        {"type": "ping"}]
    for index, (block, deltas) in enumerate(blocks):
        events += [{"type": "content_block_start", "index": index, "content_block": block},
                   *({"type": "content_block_delta", "index": index, "delta": delta} for delta in deltas),
                   {"type": "content_block_stop", "index": index}]
    events += [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": last}, {"type": "message_stop"}]
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n" for event in events)


def counted(usage: Usage) -> dict[str, int]:
    return {"input": usage.input, "output": usage.output, "write": usage.cache_write, "write_hour": usage.cache_write_hour, "read": usage.cache_read}


def read(text: str) -> dict[str, Any]:
    """Through the real library."""
    answer = httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=text.encode())
    client = anthropic.Anthropic(api_key="x", http_client=httpx2.Client(transport=httpx2.MockTransport(lambda _request: answer)))
    with client.messages.stream(model="claude-opus-5-6", max_tokens=1, messages=[{"role": "user", "content": "x"}]) as found:
        message = found.get_final_message()
    return {"stream": text, "content": [plain_block(block) for block in message.content], "stop": message.stop_reason, "usage": counted(_usage(message.usage))}


def test_answers_are_up_to_date() -> None:
    check(INTERNAL / "claude" / "testdata" / "streams.json", [{"name": name} | read(stream(*one)) for name, one in STREAMS.items()], short=True)


def test_costs_are_up_to_date() -> None:
    dice, found = random.Random(7), []  # noqa: S311 (the same numbers every time)
    for model in [*PRICES, *SMALL_PRICES]:
        for top in (3, 1000, 90_000, 2_000_000):
            hour, minutes = dice.randint(0, top), dice.randint(0, top)
            usage = Usage(dice.randint(0, top), dice.randint(0, top), hour + minutes, dice.randint(0, top), 1, hour)
            whole = usage.cost(model)
            found += [{"model": model, "usage": counted(usage), "batched": batched, "dollars": whole * (BATCH_SHARE if batched else 1)}
                      for batched in (False, True)]
    check(INTERNAL / "model" / "testdata" / "costs.json", found, short=True)


def test_estimates_are_up_to_date() -> None:
    dice, found = random.Random(8), []  # noqa: S311 (the same numbers every time)
    for model in PRICES:
        for count in (0, 2, 3, 6, 20):
            earlier = [(dice.randint(0, 9000), dice.choice([0, round(dice.uniform(0.05, 9), 6)])) for _ in range(count)]
            lines = dice.choice([0, 1, 250, 12_000])
            found.append({"model": model, "lines": lines, "earlier": earlier, "dollars": limits.estimate(model, lines, earlier),
                          "part": limits.estimate_part(model, lines, earlier)})
    check(INTERNAL / "model" / "testdata" / "estimates.json", found, short=True)


class Listener:
    """Takes what the engine asks for, and answers like the model. @relation(REV-903, scope=class)"""

    def __init__(self) -> None:
        self.requests: list[Any] = []
        call = {"type": "tool_use", "id": "toolu_1", "name": "read", "input": {"path": "ä"}, "caller": {"type": "direct"}}
        self.answers = [("tool_use", [{"type": "thinking", "thinking": "", "signature": "eA=="}, call, {**call, "id": "toolu_2", "name": "gone"}]),
                        ("schema_enforcement_failed", []), ("end_turn", [{"type": "text", "text": "{}"}])]

    def ask(self, what: str, request: Any) -> Any:
        assert what == "message"
        self.requests.append(json.loads(json.dumps(request, default=plain_block)))
        stop, content = self.answers.pop(0)
        return {"batched": False, "message": {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": content, "stop_reason": stop,
                                              "usage": {"input_tokens": 1, "output_tokens": 1}}}


def test_requests_are_up_to_date() -> None:
    """Go has to let through what the engine really sends. @relation(REV-903, scope=function)"""
    found = []
    schema = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False}
    for hour in (False, True):
        for tools in ([], [Tool("read", "reads <a> & b", schema, lambda given: f"{given['path']} \u2028")]):
            listener = Listener()
            AskingProvider(listener, "claude-opus-5-6", "high", hour).ask("S", "M \x00", "T", tools, schema)  # type: ignore[arg-type]
            found += [{"hour": hour, "request": request} for request in listener.requests]
    check(INTERNAL / "engine" / "testdata" / "requests.json", found, short=True)
