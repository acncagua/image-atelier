"""IA のループバック API と ChatGPT の添付ファイルを扱う。"""

import asyncio
import base64
import hashlib
import re
import uuid

import httpx

from toolspec import OPTIONS

DEFAULTS = {
    "model": "gpt-image-2.6-sunburst", "width": 1920, "height": 1088,
    "quality": "medium", "n": 1, "format": "png",
}
PENDING = {"queued", "sending"}
REPLAY_KEYS = (
    *OPTIONS, "mode", "prompt", "change", "keep", "target", "refs", "strokes",
    "composite", "feather", "reference_sheets", "send_generation_refs",
)


class AtelierError(Exception):
    """呼び出し元に表示できるエラー。"""


def summary(job):
    result = {
        "job_id": job["id"], "status": job["status"], "provider": job["params"]["provider"],
        "message": job["message"], "elapsed_seconds": job.get("elapsed"),
        "estimated_usd": job.get("estimate"), "usage": job.get("usage"),
        "can_cancel": job["status"] == "queued",
        "outputs": [{k: item[k] for k in ("id", "kind", "width", "height")} for item in job["outputs"]],
    }
    if job.get("error_type"):
        result["error_type"] = job["error_type"]
    if job.get("http_error"):
        error = job["http_error"]
        result["http_status"] = error["status_code"]
        result["error_code"] = error["error"].get("code")
    return result


def check_settings(params, caps, explicit):
    if not params["prompt"].strip():
        raise AtelierError("送信指示文を入力してください。")
    if ("width" in explicit) != ("height" in explicit):
        raise AtelierError("幅と高さはセットで指定してください。")
    spec = caps["models"].get(params["model"])
    if not spec or params["quality"] not in spec["qualities"]:
        raise AtelierError("モデルと画質の組み合わせを ia_get_capabilities で確認してください。")
    if spec.get("complexities"):
        params.setdefault("complexity", "high")
        if params["complexity"] not in spec["complexities"]:
            raise AtelierError("このモデルで指定できないcomplexityです。")
    elif "complexity" in explicit:
        raise AtelierError("このモデルにcomplexityは指定できません。")
    else:
        params.pop("complexity", None)
    w, h = params["width"], params["height"]
    limits = caps["dimensions"]
    if (w % limits["multiple"] or h % limits["multiple"] or max(w, h) > limits["max_edge"]
            or not limits["min_pixels"] <= w * h <= limits["max_pixels"]
            or max(w, h) > min(w, h) * limits["max_ratio"]):
        raise AtelierError("寸法がIAの制限外です。ia_get_capabilities で寸法条件を確認してください。")
    if params["n"] > caps["max_outputs"] or params["format"] not in caps["formats"]:
        raise AtelierError("IAの対応枚数または出力形式を確認してください。")


def check_file_url(value):
    # ダウンロード先を ChatGPT のファイル配信元に限定し、転送時も再確認する。
    url = httpx.URL(value)
    host = url.host.lower()
    if (url.scheme != "https" or url.port not in (None, 443) or url.userinfo
            or not (host == "oaiusercontent.com" or host.endswith(".oaiusercontent.com")
                    or host == "files.openai.com")):
        raise AtelierError("ChatGPTの添付ファイルURLが必要です。画像を添付し直してください。")
    return url


async def download_file(file, maximum):
    url = check_file_url(file["download_url"])
    async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
        for _ in range(3):
            async with client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
                if response.has_redirect_location:
                    url = check_file_url(url.join(response.headers["location"]))
                    continue
                if response.status_code != 200:
                    raise AtelierError("添付画像を取得できません。Chatに画像を添付し直してください。")
                data = bytearray()
                async for part in response.aiter_bytes(65536):
                    if len(data) + len(part) > maximum:
                        raise AtelierError("添付ファイルがIAの上限を超えています。")
                    data.extend(part)
                return bytes(data)
    raise AtelierError("添付ファイルの転送回数が上限を超えました。")


class Atelier:
    def __init__(self, client, live, *, history=None):
        self.client = client
        self.provider = "openai" if live else "mock"
        self.history = history

    async def original_range(self, asset_id, offset, length):
        # ジョブの出力に含まれることを確認した画像だけを、IAの既存の原寸APIから取得する。
        end = offset + length - 1
        response = await self.client.get(f"assets/{asset_id}/original", headers={"Range": f"bytes={offset}-{end}"})
        if response.status_code == 200:
            # Range 非対応の旧IAでもツールの応答は指定部分だけに制限する。
            total = len(response.content)
            if offset < total:
                return response.content[offset:end + 1], total
        if response.status_code == 206:
            match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("content-range", ""))
            if match:
                start, stop, total = map(int, match.groups())
                if start == offset and stop == min(end, total - 1) and len(response.content) == stop - start + 1:
                    return response.content, total
        raise AtelierError("原寸画像の指定範囲を取得できません。IAの履歴から画像を確認してください。")

    async def api(self, path, *, body=None, token=None, binary=False, allow_missing=False):
        if body is None:
            response = await self.client.get(path)
        else:
            response = await self.client.post(path, json=body, headers={"X-Atelier-Token": token})
        if allow_missing and response.status_code == 404:
            return None
        if not response.is_success:
            if response.status_code in (400, 403, 404, 409, 503, 507):
                detail = response.json().get("detail")
                if isinstance(detail, str):
                    raise AtelierError(detail)
            raise AtelierError(f"IAとの通信に失敗しました（HTTP {response.status_code}）。")
        return response.content if binary else response.json()

    async def capabilities(self):
        boot = await self.api("bootstrap")
        caps = boot["capabilities"]
        health = await self.api("worker/health")
        live_ready = boot["key_set"] and boot["settings"]["live"] and not boot["test_mode"]
        return {
            **{key: caps[key] for key in ("dimensions", "formats", "max_images", "max_outputs", "max_file_bytes")},
            "models": {name: {k: spec[k] for k in ("qualities", "complexities") if k in spec}
                       for name, spec in caps["models"].items()},
            "defaults": {**DEFAULTS, "complexity": "high"},
            "reference_roles": boot["roles"], "provider": self.provider,
            "worker": health["state"], "live_configured": bool(live_ready),
            "ready": health["state"] == "running" and (self.provider == "mock" or live_ready),
        }

    async def job(self, job_id, *, missing_ok=False):
        job = await self.api(f"jobs/{job_id}", allow_missing=missing_ok)
        if job is not None:
            p = job["params"]
            if p["provider"] not in ("mock", "openai") or p["format"] not in ("png", "webp", "jpeg"):
                raise AtelierError("対象はIAのGPT Image静止画ジョブまたはモックです。")
        return job

    async def status(self, job_id, wait_seconds=0):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_seconds
        job = await self.job(job_id)
        while job["status"] in PENDING and loop.time() < deadline:
            await asyncio.sleep(min(1, max(0, deadline - loop.time())))
            job = await self.job(job_id)
        result = summary(job)
        if job["status"] in PENDING:
            health = await self.api("worker/health")
            result["worker"] = health["state"]
            if health["state"] != "running":
                result["message"] = health["message"]
        return result

    async def cancel(self, job_id):
        if self.history:
            self.history.check_source(job_id)
        job = await self.job(job_id)
        if job["params"]["provider"] != self.provider:
            raise AtelierError("実行モードが異なるジョブは取り消せません。")
        if job["status"] == "cancelled":
            return summary(job)
        if job["status"] != "queued":
            raise AtelierError("取り消せるのは待機中のジョブのみです。")
        boot = await self.api("bootstrap")
        return summary(await self.api(f"jobs/{job_id}/cancel", body={}, token=boot["token"]))

    async def upload(self, file, boot, previous):
        # 署名付きURLは保存しない。同じ添付の再送にはIA登録済みの画像IDを利用する。
        name = "chat-" + hashlib.sha256(file["file_id"].encode()).hexdigest()
        if previous:
            for item in previous["params"]["input_snapshots"]:
                if item["name"] == name:
                    return item["id"]
            raise AtelierError("同じrequest_idで異なる添付画像は登録できません。")
        raw = await download_file(file, boot["capabilities"]["max_file_bytes"])
        body = {"name": name, "data": base64.b64encode(raw).decode("ascii")}
        asset = await self.api("assets", body=body, token=boot["token"])
        return asset["id"]

    async def inputs(self, p, args, boot, previous):
        files = args.get("references", [])
        ids = args.get("reference_ids", [])
        count = len(files) + len(ids)
        roles = args.get("reference_roles", ["reference"] * count)
        if len(roles) != count:
            raise AtelierError("参照画像の枚数とreference_rolesの数を合わせてください。")
        if count + (p["mode"] != "generate") > boot["capabilities"]["max_images"]:
            raise AtelierError("編集対象を含めた入力画像の枚数が上限を超えています。")
        if p["mode"] != "generate":
            if ("target" in args) == ("target_id" in args):
                raise AtelierError("target と target_id のどちらか一方を指定してください。")
            if (p["composite"] and not p["strokes"]) or (p["feather"] and not p["composite"]):
                raise AtelierError("局所合成にはマスクが、ぼかしには局所合成が必要です。")
            p["target"] = args.get("target_id") or await self.upload(args["target"], boot, previous)
            if "width" not in args and "height" not in args:
                meta = await self.api(f"assets/{p['target']}")
                p.update(width=meta["width"], height=meta["height"])
        check_settings(p, boot["capabilities"], args)
        uploaded = [await self.upload(file, boot, previous) for file in files]
        p["refs"] = [{"id": ident, "role": role} for ident, role in zip(uploaded + ids, roles, strict=True)]

    async def submit(self, tool, args):
        boot = await self.api("bootstrap")
        if self.provider == "openai" and (boot["test_mode"] or not boot["key_set"] or not boot["settings"]["live"]):
            raise AtelierError("IA側でAPIキーの設定と実API送信の有効化が必要です。")
        request_id = args.get("request_id") or uuid.uuid4().hex
        job_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"image-atelier-mcp:{request_id}"))
        previous = await self.job(job_id, missing_ok=True)
        if self.history and not args.get("allow_other_chat"):
            if tool == "ia_regenerate":
                self.history.check_source(args["source_job_id"])
            else:
                await self.history.check_images(self, args)
        if tool == "ia_regenerate":
            source = await self.job(args["source_job_id"])
            if source["status"] != "completed":
                raise AtelierError("完了したジョブを再生成元に指定してください。")
            p = {k: source["params"][k] for k in REPLAY_KEYS if k in source["params"]}
            if "prompt" in args:
                p.update(prompt=args["prompt"], change=args["prompt"], keep="")
        else:
            mode = "generate"
            if tool == "ia_edit":
                mode = "inpaint" if args.get("strokes") else "polish"
            p = dict(DEFAULTS, mode=mode, prompt=args["prompt"], change=args["prompt"],
                     strokes=args.get("strokes", []), composite=args.get("composite", False),
                     feather=args.get("feather", 0))
        p.update({k: args[k] for k in OPTIONS if k in args})
        p.update(id=job_id, provider=self.provider)
        if tool == "ia_regenerate":
            check_settings(p, boot["capabilities"], args)
        else:
            # トンネルの応答期限内に登録できるよう、添付ファイル取得に上限を設ける。
            try:
                async with asyncio.timeout(75):
                    await self.inputs(p, args, boot, previous)
            except TimeoutError:
                raise AtelierError("入力画像の準備がタイムアウトしました。ジョブは未登録です。") from None
        if p.get("composite"):
            target = await self.api(f"assets/{p['target']}")
            if (p["width"], p["height"]) != (target["width"], target["height"]):
                raise AtelierError("元画像と同じ寸法で局所合成してください。")
        if self.history and self.provider == "openai":
            self.history.reserve(job_id, args.get("source_job_id"), previous)
        # IAがジョブIDと入力の一致を原子的に検査する。応答喪失時も自動再送しない。
        try:
            job = await self.api("jobs", body=p, token=boot["token"])
        except (httpx.HTTPError, ValueError):
            raise AtelierError(f"登録結果が不明です。ia_get_status で job_id={job_id} を確認してください。"
                               f"再試行時は request_id={request_id} を維持してください。") from None
        return {**summary(job), "request_id": request_id}
