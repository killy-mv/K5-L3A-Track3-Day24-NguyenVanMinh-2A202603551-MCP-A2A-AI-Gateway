"""Read-only case review MCP App; flags are stored separately."""

import argparse
import json
import re
import threading
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.apps import Apps
from mcp.types import CallToolResult, TextContent

from student_agent.cases import CASE_ID_PATTERN

URI = "ui://case-review/review.html"
ROOT = Path(__file__).resolve().parents[2]
REASON = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")
LOCK = threading.Lock()


def structured(data):
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(data))], structured_content=data
    )


def build_server(root=ROOT):
    root = Path(root).resolve()
    apps = Apps()
    apps.add_html_resource(URI, Path(__file__).with_name("review.html").read_text(encoding="utf-8"))
    flags = root / "review" / "flags.jsonl"

    def read_case(case_id):
        if not CASE_ID_PATTERN.fullmatch(case_id):
            raise ValueError("Invalid case_id")
        path = root / "outputs" / (case_id + ".json")
        if not path.is_file():
            raise ValueError("Case not found")
        output = json.loads(path.read_text(encoding="utf-8"))
        if output["case_id"] != case_id:
            raise ValueError("Mismatched case_id")
        return output

    def read_flags():
        return (
            [
                json.loads(line)
                for line in flags.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            if flags.exists()
            else []
        )

    @apps.tool(resource_uri=URI)
    def review_case(case_id: str) -> CallToolResult:
        """Review an existing investigation and its evidence provenance."""
        o = read_case(case_id)
        events = []
        for line in (root / "traces" / "trace.jsonl").read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            if e["case_id"] == case_id:
                events.append(e)
        links = {}
        for e in events:
            if e["event_type"] == "tool_result_consumed":
                for ref in e.get("evidence_refs", []):
                    links.setdefault(ref, set()).add(e["actor"])
        data = {
            "case_id": case_id,
            "assessment": o["assessment"],
            "financial_resolution": o["financial_resolution"],
            "responsible_parties": o["root_cause_analysis"]["responsible_parties"],
            "data_conflicts": o["data_conflicts"],
            "timeline": [
                {k: e[k] for k in ("actor", "event_type", "decision_code", "occurred_at") if k in e}
                for e in events
            ],
            "evidence_refs": [
                {"ref": ref, "agents": sorted(links.get(ref, [])), "linked": bool(links.get(ref))}
                for ref in o["evidence_refs"]
            ],
        }
        return CallToolResult(
            content=[
                TextContent(
                    type="text",
                    text=(
                        f"{case_id}: {o['assessment']['primary_issue']}, "
                        f"refund BRL {o['financial_resolution']['recommended_refund_brl']}, "
                        f"{sum(not e['linked'] for e in data['evidence_refs'])} unlinked refs."
                    ),
                )
            ],
            structured_content=data,
        )

    @apps.tool(resource_uri=URI, visibility=["app"])
    def flag_case(case_id: str, reason_code: str) -> CallToolResult:
        """Flag a case for review without modifying its output."""
        read_case(case_id)
        if not REASON.fullmatch(reason_code):
            raise ValueError("Invalid reason_code")
        row = {"case_id": case_id, "reason_code": reason_code}
        with LOCK:
            existing = read_flags()
            if row in existing:
                return structured({"flagged": True, "created": False, **row})
            flags.parent.mkdir(parents=True, exist_ok=True)
            with flags.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
        return structured({"flagged": True, "created": True, **row})

    server = MCPServer("case-review", extensions=[apps])

    @server.tool()
    def list_cases() -> CallToolResult:
        """List available completed cases."""
        return structured(
            {
                "cases": sorted(
                    p.stem
                    for p in (root / "outputs").glob("*.json")
                    if CASE_ID_PATTERN.fullmatch(p.stem)
                )
            }
        )

    @server.tool()
    def list_flagged() -> CallToolResult:
        """List flags recorded by the app."""
        with LOCK:
            return structured({"flags": read_flags()})

    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--stdio", action="store_true")
    args = parser.parse_args()
    server = build_server()
    if args.stdio:
        server.run("stdio")
    else:
        server.run("streamable-http", host="127.0.0.1", port=args.port)
