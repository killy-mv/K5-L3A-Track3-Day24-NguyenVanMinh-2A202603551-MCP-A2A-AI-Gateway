import asyncio
import json
from pathlib import Path

from mcp import Client

from student_agent.fallback import insufficient_evidence_output

from .server import URI, build_server


def test_review_protocol(tmp_path: Path):
    cid = "CASE_001"
    ref = "ev_TEST_012345678901234567890123456789"
    missing = "ev_TEST_abcdefghijklmnopqrstuvwxyz"
    (tmp_path / "outputs").mkdir()
    (tmp_path / "traces").mkdir()
    output = insufficient_evidence_output(cid, reason="TEST_MISSING", evidence_refs=[ref, missing])
    path = tmp_path / "outputs" / (cid + ".json")
    path.write_text(json.dumps(output), encoding="utf-8")
    trace = {
        "case_id": cid,
        "event_type": "tool_result_consumed",
        "actor": "order-agent",
        "occurred_at": "2026-01-01T00:00:00Z",
        "evidence_refs": [ref],
    }
    (tmp_path / "traces" / "trace.jsonl").write_text(json.dumps(trace) + "\n", encoding="utf-8")
    original = path.read_bytes()

    async def check():
        async with Client(build_server(tmp_path)) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert tools["review_case"].meta["ui"]["resourceUri"] == URI
            assert tools["flag_case"].meta["ui"]["visibility"] == ["app"]
            resource = (await c.read_resource(URI)).contents[0]
            assert resource.mime_type == "text/html;profile=mcp-app"
            assert "ui/initialize" in resource.text
            r = await c.call_tool("review_case", {"case_id": cid})
            assert not r.is_error and r.content
            refs = r.structured_content["evidence_refs"]
            assert refs[0]["agents"] == ["order-agent"] and refs[0]["linked"]
            assert not refs[1]["linked"]
            assert (await c.call_tool("review_case", {"case_id": "../secrets"})).is_error
            assert (await c.call_tool("flag_case", {"case_id": cid, "reason_code": "bad"})).is_error
            args = {"case_id": cid, "reason_code": "LOW_CONFIDENCE"}
            first = await c.call_tool("flag_case", args)
            second = await c.call_tool("flag_case", args)
            assert first.structured_content["created"] and not second.structured_content["created"]
            assert (await c.call_tool("list_cases", {})).structured_content["cases"] == [cid]
            assert len((await c.call_tool("list_flagged", {})).structured_content["flags"]) == 1

    asyncio.run(check())
    assert path.read_bytes() == original
    assert len((tmp_path / "review" / "flags.jsonl").read_text().splitlines()) == 1
