import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

from ag_ui.core import RunAgentInput

from .server import ROOT, Investigator


class FakeMCP:
    """Deterministic transport fixture; no production evidence is fabricated."""

    async def call(self, tool_name, *, case_id, **args):
        order_id = args.get("order_id")
        if tool_name == "get_order":
            data = {"order_id": order_id, "found": True, "order_status": "canceled"}
        elif tool_name == "get_order_items":
            data = {"found": True, "items": []}
        elif tool_name == "get_payments":
            data = {
                "found": True,
                "payments": [
                    {"status": "captured", "payment_reference": "pay_test", "payment_value": 56.47}
                ],
            }
        elif tool_name == "get_policy":
            data = {"canceled_or_unavailable_after_payment": "Refund captured total"}
        else:
            raise AssertionError(tool_name)
        return {"evidence_ref": "ev_TEST_" + uuid4().hex, "domain": tool_name[4:], "data": data}


@asynccontextmanager
async def connect(*args):
    yield FakeMCP()


def request(mode="investigate", q=""):
    return RunAgentInput(
        threadId="test-thread",
        runId=uuid4().hex,
        messages=[{"id": "q", "role": "user", "content": q}] if q else [],
        forwardedProps={"mode": mode, "case_id": "L3A_MOCK_001"},
    )


async def collect(agent, req):
    return [
        e.model_dump(by_alias=True, mode="json", exclude_none=True) async for e in agent.events(req)
    ]


def check_order(events):
    assert events[0]["type"] == "RUN_STARTED"
    assert events[-1]["type"] == "RUN_FINISHED"
    tools, texts, steps = {}, {}, {}
    for e in events:
        t = e["type"]
        if t.startswith("TOOL_CALL_"):
            tools.setdefault(e["toolCallId"], []).append(t)
        if t.startswith("TEXT_MESSAGE_"):
            texts.setdefault(e["messageId"], []).append(t)
        if t.startswith("STEP_"):
            steps.setdefault(e["stepName"], []).append(t)
    assert all(
        t == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"]
        for t in tools.values()
    )
    assert all(
        t[0] == "TEXT_MESSAGE_START"
        and t[-1] == "TEXT_MESSAGE_END"
        and t[1:-1]
        and set(t[1:-1]) == {"TEXT_MESSAGE_CONTENT"}
        for t in texts.values()
    )
    assert all(t == ["STEP_STARTED", "STEP_FINISHED"] for t in steps.values())


def test_stream_and_chat(tmp_path, monkeypatch):
    import shutil

    monkeypatch.setenv("MCP_API_KEY", "sk-team-test-fixture-123456")
    monkeypatch.setenv("MCP_ENDPOINT", "http://127.0.0.1:1/mcp")
    shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    shutil.copytree(ROOT / "inputs", tmp_path / "inputs")
    shutil.copy(ROOT / "case-set.json", tmp_path / "case-set.json")

    async def run():
        agent = Investigator(tmp_path, connector=connect)
        events = await collect(agent, request())
        check_order(events)
        state = None
        for e in events:
            if e["type"] == "STATE_SNAPSHOT":
                state = e["snapshot"]
            if e["type"] == "STATE_DELTA":
                for p in e["delta"]:
                    if p["path"] == "/timeline/-":
                        state["timeline"].append(p["value"])
                    else:
                        state[p["path"][1:]] = p["value"]
        assert state["status"] == "done" and state["output"]["case_id"] == "L3A_MOCK_001"
        assert {
            "case_received",
            "task_assigned",
            "tool_result_consumed",
            "handoff",
            "verification_completed",
            "case_finalized",
        } <= {e["event_type"] for e in state["timeline"]}
        chat = await collect(agent, request("chat", "hoàn bao nhiêu?"))
        check_order(chat)
        assert not any(e["type"].startswith("TOOL_CALL_") for e in chat)
        assert any(
            "56.47" in e.get("delta", "") for e in chat if e["type"] == "TEXT_MESSAGE_CONTENT"
        )

        async def broken(*args):
            raise NotImplementedError()

        failed = await collect(Investigator(tmp_path, solver=broken, connector=connect), request())
        assert failed[0]["type"] == "RUN_STARTED" and failed[-1]["type"] == "RUN_ERROR"
        assert not any(e["type"] == "RUN_FINISHED" for e in failed)

    asyncio.run(run())
