"""個人用の Secure MCP Tunnel とローカル MCP を同じ端末で起動する。"""

import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from zipfile import BadZipFile, ZipFile

import httpx
import uvicorn

from atelier import Atelier, AtelierError
from build_plugin import build, remote_server
from ia_mcp import ROOT, http_app, make_server
from personal_tunnel import client_environment, personal_id
from tunnel_credentials import credentials

PORT = 18796
IA_PORT = 18791


def previous_tunnel_id():
    archive = ROOT / "dist/image-atelier-mcp-chatgpt.zip"
    if not archive.is_file():
        return None
    try:
        with ZipFile(archive) as package:
            config = json.loads(package.read("mcp.json"))
        server = config["mcpServers"]["image-atelier"]
        tunnel_id = server["extensions"]["com.openai"]["tunnelId"]
        remote_server(tunnel_id=tunnel_id)
        return tunnel_id
    except (BadZipFile, KeyError, TypeError, ValueError) as exc:
        raise ValueError("既存ZIPのトンネルIDを確認できません。start-chatgpt.cmd で接続を再設定してください。") from exc


async def serve(app, executable, env):
    config = uvicorn.Config(app, host="127.0.0.1", port=PORT, access_log=False, proxy_headers=False)
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    client = None
    try:
        while not server.started:
            if task.done():
                await task
                raise RuntimeError("MCPを起動できません。")
            await asyncio.sleep(.1)
        client = subprocess.Popen([str(executable), "run"], env=env)
        while not task.done():
            if client.poll() is not None:
                raise RuntimeError("tunnel-clientが停止しました。トンネルIDと権限を確認してください。"
                                   "認証情報を更新するには set-credentials.bat を実行します。")
            await asyncio.sleep(.5)
        await task
    finally:
        server.should_exit = True
        if client is not None and client.poll() is None:
            client.terminate()
            client.wait(timeout=10)
        await task


def tunnel_executable():
    binary = ROOT / "bin/tunnel-client.exe"
    if binary.is_file():
        return binary
    found = shutil.which("tunnel-client")
    if not found:
        raise RuntimeError("公式のtunnel-client.exeを bin に置くか、PATHに追加してください。")
    return Path(found)


async def start(live, reuse_plugin=False):
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:
            raise RuntimeError(
                f"ポート{PORT}は使用中です。既存のMCPを切り替えるには、"
                "MCPの端末で Ctrl+C を押してからもう一度起動してください。IAは起動したままで構いません。"
            )
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{IA_PORT}/api/", trust_env=False) as http:
        caps = await Atelier(http, live).capabilities()
        qwen=caps.get('qwen_cloud') or {}
        if not caps["ready"] and not qwen.get('enabled') and not qwen.get('recovery_enabled'):
            raise AtelierError("IAのワーカー状態を確認してください。実行モードではAPI設定と実API送信の有効化も必要です。")
    print("実APIで生成します（有料）。" if live else "モックで起動します。実APIを使うときは --live を指定してください。")
    tunnel_id = personal_id()
    if not tunnel_id and reuse_plugin:
        tunnel_id = previous_tunnel_id()
    if tunnel_id:
        print("登録済みのトンネルIDを再利用します。")
    else:
        tunnel_id = os.environ.get("CONTROL_PLANE_TUNNEL_ID") or input("Secure MCP Tunnel ID > ").strip()
        if not tunnel_id:
            raise ValueError("接続するトンネルIDを指定してください。")
        archive = build(tunnel_id=tunnel_id)
        print("トンネル設定の保存先", archive)
    binary = tunnel_executable()
    token, runtime_key = credentials(tunnel_id)
    app = http_app(make_server(IA_PORT, live, web=True), PORT, token)
    env = client_environment(binary, tunnel_id, runtime_key, token, PORT)
    await serve(app, binary, env)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="IAの実APIで生成する（有料）")
    parser.add_argument("--reuse-plugin", action="store_true", help="個人設定がなければ旧ZIPのトンネルIDを使う")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--set-credentials", action="store_true", help="登録済みトンネルの認証情報を保存・更新する")
    action.add_argument("--bind-personal-tunnel", action="store_true",
                        help="個人専用と確認したトンネルの利用者にIAへの接続を許可する")
    args = parser.parse_args()
    try:
        if args.set_credentials or args.bind_personal_tunnel:
            if args.bind_personal_tunnel and os.environ.get("CONTROL_PLANE_TUNNEL_ID"):
                tunnel_id = os.environ["CONTROL_PLANE_TUNNEL_ID"]
                remote_server(tunnel_id=tunnel_id)
            else:
                tunnel_id = personal_id() or previous_tunnel_id()
            if not tunnel_id:
                raise ValueError("先に start-live.bat でトンネルIDを設定してください。")
            token, runtime_key = credentials(tunnel_id, replace=args.set_credentials)
            if args.bind_personal_tunnel:
                client_environment(tunnel_executable(), tunnel_id, runtime_key, token, PORT, bind=True)
        else:
            asyncio.run(start(args.live, args.reuse_plugin))
    except KeyboardInterrupt:
        parser.exit(130)
    except EOFError:
        parser.exit(1, "入力を中断しました。\n")
    except httpx.HTTPError:
        parser.exit(1, "Image Atelier を先に起動してください。\n")
    except (AtelierError, OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
