"""会話とIAジョブの対応を保持し、指定範囲の編集履歴を組み立てる。"""

import asyncio
import base64
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unicodedata
import uuid

import httpx
from mcp import types

from atelier import AtelierError, summary
from results import make_preview
from toolspec import QWEN_MODEL


def chat_digest(meta):
    # 接続IDやユーザーIDだけでは同じ人の別の会話を区別できない。
    session = meta.get("openai/session")
    if not isinstance(session, str) or not session.strip():
        return None
    subject = meta.get("openai/subject")
    identity = [subject if isinstance(subject, str) else None, session]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


def timestamp(value):
    if value is None:
        return None
    try:
        instant = datetime.fromisoformat(value)
        if instant.tzinfo is None:
            raise ValueError
        return instant
    except (ValueError, TypeError):
        raise AtelierError("日時はタイムゾーン付きで指定してください。例 2026-12-16T00:00:00+09:00") from None


def normalized(text):
    return unicodedata.normalize("NFKC", text).casefold()


def eligible(job):
    params = job["params"]
    if params.get('model')==QWEN_MODEL:
        return job['status'] in ('completed','local_error') and bool(job.get('outputs'))
    if params["provider"] == "swinir":
        return job["status"] in ("completed", "local_error") and bool(job["outputs"])
    return (job["status"] == "completed" and job.get("outputs")
            and params["provider"] == "openai" and params.get("format", "png") in ("png", "jpeg", "webp")
            and params.get("model", "").startswith("gpt-image-"))


class History:
    def __init__(self, directory, meta):
        self.directory = Path(directory)
        self.chat = chat_digest(meta)

    def _path(self, job_id):
        return self.directory / (uuid.UUID(job_id).hex + ".json")

    def link(self, job_id):
        try:
            record = json.loads(self._path(job_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (ValueError, OSError):
            raise AtelierError("ジョブの会話情報を読み取れません。IAの履歴と保存先を確認してください。") from None
        if not isinstance(record, dict) or "chat" not in record:
            raise AtelierError("ジョブの会話情報を確認できません。")
        return record

    def relation(self, link):
        if not link.get("chat"):
            return "unassigned"
        if not self.chat:
            return "unverified"
        return "same_chat" if self.chat == link["chat"] else "other_chat"

    def reserve(self, job_id, source_id, previous, *, kind=None, private=False):
        # 送信前に予約する。応答が失われても再送時に他の会話へ付け替えない。
        # IAに実在する完了ジョブしか検索対象にしないので、登録失敗分は表示されない。
        entry = {"chat": self.chat, "source_job_id": source_id}
        if kind:
            entry["kind"] = kind
        if private:
            entry["private"] = True
        if previous:
            saved = self.link(job_id)
            if not saved or saved == entry:
                return
        else:
            self.directory.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.directory) as tmp:
                path = Path(tmp) / "link.json"
                path.write_text(json.dumps(entry), encoding="utf-8")
                try:
                    os.link(path, self._path(job_id))
                    return
                except FileExistsError:
                    if self.link(job_id) == entry:
                        return
        raise AtelierError("同じrequest_idが別の会話または異なる再生成元で使われています。登録済みの依頼を確認してください。")

    def check_source(self, job_id):
        entry=self.link(job_id)
        if entry.get('private') and self.relation(entry)!='same_chat':
            raise AtelierError('この画像は元の会話だけで利用できます。')
        if self.relation(entry) in ("other_chat", "unverified"):
            raise AtelierError("画像の会話が一致しません。他の会話の画像を使う場合は、ユーザーが指定した画像を確認してください。")

    async def check_images(self, ia, args, *, strict=False, allow_other=False):
        from qwen_mcp import check_link
        ids = set(args.get("reference_ids", []))
        if args.get("target_id"):
            ids.add(args["target_id"])
        if not ids:
            return False
        private=False
        for job in await ia.api("jobs"):
            found = ids.intersection(item["id"] for item in job.get("outputs", []))
            if job['params'].get('model')==QWEN_MODEL:
                if found or ids.intersection(job['params'].get('input_ids',[])):
                    check_link(ia,job['id'])
                    private=True
                ids.difference_update(found)
                continue
            if found:
                link=self.link(job['id'])
                if (strict or link.get('private')) and self.relation(link)!='same_chat':
                    raise AtelierError('同じ会話で取得した画像を指定してください。')
                private=private or bool(link.get('private'))
                if not allow_other:
                    self.check_source(job["id"])
                ids.difference_update(found)
        if ids:
            for job in await ia.api("upscale/jobs", allow_missing=True) or ():
                if job.get("output") and job["output"]["id"] in ids:
                    link=self.link(job['id'])
                    if (strict or link.get('private')) and self.relation(link)!='same_chat':
                        raise AtelierError('同じ会話の拡大結果を指定してください。')
                    private=private or bool(link.get('private'))
                    if not allow_other:
                        self.check_source(job["id"])
                    ids.discard(job["output"]["id"])
        if strict and ids:
            raise AtelierError('この会話の出力画像であることを確認できません。')
        return private

    async def records(self, ia, scope):
        from qwen_mcp import MODES,mode
        # IA全件の応答には画像編集の筆跡も含まれる。通常はこの会話のジョブだけを個別に取得する。
        own = {}
        if scope == "chat":
            for path in self.directory.glob("*.json"):
                link = self.link(path.stem)
                if link.get('kind') in MODES and link['kind']!=mode(ia):
                    continue
                if self.relation(link) == "same_chat":
                    own[str(uuid.UUID(path.stem))] = link
            if len(own) <= 32:
                jobs = await asyncio.gather(*(ia.job(key, missing_ok=True) for key in own))
                jobs = sorted((j for j in jobs if j and eligible(j)), key=lambda j: j["created"], reverse=True)
                return {j["id"]: describe(j, "same_chat", own[j["id"]].get("source_job_id")) for j in jobs}
        records = {}
        for job in await ia.history_jobs():
            if not eligible(job):
                continue
            if scope == "chat" and job["id"] not in own:
                continue
            link = own[job["id"]] if scope == "chat" else self.link(job["id"])
            if link.get('private') and self.relation(link)!='same_chat':
                continue
            if job['params'].get('model')==QWEN_MODEL:
                if self.relation(link)!='same_chat' or link.get('kind')!=mode(ia):
                    continue
                job=await ia.job(job['id'])
            records[job["id"]] = describe(job, self.relation(link), link.get("source_job_id"))
        return records

    async def get(self, ia, *, scope="chat", limit=5, job_id=None, asset_id=None, direction=None,
                  query="", model=None, since=None, before=None, include_thumbnails=False):
        if job_id and asset_id:
            raise AtelierError("起点はjob_idかasset_idのどちらか一方を指定してください。")
        if direction and not (job_id or asset_id):
            raise AtelierError("方向を指定する場合は起点のジョブIDか画像IDも指定してください。")
        start, end = timestamp(since), timestamp(before)
        if start and end and start >= end:
            raise AtelierError("sinceにはbeforeより前の日時を指定してください。")
        data = {"scope": scope, "chat_identified": bool(self.chat), "items": [], "has_more": False}
        if scope == "chat" and not self.chat:
            data["message"] = "会話を識別できません。対象の画像かジョブIDを確認してください。"
            return data
        records = await self.records(ia, scope)
        # 範囲外の親や子をたどって別チャットの情報が混じらないよう、絞り込み後に関連付ける。
        owners = {o["id"]: row["job_id"] for row in records.values() for o in row["outputs"]}
        for row in records.values():
            source = row.pop("_source")
            parent = source if source else owners.get(row["target_id"])
            row["parent_job_id"] = parent if parent in records else None
            if row["parent_job_id"]:
                records[parent]["child_count"] += 1
        anchor = job_id or owners.get(asset_id)
        if job_id or asset_id:
            if anchor not in records:
                data["message"] = "指定した範囲に起点がありません。対象の会話やIDを確認してください。"
                return data
            if direction == "children":
                rows = [r for r in records.values() if r["parent_job_id"] == anchor
                        and (not asset_id or r["target_id"] == asset_id or r["operation"] == "regenerate")]
            else:
                rows = ancestors(records, anchor)
        else:
            rows = list(records.values())
            # IAの登録順（新しい順）を各グループ内で維持する。
            rows.sort(key=lambda row: row["relation"] != "same_chat")
        keyword = normalized(query.strip())
        for row in rows:
            prompt = row.pop("_prompt")
            if model and row["model"] != model:
                continue
            if keyword and keyword not in normalized(prompt):
                continue
            created = timestamp(row["created"])
            if (start and created < start) or (end and created >= end):
                continue
            if len(data["items"]) == limit:
                data["has_more"] = True
                break
            data["items"].append(row)
        if not data["items"]:
            data["message"] = "該当する完了画像がありません。別の会話やIA全体を自動検索せず、対象を確認してください。"
        if include_thumbnails and data["items"]:
            return await thumbnails(ia, data)
        return data


def describe(job, relation, source):
    params = job["params"]
    prompt = params.get("prompt", "")
    outputs = summary(job)["outputs"]
    preferred = [o["id"] for o in outputs if o["kind"] == "composite"] or [o["id"] for o in outputs]
    return {
        "job_id": job["id"], "created": job["created"], "relation": relation,
        "operation": "regenerate" if source else params["mode"],
        "model": params["model"], "quality": params.get("quality"),
        "provider":params["provider"],
        **({"rewrite_status":job.get("rewrite_status")} if params["model"]==QWEN_MODEL else {}),
        "target_id": params.get("target"), "outputs": outputs, "display_ids": preferred,
        "prompt_excerpt": " ".join(prompt.split())[:120],
        **({"upscale": job["upscale"]} if "upscale" in job else {}),
        "child_count": 0, "_source": source, "_prompt": prompt,
    }


def ancestors(records, anchor):
    visited = set()
    while anchor and anchor not in visited:
        row = records[anchor]
        row["steps_back"] = len(visited)
        visited.add(anchor)
        yield row
        anchor = row["parent_job_id"]


async def thumbnails(ia, data):
    images = []
    for row in data["items"]:
        for asset_id in row["display_ids"]:
            if len(images) >= 5:
                break
            try:
                raw = await ia.api(f"assets/{asset_id}/image", binary=True)
                _, mime, small = await asyncio.to_thread(make_preview, raw, 18_000, edge_limit=256)
            except (AtelierError, httpx.HTTPError, OSError, ValueError):
                row.setdefault("unavailable_ids", []).append(asset_id)
                continue
            images.append(types.ImageContent(type="image", mimeType=mime, data=base64.b64encode(small).decode("ascii")))
            row.setdefault("thumbnails", []).append({"asset_id": asset_id, "number": len(images)})
    return types.CallToolResult(structuredContent=data, content=[
        types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False)), *images])
