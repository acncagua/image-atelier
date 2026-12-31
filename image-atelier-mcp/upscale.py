"""IAのローカルSwinIRで画像を拡大する。生成APIの設定や予算は変更しない。"""

import asyncio
import uuid

import httpx

from atelier import AtelierError, summary, upscale_job


async def capabilities(ia):
    # モデルのパス、推論環境やワーカーの例外を会話へ渡さない。
    result = {"model": "SwinIR", "ready": False, "default_factor": 2, "format": "png",
              "fit": ["pad", "crop", "stretch"], "estimated_usd": 0}
    try:
        config = await ia.api("upscale/config", allow_missing=True)
    except (AtelierError, httpx.HTTPError, ValueError):
        config = None
    if not config:
        result["message"] = "IAのアップスケール設定を取得できません。"
        return result
    result["limits"] = {k: v for k, v in config["limits"].items() if type(v) is int}
    if not config["python_exists"] or not config["model_exists"]:
        result["message"] = "IAでSwinIR専用Pythonとモデルを設定してください。"
    elif config.get("worker_error"):
        result["message"] = "IAのGPUワーカーが停止しています。保存先とIAの状態を確認してください。"
    else:
        result["ready"] = True
    return result


def options(args):
    if sum(key in args for key in ("source_id", "source_job_id", "source")) != 1:
        raise AtelierError("source_id、source_job_id、source のいずれか1つを指定してください。")
    if ("width" in args) != ("height" in args):
        raise AtelierError("幅と高さはセットで指定してください。")
    settings = {k: args[k] for k in ("tile", "overlap") if k in args}
    if "width" in args:
        if "factor" in args:
            raise AtelierError("倍率と出力寸法は同時に指定できません。")
        settings.update(mode="size", width=args["width"], height=args["height"], fit=args.get("fit", "pad"))
    else:
        if "fit" in args:
            raise AtelierError("fit は幅と高さを指定するときに使ってください。")
        settings.update(mode="factor", factor=args.get("factor", 2))
    return settings


async def source_image(ia, args, boot, previous):
    if "source" in args:
        try:
            async with asyncio.timeout(75):
                return await ia.upload(args["source"], boot, previous),False
        except TimeoutError:
            raise AtelierError("添付画像の準備がタイムアウトしました。拡大は未実行です。") from None
    check = ia.history and not args.get("allow_other_chat")
    if "source_job_id" in args:
        job_id = args["source_job_id"]
        if check:
            ia.history.check_source(job_id)
        source = await ia.job(job_id,allow_other=not check)
        outputs = source["outputs"]
        finished = [o for o in outputs if o["kind"] == "composite"] or outputs
        if source["status"] not in ("completed", "local_error") or not finished:
            raise AtelierError("拡大できる完成画像がありません。")
        if len(finished) != 1:
            raise AtelierError("複数の完成画像があります。拡大する1枚の画像IDを source_id で指定してください。")
        link=ia.history.link(job_id) if ia.history else {}
        return finished[0]["id"],bool(link.get('private'))
    private=False
    if ia.history:
        private=await ia.history.check_images(ia, {"target_id": args["source_id"]},allow_other=not check)
    return args["source_id"],private


async def submit(ia, args):
    settings = options(args)
    request_id = args.get("request_id") or uuid.uuid4().hex
    job_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"image-atelier-mcp:upscale:{request_id}"))
    raw = await ia.api(f"upscale/jobs/{job_id}", allow_missing=True)
    previous = upscale_job(raw) if raw else None
    if previous and ia.history:
        ia.history.check_source(job_id)
    if not previous:
        config = await capabilities(ia)
        if not config["ready"]:
            raise AtelierError(config["message"])
    boot = await ia.api("bootstrap")
    source_id,private = await source_image(ia, args, boot, previous)
    meta = await ia.api(f"assets/{source_id}")
    if meta.get("format") == "gif":
        raise AtelierError("拡大する静止画を指定してください。")
    body = {"source_id": source_id, "options": settings}
    # IA自身で入力上限・出力画素数・タイル数を判定し、無効な依頼の会話リンクを残さない。
    await ia.api("upscale/plan", body=body, token=boot["token"])
    if ia.history:
        ia.history.reserve(job_id, None, previous, kind="upscale",private=private)
    try:
        raw = await ia.api("upscale/jobs", body={"id": job_id, "kind": "upscale", **body}, token=boot["token"])
    except (httpx.HTTPError, ValueError):
        raise AtelierError(f"拡大の登録結果が不明です。ia_get_status で job_id={job_id} を確認してください。"
                           f"再試行時は request_id={request_id} を維持してください。") from None
    return {**summary(upscale_job(raw)), "request_id": request_id}
