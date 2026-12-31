"""実IAのモックワーカー、公式MCPクライアント、添付配信の代替応答で検証する。"""

import asyncio
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from atelier import Atelier, AtelierError, check_file_url
from build_plugin import build
from ia_mcp import VALIDATORS, http_app, make_server
from results import PART_BYTES, PREVIEW_BUDGET, result
from toolspec import LEGACY_VIEW_URIS, VIEW_TYPE, VIEW_URI

IA = ROOT.parent / "image-atelier"
IA_PYTHON = IA / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PROMPT = "水彩画。桜並木を歩く猫。看板に「春」。\n文字はこの一語のみ。"
BASE = {"prompt": PROMPT, "width": 1024, "height": 1024, "request_id": "original-01"}


def stop_process(process):
    process.stdin.close()
    process.wait(timeout=10)
    process.stdout.close()


async def ready(client, path):
    for _ in range(120):
        try:
            return await client.get(path)
        except httpx.ConnectError:
            await asyncio.sleep(.1)
    raise RuntimeError("テストサーバーの起動に失敗しました。")


class Backend(unittest.IsolatedAsyncioTestCase):
    fake_api = False

    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        extra = ["--fake-api"] if self.fake_api else []
        if getattr(self,'fake_qwen',False):
            extra.append('--fake-qwen')
        ia = subprocess.Popen([IA_PYTHON, "-B", ROOT / "tests/mock_ia.py", folder.name, *extra],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.addCleanup(stop_process, ia)
        self.port = int(await asyncio.to_thread(ia.stdout.readline))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{self.port}/api/", trust_env=False))
        boot = (await ready(self.http, "bootstrap")).json()
        self.assertEqual(boot["test_mode"], not self.fake_api)
        self.http.headers["X-Atelier-Token"] = boot["token"]


class ApiPayload(Backend):
    fake_api = True

    async def test_conversation_history_through_mcp(self):
        folder = self.folder / "links"
        token = secrets.token_urlsafe(32)
        app = http_app(make_server(self.port, True, web=True, history_dir=folder), 18796, token)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), headers={"Authorization": "Bearer " + token}) as http:
            async with streamable_http_client("http://127.0.0.1:18796/mcp", http_client=http) as (r, w, _), ClientSession(r, w) as client:
                await client.initialize()
                chat_a = {"openai/session": "private-A", "openai/subject": "person"}
                chat_b = {"openai/session": "private-B", "openai/subject": "person"}

                async def call(tool, args, meta=chat_a):
                    response = await client.call_tool(tool, args, meta=meta)
                    self.assertFalse(response.isError, response.content[0].text)
                    return response.structuredContent

                async def submit(tool, args, meta=chat_a):
                    sent = await call(tool, args, meta)
                    status = await call("ia_get_status", {"job_id": sent["job_id"], "wait_seconds": 8}, meta)
                    self.assertEqual(status["status"], "completed")
                    return sent["job_id"], status["outputs"][0]["id"]

                root, asset = await submit("ia_generate", BASE)
                edit, finished = await submit("ia_edit", {
                    "prompt": "手を修正", "target_id": asset, "composite": True,
                    "strokes": [{"width": 15, "points": [[10, 10]]}]})
                replay, _ = await submit("ia_regenerate", {"source_job_id": edit, "quality": "low"})
                other, foreign = await submit("ia_generate", {"prompt": "別の作品"}, chat_b)
                history = await call("ia_get_history", {})
                self.assertTrue(history["chat_identified"])
                self.assertEqual([row["job_id"] for row in history["items"]], [replay, edit, root])
                self.assertNotIn(other, str(history))
                self.assertNotIn("別の作品", str(history))
                self.assertNotIn("private-A", str(history))
                self.assertEqual(history["items"][1]["display_ids"], [finished])
                self.assertEqual(history["items"][0]["parent_job_id"], edit)
                self.assertEqual(history["items"][1]["parent_job_id"], root)
                self.assertEqual(history["items"][2]["child_count"], 1)
                chain = await call("ia_get_history", {"job_id": replay})
                self.assertEqual([r["steps_back"] for r in chain["items"]], [0, 1, 2])
                self.assertEqual(chain["items"][0]["operation"], "regenerate")
                branch = await call("ia_get_history", {"asset_id": asset, "direction": "children"})
                self.assertEqual([r["job_id"] for r in branch["items"]], [edit])
                self.assertEqual((await call("ia_get_history", {"job_id": other}))["items"], [])
                self.assertEqual((await call("ia_get_history", {}, {}))["items"], [])
                self.assertEqual((await call("ia_get_history", {}, {"openai/subject": "person"}))["items"], [])
                global_view = await call("ia_get_history", {"scope": "all"})
                self.assertEqual(global_view["items"][-1]["relation"], "other_chat")
                self.assertEqual(global_view["items"][-1]["job_id"], other)
                small = await client.call_tool("ia_get_history", {"include_thumbnails": True, "limit": 1}, meta=chat_a)
                self.assertTrue(small.structuredContent["has_more"])
                self.assertEqual(small.content[1].type, "image")
                with Image.open(io.BytesIO(base64.b64decode(small.content[1].data))) as img:
                    self.assertLessEqual(max(img.size), 256)
                inspected = await client.call_tool("ia_get_result", {"job_id": edit, "inspect_image": True}, meta=chat_a)
                self.assertEqual(inspected.content[1].type, "image")
                self.assertEqual(inspected.structuredContent["display_ids"], [finished])
                for tool, args in [
                    ("ia_edit", {"target_id": foreign, "prompt": "修正"}),
                    ("ia_generate", {"reference_ids": [foreign], "prompt": "参考"}),
                    ("ia_regenerate", {"source_job_id": other}),
                    ("ia_get_history", {"limit": 21}),
                    ("ia_get_history", {"session": "private-B"}),
                ]:
                    self.assertTrue((await client.call_tool(tool, args, meta=chat_a)).isError)
                self.assertTrue((await client.call_tool("ia_generate", BASE, meta=chat_b)).isError)
                self.assertEqual(len((await self.http.get("jobs")).json()), 4)
                for link in folder.glob("*.json"):
                    saved = link.read_text(encoding="utf-8")
                    self.assertNotIn("private-", saved)
                    self.assertNotIn("person", saved)
                    self.assertNotIn("prompt", saved)

    async def test_live_request_without_network(self):
        ia = Atelier(self.http, True)
        job = await ia.submit("ia_generate", dict(BASE, complexity="low", quality="xhigh"))
        done = await ia.status(job["job_id"], 10)
        self.assertEqual(done["status"], "completed")
        self.assertGreater(done["estimated_usd"], 0)
        body = json.loads((self.folder / "generation.json").read_text(encoding="utf-8"))
        self.assertEqual(body, {"model": "gpt-image-2.6-sunburst", "prompt": PROMPT, "n": 1,
                                "size": "1024x1024", "complexity": "low", "quality": "xhigh", "output_format": "png"})
        image_id = done["outputs"][0]["id"]
        reference = io.BytesIO()
        Image.new("RGB", (1024, 1024), "purple").save(reference, format="PNG")
        asset = await ia.api("assets", body={"data": base64.b64encode(reference.getvalue()).decode("ascii")},
                             token=self.http.headers["X-Atelier-Token"])
        edited = await ia.submit("ia_edit", {"target_id": image_id, "reference_ids": [asset["id"]],
                                 "prompt": PROMPT, "strokes": [{"width": 5, "points": [[100, 100]]}]})
        self.assertEqual((await ia.status(edited["job_id"], 10))["status"], "completed")
        multipart = (self.folder / "edit.bin").read_bytes()
        self.assertIn(PROMPT.encode("utf-8"), multipart)
        self.assertEqual(multipart.count(b'name="image[]"'), 2)
        self.assertIn(b'name="mask"', multipart)
        target = await ia.api(f"assets/{image_id}/image", binary=True)
        ref = await ia.api(f"assets/{asset['id']}/image", binary=True)
        self.assertLess(multipart.index(target), multipart.index(ref))
        lost = await ia.submit("ia_generate", {"prompt": "timeout", "request_id": "test-timeout"})
        self.assertEqual((await ia.status(lost["job_id"], 10))["status"], "unknown")
        again = await ia.submit("ia_generate", {"prompt": "timeout", "request_id": "test-timeout"})
        self.assertEqual(again["status"], "unknown")
        self.assertEqual(len((await self.http.get("jobs")).json()), 3)


class Bridge(Backend):
    async def gate(self, state):
        response = await self.http.post("__test/mock-gate", json={"open": state})
        response.raise_for_status()

    async def call(self, name, **args):
        response = await self.client.call_tool(name, args)
        self.assertFalse(response.isError, response.content[0].text)
        return response.structuredContent

    async def test_stdio_workflow(self):
        params = StdioServerParameters(command=sys.executable,
                                      args=["-B", str(ROOT / "launch_mcp.py"), "--ia-port", str(self.port)])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            self.client = client
            await client.initialize()
            listed = (await client.list_tools()).tools
            self.assertEqual(len(listed), 10)
            self.assertIn('ia_recover',{tool.name for tool in listed})
            upscale = next(t for t in listed if t.name == "ia_upscale")
            self.assertEqual(upscale.meta["openai/fileParams"], ["source"])
            self.assertEqual({t.name for t in listed}, set(VALIDATORS))
            for tool in listed:
                self.assertEqual(tool.annotations.readOnlyHint, tool.name.startswith("ia_get_"))
            edit = next(t for t in listed if t.name == "ia_edit")
            self.assertEqual(edit.meta["openai/fileParams"], ["target", "references"])
            view = (await client.read_resource(VIEW_URI)).contents[0]
            self.assertEqual(view.mimeType, VIEW_TYPE)
            self.assertIn("ui/notifications/tool-result", view.text)
            for old_uri in LEGACY_VIEW_URIS:
                self.assertEqual((await client.read_resource(old_uri)).contents[0].text, view.text)
            caps = await self.call("ia_get_capabilities")
            self.assertEqual(caps["provider"], "mock")
            self.assertNotIn("token", caps)
            self.assertEqual(caps["dimensions"]["multiple"], 16)
            invalid = await client.call_tool("ia_generate", {**BASE, "width": 1000})
            self.assertTrue(invalid.isError)
            invalid = await client.call_tool("ia_generate", {**BASE, "provider": "openai"})
            self.assertTrue(invalid.isError)
            invalid = await client.call_tool("ia_get_status", {"job_id": "../settings"})
            self.assertTrue(invalid.isError)
            first, duplicate = await asyncio.gather(
                self.call("ia_generate", **BASE, n=2), self.call("ia_generate", **BASE, n=2))
            job = first["job_id"]
            self.assertEqual(duplicate["job_id"], job)
            self.assertEqual(len((await self.http.get("jobs")).json()), 1)
            conflict = await client.call_tool("ia_generate", {**BASE, "prompt": "別の条件"})
            self.assertTrue(conflict.isError)
            running = await self.call("ia_get_status", job_id=job, wait_seconds=1)
            self.assertEqual(running["status"], "sending")
            self.assertTrue((await client.call_tool("ia_cancel", {"job_id": job})).isError)
            second = await self.call("ia_generate", prompt=PROMPT)
            cancelled = await self.call("ia_cancel", job_id=second["job_id"])
            self.assertEqual(cancelled["status"], "cancelled")
            await self.gate(True)
            done = await self.call("ia_get_status", job_id=job, wait_seconds=10)
            self.assertEqual(done["status"], "completed")
            ambiguous = await client.call_tool("ia_upscale", {"source_job_id": job})
            self.assertTrue(ambiguous.isError)
            self.assertIn("複数", ambiguous.content[0].text)
            self.assertEqual((await self.http.get("upscale/jobs")).json(), [])
            response = await client.call_tool("ia_get_result", {"job_id": job})
            self.assertEqual(response.structuredContent["settings"]["prompt"], PROMPT)
            self.assertEqual(len(response.meta["previews"]), 2)
            self.assertEqual(len(response.content), 3)
            self.assertEqual(response.content[1].type, "image")
            self.assertNotIn("saved_path", response.model_dump_json())
            self.assertNotIn("input_snapshots", response.model_dump_json())
            asset = done["outputs"][0]["id"]
            raw = await client.call_tool("ia_get_result", {"job_id": job, "asset_id": asset, "original": True})
            expected = (await self.http.get(f"assets/{asset}/original")).content
            self.assertEqual(base64.b64decode(raw.content[1].data), expected)
            edited = await self.call("ia_edit", target_id=asset, prompt="左上だけ塗り直す。",
                                     reference_ids=[asset], reference_roles=["style"],
                                     strokes=[{"width": 10, "points": [[20, 20], [40, 40]]}], composite=True)
            edit_done = await self.call("ia_get_status", job_id=edited["job_id"], wait_seconds=10)
            self.assertEqual([o["kind"] for o in edit_done["outputs"]], ["raw", "composite"])
            other_id = edit_done["outputs"][0]["id"]
            final_id = edit_done["outputs"][1]["id"]
            displayed = await client.call_tool("ia_get_result", {"job_id": edited["job_id"]})
            self.assertEqual([v["id"] for v in displayed.meta["previews"]], [final_id])
            self.assertEqual(len(displayed.content), 2)
            before, after = displayed.structuredContent["outputs"]
            self.assertNotIn("returned", before)
            self.assertEqual(after["alternate_id"], other_id)
            raw_view = await client.call_tool("ia_get_result", {"job_id": edited["job_id"], "asset_id": other_id})
            self.assertEqual(raw_view.meta["previews"][0]["id"], other_id)
            self.assertEqual(raw_view.structuredContent["outputs"][0]["alternate_id"], final_id)
            self.assertTrue((await client.call_tool("ia_get_result", {"job_id": job, "asset_id": other_id})).isError)
            regen = await self.call("ia_regenerate", source_job_id=job, width=2048, height=1152)
            cloned = (await self.http.get("jobs/" + regen["job_id"])).json()["params"]
            self.assertEqual((cloned["width"], cloned["height"], cloned["n"]), (2048, 1152, 2))
            self.assertEqual(cloned["prompt"], PROMPT)
            self.assertNotEqual(regen["job_id"], job)
            await self.call("ia_get_status", job_id=regen["job_id"], wait_seconds=10)

    async def test_large_preview_budget_and_original(self):
        await self.gate(True)
        ia = Atelier(self.http, False)
        buffer = io.BytesIO()
        Image.effect_noise((1920, 1088), 100).convert("RGB").save(buffer, format="PNG")
        image = await ia.api("assets", body={"data": base64.b64encode(buffer.getvalue()).decode("ascii")},
                             token=self.http.headers["X-Atelier-Token"])
        job = await ia.submit("ia_edit", {"prompt": "一部の修正", "target_id": image["id"], "n": 2,
                             "composite": True, "strokes": [{"width": 32, "points": [[55, 50]]}]})
        self.assertEqual((await ia.status(job["job_id"], 20))["status"], "completed")
        response = await result(ia, job["job_id"])
        previews = [item for item in response.structuredContent["outputs"] if item.get("returned")]
        self.assertEqual([item["kind"] for item in previews], ["composite", "composite"])
        self.assertLessEqual(sum(len(base64.b64decode(c.data)) for c in response.content[1:]), PREVIEW_BUDGET)
        for item in previews:
            self.assertEqual((item["width"], item["height"]), (1920, 1088))
            self.assertEqual((await result(ia, job["job_id"], asset_id=item["alternate_id"])).meta["previews"][0]["id"],
                             item["alternate_id"])
        ident = previews[0]["id"]
        raw = await result(ia, job["job_id"], asset_id=ident, original=True)
        self.assertEqual(base64.b64decode(raw.content[1].data), await ia.api(f"assets/{ident}/original", binary=True))
        # 原寸を要求する既存のチャットでも、初回の応答に巨大な添付を作らない。
        view = await result(ia, job["job_id"], asset_id=ident, original=True, web=True)
        self.assertEqual([item.type for item in view.content], ["text"])
        self.assertEqual(view.structuredContent["outputs"][0]["kind"], "composite")
        self.assertEqual(view.structuredContent["display_ids"], [ident])
        self.assertLess(len(view.model_dump_json().encode()), 200_000)
        total = view.structuredContent["outputs"][0]["original_bytes"]
        self.assertGreater(total, PART_BYTES)
        assembled = bytearray()
        for index in range((total + PART_BYTES - 1) // PART_BYTES):
            response = await result(ia, job["job_id"], asset_id=ident, image_part=index, web=True)
            self.assertEqual(response.structuredContent["index"], index)
            self.assertEqual(response.structuredContent["total"], total)
            self.assertEqual(response.structuredContent["asset_id"], ident)
            self.assertNotIn("imagePart", response.structuredContent)
            assembled.extend(base64.b64decode(response.meta["imagePart"], validate=True))
        self.assertEqual(assembled, base64.b64decode(raw.content[1].data))
        self.assertEqual(response.meta["sha256"], hashlib.sha256(assembled).hexdigest())
        # 直接取得の上限を超えても、ボタンで分割取得するための情報は維持する。
        with patch("results.MAX_ORIGINAL", total - 1):
            large = await result(ia, job["job_id"], asset_id=ident, original=True, web=True)
            self.assertEqual(large.structuredContent["outputs"][0]["original_bytes"], total)
            last_part = await result(ia, job["job_id"], asset_id=ident, image_part=index, web=True)
            self.assertEqual(base64.b64decode(last_part.meta["imagePart"]), assembled[index * PART_BYTES:])
        with patch("results.MAX_CHUNKED_ORIGINAL", total - 1):
            oversized = await result(ia, job["job_id"], asset_id=ident, web=True)
            self.assertNotIn("original_bytes", oversized.structuredContent["outputs"][0])
            with self.assertRaises(AtelierError):
                await result(ia, job["job_id"], asset_id=ident, image_part=0, web=True)
        with self.assertRaises(AtelierError):
            await result(ia, job["job_id"], asset_id=image["id"], image_part=0, web=True)
        with self.assertRaises(AtelierError):
            await result(ia, job["job_id"], asset_id=ident, image_part=index + 1, web=True)

    async def test_attachments_and_replay(self):
        await self.gate(True)
        ia = Atelier(self.http, False)
        with self.assertRaises(AtelierError):
            await Atelier(self.http, True).submit("ia_generate", BASE)
        source = io.BytesIO()
        Image.new("RGB", (1024, 1024), "purple").save(source, format="PNG")
        file = {"file_id": "file_A", "download_url": "https://files.oaiusercontent.com/a?sig=secret"}
        args = dict(BASE, references=[file], reference_roles=["outfit"])
        with patch("atelier.download_file", return_value=source.getvalue()) as fetch:
            job = await ia.submit("ia_generate", args)
            replay = await ia.submit("ia_generate", args)
            self.assertEqual(job["job_id"], replay["job_id"])
            self.assertEqual(fetch.await_count, 1)
            self.assertEqual((await ia.status(job["job_id"], 10))["status"], "completed")
            original = (await ia.job(job["job_id"]))["params"]
            self.assertNotIn("sig=secret", json.dumps(original))
            new = await ia.submit("ia_regenerate", {"source_job_id": job["job_id"], "quality": "high"})
            clone = (await ia.job(new["job_id"]))["params"]
            self.assertEqual(original["refs"], clone["refs"])
            self.assertEqual(original["prompt"], clone["prompt"])
            self.assertEqual(clone["quality"], "high")
            with patch("results.MAX_ORIGINAL", 1):
                fallback = await result(ia, job["job_id"], original=True)
                self.assertEqual(fallback.structuredContent["outputs"][0]["returned"], "preview")
                self.assertIn("転送上限", fallback.structuredContent["message"])
            edit = await ia.submit("ia_edit", {"target": file, "prompt": PROMPT})
            edited = (await ia.job(edit["job_id"]))["params"]
            self.assertEqual(edited["mode"], "polish")
            self.assertEqual(edited["width"], 1024)
            self.assertEqual((await ia.status(edit["job_id"], 10))["status"], "completed")

    async def test_http(self):
        token = secrets.token_urlsafe(32)
        app = http_app(make_server(self.port, False, web=True), 18796, token)
        url = "http://127.0.0.1:18796/mcp"
        async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as http:
            self.assertEqual((await ready(http, url)).status_code, 401)
            http.headers["Authorization"] = "Bearer " + token
            self.assertEqual((await http.get(url, headers={"Origin": "https://example.com"})).status_code, 403)
            async with streamable_http_client(url, http_client=http) as (r, w, _), ClientSession(r, w) as client:
                self.client = client
                await client.initialize()
                self.assertEqual(len((await client.list_tools()).tools), 10)
                self.assertTrue((await self.call("ia_get_capabilities"))["ready"])
                await self.gate(True)
                job = await self.call("ia_generate", **BASE)
                await self.call("ia_get_status", job_id=job["job_id"], wait_seconds=10)
                output = await client.call_tool("ia_get_result", {"job_id": job["job_id"]})
                self.assertEqual(output.structuredContent["status"], "completed")
                self.assertEqual(len(output.meta["previews"]), 1)
                self.assertEqual([item.type for item in output.content], ["text"])
                inspect = await client.call_tool("ia_get_result", {"job_id": job["job_id"], "inspect_image": True})
                self.assertEqual(inspect.content[1].type, "image")
                part = await client.call_tool("ia_get_result", {
                    "job_id": job["job_id"], "asset_id": output.structuredContent["display_ids"][0], "image_part": 0})
                self.assertFalse(part.isError)
                self.assertTrue(part.meta["imagePart"])


class InputTests(unittest.TestCase):
    def test_packages(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            with ZipFile(build(output_dir=directory)) as archive:
                self.assertIn("ia_mcp.py", archive.namelist())
                self.assertIn("launch_mcp.py", archive.namelist())
                self.assertIn("qwen_mcp.py", archive.namelist())
                self.assertIn("upscale.py", archive.namelist())
                self.assertIn("preview.html", archive.namelist())
            tunnel_id = "tunnel_" + "0" * 32
            with ZipFile(build(tunnel_id=tunnel_id, output_dir=directory)) as archive:
                self.assertEqual(set(archive.namelist()), {"mcp.json", "plugin.json", "skills/ia-prompt/SKILL.md"})
                server = json.loads(archive.read("mcp.json"))["mcpServers"]["image-atelier"]
                self.assertNotIn("url", server)
                options = server["extensions"]["com.openai"]
                self.assertEqual(options["tunnelId"], tunnel_id)
                self.assertEqual(options["auth"], {"type": "api_key", "headerScheme": "bearer"})
            with ZipFile(build(app_id="asdk_app_test", output_dir=directory)) as archive:
                self.assertEqual(set(archive.namelist()), {".app.json", "plugin.json", "skills/ia-prompt/SKILL.md"})
                app = json.loads(archive.read(".app.json"))["apps"]["image-atelier"]
                self.assertEqual(app, {"id": "asdk_app_test", "required": True})
                manifest = json.loads(archive.read("plugin.json"))
                self.assertEqual(manifest["extensions"]["com.openai"]["apps"], "./.app.json")
            with self.assertRaises(ValueError):
                build(app_id="plugin_asdk_app_test", output_dir=directory)
            with self.assertRaises(ValueError):
                build(app_id="asdk_app_test", tunnel_id=tunnel_id, output_dir=directory)
            with self.assertRaises(ValueError):
                build(url="https://token@example.com/mcp", output_dir=directory)
            with self.assertRaises(ValueError):
                build(tunnel_id="", output_dir=directory)

    def test_download_hosts(self):
        for url in ("https://127.0.0.1/", "http://files.oaiusercontent.com", "https://not-oaiusercontent.com",
                    "https://files.oaiusercontent.com:8000", "https://files.oaiusercontent.com@localhost"):
            with self.assertRaises(AtelierError):
                check_file_url(url)
        self.assertEqual(check_file_url("https://files.oaiusercontent.com/blob").host, "files.oaiusercontent.com")

    def test_tool_contracts(self):
        for validator in VALIDATORS.values():
            validator.check_schema(validator.schema)


if __name__ == "__main__":
    unittest.main()
