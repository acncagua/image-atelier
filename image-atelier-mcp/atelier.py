"""IA のループバック API と ChatGPT の添付ファイルを扱う。"""

import asyncio
import base64
import hashlib
import re
import uuid

import httpx

from toolspec import OPTIONS, QWEN_FIELDS, QWEN_MODEL

DEFAULTS = {
    "model": "gpt-image-2.6-sunburst", "width": 1920, "height": 1088,
    "quality": "medium", "n": 1, "format": "png",
}
PENDING = {"queued", "sending"}
UPSCALE_ACTIVE = {"queued", "loading", "upscaling", "adjusting", "saving", "cancel_requested"}
REPLAY_KEYS = (
    *OPTIONS, *QWEN_FIELDS, "mode", "prompt", "change", "keep", "target", "refs", "strokes",
    "composite", "feather", "reference_sheets", "send_generation_refs",
)


class AtelierError(Exception):
    """呼び出し元に表示できるエラー。"""


def upscale_job(raw):
    """IAの専用GPUキューを通常の結果取得・履歴で扱える形に揃える。"""
    params = raw["params"]
    if params.get("kind") != "upscale":
        raise AtelierError("GPU診断はアップスケールの対象外です。")
    options = params["options"]
    status = raw["status"]
    output = raw.get("output")
    if status == "export_failed":
        status = "local_error"
    message = raw["message"]
    # 子プロセスが返す例外にはローカルのパスが含まれる場合がある。
    if status == "failed":
        message = "拡大に失敗しました。IAのアップスケール履歴で詳細を確認してください。"
    return {
        "id": raw["id"], "created": raw["created"], "status": status, "message": message,
        "elapsed": raw.get("elapsed"), "estimate": 0,
        "params": {"provider": "swinir", "mode": "upscale", "model": "SwinIR",
                   "format": "png", "target": params["source_id"],
                   "width": options["width"], "height": options["height"]},
        "outputs": [output] if output and status in ("completed", "local_error") else [],
        "upscale": {k: options[k] for k in ("mode", "factor", "width", "height", "fit", "tile", "overlap")},
        "progress": {"done": raw.get("done", 0), "total": raw.get("total", options["tiles"])},
        "worker_error": bool(raw.get("manager_error")),
    }


def summary(job):
    result = {
        "job_id": job["id"], "status": job["status"], "provider": job["params"]["provider"],
        "message": job["message"], "elapsed_seconds": job.get("elapsed"),
        "estimated_usd": job.get("estimate"), "usage": job.get("usage"),
        "can_cancel": job["status"] == "queued",
        "outputs": [{k: item[k] for k in ("id", "kind", "width", "height")} for item in job["outputs"]],
    }
    if job["params"].get("model")==QWEN_MODEL:
        result.update(model=QWEN_MODEL,phase=job.get('phase'),remote_state=job.get('remote_state'),
                      rewrite_status=job.get('rewrite_status'),
                      acquired=job.get('acquired',0),received_count=job.get('received_count'),
                      can_cancel=bool(job.get('can_cancel')),can_resume=bool(job.get('can_resume')),
                      can_reprocess=bool(job.get('recovery')),deadline=job.get('cloud_deadline'),
                      pending_usd=job.get('unconfirmed'),budget_status=job.get('budget_status'))
        for item,raw in zip(result['outputs'],job['outputs']):
            if 'pixels' in raw:
                item['pixels']=raw['pixels']
            if 'lineage' in raw:
                item['lineage']=raw['lineage']
    if job["params"]["provider"] == "swinir":
        result.update(operation="upscale", source_id=job["params"]["target"], upscale=job["upscale"],
                      progress=job["progress"], can_cancel=job["status"] in UPSCALE_ACTIVE - {"cancel_requested"})
        if job["status"] in UPSCALE_ACTIVE:
            result["worker"] = "error" if job["worker_error"] else "running"
            if job["worker_error"]:
                result["message"] = "IAのGPUワーカーが停止しています。保存先とIAの状態を確認してください。"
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

    async def api(self, path, *, body=None, token=None, binary=False, allow_missing=False,bridge=None):
        if path=='bootstrap' and self.provider=='mock':
            path='bootstrap?no_credentials=true'
        if body is None:
            response = await self.client.get(path)
        else:
            headers={"X-Atelier-Token": token}
            if bridge:
                headers["X-Atelier-MCP"]=bridge
            response = await self.client.post(path, json=body, headers=headers)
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
        import qwen_mcp
        boot = await self.api("bootstrap")
        caps = boot["capabilities"]
        health = await self.api("worker/health")
        live_ready = boot["key_set"] and boot["settings"]["live"] and not boot["test_mode"]
        qwen,_=await qwen_mcp.discovery(self)
        return {
            "qwen_cloud":qwen,
            **{key: caps[key] for key in ("dimensions", "formats", "max_images", "max_outputs", "max_file_bytes")},
            "models": {name: {k: spec[k] for k in ("qualities", "complexities") if k in spec}
                       for name, spec in caps["models"].items()},
            "defaults": {**DEFAULTS, "complexity": "high"},
            "reference_roles": boot["roles"], "provider": self.provider,
            "worker": health["state"], "live_configured": bool(live_ready),
            "ready": health["state"] == "running" and (self.provider == "mock" or live_ready),
        }

    async def history_jobs(self):
        jobs = await self.api("jobs")
        local = await self.api("upscale/jobs", allow_missing=True)
        jobs.extend(upscale_job(j) for j in local or () if j["params"].get("kind") == "upscale")
        return sorted(jobs, key=lambda job: job["created"], reverse=True)

    async def generation_job(self, job_id):
        import qwen_mcp
        if self.history and self.history.link(job_id).get('kind') in qwen_mcp.MODES:
            return await qwen_mcp.job(self,job_id)
        job = await self.api(f"jobs/{job_id}", allow_missing=True)
        if job is not None:
            p = job["params"]
            if p.get("model")==QWEN_MODEL:
                raise AtelierError("このQwenジョブと会話の対応を確認できません。")
            if p["provider"] not in ("mock", "openai") or p["format"] not in ("png", "webp", "jpeg"):
                raise AtelierError("対象はIAのGPT Image静止画、SwinIR拡大画像またはモックです。")
        return job

    async def job(self, job_id, *, missing_ok=False, allow_other=False):
        if self.history and (not allow_other or self.history.link(job_id).get('private')):
            self.history.check_source(job_id)
        # 原寸の分割取得では同じIDを繰り返し照会するため、登録済みの拡大は直接GPUキューを読む。
        local = self.history and self.history.link(job_id).get("kind") == "upscale"
        if not local:
            job = await self.generation_job(job_id)
            if job is not None:
                return job
            if self.history and self.history.link(job_id).get("kind","").startswith("qwen_"):
                if missing_ok:
                    return None
                raise AtelierError("この会話のQwenジョブが見つかりません。")
        raw = await self.api(f"upscale/jobs/{job_id}", allow_missing=True)
        if raw is not None:
            return upscale_job(raw)
        if missing_ok:
            return None
        raise AtelierError("ジョブが見つかりません。")

    async def status(self, job_id, wait_seconds=0):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_seconds
        job = await self.job(job_id)
        local = job["params"]["provider"] == "swinir"
        active = UPSCALE_ACTIVE if local else PENDING
        while job["status"] in active and not job.get("worker_error") and loop.time() < deadline:
            await asyncio.sleep(min(1, max(0, deadline - loop.time())))
            job = await self.job(job_id)
        result = summary(job)
        if not local and job["status"] in PENDING:
            health = await self.api("worker/health")
            if job["params"]["model"]==QWEN_MODEL:
                result["worker"]="fault" if health.get("cloud_fault") else "running"
                if health.get("cloud_fault"):
                    result["message"]="Qwenワーカーを確認してください。再送は行いません。"
            elif health["state"] != "running":
                result["worker"] = health["state"]
                result["message"] = health["message"]
            else:
                result["worker"]="running"
        return result

    async def cancel(self, job_id):
        import qwen_mcp
        if self.history and self.history.link(job_id).get('kind') in qwen_mcp.MODES:
            return await qwen_mcp.action(self,job_id,'cancel')
        if self.history:
            self.history.check_source(job_id)
        job = await self.job(job_id)
        if job["params"]["provider"] == "swinir":
            if job["status"] in ("cancelled", "cancel_requested"):
                return summary(job)
            if job["status"] not in UPSCALE_ACTIVE:
                raise AtelierError("このアップスケールは終了しています。")
            boot = await self.api("bootstrap")
            raw = await self.api(f"upscale/jobs/{job_id}/cancel", body={}, token=boot["token"])
            return summary(upscale_job(raw))
        if job["params"]["provider"] != self.provider:
            raise AtelierError("実行モードが異なるジョブは取り消せません。")
        if job["status"] == "cancelled":
            return summary(job)
        if job["status"] != "queued":
            raise AtelierError("取り消せるのは待機中のジョブのみです。")
        boot = await self.api("bootstrap")
        return summary(await self.api(f"jobs/{job_id}/cancel", body={}, token=boot["token"]))

    async def upload(self, file, boot, previous, *, cloud=False):
        # 署名付きURLは保存しない。同じ添付の再送にはIA登録済みの画像IDを利用する。
        name = "chat-" + hashlib.sha256(file["file_id"].encode()).hexdigest()
        if previous:
            params = previous["params"]
            snapshots = ([await self.api(f"assets/{params['target']}")] if params["provider"] == "swinir"
                         else params["input_snapshots"])
            for item in snapshots:
                if item["name"] == name:
                    return item["id"]
            raise AtelierError("同じrequest_idで異なる添付画像は登録できません。")
        raw = await download_file(file, boot["capabilities"]["max_file_bytes"])
        body = {"name": name, "data": base64.b64encode(raw).decode("ascii")}
        if cloud:
            body["cloud_input"]=True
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
        import qwen_mcp
        replay = tool=="ia_regenerate" and self.history and self.history.link(args["source_job_id"]).get("kind") in qwen_mcp.MODES
        if replay and args.get("model",QWEN_MODEL)!=QWEN_MODEL:
            raise AtelierError("Qwenの再生成先を別サービスに変更できません。")
        if args.get("model")==QWEN_MODEL or replay:
            return await qwen_mcp.submit(self,tool,args)
        if set(args).intersection({*QWEN_FIELDS,'reference_people','confirmation'}):
            raise AtelierError("Qwen専用の設定にはmodel=qwen-image-3.5を明示してください。")
        boot = await self.api("bootstrap")
        if self.provider == "openai" and (boot["test_mode"] or not boot["key_set"] or not boot["settings"]["live"]):
            raise AtelierError("IA側でAPIキーの設定と実API送信の有効化が必要です。")
        request_id = args.get("request_id") or uuid.uuid4().hex
        job_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"image-atelier-mcp:{request_id}"))
        if self.history and qwen_mcp.read_preview(self.history,job_id):
            raise AtelierError('Qwenの見積もりに使用したrequest_idを他のモデルに使用できません。')
        previous = await self.generation_job(job_id)
        private=False
        if self.history:
            if tool == "ia_regenerate":
                private=bool(self.history.link(args["source_job_id"]).get('private'))
                if not args.get("allow_other_chat"):
                    self.history.check_source(args["source_job_id"])
            else:
                private=await self.history.check_images(self,args,allow_other=args.get("allow_other_chat",False))
        if tool == "ia_regenerate":
            source = await self.job(args["source_job_id"],allow_other=args.get("allow_other_chat",False))
            if source["params"]["provider"] == "swinir":
                raise AtelierError("拡大結果は再生成できません。拡大元から ia_upscale を使ってください。")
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
        if self.history and (self.provider == "openai" or self.history.chat):
            self.history.reserve(job_id, args.get("source_job_id"), previous,private=private)
        # IAがジョブIDと入力の一致を原子的に検査する。応答喪失時も自動再送しない。
        try:
            job = await self.api("jobs", body=p, token=boot["token"])
        except (httpx.HTTPError, ValueError):
            raise AtelierError(f"登録結果が不明です。ia_get_status で job_id={job_id} を確認してください。"
                               f"再試行時は request_id={request_id} を維持してください。") from None
        return {**summary(job), "request_id": request_id}
