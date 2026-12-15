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


async def serve(app, executable, tunnel_id, runtime_key):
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
        env = {k: v for k, v in os.environ.items()
               if k not in ("OPENAI_API_KEY", "OPENAI_ADMIN_KEY", "IA_MCP_TOKEN")}
        env.update(CONTROL_PLANE_TUNNEL_ID=tunnel_id, CONTROL_PLANE_API_KEY=runtime_key,
                   HEALTH_LISTEN_ADDR="127.0.0.1:0", MCP_OAUTH_DISCOVERY="disabled",
                   MCP_SERVER_URL=f"http://127.0.0.1:{PORT}/mcp")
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
        if not caps["ready"]:
            raise AtelierError("IAのワーカー状態を確認してください。実行モードではAPI設定と実API送信の有効化も必要です。")
    print("実APIで生成します（有料）。" if live else "モックで起動します。実APIを使うときは --live を指定してください。")
    tunnel_id = previous_tunnel_id() if reuse_plugin else None
    if tunnel_id:
        print("ChatGPT用ZIPのトンネルIDを再利用します。")
    else:
        tunnel_id = os.environ.get("CONTROL_PLANE_TUNNEL_ID") or input("Secure MCP Tunnel ID > ").strip()
        if not tunnel_id:
            raise ValueError("接続するトンネルIDを指定してください。")
        archive = build(tunnel_id=tunnel_id)
        print("ChatGPTに登録するZIP", archive)
    binary = ROOT / "bin/tunnel-client.exe"
    if not binary.is_file():
        found = shutil.which("tunnel-client")
        if not found:
            raise RuntimeError("公式のtunnel-client.exeを bin に置くか、PATHに追加してください。")
        binary = Path(found)
    token, runtime_key = credentials(tunnel_id)
    app = http_app(make_server(IA_PORT, live), PORT, token)
    await serve(app, binary, tunnel_id, runtime_key)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="IAの実APIで生成する（有料）")
    parser.add_argument("--reuse-plugin", action="store_true", help="既存のChatGPT用ZIPからトンネルIDを読む")
    parser.add_argument("--set-credentials", action="store_true", help="登録済みトンネルの認証情報を保存・更新する")
    args = parser.parse_args()
    try:
        if args.set_credentials:
            tunnel_id = previous_tunnel_id()
            if not tunnel_id:
                raise ValueError("先に start-live.bat でトンネルIDを設定してください。")
            credentials(tunnel_id, replace=True)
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
