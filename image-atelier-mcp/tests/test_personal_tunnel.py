"""トンネルを明示的に登録した個人接続だけに認証情報を渡す。"""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import personal_tunnel as tunnel
from launch_mcp import client_env


class PersonalTunnelTests(unittest.TestCase):
    def test_generation_keys_do_not_reach_server_or_tunnel(self):
        with patch.dict(os.environ, {'IA_QWEN_API_KEY_TEST':'dummy', 'OPENAI_API_KEY':'dummy',
                                     'CONTROL_PLANE_API_KEY':'test-runtime', 'IA_MCP_TOKEN':'test-token'}):
            for env in (client_env(True), client_env(False), tunnel.client_environment(*self.args)):
                self.assertNotIn('IA_QWEN_API_KEY_TEST',env)
                self.assertNotIn('OPENAI_API_KEY',env)
            self.assertNotIn('CONTROL_PLANE_API_KEY',client_env(False))
            self.assertEqual(client_env(True)['IA_MCP_TOKEN'],'test-token')
            self.assertEqual(os.environ['IA_QWEN_API_KEY_TEST'],'dummy')

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.config = Path(folder) / "test.json"
        self.enterContext(patch.object(tunnel, "CONFIG", self.config))
        self.tid = "tunnel_" + "0" * 32
        self.args = ("test.exe", self.tid, "test-runtime-key", "test-bearer", 18796)
        self.scope = {"id": self.tid, "organization_ids": ["test-org"], "workspace_ids": []}
        self.inspect = self.enterContext(patch.object(tunnel, "inspect_scope", return_value=self.scope))

    def test_no_binding_no_injected_credentials(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "ignored", "MCP_EXTRA_HEADERS": "ignored",
                                     "MCP_SERVER_URL": "https://example.org", "TUNNEL_CLIENT_CONFIG": "ignored"}):
            env = tunnel.client_environment(*self.args)
        self.inspect.assert_not_called()
        self.assertEqual(env["MCP_SERVER_URL"], "http://127.0.0.1:18796/mcp")
        for key in ("OPENAI_API_KEY", "MCP_EXTRA_HEADERS", "IA_LOCAL_AUTH", "TUNNEL_CLIENT_CONFIG"):
            self.assertNotIn(key, env)

    def test_binding_is_restored_and_secrets_are_not_persisted(self):
        tunnel.client_environment(*self.args, bind=True)
        self.assertEqual(tunnel.personal_id(), self.tid)
        stored = self.config.read_text(encoding="utf-8")
        self.assertNotIn("test-bearer", stored)
        self.assertNotIn("test-runtime-key", stored)
        env = tunnel.client_environment(*self.args)
        self.assertEqual(env["MCP_EXTRA_HEADERS"], "Authorization: env:IA_LOCAL_AUTH")
        self.assertEqual(env["IA_LOCAL_AUTH"], "Bearer test-bearer")
        self.assertEqual(env["CONTROL_PLANE_API_KEY"], "test-runtime-key")

    def test_scope_change_stops_startup(self):
        tunnel.client_environment(*self.args, bind=True)
        for change in ({"organization_ids": ["other"]}, {"workspace_ids": ["new"]}):
            self.inspect.return_value = {**self.scope, **change}
            with self.assertRaises(RuntimeError):
                tunnel.client_environment(*self.args)
        self.inspect.side_effect = RuntimeError("確認不可")
        with self.assertRaises(RuntimeError):
            tunnel.client_environment(*self.args)

    def test_ambiguous_scopes_rejected(self):
        for change in ({"id": "wrong"}, {"organization_ids": []}, {"organization_ids": ["a", "b"]},
                       {"workspace_ids": ["a", "b"]}, {"workspace_ids": "invalid"}):
            with self.assertRaises(ValueError):
                tunnel.connection_scope({**self.scope, **change}, self.tid)
        self.assertEqual(tunnel.connection_scope({"id": self.tid, "organization_ids": ["test-org"]}, self.tid),
                         self.scope)
