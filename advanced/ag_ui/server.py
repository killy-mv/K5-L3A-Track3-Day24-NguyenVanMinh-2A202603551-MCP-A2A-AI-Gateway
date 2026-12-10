"""AG-UI adapter for the existing case workflow; separate demo trace."""

import asyncio
import json
import uuid
from pathlib import Path

from ag_ui import core as E
from ag_ui.encoder import EventEncoder
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from student_agent.cases import load_case_set
from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import ResilientGateway
from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case

ROOT = Path(__file__).resolve().parents[2]


class ObservingGateway:
    def __init__(self, inner, emit):
        self.inner, self.emit = inner, emit

    async def call(self, tool_name, *, case_id, **args):
        cid = uuid.uuid4().hex
        self.emit(E.ToolCallStartEvent(toolCallId=cid, toolCallName=tool_name))
        self.emit(
            E.ToolCallArgsEvent(
                toolCallId=cid, delta=json.dumps({"case_id": case_id, "parameters": sorted(args)})
            )
        )
        before = self.inner.stats.retries
        try:
            evidence = await self.inner.call(tool_name, case_id=case_id, **args)
        except Exception:
            self.result(
                cid, {"error": "MCP request failed", "retries": self.inner.stats.retries - before}
            )
            raise
        self.result(
            cid,
            {
                "evidence_ref": evidence["evidence_ref"],
                "domain": evidence["domain"],
                "found": evidence["data"].get("found", True),
                "retries": self.inner.stats.retries - before,
            },
        )
        return evidence

    def result(self, cid, summary):
        self.emit(E.ToolCallEndEvent(toolCallId=cid))
        self.emit(
            E.ToolCallResultEvent(
                toolCallId=cid, messageId=uuid.uuid4().hex, content=json.dumps(summary), role="tool"
            )
        )

    async def list_tools(self):
        return await self.inner.list_tools()


class ObservingTrace:
    def __init__(self, inner, emit):
        self.inner, self._send = inner, emit
        self.contracts = inner.contracts
        self.steps = {}

    def emit(self, **kwargs):
        event = self.inner.emit(**kwargs)
        kind = event["event_type"]
        if kind == "task_assigned":
            name = event["target"] + ":" + event["event_id"]
            self.steps[event["target"]] = name
            self.emit_event(E.StepStartedEvent(stepName=name))
        elif kind == "handoff" and event["actor"] in self.steps:
            self.emit_event(E.StepFinishedEvent(stepName=self.steps.pop(event["actor"])))
        safe = {
            k: event[k]
            for k in (
                "actor",
                "event_type",
                "decision_code",
                "occurred_at",
                "tool_name",
                "evidence_refs",
            )
            if k in event
        }
        self.emit_event(
            E.StateDeltaEvent(delta=[{"op": "add", "path": "/timeline/-", "value": safe}])
        )
        return event

    def emit_event(self, event):
        self._send(event)

    def close_steps(self):
        for name in self.steps.values():
            self.emit_event(E.StepFinishedEvent(stepName=name))
        self.steps.clear()


def answer(output, question):
    a = output["assessment"]
    f = output["financial_resolution"]
    q = question.lower()
    if any(k in q for k in ("hoàn", "refund", "bao nhiêu", "amount")):
        return f"Khoản hoàn đề xuất: {f['recommended_refund_brl']:.2f} BRL."
    if any(k in q for k in ("trách nhiệm", "responsib", "ai chịu")):
        return "Bên chịu trách nhiệm: " + ", ".join(
            p["party_type"] + " (" + (p["party_id"] or "unspecified") + ")"
            for p in output["root_cause_analysis"]["responsible_parties"]
        )
    if any(k in q for k in ("bằng chứng", "evidence", "ref")):
        return "Evidence: " + ", ".join(output["evidence_refs"])
    return (
        f"{output['case_id']}: {a['primary_issue']}; confidence "
        f"{a['confidence']}; refund {f['recommended_refund_brl']:.2f} BRL."
    )


def message(emit, content):
    mid = uuid.uuid4().hex
    emit(E.TextMessageStartEvent(messageId=mid, role="assistant"))
    emit(E.TextMessageContentEvent(messageId=mid, delta=content))
    emit(E.TextMessageEndEvent(messageId=mid))


class Investigator:
    def __init__(self, root=ROOT, solver=solve_case, connector=connect_gateway):
        self.root, self.solver, self.connector = Path(root), solver, connector
        self.threads = {}
        self.lock = asyncio.Lock()

    async def events(self, request):
        queue = asyncio.Queue()
        emit = queue.put_nowait

        async def run():
            emit(E.RunStartedEvent(threadId=request.thread_id, runId=request.run_id))
            trace = None
            try:
                async with self.lock:
                    props = request.forwarded_props or {}
                    if props.get("mode") == "chat":
                        state = self.threads.get(request.thread_id)
                        if state is None:
                            raise ValueError("No completed investigation for this thread")
                        emit(E.StateSnapshotEvent(snapshot=state))
                        question = next(
                            (m.content for m in reversed(request.messages) if m.role == "user"), ""
                        )
                        message(emit, answer(state["output"], str(question)))
                    else:
                        cid = props.get("case_id")
                        case_set = load_case_set(self.root)
                        if cid not in case_set.cases:
                            raise ValueError("Unknown case_id")
                        state = {"status": "running", "timeline": [], "output": None}
                        emit(
                            E.StateSnapshotEvent(
                                snapshot={"status": "running", "timeline": [], "output": None}
                            )
                        )

                        def observe(event):
                            if isinstance(event, E.StateDeltaEvent):
                                for patch in event.delta:
                                    if patch.path == "/timeline/-":
                                        state["timeline"].append(patch.value)
                                    elif patch.path == "/output":
                                        state["output"] = patch.value
                                    elif patch.path == "/status":
                                        state["status"] = patch.value
                            emit(event)

                        settings = Settings.load(self.root)
                        contracts = Contracts(self.root / "contracts" / "schemas")
                        writer = TraceWriter(self.root / "traces" / "agui-trace.jsonl", contracts)
                        trace = ObservingTrace(writer, observe)
                        async with self.connector(
                            settings.mcp_endpoint, settings.team_api_key, contracts
                        ) as raw:
                            gateway = ObservingGateway(ResilientGateway(raw), emit)
                            trace.emit(case_id=cid, event_type="case_received", actor="coordinator")
                            output = await self.solver(case_set.cases[cid], gateway, trace)
                            contracts.validate_output(output, "agui output")
                            trace.emit(
                                case_id=cid, event_type="case_finalized", actor="coordinator"
                            )
                        observe(
                            E.StateDeltaEvent(
                                delta=[
                                    {"op": "replace", "path": "/output", "value": output},
                                    {"op": "replace", "path": "/status", "value": "done"},
                                ]
                            )
                        )
                        self.threads[request.thread_id] = state
                        message(emit, answer(output, "summary"))
                emit(E.RunFinishedEvent(threadId=request.thread_id, runId=request.run_id))
            except Exception as exc:
                if trace:
                    trace.close_steps()
                emit(
                    E.RunErrorEvent(
                        message=f"Investigation failed: {type(exc).__name__}",
                        code="INVESTIGATION_ERROR",
                    )
                )
            finally:
                emit(None)

        task = asyncio.create_task(run())
        try:
            while (event := await queue.get()) is not None:
                yield event
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def create_app(investigator=None):
    agent = investigator or Investigator()

    async def index(request):
        return HTMLResponse(Path(__file__).with_name("index.html").read_text(encoding="utf-8"))

    async def cases(request):
        return JSONResponse(list(load_case_set(agent.root).case_ids))

    async def stream(request):
        try:
            data = E.RunAgentInput.model_validate(await request.json())
        except ValueError:
            return JSONResponse({"error": "Invalid RunAgentInput"}, status_code=400)
        encoder = EventEncoder()

        async def generate():
            async for event in agent.events(data):
                yield encoder.encode(event)

        return StreamingResponse(generate(), media_type="text/event-stream")

    return Starlette(
        routes=[Route("/", index), Route("/cases", cases), Route("/run", stream, methods=["POST"])]
    )


app = create_app()
