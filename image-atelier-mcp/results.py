"""IA の出力を MCP の画像とプレビュー用データに変換する。"""

import asyncio
import base64
import io

from PIL import Image
from mcp import types

from atelier import AtelierError, REPLAY_KEYS, summary

# 原寸は明示指定された1枚だけ。プレビューは会話とウィジェットの両方に載るので合計で制限する。
MAX_ORIGINAL = 5_000_000
PREVIEW_BUDGET = 128 * 1024


def make_preview(raw, budget):
    with Image.open(io.BytesIO(raw)) as image:
        mime = Image.MIME[image.format]
        image.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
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


async def result(ia, job_id, asset_id=None, original=False):
    job = await ia.job(job_id)
    data = summary(job)
    p = job["params"]
    data["settings"] = {k: p[k] for k in REPLAY_KEYS if k in p and k not in ("strokes", "change", "keep")}
    data["settings"]["stroke_count"] = len(p.get("strokes", []))
    if job["status"] not in ("completed", "local_error") or not data["outputs"]:
        return reply(data)
    selected = [item for item in data["outputs"] if not asset_id or item["id"] == asset_id]
    if not selected:
        raise AtelierError("このジョブに指定した出力画像はありません。")
    if original and len(selected) != 1:
        raise AtelierError("原寸画像を取得するには、出力をasset_idで1枚に絞ってください。")
    # IAは1枚ごとに生出力と合成結果をこの順で記録する。初回は完成版だけを送る。
    if p.get("composite") and job["status"] == "completed":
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
        if original and len(raw) <= MAX_ORIGINAL:
            item["returned"] = "original"
            images.append(types.ImageContent(type="image", mimeType=mime, data=base64.b64encode(raw).decode("ascii")))
        else:
            item["returned"] = "preview"
            images.append(types.ImageContent(type="image", mimeType=preview_mime, data=encoded))
            if original:
                data["message"] += " 原寸画像が転送上限を超えたため、プレビューを表示します。原寸はIAで取得できます。"
    return reply(data, images, previews)
