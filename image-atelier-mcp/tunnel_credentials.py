"""トンネルごとの接続情報を現在の Windows ユーザーの資格情報マネージャーに保存する。"""

from getpass import getpass
import json
import os
import sys

from ia_mcp import validate_bearer

if os.name == "nt":
    import pywintypes
    import win32cred
    import winerror


def read_pair(target: str) -> tuple[str, str] | None:
    try:
        entry = win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC)
    except pywintypes.error as exc:
        if exc.winerror == winerror.ERROR_NOT_FOUND:
            return None
        raise RuntimeError(f"Windows資格情報を読み取れません（エラー {exc.winerror}）。") from None
    try:
        pair = json.loads(entry["CredentialBlob"].decode("utf-16-le"))
        token, key = pair["bearer"], pair["runtime_key"]
        if not isinstance(token, str) or not isinstance(key, str):
            raise ValueError
        return token, key
    except (KeyError, TypeError, ValueError):
        raise ValueError("保存データを読み取れません。set-credentials.bat で再登録してください。") from None


def write_pair(target: str, token: str, key: str) -> None:
    # 両方の入力を検証してから1件として書き込み、更新中に古いキーと混在するのを防ぐ。
    # pywin32 は書き込み時に文字列を UTF-16LE に変換し、読み込み時はバイト列を返す。
    blob = json.dumps({"bearer": token, "runtime_key": key})
    if len(blob.encode("utf-16-le")) > 2560:
        raise ValueError("入力がWindows資格情報の容量を超えています。貼り付けた内容を確認してください。")
    try:
        win32cred.CredWrite({
            "Type": win32cred.CRED_TYPE_GENERIC,
            "TargetName": target,
            "UserName": "Image Atelier MCP",
            "CredentialBlob": blob,
            "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
        })
    except pywintypes.error as exc:
        raise RuntimeError(f"Windows資格情報に保存できません（エラー {exc.winerror}）。") from None


def credentials(tunnel_id: str, *, replace: bool = False) -> tuple[str, str]:
    target = "ImageAtelierMCP/" + tunnel_id
    token = None if replace else os.environ.get("IA_MCP_TOKEN")
    key = None if replace else os.environ.get("CONTROL_PLANE_API_KEY")
    if not replace and os.name == "nt" and not (token and key):
        saved = read_pair(target)
        if saved:
            token = token or saved[0]
            key = key or saved[1]

    needs_input = not token or not key
    if needs_input:
        if not sys.stdin.isatty():
            raise ValueError("認証情報を登録するには set-credentials.bat をダブルクリックしてください。")
        if os.name == "nt":
            print("入力した接続情報はこのPCのWindows資格情報マネージャーに保存します。")
    if not token:
        token = getpass("プラグインのBearerトークン（32文字以上・非表示）> ").strip()
    validate_bearer(token)
    if token.startswith("sk-"):
        raise ValueError("プラグイン専用の独立したトークンを使ってください。")
    if not key:
        key = getpass("トンネル用のランタイムAPIキー（非表示）> ").strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("トンネル用のランタイムAPIキーを確認してください。")
    if token == key:
        raise ValueError("プラグインとトンネルに別の資格情報を使用してください。")
    if needs_input and os.name == "nt":
        write_pair(target, token, key)
        print("接続情報を保存しました。次回から start-live.bat で起動できます。")
    return token, key
