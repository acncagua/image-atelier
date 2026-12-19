"""実際のMCPとIAの間で、生成APIとSwinIR推論だけを置き換えて検証する。"""

import base64
import hashlib
import io
import secrets
from functools import wraps
from unittest.mock import patch

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from PIL import Image

from test_bridge import Backend, BASE
from ia_mcp import http_app, make_server


def connected(test):
    # AnyIOのタスクグループを同じタスク内で開始・終了する。
    @wraps(test)
    async def run(self):
        token = secrets.token_urlsafe(32)
        server = make_server(self.port, True, web=True, history_dir=self.folder / "links")
        app = http_app(server, 18796, token)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), headers={"Authorization": "Bearer " + token}) as http,
            streamable_http_client("http://127.0.0.1:18796/mcp", http_client=http) as (r, w, _),
            ClientSession(r, w) as client,
        ):
            self.client = client
            await client.initialize()
            await test(self)
    return run


class Upscale(Backend):
    fake_api = True

    async def call(self, name, args, *, chat="A", error=False):
        response = await self.client.call_tool(name, args, meta={"openai/session": chat})
        self.assertEqual(response.isError, error, response.content[0].text)
        for field in ("saved_path", "mock-swinir.pth", "process_id", "download_url", "model_sha256"):
            self.assertNotIn(field, response.model_dump_json())
        return response

    async def wait_for(self, job, state="completed"):
        out = await self.call("ia_get_status", {"job_id": job, "wait_seconds": 15})
        self.assertEqual(out.structuredContent["status"], state, out.structuredContent)
        return out.structuredContent

    @connected
    async def test_generation_upscale_and_chat_boundary(self):
        cap = (await self.call("ia_get_capabilities", {})).structuredContent["upscale"]
        self.assertTrue(cap["ready"])
        self.assertEqual(cap["limits"]["max_input_edge"], 2048)
        root = (await self.call("ia_generate", BASE)).structuredContent["job_id"]
        source = (await self.wait_for(root))["outputs"][0]["id"]
        args = {"source_job_id": root, "request_id": "upscale-001"}
        await self.call("ia_upscale", args, chat="B", error=True)
        await self.call("ia_upscale", {"source_id": source}, chat="B", error=True)
        sent = (await self.call("ia_upscale", args)).structuredContent
        self.assertEqual(sent["source_id"], source)
        self.assertEqual(sent["upscale"]["factor"], 2)
        job = sent["job_id"]
        self.assertEqual((await self.call("ia_upscale", args)).structuredContent["job_id"], job)
        await self.call("ia_upscale", dict(args, factor=3), error=True)
        done = await self.wait_for(job)
        self.assertEqual(done["estimated_usd"], 0)
        self.assertEqual(done["provider"], "swinir")
        self.assertEqual(done["relation"], "same_chat")
        self.assertFalse(done["can_cancel"])
        output = done["outputs"][0]
        self.assertEqual((output["width"], output["height"], output["kind"]), (2048, 2048, "upscaled"))
        asset = output["id"]
        view = await self.call("ia_get_result", {"job_id": job, "inspect_image": True})
        self.assertEqual(view.structuredContent["display_ids"], [asset])
        self.assertEqual(view.structuredContent["settings"]["model"], "SwinIR")
        self.assertEqual(view.content[1].type, "image")
        self.assertEqual(view.meta["previews"][0]["id"], asset)
        original = (await self.http.get(f"assets/{asset}/original")).content
        part = await self.call("ia_get_result", {"job_id": job, "asset_id": asset, "image_part": 0})
        self.assertEqual(base64.b64decode(part.meta["imagePart"]), original)
        self.assertEqual(part.meta["sha256"], hashlib.sha256(original).hexdigest())
        history = (await self.call("ia_get_history", {"asset_id": asset})).structuredContent["items"]
        self.assertEqual([row["job_id"] for row in history], [job, root])
        self.assertEqual(history[0]["operation"], "upscale")
        self.assertEqual(history[0]["target_id"], source)
        self.assertEqual((await self.call("ia_get_history", {}, chat="B")).structuredContent["items"], [])
        other = (await self.call("ia_get_history", {"scope": "all"}, chat="B")).structuredContent["items"]
        self.assertEqual(other[0]["relation"], "other_chat")
        await self.call("ia_upscale", {"source_id": asset}, chat="B", error=True)
        await self.call("ia_edit", {"target_id": asset, "prompt": "隔離確認"}, chat="B", error=True)
        await self.call("ia_regenerate", {"source_job_id": job}, error=True)
        self.assertEqual(len((await self.http.get("jobs")).json()), 1)
        self.assertEqual(len((await self.http.get("upscale/jobs")).json()), 1)

    @connected
    async def test_composite_selection_and_failed_job(self):
        root = (await self.call("ia_generate", BASE)).structuredContent["job_id"]
        source = (await self.wait_for(root))["outputs"][0]["id"]
        edit = await self.call("ia_edit", {"target_id": source, "prompt": "局所合成", "composite": True,
                                          "strokes": [{"width": 10, "points": [[20, 20]]}]})
        edited = await self.wait_for(edit.structuredContent["job_id"])
        # Webの状態応答は完成版が先頭、IAのジョブ本体は生出力が先頭。
        self.assertEqual([a["kind"] for a in edited["outputs"]], ["composite", "raw"])
        (self.folder / "mock-swinir.pth").write_text("oom", encoding="utf-8")
        sent = (await self.call("ia_upscale", {"source_job_id": edited["job_id"]})).structuredContent
        self.assertEqual(sent["source_id"], edited["outputs"][0]["id"])
        failed = await self.wait_for(sent["job_id"], "failed")
        self.assertFalse(failed["outputs"])
        self.assertFalse(failed["can_cancel"])
        result = await self.call("ia_get_result", {"job_id": sent["job_id"]})
        self.assertNotIn("previews", result.meta or {})
        self.assertNotIn(sent["job_id"], str((await self.call("ia_get_history", {})).structuredContent))

    @connected
    async def test_attachment_size_retry_and_validation(self):
        file = {"file_id": "mock-file", "download_url": "https://files.oaiusercontent.com/test"}
        args = {"source": file, "width": 120, "height": 100, "request_id": "upscale-file"}
        raw = io.BytesIO()
        Image.new("RGB", (64, 32), "blue").save(raw, "PNG")
        with patch("atelier.download_file", return_value=raw.getvalue()) as fetch:
            await self.call("ia_upscale", {"source": file, "width": 12}, error=True)
            for invalid in ({}, {"factor": 1}, {"factor": 5}, {"tile": 35}, {"factor": 2},
                            {"source_job_id": "a"*32}, {"source_id": "b"*32}):
                await self.call("ia_upscale", {**args, **invalid} if invalid else {}, error=True)
            fetch.assert_not_called()
            job = (await self.call("ia_upscale", args)).structuredContent["job_id"]
            self.assertEqual((await self.call("ia_upscale", args)).structuredContent["job_id"], job)
            await self.call("ia_upscale", dict(args, source=dict(file, file_id="different")), error=True)
            fetch.assert_awaited_once()
        done = await self.wait_for(job)
        self.assertEqual(done["upscale"]["fit"], "pad")
        original = (await self.http.get("assets/" + done["outputs"][0]["id"] + "/original")).content
        with Image.open(io.BytesIO(original)) as image:
            self.assertEqual(image.size, (120, 100))
            self.assertEqual(image.getpixel((0, 0))[3], 0)
        for invalid in ({"factor": 1}, {"factor": 4.1}, {"tile": 32, "overlap": 32},
                        {"fit": "crop"}, {"width": 257, "height": 100}, {"width": 10, "height": 10}):
            await self.call("ia_upscale", {"source_id": done["source_id"], **invalid}, error=True)
        self.assertEqual((await self.http.get("jobs")).json(), [])
        self.assertEqual(len((await self.http.get("upscale/jobs")).json()), 1)

    @connected
    async def test_cancel_and_unavailable_model(self):
        path = self.folder / "mock-swinir.pth"
        path.write_text("wait", encoding="utf-8")
        raw = io.BytesIO()
        Image.new("RGB", (64, 32), "red").save(raw, "PNG")
        asset = (await self.http.post("assets", json={"data": base64.b64encode(raw.getvalue()).decode()})).json()
        sent = await self.call("ia_upscale", {"source_id": asset["id"], "factor": 1.5})
        job = sent.structuredContent["job_id"]
        status = (await self.call("ia_get_status", {"job_id": job, "wait_seconds": 2})).structuredContent
        self.assertTrue(status["can_cancel"])
        self.assertEqual(status["upscale"]["width"], 96)
        await self.call("ia_cancel", {"job_id": job}, chat="B", error=True)
        await self.call("ia_cancel", {"job_id": job})
        self.assertEqual((await self.wait_for(job, "cancelled"))["outputs"], [])
        path.unlink()
        caps = (await self.call("ia_get_capabilities", {})).structuredContent
        self.assertFalse(caps["upscale"]["ready"])
        self.assertTrue(caps["ready"])
        await self.call("ia_upscale", {"source_id": asset["id"]}, error=True)
