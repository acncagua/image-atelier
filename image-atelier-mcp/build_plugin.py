"""ローカル用または個人の ChatGPT 用に、必要なファイルだけで配布 ZIP を作成する。"""

import argparse
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile

import yaml

ROOT = Path(__file__).resolve().parent
SKILL = "skills/ia-prompt/SKILL.md"
LOCAL_FILES = ("launch_mcp.py", "ia_mcp.py", "atelier.py", "history.py", "results.py", "toolspec.py", "upscale.py","qwen_mcp.py",
               "requirements.txt", "preview.html")


def remote_server(tunnel_id=None, url=None):
    options = {"auth": {"type": "api_key", "headerScheme": "bearer"}}
    server = {"type": "streamable-http", "extensions": {"com.openai": options}}
    if tunnel_id is not None:
        if not re.fullmatch(r"tunnel_[a-z0-9]{32}", tunnel_id):
            raise ValueError("プラグイン用のトンネルIDを確認してください。")
        options["tunnelId"] = tunnel_id
    else:
        parsed = urlsplit(url or "")
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.query or parsed.fragment or parsed.path == ""):
            raise ValueError("資格情報やクエリを含まないHTTPSのMCPエンドポイントが必要です。")
        server["url"] = url
    return server


def build(*, tunnel_id=None, url=None, app_id=None, output_dir=ROOT / "dist"):
    if sum(x is not None for x in (tunnel_id, url, app_id)) > 1:
        raise ValueError("接続先は1つだけ指定してください。")
    manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
    files = [SKILL]
    if app_id is not None:
        if not re.fullmatch(r"(?:asdk_app_|connector_|templated_apps_)[a-zA-Z0-9][a-zA-Z0-9_-]*", app_id):
            raise ValueError("登録したアプリのIDを指定してください。")
        kind = "web"
        manifest["extensions"]["com.openai"]["apps"] = "./.app.json"
        connection_file = ".app.json"
        connection = {"apps": {"image-atelier": {"id": app_id, "required": True}}}
    else:
        connection_file = "mcp.json"
        connection = json.loads((ROOT / connection_file).read_text(encoding="utf-8"))
        if tunnel_id is not None or url is not None:
            kind = "chatgpt"
            connection["mcpServers"]["image-atelier"] = remote_server(tunnel_id, url)
        else:
            kind = "local"
            files.extend(LOCAL_FILES)
    name = manifest["name"]
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / f"{name}-{kind}.zip"
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for filename in files:
            archive.write(ROOT / filename, filename)
        archive.writestr("plugin.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        archive.writestr(connection_file, json.dumps(connection, ensure_ascii=False, indent=2))
    with ZipFile(output) as archive:
        if set(archive.namelist()) != {*files, "plugin.json", connection_file} or archive.testzip():
            raise ValueError("プラグインZIPの内容を確認してください。")
        front = archive.read(SKILL).decode("utf-8").split("---", 2)[1]
        skill = yaml.safe_load(front)
        if skill["name"] != "ia-prompt" or not skill["description"]:
            raise ValueError("Skillの名前または説明が不正です。")
        if json.loads(archive.read(connection_file)) != connection or json.loads(archive.read("plugin.json")) != manifest:
            raise ValueError("プラグインの設定が一致しません。")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--local", action="store_true", help="ローカルstdioホスト用")
    target.add_argument("--tunnel-id", help="ChatGPTに関連付けたSecure MCP TunnelのID")
    target.add_argument("--url", help="認証付きHTTPSのMCPエンドポイント")
    target.add_argument("--app-id", help="ChatGPTで接続済みのカスタムMCPアプリのID")
    args = parser.parse_args()
    try:
        print(build(tunnel_id=args.tunnel_id, url=args.url, app_id=args.app_id))
    except ValueError as exc:
        parser.error(str(exc))
