"""Evidence-based shipment and refund decisions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from .workflow import (
    ZERO,
    CaseContext,
    entities,
    make_output,
    money,
    policy_agent,
    refund_line,
    unique_ids,
    unresolved,
)


def timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


async def shipment_agent(ctx: CaseContext, order_id: str) -> dict:
    start = len(ctx.refs)
    ctx.assign("shipment-agent", "CHECK_SHIPMENT")
    data = await ctx.fetch("shipment-agent", "get_shipment", order_id=order_id)
    ctx.handoff("shipment-agent", "SHIPMENT_CHECKED", start)
    return data


async def refund_agent(ctx: CaseContext, order_id: str) -> dict:
    start = len(ctx.refs)
    ctx.assign("refund-agent", "CHECK_REFUNDS")
    data = await ctx.fetch("refund-agent", "get_refunds", order_id=order_id)
    ctx.handoff("refund-agent", "REFUNDS_CHECKED", start)
    return data


async def resolve_shipment(
    ctx: CaseContext,
    order: dict,
    items: list[dict],
    items_found: bool,
    message: str,
) -> dict:
    affected = entities(order, items, [])
    order_id = order["order_id"]
    shipment = await shipment_agent(ctx, order_id)
    if shipment.get("found") is False or not shipment.get("delivered_at"):
        return unresolved(ctx, "SHIPMENT_EVIDENCE_MISSING", affected)
    affected["shipment_ids"] = unique_ids([shipment.get("shipment_id")])
    policy = await policy_agent(ctx, "late_delivery")
    if not policy.get("definition"):
        return unresolved(ctx, "DELIVERY_POLICY_MISSING", affected)
    delivered = timestamp(shipment["delivered_at"])
    conflicts = []
    recorded = order.get("order_delivered_customer_date")
    if recorded and timestamp(recorded) != delivered:
        source_policy = await policy_agent(ctx, "data_sources")
        if "authoritative" not in source_policy.get("delivery_date", "").lower():
            return unresolved(ctx, "DELIVERY_SOURCE_CONFLICT", affected)
        conflicts.append(
            {
                "field": "delivered_at",
                "sources": ["order", "shipment"],
                "selected_source": "shipment",
                "resolution_code": "CARRIER_TRACKING_AUTHORITATIVE",
            }
        )
    promised = timestamp(order["order_estimated_delivery_date"])
    late_days = (delivered.date() - promised.date()).days
    confidence = 0.93 if conflicts else 0.95
    nonreceipt = "never received" in message.lower()
    if shipment.get("status") != "delivered":
        return unresolved(ctx, "DELIVERY_STATUS_UNCERTAIN", affected)
    if late_days <= 0 or nonreceipt:
        cause = "DELIVERY_CONFIRMED" if nonreceipt else "DELIVERED_ON_TIME"
        output = make_output(
            ctx,
            affected,
            "unsupported_claim",
            cause,
            "customer",
            "EXPLAIN_DELIVERY_EVIDENCE",
            [],
            confidence=confidence,
            status="no_action",
        )
    else:
        if not items_found or not items or not policy.get("compensation"):
            return unresolved(ctx, "FREIGHT_EVIDENCE_MISSING", affected)
        if not policy.get("responsibility") or not shipment.get("handed_to_carrier_at"):
            return unresolved(ctx, "HANDOFF_EVIDENCE_MISSING", affected)
        latest_limit = max(timestamp(i["shipping_limit_date"]) for i in items)
        handoff = timestamp(shipment["handed_to_carrier_at"])
        freight = sum((money(i["freight_value"]) for i in items), ZERO)
        lines = [refund_line("LATE_DELIVERY_FREIGHT", freight, order_id)] if freight else []
        if handoff > latest_limit:
            sellers = unique_ids(i.get("seller_id") for i in items)
            output = make_output(
                ctx,
                affected,
                "late_delivery_seller",
                "SELLER_LATE_HANDOFF",
                "seller",
                "REFUND_SHIPPING",
                lines,
                party_id=sellers[0] if len(sellers) == 1 else None,
                confidence=confidence,
            )
        else:
            output = make_output(
                ctx,
                affected,
                "late_delivery_logistics",
                "CARRIER_LATE_DELIVERY",
                "logistics_provider",
                "REFUND_SHIPPING",
                lines,
                party_id=shipment.get("carrier_id"),
                confidence=confidence,
            )
    output["data_conflicts"] = conflicts
    return output


async def resolve_refund(
    ctx: CaseContext,
    order: dict,
    items: list[dict],
    received_at: str,
) -> dict:
    affected = entities(order, items, [])
    data = await refund_agent(ctx, order["order_id"])
    records = data.get("refunds", [])
    if data.get("found") is False or not records:
        return unresolved(ctx, "REFUND_EVIDENCE_MISSING", affected)
    affected["payment_references"] = unique_ids(r.get("payment_reference") for r in records)
    policy = await policy_agent(ctx, "refund_sla")
    failed = [r for r in records if r.get("status") == "failed"]
    pending = [r for r in records if r.get("status") == "pending"]
    if failed and policy.get("failed_refund"):
        lines = [refund_line("REFUND_FAILED", money(r["amount"]), r["refund_id"]) for r in failed]
        return make_output(
            ctx,
            affected,
            "refund_failed",
            "PAYMENT_PROVIDER_REFUND_FAILED",
            "payment_provider",
            "REISSUE_REFUND",
            lines,
        )
    if pending and policy.get("pending_within_sla"):
        received = timestamp(received_at)
        days = int(policy["processing_days"])
        if all(
            timestamp(r["requested_at"])
            <= received
            <= min(timestamp(r["expected_by"]), timestamp(r["requested_at"]) + timedelta(days=days))
            for r in pending
        ):
            return make_output(
                ctx,
                affected,
                "refund_pending",
                "REFUND_WITHIN_SLA",
                "payment_provider",
                "INFORM_REFUND_EXPECTED_DATE",
                [],
                status="no_action",
            )
        return unresolved(ctx, "REFUND_SLA_EXCEEDED_OR_INCONSISTENT", affected)
    return unresolved(ctx, "REFUND_STATE_UNRESOLVED", affected)
