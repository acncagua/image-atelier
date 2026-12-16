"""IAの履歴を模したデータで会話の境界、検索、分岐、旧ジョブを検証する。"""

from pathlib import Path
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from atelier import AtelierError
from history import History


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.a = History(directory, {"openai/session": "a"})
        self.b = History(directory, {"openai/session": "b"})
        self.jobs = {}

    def add(self, chat, *, target=None, source=None, prompt="画像", status="completed", provider="openai"):
        job_id = str(uuid.uuid4())
        asset_id = uuid.uuid4().hex
        if chat:
            chat.reserve(job_id, source, None)
        self.jobs[job_id] = {
            "id": job_id, "status": status, "created": f"2026-12-16T00:{len(self.jobs):02}:00+00:00",
            "message": "完了",
            "params": {"mode": "polish" if target else "generate", "target": target, "prompt": prompt,
                       "model": "gpt-image-2.6-flare", "provider": provider, "format": "png"},
            "outputs": [{"id": asset_id, "kind": "raw", "width": 1920, "height": 1088}],
        }
        return job_id, asset_id

    async def job(self, key, missing_ok=False):
        return self.jobs.get(key)

    async def api(self, path):
        self.assertEqual(path, "jobs")
        return list(reversed(self.jobs.values()))

    async def test_limits_filters_and_unassigned(self):
        for i in range(35):
            self.add(self.a, prompt="Ｆｏｘ" if i == 4 else "猫" * 150)
        for status in ("failed", "cancelled", "unknown", "queued", "local_error"):
            self.add(self.a, status=status)
        self.add(self.a, provider="mock")
        self.add(self.b)
        old_id, _ = self.add(None)
        recent = await self.a.get(self)
        self.assertEqual(len(recent["items"]), 5)
        self.assertTrue(recent["has_more"])
        self.assertEqual(len(recent["items"][0]["prompt_excerpt"]), 120)
        self.assertEqual(len((await self.a.get(self, limit=20))["items"]), 20)
        search = await self.a.get(self, query="fox", model="gpt-image-2.6-flare",
                                  since="2026-12-16T09:04:00+09:00", before="2026-12-16T00:05:00Z")
        self.assertEqual(len(search["items"]), 1)
        self.assertEqual(search["items"][0]["prompt_excerpt"], "Ｆｏｘ")
        self.assertNotIn("_prompt", search["items"][0])
        self.assertFalse((await self.a.get(self, job_id=old_id))["items"])
        old = await self.a.get(self, scope="all", job_id=old_id)
        self.assertEqual(old["items"][0]["relation"], "unassigned")

    async def test_branches_and_other_chat_boundary(self):
        root, asset = self.add(self.a)
        left, edited = self.add(self.a, target=asset)
        right, _ = self.add(self.a, target=asset)
        redo, _ = self.add(self.a, source=left, target=asset)
        foreign, _ = self.add(self.b, target=edited)
        self.assertEqual([r["job_id"] for r in (await self.a.get(self, job_id=redo))["items"]], [redo, left, root])
        branch = await self.a.get(self, asset_id=asset, direction="children")
        self.assertEqual([r["job_id"] for r in branch["items"]], [right, left])
        self.assertNotIn(foreign, str(branch))
        self.assertEqual((await self.b.get(self, job_id=foreign))["items"][0]["parent_job_id"], None)
        self.assertEqual((await self.a.get(self, asset_id=edited))["items"][0]["child_count"], 1)

    async def test_no_chat_and_unfinished_submission(self):
        missing = History(self.a.directory, {"openai/subject": "a"})
        self.a.reserve(str(uuid.uuid4()), None, None)
        self.assertFalse((await self.a.get(self))["items"])
        self.add(self.a)
        self.assertFalse((await missing.get(self))["items"])
        with self.assertRaises(AtelierError):
            await self.a.get(self, direction="children")
        with self.assertRaises(AtelierError):
            await self.a.get(self, before="2026-12-16")
