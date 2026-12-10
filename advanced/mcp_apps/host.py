"""Minimal local MCP Apps host: in-process MCP client and sandboxed iframe."""

from pathlib import Path

from mcp import Client
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from .server import URI, build_server

server = build_server()


async def index(request):
    return HTMLResponse(Path(__file__).with_name("host.html").read_text(encoding="utf-8"))


async def resource(request):
    async with Client(server) as c:
        r = await c.read_resource(URI)
        return HTMLResponse(r.contents[0].text)


async def call(request):
    body = await request.json()
    name = body.get("name")
    if name not in {"review_case", "flag_case", "list_cases", "list_flagged"}:
        return JSONResponse({"error": "Unsupported tool"}, status_code=400)
    async with Client(server) as c:
        r = await c.call_tool(name, body.get("arguments", {}))
    return JSONResponse(r.model_dump(by_alias=True, mode="json", exclude_none=True))


app = Starlette(
    routes=[Route("/", index), Route("/resource", resource), Route("/call", call, methods=["POST"])]
)
