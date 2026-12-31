"""IA の出力を MCP の画像とプレビュー用データに変換する。"""

import asyncio
import base64
import io

from PIL import Image
from mcp import types

from atelier import AtelierError, REPLAY_KEYS, summary
from toolspec import QWEN_MODEL

# 原寸は明示指定された1枚だけ。プレビューは会話とウィジェットの両方に載るので合計で制限する。
MAX_ORIGINAL = 5_000_000
# 4K PNGも小分けで取得できるよう、分割取得は1回の応答とは別の上限を使う。
MAX_CHUNKED_ORIGINAL = 40 * 1024 * 1024
PREVIEW_BUDGET = 128 * 1024
# base64化後も1回あたり1MiBに収め、Web側の往復を減らす。
PART_BYTES = 704 * 1024


def make_preview(raw, budget, *, edge_limit=1024):
    with Image.open(io.BytesIO(raw)) as image:
        mime = Image.MIME[image.format]
        image.thumbnail((edge_limit, edge_limit), Image.Resampling.LANCZOS)
        rgba = image.convert("RGBA")
        if rgba.getchannel("A").getextrema()[0] < 255:
            output = io.BytesIO()
            rgba.save(output, "PNG")
            if output.tell() <= budget:
                return mime, "image/png", output.getvalue()
        background = Image.new("RGB", rgba.size, "#ffffff")
        background.paste(rgba, mask=rgba.getchannel("A"))
        for edge, quality in ((1024, 86), (896, 80), (768, 74), (640, 70), (512, 66),
                              (384, 60), (288, 55), (192, 48), (128, 42)):
            output = io.BytesIO()
            background.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            background.save(output, "JPEG", quality=quality)
            if output.tell() <= budget:
                return mime, "image/jpeg", output.getvalue()
    raise AtelierError("プレビューの作成に失敗しました。IAの履歴から画像を確認してください。")


def reply(data, images=(), previews=()):
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=data["message"]), *images],
        structuredContent=data, _meta={"previews": previews} if previews else {},
    )


def available(job):
    return job['status'] in ('completed','local_error') or (
        job['params'].get('model')==QWEN_MODEL and job.get('remote_state')=='SUCCEEDED'
        and job['status']=='unknown')


async def original_part(ia, job, asset_id, index):
    # 大きなPNGを会話の画像添付に変換させず、表示欄だけで受け取る。
    output = next((item for item in job["outputs"] if item["id"] == asset_id), None)
    if not output or not available(job):
        raise AtelierError("取得対象の出力画像がありません。")
    offset = index * PART_BYTES
    if offset >= MAX_CHUNKED_ORIGINAL:
        raise AtelierError("原寸画像の指定範囲が上限を超えています。")
    part, total = await ia.original_range(asset_id, offset, PART_BYTES)
    if total > MAX_CHUNKED_ORIGINAL:
        raise AtelierError("原寸画像が転送上限を超えています。IAの履歴から取得してください。")
    return types.CallToolResult(
        content=[types.TextContent(type="text", text="原寸画像を読み込んでいます。")],
        structuredContent={"job_id": job["id"], "asset_id": asset_id, "index": index, "total": total},
        _meta={"imagePart": base64.b64encode(part).decode("ascii"), "sha256": output["sha256"]},
    )


async def result(ia, job_id, asset_id=None, original=False, *, web=False, inspect_image=False, image_part=None):
    job = await ia.job(job_id)
    if image_part is not None:
        if not asset_id or original or inspect_image:
            raise AtelierError("原寸の分割取得にはjob_id、asset_idとimage_partを指定してください。")
        return await original_part(ia, job, asset_id, image_part)
    data = summary(job)
    p = job["params"]
    data["settings"] = {k: p[k] for k in REPLAY_KEYS if k in p and k not in ("strokes", "change", "keep")}
    if p["provider"] == "swinir":
        data["settings"].update({k: job["upscale"][k] for k in ("factor", "fit", "tile", "overlap")})
    data["settings"]["stroke_count"] = len(p.get("strokes", []))
    if not available(job) or not data["outputs"]:
        return reply(data)
    selected = [item for item in data["outputs"] if not asset_id or item["id"] == asset_id]
    if not selected:
        raise AtelierError("このジョブに指定した出力画像はありません。")
    if original and not web and len(selected) != 1:
        raise AtelierError("原寸画像を取得するには、出力をasset_idで1枚に絞ってください。")
    # IAは1枚ごとに生出力と合成結果をこの順で記録する。初回は完成版だけを送る。
    if p.get("composite") and p.get('model')==QWEN_MODEL:
        # Match by original output index, even after partial downloads or size mismatch.
        pairs={}
        for item in data['outputs']:
            index=item.get('lineage',{}).get('index')
            if index is not None:
                pairs.setdefault(index,{})[item['kind']]=item
        for pair in pairs.values():
            if 'raw' in pair and 'composite' in pair:
                pair['raw']['alternate_id']=pair['composite']['id']
                pair['composite']['alternate_id']=pair['raw']['id']
        if not asset_id:
            selected=[item for item in selected if item['kind']!='raw' or 'alternate_id' not in item]
    elif p.get("composite") and job["status"] == "completed":
        raw_items = [item for item in data["outputs"] if item["kind"] == "raw"]
        combined = [item for item in data["outputs"] if item["kind"] == "composite"]
        if len(combined) == len(raw_items) == p.get("n", 1):
            for before, after in zip(raw_items, combined, strict=True):
                before["alternate_id"] = after["id"]
                after["alternate_id"] = before["id"]
            if not asset_id:
                selected = combined
    budget = PREVIEW_BUDGET // len(selected)
    images, previews = [], []
    for item in selected:
        raw = await ia.api(f"assets/{item['id']}/original", binary=True)
        mime, preview_mime, preview = await asyncio.to_thread(make_preview, raw, budget)
        encoded = base64.b64encode(preview).decode("ascii")
        previews.append({"id": item["id"], "src": f"data:{preview_mime};base64,{encoded}"})
        item["mime_type"] = mime
        if len(raw) <= MAX_CHUNKED_ORIGINAL:
            item["original_bytes"] = len(raw)
        if web:
            # 表示用画像は _meta のみに載せる。視覚的な分析時のみ縮小画像を会話にも渡す。
            item["returned"] = "preview"
            if inspect_image:
                images.append(types.ImageContent(type="image", mimeType=preview_mime, data=encoded))
        elif original and len(raw) <= MAX_ORIGINAL:
            item["returned"] = "original"
            images.append(types.ImageContent(type="image", mimeType=mime, data=base64.b64encode(raw).decode("ascii")))
        else:
            item["returned"] = "preview"
            images.append(types.ImageContent(type="image", mimeType=preview_mime, data=encoded))
            if original:
                data["message"] += " 原寸画像が転送上限を超えたため、プレビューを表示します。原寸はIAで取得できます。"
    if web:
        data["outputs"].sort(key=lambda item: "returned" not in item)
        data["display_ids"] = [item["id"] for item in selected]
        data["display_hint"] = (
            "完成画像は表示欄で確認できます。ファイルを作成せず、添付リンクを記載しないでください。"
            "回答完了後に「原寸を開く」「原寸を保存」「共有」を利用できます。初回は準備後にもう一度タップします。"
        )
    return reply(data, images, previews)
