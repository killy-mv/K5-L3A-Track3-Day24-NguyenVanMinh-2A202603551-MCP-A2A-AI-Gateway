"""Inspect case-scoped MCP evidence without producing submission artifacts."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from .cases import load_case_set
from .config import Settings
from .contracts import Contracts
from .mcp_gateway import connect_gateway
from .resilience import ResilientGateway

ORDER_TOOLS = ("get_order", "get_payments", "get_shipment")
DETAIL_TOOLS = ("get_order_items", "get_refunds")
POLICY_TOPICS = ("refund", "payments", "late_delivery", "refund_sla", "data_sources")


async def probe(root: Path, case_ids: list[str], details: bool, policies: bool) -> None:
    settings = Settings.load(root)
    case_set = load_case_set(root)
    contracts = Contracts(root / "contracts" / "schemas")
    async with connect_gateway(settings.mcp_endpoint, settings.team_api_key, contracts) as raw:
        gateway = ResilientGateway(raw)
        available = set(await gateway.list_tools())
        for case_id in case_ids:
            case = case_set.cases[case_id]
            tools = ORDER_TOOLS + DETAIL_TOOLS if details else ORDER_TOOLS
            for order_id in case["referenced_order_ids"]:
                for tool in tools:
                    if tool not in available:
                        raise RuntimeError(f"Missing MCP tool: {tool}")
                    evidence = await gateway.call(tool, case_id=case_id, order_id=order_id)
                    print(json.dumps({"case_id": case_id, "tool": tool, **evidence}))
            if policies:
                if "get_policy" not in available:
                    raise RuntimeError("Missing MCP tool: get_policy")
                for topic in POLICY_TOPICS:
                    evidence = await gateway.call("get_policy", case_id=case_id, topic=topic)
                    print(json.dumps({"case_id": case_id, "tool": "get_policy", **evidence}))
            gateway.forget_case(case_id)
        print("MCP stats:", json.dumps(gateway.stats.as_dict()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_ids", nargs="*", default=["L3A_MOCK_001"])
    parser.add_argument("--details", action="store_true")
    parser.add_argument("--policies", action="store_true")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    asyncio.run(probe(args.root.resolve(), args.case_ids, args.details, args.policies))


if __name__ == "__main__":
    main()
