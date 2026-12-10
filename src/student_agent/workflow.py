from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value: Any) -> Decimal:
    result = Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    if not result.is_finite() or result < ZERO:
        raise ValueError("Invalid non-negative monetary amount")
    return result


def unique_ids(values: Any) -> list[str]:
    return list(dict.fromkeys(v for v in values if isinstance(v, str) and v))[:20]


@dataclass
class CaseContext:
    case_id: str
    gateway: ResilientGateway
    trace: TraceWriter
    refs: list[str] = field(default_factory=list)
    observed: dict[str, set[str]] = field(default_factory=dict)

    def record_entities(self, data: Any) -> None:
        if isinstance(data, dict):
            if data.get("found") is False:
                return
            for key, value in data.items():
                if (
                    key
                    in {
                        "order_id",
                        "item_id",
                        "seller_id",
                        "payment_reference",
                        "shipment_id",
                        "refund_id",
                        "carrier_id",
                        "customer_id",
                    }
                    and isinstance(value, str)
                    and value
                ):
                    self.observed.setdefault(key, set()).add(value)
                elif isinstance(value, (dict, list)):
                    self.record_entities(value)
        elif isinstance(data, list):
            for entry in data:
                self.record_entities(entry)

    def assign(self, agent: str, code: str) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="task_assigned",
            actor="coordinator",
            target=agent,
            decision_code=code,
        )

    async def fetch(self, agent: str, tool: str, **args: str) -> dict[str, Any]:
        evidence = await self.gateway.call(tool, case_id=self.case_id, **args)
        ref = evidence["evidence_ref"]
        if ref not in self.refs:
            self.refs.append(ref)
        self.trace.emit(
            case_id=self.case_id,
            event_type="tool_result_consumed",
            actor=agent,
            tool_name=tool,
            evidence_refs=[ref],
        )
        self.record_entities(evidence["data"])
        return evidence["data"]

    def handoff(self, agent: str, code: str, start: int) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="handoff",
            actor=agent,
            target="coordinator",
            decision_code=code,
            evidence_refs=self.refs[start:],
        )


async def order_agent(ctx: CaseContext, order_id: str) -> tuple[dict, list[dict], bool]:
    start = len(ctx.refs)
    ctx.assign("order-agent", "LOOKUP_ORDER")
    order = await ctx.fetch("order-agent", "get_order", order_id=order_id)
    if order.get("found") is False:
        ctx.handoff("order-agent", "ORDER_NOT_FOUND", start)
        return order, [], False
    item_data = await ctx.fetch("order-agent", "get_order_items", order_id=order_id)
    items = item_data.get("items", [])
    if order.get("order_status") == "unavailable":
        for seller_id in unique_ids(i.get("seller_id") for i in items):
            await ctx.fetch("order-agent", "get_seller", seller_id=seller_id)
    ctx.handoff("order-agent", "ORDER_FOUND", start)
    return order, items, item_data.get("found") is not False


async def payment_agent(ctx: CaseContext, order_id: str) -> tuple[list[dict], bool]:
    start = len(ctx.refs)
    ctx.assign("payment-agent", "CHECK_PAYMENTS")
    data = await ctx.fetch("payment-agent", "get_payments", order_id=order_id)
    captures = [p for p in data.get("payments", []) if p.get("status") == "captured"]
    ctx.handoff("payment-agent", "PAYMENTS_CHECKED", start)
    return captures, data.get("found") is not False


async def policy_agent(ctx: CaseContext, topic: str) -> dict:
    start = len(ctx.refs)
    ctx.assign("policy-agent", "LOOKUP_POLICY")
    data = await ctx.fetch("policy-agent", "get_policy", topic=topic)
    ctx.handoff("policy-agent", "POLICY_FOUND", start)
    return data


def claim_route(message: str) -> str:
    message = message.lower()
    if (
        "where is the refund" in message
        or "haven't received my refund" in message
        or "refund status" in message
    ):
        return "refund"
    if any(
        term in message
        for term in (
            "late",
            "promised date",
            "never received",
            "delivery",
            "package",
        )
    ):
        return "shipment"
    return "payment"


def entities(order: dict, items: list[dict], captures: list[dict]) -> dict:
    return {
        "order_ids": unique_ids([order.get("order_id")] if order.get("found") is not False else []),
        "item_ids": unique_ids(i.get("item_id") for i in items),
        "seller_ids": unique_ids(i.get("seller_id") for i in items),
        "payment_references": unique_ids(p.get("payment_reference") for p in captures),
        "shipment_ids": [],
    }


def refund_line(reason: str, amount: Decimal, entity_id: str | None) -> dict:
    return {"reason_code": reason, "amount_brl": float(amount), "entity_id": entity_id}


def make_output(
    ctx: CaseContext,
    affected: dict,
    issue: str,
    cause: str,
    party: str,
    action: str,
    lines: list[dict],
    *,
    party_id: str | None = None,
    confidence: float = 0.95,
    status: str = "action_required",
) -> dict:
    total = sum((money(line["amount_brl"]) for line in lines), ZERO)
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": ctx.case_id,
        "assessment": {"primary_issue": issue, "case_status": status, "confidence": confidence},
        "affected_entities": affected,
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": cause, "rank": 1}],
            "responsible_parties": [{"party_type": party, "party_id": party_id}],
        },
        "evidence_refs": list(ctx.refs),
        "data_conflicts": [],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": float(total),
            "refund_lines": lines,
        },
        "resolution_actions": [action],
    }


def unresolved(ctx: CaseContext, reason: str, affected: dict | None = None) -> dict:
    output = insufficient_evidence_output(ctx.case_id, reason=reason, evidence_refs=ctx.refs)
    if affected is not None:
        output["affected_entities"] = affected
    return output


def duplicate_captures(captures: list[dict]) -> list[dict]:
    seen = set()
    duplicates = []
    for payment in sorted(
        captures, key=lambda p: (p.get("payment_sequential", 0), p.get("captured_at") or "")
    ):
        authorization = payment.get("authorization_id")
        if not authorization:
            continue
        key = (authorization, money(payment["payment_value"]))
        if key in seen:
            duplicates.append(payment)
        seen.add(key)
    return duplicates


async def resolve_payment(
    ctx: CaseContext,
    order: dict,
    items: list[dict],
    items_found: bool,
    captures: list[dict],
    payments_found: bool,
) -> dict:
    affected = entities(order, items, captures)
    if not payments_found or not captures:
        return unresolved(ctx, "PAYMENT_EVIDENCE_MISSING", affected)
    order_id = order["order_id"]
    total = sum((money(p["payment_value"]) for p in captures), ZERO)
    status = order.get("order_status")
    if status in {"canceled", "unavailable"} and total > ZERO:
        policy = await policy_agent(ctx, "refund")
        if not policy.get("canceled_or_unavailable_after_payment"):
            return unresolved(ctx, "REFUND_POLICY_MISSING", affected)
        if status == "canceled":
            return make_output(
                ctx,
                affected,
                "canceled_order_paid",
                "CANCELED_ORDER_PAID",
                "platform",
                "ISSUE_REFUND",
                [refund_line("CANCELED_ORDER_PAID", total, order_id)],
            )
        seller_ids = affected["seller_ids"]
        return make_output(
            ctx,
            affected,
            "unavailable_order_paid",
            "UNAVAILABLE_ORDER_PAID",
            "seller",
            "ISSUE_REFUND",
            [refund_line("UNAVAILABLE_ORDER_PAID", total, order_id)],
            party_id=seller_ids[0] if len(seller_ids) == 1 else None,
        )
    policy = await policy_agent(ctx, "payments")
    duplicates = duplicate_captures(captures)
    if duplicates and policy.get("duplicate_capture"):
        lines = [
            refund_line("DUPLICATE_CAPTURE", money(p["payment_value"]), p["payment_reference"])
            for p in duplicates
        ]
        return make_output(
            ctx,
            affected,
            "duplicate_charge",
            "DUPLICATE_CAPTURE",
            "payment_provider",
            "REFUND_DUPLICATE_CHARGE",
            lines,
        )
    if not items_found or not items:
        return unresolved(ctx, "ITEM_EVIDENCE_MISSING", affected)
    expected = sum((money(i["price"]) + money(i["freight_value"]) for i in items), ZERO)
    if total > expected and policy.get("overcharge"):
        return make_output(
            ctx,
            affected,
            "payment_mismatch",
            "PAYMENT_OVERCHARGE",
            "platform",
            "REFUND_OVERCHARGE",
            [refund_line("PAYMENT_OVERCHARGE", total - expected, order_id)],
        )
    if total == expected and len(captures) > 1 and policy.get("split_payment"):
        return make_output(
            ctx,
            affected,
            "valid_split_payment",
            "VALID_SPLIT_PAYMENT",
            "customer",
            "EXPLAIN_SPLIT_PAYMENT",
            [],
            status="no_action",
        )
    if total == expected and policy.get("overcharge") and status not in {"canceled", "unavailable"}:
        return make_output(
            ctx,
            affected,
            "unsupported_claim",
            "PAYMENT_MATCHES_ORDER",
            "customer",
            "EXPLAIN_PAYMENT_EVIDENCE",
            [],
            status="no_action",
        )
    return unresolved(ctx, "PAYMENT_CLAIM_NOT_RESOLVED", affected)


def finalize(ctx: CaseContext, output: dict) -> dict:
    """Check financial and evidence consistency before returning a decision."""
    from .contracts import ContractError

    try:
        ctx.trace.contracts.validate_output(output, "verifier")
        financial = output["financial_resolution"]
        total = sum((money(line["amount_brl"]) for line in financial["refund_lines"]), ZERO)
        assessment = output["assessment"]
        affected = output["affected_entities"]
        entity_keys = {
            "order_ids": "order_id",
            "item_ids": "item_id",
            "seller_ids": "seller_id",
            "payment_references": "payment_reference",
            "shipment_ids": "shipment_id",
        }
        refund_targets = set().union(
            *(
                ctx.observed.get(k, set())
                for k in (
                    "order_id",
                    "payment_reference",
                    "refund_id",
                )
            )
        )
        entity_ok = all(
            set(affected[field]).issubset(ctx.observed.get(key, set()))
            for field, key in entity_keys.items()
        )
        party_keys = {
            "seller": "seller_id",
            "logistics_provider": "carrier_id",
            "customer": "customer_id",
        }
        parties_ok = all(
            party["party_id"] is None
            or (
                party["party_type"] in party_keys
                and party["party_id"] in ctx.observed.get(party_keys[party["party_type"]], set())
            )
            for party in output["root_cause_analysis"]["responsible_parties"]
        )
        valid = (
            output["case_id"] == ctx.case_id
            and entity_ok
            and parties_ok
            and all(line["entity_id"] in refund_targets for line in financial["refund_lines"])
            and (
                assessment["primary_issue"] == "insufficient_evidence"
                or bool(output["evidence_refs"])
            )
            and total == money(financial["recommended_refund_brl"])
            and set(output["evidence_refs"]).issubset(ctx.refs)
            and len(output["evidence_refs"]) == len(set(output["evidence_refs"]))
            and 0 <= assessment["confidence"] <= 1
            and (assessment["case_status"] != "no_action" or total == ZERO)
            and (
                assessment["case_status"] != "action_required" or bool(output["resolution_actions"])
            )
            and (
                assessment["primary_issue"] != "insufficient_evidence"
                or (total == ZERO and assessment["confidence"] <= 0.3)
            )
        )
    except (ContractError, KeyError, TypeError, ValueError, InvalidOperation):
        valid = False
    if not valid:
        output = unresolved(ctx, "VERIFICATION_FAILED")
    assessment = output["assessment"]
    issue = assessment["primary_issue"]
    verdict = (
        "insufficient_evidence"
        if issue == "insufficient_evidence"
        else "unsupported"
        if issue in {"unsupported_claim", "valid_split_payment"}
        else "supported"
    )
    output["claim_assessments"] = [
        {
            "claim_id": "primary_claim",
            "verdict": verdict,
            "confidence": assessment["confidence"],
            "evidence_refs": output["evidence_refs"],
        }
    ]
    ctx.trace.emit(
        case_id=ctx.case_id,
        event_type="verification_completed",
        actor="verifier",
        decision_code="PASS" if valid else "DOWNGRADE_INVALID_RESULT",
        evidence_refs=output["evidence_refs"],
    )
    return output


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    ctx = CaseContext(case["case_id"], gateway, trace)
    order_ids = case.get("referenced_order_ids", [])
    if len(order_ids) != 1:
        return finalize(ctx, unresolved(ctx, "ORDER_SCOPE_AMBIGUOUS"))
    order_id = order_ids[0]
    order, items, items_found = await order_agent(ctx, order_id)
    if order.get("found") is False:
        return finalize(ctx, unresolved(ctx, "ORDER_NOT_FOUND"))
    from .shipment_refund import resolve_refund, resolve_shipment

    message = case.get("customer_message", "")
    route = claim_route(message)
    captures = []
    try:
        if route == "shipment":
            output = await resolve_shipment(ctx, order, items, items_found, message)
        elif route == "refund":
            output = await resolve_refund(ctx, order, items, case["received_at"])
        else:
            captures, payments_found = await payment_agent(ctx, order_id)
            output = await resolve_payment(ctx, order, items, items_found, captures, payments_found)
    except (KeyError, TypeError, ValueError, InvalidOperation):
        output = unresolved(ctx, "INVALID_SPECIALIST_DATA", entities(order, items, captures))
    return finalize(ctx, output)
