"""確認済みの個人用トンネルだけで、ローカルMCPへの認証情報を補う。"""

import json
import os
from pathlib import Path
import subprocess
import tempfile

from build_plugin import ROOT, remote_server

CONFIG = ROOT / "personal-tunnel.local.json"


def personal_id():
    if not CONFIG.is_file():
        return None
    try:
        tunnel_id = json.loads(CONFIG.read_text(encoding="utf-8"))["id"]
        remote_server(tunnel_id=tunnel_id)
        return tunnel_id
    except (KeyError, TypeError, ValueError):
        raise ValueError("個人用のトンネル設定を読み取れません。関連付けを確認してください。") from None


def connection_scope(metadata, tunnel_id):
    # 管理画面で紐付け先を追加した場合は、自動認証を続けずに再確認する。
    if not isinstance(metadata, dict):
        raise ValueError("トンネルの応答形式を確認してください。")
    orgs = metadata.get("organization_ids")
    workspaces = metadata.get("workspace_ids", [])
    if (metadata.get("id") != tunnel_id or not isinstance(orgs, list) or len(orgs) != 1
            or not isinstance(workspaces, list) or len(workspaces) > 1
            or not all(isinstance(x, str) and x for x in orgs + workspaces)):
        raise ValueError("個人用トンネルの組織とワークスペースを確認してください。")
    return {"id": tunnel_id, "organization_ids": orgs, "workspace_ids": workspaces}


def inspect_scope(executable, tunnel_id, env):
    try:
        result = subprocess.run(
            [str(executable), "admin", "--json", "tunnels", "get", tunnel_id],
            env=env, capture_output=True, timeout=20, check=True,
        )
        metadata = json.loads(result.stdout)
    except (subprocess.SubprocessError, ValueError):
        raise RuntimeError("トンネルの関連付けを確認できません。通信とランタイムキーの権限を確認してください。") from None
    return connection_scope(metadata, tunnel_id)


def client_environment(executable, tunnel_id, runtime_key, token, port, *, bind=False):
    # 接続先や追加ヘッダーを親プロセスの設定で上書きさせない。
    allowed = {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA",
               "APPDATA", "PROGRAMDATA", "HOMEDRIVE", "HOMEPATH", "COMSPEC", "PATHEXT"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update(CONTROL_PLANE_TUNNEL_ID=tunnel_id, CONTROL_PLANE_API_KEY=runtime_key,
               HEALTH_LISTEN_ADDR="127.0.0.1:0", MCP_OAUTH_DISCOVERY="disabled",
               MCP_SERVER_URL=f"http://127.0.0.1:{port}/mcp")
    if not bind and not CONFIG.exists():
        return env
    scope = inspect_scope(executable, tunnel_id, env)
    if bind:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CONFIG.parent,
                                         suffix=".tmp", delete=False) as tmp:
            json.dump(scope, tmp, indent=2)
        Path(tmp.name).replace(CONFIG)
        print("個人用トンネルの関連付けを登録しました。")
    elif scope != json.loads(CONFIG.read_text(encoding="utf-8")):
        raise RuntimeError("トンネルの関連付けが登録時と異なるため接続を停止しました。個人用の設定を確認してください。")
    # env: 参照は tunnel-client が解決する。値はプロセス引数や ZIP に記録しない。
    env["IA_LOCAL_AUTH"] = "Bearer " + token
    env["MCP_EXTRA_HEADERS"] = "Authorization: env:IA_LOCAL_AUTH"
    return env
