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
LOCAL_FILES = ("ia_mcp.py", "atelier.py", "results.py", "toolspec.py", "requirements.txt", "preview.html")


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


def build(*, tunnel_id=None, url=None, output_dir=ROOT / "dist"):
    local = tunnel_id is None and url is None
    manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
    mcp = json.loads((ROOT / "mcp.json").read_text(encoding="utf-8"))
    if not local:
        mcp["mcpServers"]["image-atelier"] = remote_server(tunnel_id, url)
    name = manifest["name"]
    output_dir.mkdir(parents=True, exist_ok=True)
    kind = "local" if local else "chatgpt"
    output = output_dir / f"{name}-{kind}.zip"
    files = ("plugin.json", SKILL, *LOCAL_FILES) if local else ("plugin.json", SKILL)
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for filename in files:
            archive.write(ROOT / filename, filename)
        archive.writestr("mcp.json", json.dumps(mcp, ensure_ascii=False, indent=2))
    with ZipFile(output) as archive:
        if set(archive.namelist()) != {*files, "mcp.json"} or archive.testzip():
            raise ValueError("プラグインZIPの内容を確認してください。")
        front = archive.read(SKILL).decode("utf-8").split("---", 2)[1]
        skill = yaml.safe_load(front)
        if skill["name"] != "ia-prompt" or not skill["description"]:
            raise ValueError("Skillの名前または説明が不正です。")
        if json.loads(archive.read("mcp.json")) != mcp or json.loads(archive.read("plugin.json")) != manifest:
            raise ValueError("プラグインの設定が一致しません。")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--local", action="store_true", help="ローカルstdioホスト用")
    target.add_argument("--tunnel-id", help="ChatGPTに関連付けたSecure MCP TunnelのID")
    target.add_argument("--url", help="認証付きHTTPSのMCPエンドポイント")
    args = parser.parse_args()
    try:
        print(build(tunnel_id=args.tunnel_id, url=args.url))
    except ValueError as exc:
        parser.error(str(exc))
