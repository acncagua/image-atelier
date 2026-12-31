"""Image Atelier 用 MCP サーバー。標準入出力または認証付きループバック HTTP。"""

import argparse
import asyncio
import json
import logging
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn
from jsonschema import Draft202012Validator
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.stdio import stdio_server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

import upscale
from atelier import Atelier, AtelierError
from history import History
from results import result
from toolspec import INSTRUCTIONS, LEGACY_VIEW_URIS, TOOLS, VIEW_TYPE, VIEW_URI

ROOT = Path(__file__).resolve().parent
UI_META = {"ui": {"prefersBorder": True, "csp": {"connectDomains": [], "resourceDomains": []}}}
VALIDATORS = {tool.name: Draft202012Validator(tool.inputSchema) for tool in TOOLS}


def failure(text):
    return types.CallToolResult(isError=True, content=[types.TextContent(type="text", text=text)])


async def dispatch(ia, name, args, *, web=False):
    if name == "ia_get_capabilities":
        return {**await ia.capabilities(), "chat_identified": bool(ia.history.chat),
                "upscale": await upscale.capabilities(ia)}
    if name == "ia_upscale":
        return await upscale.submit(ia, args)
    if name == "ia_get_history":
        return await ia.history.get(ia, **args)
    if name == "ia_get_status":
        status = await ia.status(**args)
        status["relation"] = ia.history.relation(ia.history.link(args["job_id"]))
        return status
    if name == "ia_get_result":
        response = await result(ia, web=web, **args)
        if response.structuredContent and "image_part" not in args:
            response.structuredContent["relation"] = ia.history.relation(ia.history.link(args["job_id"]))
        return response
    if name == "ia_cancel":
        return await ia.cancel(**args)
    if name == "ia_recover":
        import qwen_mcp
        return await qwen_mcp.action(ia,**args)
    if name in ("ia_generate", "ia_edit", "ia_regenerate"):
        return await ia.submit(name, args)
    raise AtelierError("未対応のツールです。")


def make_server(ia_port, live, *, web=False, history_dir=None):
    server = Server("image-atelier-mcp", version="0.5.0", instructions=INSTRUCTIONS)
    if history_dir is None:
        history_dir = Path(os.environ.get("PLUGIN_DATA") or ROOT) / ".job-links"
    base = f"http://127.0.0.1:{ia_port}/api/"

    @server.list_tools()
    async def list_tools():
        return TOOLS

    @server.list_resources()
    async def list_resources():
        return [types.Resource(uri=VIEW_URI, name="Image Atelier", mimeType=VIEW_TYPE, _meta=UI_META)]

    @server.read_resource()
    async def read_resource(uri):
        if str(uri) not in (VIEW_URI, *LEGACY_VIEW_URIS):
            raise ValueError("未登録のリソースです。")
        html = (ROOT / "preview.html").read_text(encoding="utf-8")
        return [ReadResourceContents(html, VIEW_TYPE, UI_META)]

    # 既定のスキーマエラーには署名付きURLや指示文を含む場合があるため、項目名だけを返す。
    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        validator = VALIDATORS.get(name)
        if not validator:
            return failure("未対応のツールです。")
        error = next(validator.iter_errors(arguments), None)
        if error:
            location = ".".join(str(part) for part in error.path) or "引数"
            return failure(f"{location} の指定を確認してください（{error.validator}）。")
        try:
            meta = server.request_context.meta
            history = History(history_dir, meta.model_dump(by_alias=True) if meta else {})
            async with httpx.AsyncClient(base_url=base, trust_env=False, timeout=30) as client:
                data = await dispatch(Atelier(client, live, history=history), name, arguments, web=web)
            if isinstance(data, types.CallToolResult):
                return data
            if web and data.get("outputs"):
                data["outputs"].sort(key=lambda output: output["kind"] != "composite")
            return types.CallToolResult(
                structuredContent=data,
                content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
            )
        except AtelierError as exc:
            return failure(str(exc))
        except (httpx.HTTPError, httpx.InvalidURL):
            return failure("IAまたは添付画像と通信できません。IAの起動と接続先、添付URLの期限を確認してください。")
        except (ValueError, TypeError, KeyError, OSError):
            return failure("IAの応答または画像を処理できません。IAの履歴で状態を確認してください。")

    return server


def validate_bearer(token):
    if len(token) < 32 or not token.isascii() or not token.isprintable() or " " in token:
        raise ValueError("IA_MCP_TOKENには32文字以上の空白を含まない半角英数字等を設定してください。")


def http_app(server, port, token):
    validate_bearer(token)
    security = TransportSecuritySettings(allowed_hosts=[f"127.0.0.1:{port}", f"localhost:{port}"])
    manager = StreamableHTTPSessionManager(server, stateless=True, json_response=True, security_settings=security)
    credential = f"Bearer {token}".encode("ascii")

    @asynccontextmanager
    async def lifespan(app):
        async with manager.run():
            yield

    class Endpoint:
        async def __call__(self, scope, receive, send):
            headers = dict(scope["headers"])
            if not secrets.compare_digest(headers.get(b"authorization", b""), credential):
                response = PlainTextResponse("Unauthorized", 401, headers={"WWW-Authenticate": "Bearer"})
                await response(scope, receive, send)
                return
            await manager.asgi_app(scope, receive, send)

    return Starlette(routes=[Route("/mcp", Endpoint())], lifespan=lifespan)


async def run_stdio(server):
    async with stdio_server() as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--http", action="store_true", help="ローカルの /mcp で待ち受ける")
    parser.add_argument("--port", type=int, default=18796)
    parser.add_argument("--ia-port", type=int, default=18791)
    parser.add_argument("--live", action="store_true", help="IAで有効にした実APIを使用する（有料）")
    args = parser.parse_args()
    if not 1 <= args.ia_port <= 65535 or not 1 <= args.port <= 65535 or (args.http and args.port == args.ia_port):
        parser.error("ポート番号を確認してください。")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    server = make_server(args.ia_port, args.live)
    if args.http:
        try:
            app = http_app(server, args.port, os.environ.get("IA_MCP_TOKEN", ""))
        except ValueError as exc:
            parser.error(str(exc))
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False)
    else:
        asyncio.run(run_stdio(server))


if __name__ == "__main__":
    main()
